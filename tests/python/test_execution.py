"""Exercise the Designer boundary with synthetic controls and a deterministic clock."""

import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pydantic import ValidationError
from test_console import CONTEXT, WINDOW

from power_automate_mcp import execution as api
from power_automate_mcp.automation import execution as native
from power_automate_mcp.automation.canvas import Canvas
from power_automate_mcp.automation.worker import Request, Response
from power_automate_mcp.designer import Control
from power_automate_mcp.sessions import Navigation, Scan, Session, Sessions

_TARGET = WINDOW.identity.model_copy(update={"environment_name": CONTEXT.environment})
_WINDOW = WINDOW.model_copy(update={"identity": _TARGET})


@pytest.mark.parametrize(
    "op,initial,after",
    [
        ("run", "ready", "running"),
        ("run", "ready", "ready"),
        ("run", "ready", "paused"),
        ("resume", "paused", "running"),
        ("resume", "paused", "ready"),
        ("pause", "running", "paused"),
        ("pause", "running", "ready"),
        ("stop", "running", "stopping"),
        ("stop", "paused", "ready"),
        ("stop", "running", "ready"),
    ],
)
@pytest.mark.parametrize(
    "case", ["normal", "disabled", "changed", "duplicate", "missing", "accepted", "cancel"]
)
def test_boundary(op: api.Operation, initial: str, after: str, case: str) -> None:
    """Count actual method entries, including failure after provider acceptance."""
    uia = Mock()
    lib = Mock()
    bar = Mock(CurrentControlType=lib.UIA_StatusBarControlTypeId)
    button = Mock(
        CurrentClassName="Button",
        CurrentControlType=lib.UIA_ButtonControlTypeId,
        CurrentIsOffscreen=False,
        CurrentIsEnabled=case != "disabled",
    )
    marker = Mock(
        CurrentAutomationId="Flow_status_" + initial,
        CurrentIsOffscreen=False,
        CurrentClassName="TextBlock",
        CurrentControlType=lib.UIA_TextControlTypeId,
    )
    pattern = button.GetCurrentPattern.return_value.QueryInterface.return_value
    invoked = 0

    def invoke() -> None:
        nonlocal invoked
        invoked += 1
        marker.CurrentAutomationId = "Flow_status_" + after

        if case == "accepted":
            raise OSError

    if case == "missing":
        pattern.Invoke = None
    else:
        pattern.Invoke = invoke

    stop_owner = Mock()
    stop = Mock(
        CurrentControlType=lib.UIA_ButtonControlTypeId,
        CurrentClassName="Button",
        CurrentIsOffscreen=False,
        CurrentIsEnabled=initial == "paused",
    )
    root = Mock()
    stop.CurrentProcessId = stop_owner.CurrentProcessId = root.CurrentProcessId
    button.CurrentProcessId = bar.CurrentProcessId = root.CurrentProcessId
    guard = Mock(return_value=root)

    def lookup(parent: Mock, scope: object, condition: object) -> list[Mock]:
        if parent is bar:
            if case == "changed" and guard.call_count > 1:
                marker.CurrentAutomationId = (
                    "Flow_status_running" if op == "run" else "Flow_status_ready"
                )

            return [marker]

        if condition == Control.STOP_FLOW and op in ("run", "resume"):
            return [stop_owner]

        if parent is stop_owner:
            return [stop]

        if condition == Control.STATUS_BAR:
            return [bar]

        return [button]

    uia.CreatePropertyCondition.side_effect = lambda prop, key: key
    windows = [_WINDOW] * (2 if case == "duplicate" else 1)
    check = Mock(side_effect=OSError if case == "cancel" else None)
    command = Navigation(target=_TARGET, name=None, execution=op)

    with (
        patch.object(native, "_inspect", return_value=Scan(windows=windows)),
        patch.object(native, "elements", side_effect=lookup),
        patch.object(native, "sleep"),
        patch("power_automate_mcp.automation.console.monotonic", return_value=0),
        patch.object(native, "monotonic", side_effect=[0, 0, 1, 3]),
    ):
        result = native.execute(uia, lib, command, guard, check).execution

    assert result and result.compatible(op)
    assert invoked == int(case in ("normal", "accepted"))
    assert result.dispatched == bool(invoked)

    if case == "disabled":
        assert result.reason == "COMMAND_DISABLED" and result.phase == "control"

    if case == "missing":
        assert result.reason == "CONTROL_UNCONFIRMED" and not result.dispatched

    if case == "changed":
        assert result.reason == "STATE_CHANGED"
        assert result.status == "STATE_CONFLICT"
        assert result.before == initial
        assert result.state == ("running" if op == "run" else "ready")
        assert not result.activity_observed

    if invoked:
        assert result.state == after
        assert result.activity_observed == (
            op in ("run", "resume") and after in ("running", "paused")
        )
        assert (result.status == "EFFECT_UNKNOWN") == (op in ("run", "resume") and after == "ready")


@pytest.mark.parametrize(
    "state",
    ["ready", "paused", "starting", "running", "stopping", "unknown", "errors", "runtime_error"],
)
def test_permissions(state: api.State) -> None:
    """Do not infer permission to resume or start from a shared button."""
    assert api.allowed("run", state) == (state == "ready")
    assert api.allowed("pause", state) == (state == "running")
    assert api.allowed("stop", state) == (state in ("running", "paused"))
    assert api.allowed("resume", state) == (state == "paused")


@pytest.mark.parametrize("op", ["pause", "stop"])
def test_concurrent_control(op: api.Operation) -> None:
    """An ongoing wait must yield the desktop lock between observations."""

    async def check() -> None:
        observed = asyncio.Event()
        release = asyncio.Event()
        scanner = AsyncMock()
        sessions = Sessions(scanner)
        sessions._bindings["s"] = Session(_TARGET, None)
        final: api.State = "paused" if op == "pause" else "ready"

        async def scan(command: Navigation) -> Scan:
            if command.execution == "wait":
                observed.set()
                return Scan(
                    execution=api.Result(
                        operation="wait",
                        status="observed",
                        dispatched=False,
                        state=final if release.is_set() else "running",
                    )
                )

            assert command.execution == op
            release.set()
            return Scan(
                execution=api.Result(
                    operation=op, status="requested", before="running", state=final, dispatched=True
                )
            )

        scanner.scan.side_effect = scan
        request = api.Wait(session_id="s", until="paused" if op == "pause" else "idle")
        with patch.object(api, "_INTERVAL_S", 0):
            task = asyncio.create_task(sessions.execution_request("wait", request))
            await observed.wait()
            result = await sessions.execution_request(
                op, api.Current(session_id="s", target="current")
            )
            assert result.dispatched
            assert (await task).wait == "met"

    asyncio.run(asyncio.wait_for(check(), 2))


def test_timeout() -> None:
    """Preserve confirmed activity when later samples never establish idle."""
    sample = AsyncMock(
        return_value=api.Result(
            operation="wait", status="observed", state="stopping", dispatched=False
        )
    )
    first = api.Result(
        operation="run",
        status="requested",
        before="ready",
        state="running",
        activity_observed=True,
        dispatched=True,
    )

    with (
        patch.object(api, "monotonic", side_effect=[0, 0, 0.5, 1, 2]),
        patch.object(asyncio, "sleep", new_callable=AsyncMock),
    ):
        result = asyncio.run(api.monitor(sample, api.Run(session_id="s", wait_ms=1000), first))

    assert result.wait == "timeout" and result.activity_observed
    assert result.state == "stopping"
    sample.assert_awaited_once()


def test_routes() -> None:
    """Reject ambiguous requests, uncorrelated evidence and impossible effects."""
    with pytest.raises(ValidationError):
        Navigation(target=_TARGET, name=None, inspect="status", execution="run")

    with pytest.raises(ValidationError):
        api.Result(operation="wait", status="requested", dispatched=True)

    with pytest.raises(ValidationError):
        api.Current.model_validate({"session_id": "s", "run_ref": "stale"})

    command = Navigation(target=_TARGET, name=None, execution="run")
    sample = api.Result(operation="wait", status="observed", dispatched=False)
    reply = Response(sequence=1, generation=1, scan=Scan(execution=sample))

    with pytest.raises(ValueError):
        reply.checked(Request(sequence=1, generation=1, command=command))


@pytest.mark.parametrize("problem", ["none", "changed", "block", "disabled", "missing", "partial"])
def test_position(problem: str) -> None:
    """Require an unchanged complete canvas and the correct contextual method."""
    ui = Mock()
    ui.choose.return_value = [2]
    ui.observe.return_value.size = ui.observe.return_value.total = 3
    ui.observe.return_value.foreground = True
    ui.observe.return_value.indexed = True
    ui.bound_frame.return_value = ui.observe.return_value
    ui.uncertain_blocks = set()
    ui.current_menu.return_value.CurrentIsOffscreen = False
    ui.selected.return_value = [2]
    ui.fingerprint.side_effect = ["old", "new" if problem == "changed" else "old"]
    ui.total.return_value = 3
    ui.observe.return_value.rows = {
        i: Mock(ordinal=i, visible=True, action=Mock(position=i, block=problem == "block"))
        for i in range(1, 3 if problem == "partial" else 4)
    }
    item = Mock(
        CurrentClassName="MenuItem",
        CurrentControlType=ui.lib.UIA_MenuItemControlTypeId,
        CurrentIsOffscreen=False,
        CurrentIsEnabled=True,
    )
    ui.by_id.return_value = [item]
    action = Mock()
    ui.invoke.return_value = None if problem == "missing" else action
    request = Navigation(
        target=_TARGET, name=None, execution="run", start_from=api.Start(subflow="Main", position=2)
    )

    with patch.object(native, "enabled_state", return_value=problem != "disabled"):
        if problem == "none":
            submit = native._from_here(ui, request, Mock())
            action.assert_not_called()
            submit()
            action.assert_called_once_with()

        else:
            with pytest.raises(ValueError):
                native._from_here(ui, request, Mock())

            action.assert_not_called()


def test_cancel_wait() -> None:
    """Cancellation propagates without issuing a control or scheduling another sample."""

    async def check() -> None:
        started = asyncio.Event()
        calls = 0

        async def sample() -> api.Result:
            nonlocal calls
            calls += 1
            started.set()
            await asyncio.Event().wait()
            raise AssertionError

        task = asyncio.create_task(api.monitor(sample, api.Wait(session_id="s"), None))
        await started.wait()
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        assert calls == 1

    asyncio.run(asyncio.wait_for(check(), 2))


@pytest.mark.parametrize("state", ["ready", "runtime_error", "errors"])
def test_idle(state: api.State) -> None:
    """Idle covers both error categories without inventing execution success."""
    sample = AsyncMock(
        return_value=api.Result(operation="wait", status="observed", state=state, dispatched=False)
    )
    result = asyncio.run(api.monitor(sample, api.Wait(session_id="s"), None))
    assert result.wait == "met" and result.state == state and not result.activity_observed


@pytest.mark.parametrize("bad", [0, -1, 60001, True, "5000"])
def test_limits(bad: object) -> None:
    """Keep the waiting budget bounded and strictly typed."""
    with pytest.raises(ValidationError):
        api.Wait.model_validate({"session_id": "s", "timeout_ms": bad})


@pytest.mark.parametrize("position", [1, 2, 3])
@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "uncertain",
        "unindexed",
        "size",
        "total",
        "ordinal",
        "missing",
        "block",
        "selection",
        "late_index",
        "subflow",
        "deadline",
        "revision",
        "disabled",
        "closed",
        "menu",
        "item",
        "identity",
        "status",
        "cancel",
        "accepted",
        "focus",
        "tab",
        "action_disabled",
    ],
)
def test_positional_dispatch(position: int, fault: str) -> None:
    """Mutate the workspace during final status sampling and count actual entries."""
    ui = Mock()
    ui.choose.return_value = [position]
    ui.selected.return_value = [position]
    ui.uncertain_blocks = {position} if fault == "uncertain" else set()
    ui.total.return_value = 3
    ui.fingerprint.return_value = "first"
    view = ui.observe.return_value
    ui.bound_frame.return_value = view
    view.indexed = fault != "unindexed"
    view.size = 2 if fault == "size" else 3
    view.total = 4 if fault == "total" else 3
    view.foreground = True
    view.rows = {
        n: Mock(ordinal=n, visible=True, uncertain=False, action=Mock(position=n, block=None))
        for n in range(1, 4)
    }

    if fault == "ordinal":
        view.rows[2].ordinal = 1
    elif fault == "missing":
        del view.rows[2]
    elif fault == "block":
        view.rows[1].action.block = Mock()

    ui.selection_rows = {position: view.rows.get(position)}
    menu = Mock(CurrentIsOffscreen=False)
    ui.context_popup.return_value = menu
    ui.current_menu.return_value = menu
    ui.uia.GetFocusedElement.return_value = menu
    ui.uia.CompareElements.side_effect = lambda a, b: a is b
    item = Mock(
        CurrentClassName="MenuItem",
        CurrentControlType=ui.lib.UIA_MenuItemControlTypeId,
        CurrentIsEnabled=True,
        CurrentIsOffscreen=False,
    )
    ui.by_id.return_value = [item]
    action = Mock(side_effect=OSError if fault == "accepted" else None)
    ui.invoke.return_value = action
    guard = Mock()
    check = Mock()
    stop = Mock(CurrentIsEnabled=False)
    count = 0

    def sample(*args: object) -> api.State:
        nonlocal count
        count += 1

        if action.called:
            return "running"

        if count == 2:
            if fault == "selection":
                ui.selected.return_value = []
            elif fault == "late_index":
                view.indexed = False
            elif fault == "revision":
                ui.fingerprint.return_value = "second"
            elif fault == "disabled":
                item.CurrentIsEnabled = False
            elif fault == "closed":
                menu.CurrentIsOffscreen = True
            elif fault == "menu":
                ui.current_menu.return_value = Mock()
            elif fault == "item":
                ui.by_id.return_value = [Mock()]
            elif fault == "identity":
                guard.side_effect = OSError
            elif fault == "status":
                return "running"
            elif fault == "cancel":
                check.side_effect = OSError
            elif fault == "focus":
                ui.front.side_effect = OSError
            elif fault == "tab":
                ui._selected.side_effect = OSError

        return "ready"

    window = _WINDOW.model_copy(update={"active_tab": "Other"}) if fault == "subflow" else _WINDOW
    request = Navigation(
        target=_TARGET,
        name=None,
        execution="run",
        start_from=api.Start(subflow="Main", position=position),
    )
    with (
        patch.object(native, "Workspace", return_value=ui),
        patch.object(native, "_inspect", return_value=Scan(windows=[window])),
        patch.object(native, "_bar", return_value=Mock()),
        patch.object(native, "_button", return_value=stop),
        patch(
            "power_automate_mcp.automation.console.monotonic",
            return_value=float("inf") if fault == "deadline" else 0,
        ),
        patch.object(native, "enabled_state", return_value=fault != "action_disabled"),
        patch.object(native, "read", side_effect=sample),
    ):
        result = native.execute(ui.uia, ui.lib, request, guard, check).execution

    assert result
    assert action.call_count == int(fault in ("none", "accepted"))
    assert result.dispatched == bool(action.call_count)
    assert result.activity_observed == bool(action.call_count)
    stop.GetCurrentPattern.assert_not_called()

    if fault == "subflow":
        assert result.reason == "SUBFLOW_CHANGED"
        ui.choose.assert_not_called()

    if fault == "deadline":
        assert result.reason == "PREPARATION_EXPIRED" and result.phase == "dispatch"


@pytest.mark.parametrize(
    "op,phase",
    [
        (op, phase)
        for op in ("run", "pause", "resume", "stop", "wait")
        for phase in (
            "initial",
            "first",
            "last",
            "confirmation",
            "duplicate",
            "bar",
            "blocked",
            "control",
            "after",
        )
        if op != "wait" or phase not in ("last", "confirmation", "control", "after")
    ],
)
def test_identity_during_read(op: api.Operation, phase: str) -> None:
    """A mismatched read may neither trigger a command nor confirm its effect."""
    uia = Mock()
    root = Mock()
    guard = Mock(return_value=root)
    button = Mock(CurrentIsEnabled=True)
    stop = Mock(CurrentIsEnabled=op == "resume")
    provider = button.GetCurrentPattern.return_value.QueryInterface.return_value
    toolbar = Mock(
        side_effect=lambda u, lib, r, key: stop if key == "stop" and op != "stop" else button
    )
    inventory = Mock(return_value=Scan(windows=[_WINDOW]))
    bar = Mock(return_value=Mock())
    states: dict[str, api.State] = {
        "run": "ready",
        "pause": "running",
        "resume": "paused",
        "stop": "running",
        "wait": "ready",
    }
    initial = states[op]
    reads = 0

    if phase == "initial":
        guard.side_effect = OSError
    elif phase == "control":
        button.GetCurrentPattern.side_effect = lambda *args: replace_control()
    elif phase == "after":
        provider.Invoke.side_effect = lambda: setattr(guard, "side_effect", OSError)

    def replace_control() -> Mock:
        guard.side_effect = OSError
        return_value: Mock = button.GetCurrentPattern.return_value
        return return_value

    def sample(*args: object) -> api.State:
        nonlocal reads
        reads += 1

        if phase == "duplicate":
            inventory.return_value = Scan(windows=[_WINDOW, _WINDOW])
        elif phase == "bar":
            bar.side_effect = OSError
        elif phase == "blocked":
            guard.side_effect = OSError
        elif (
            (phase == "first" and reads == 1)
            or (phase == "last" and reads == 2)
            or (phase == "confirmation" and provider.Invoke.called)
        ):
            guard.side_effect = OSError

        if provider.Invoke.called:
            if op == "stop":
                return "ready"
            if op == "pause":
                return "paused"
            return "running"

        return initial

    command = Navigation(target=_TARGET, name=None, execution=op)
    with (
        patch.object(native, "_inspect", inventory),
        patch.object(native, "_bar", bar),
        patch.object(native, "_button", toolbar),
        patch.object(native, "read", side_effect=sample),
    ):
        result = native.execute(uia, Mock(), command, guard, Mock()).execution

    assert result
    sent = phase in ("confirmation", "after")
    assert provider.Invoke.call_count == int(sent)
    assert result.dispatched == sent
    assert (
        result.status == "EFFECT_UNKNOWN"
        if sent
        else result.status not in ("requested", "observed")
    )
    assert result.state == "unknown" and not result.activity_observed


@pytest.mark.parametrize("end", ["timeout", "cancel", "close", "watchdog", "broken"])
def test_worker_deadline(end: str) -> None:
    """The observation timer must not retire a healthy generation or consume the next reply."""

    async def check() -> None:
        import sys
        from unittest.mock import patch

        from power_automate_mcp.automation.worker import Worker, frame

        worker = Worker()
        service = Sessions(worker, timeout_s=0.1 if end == "watchdog" else 1.0)
        service._bindings["s"] = Session(_TARGET, None)
        gate = asyncio.Event()
        requests: list[tuple[int, int]] = []
        process = Mock(returncode=None)
        stream = asyncio.StreamReader()
        process.stdout = stream
        process.stdin.drain = AsyncMock()
        process.wait = AsyncMock(return_value=0)
        process.kill.side_effect = stream.feed_eof

        def send(payload: bytes) -> None:
            req = Request.model_validate_json(payload[4:])
            requests.append((req.generation, req.sequence))
            state: api.State = "ready" if req.sequence == 1 else "paused"
            result = api.Result(operation="wait", status="observed", dispatched=False, state=state)
            reply = Response(
                generation=req.generation, sequence=req.sequence, scan=Scan(execution=result)
            )
            if req.sequence == 1:
                gate.set()
                process.reply = frame(reply)
            else:
                stream.feed_data(frame(reply))

        process.stdin.write.side_effect = send
        with (
            patch.object(sys, "platform", "win32"),
            patch("subprocess.CREATE_NO_WINDOW", 0, create=True),
            patch("asyncio.create_subprocess_exec", return_value=process),
            patch("power_automate_mcp.automation.worker.import_module", side_effect=ImportError),
        ):
            request = api.Wait(session_id="s", timeout_ms=40)
            pending = asyncio.create_task(service.execution_request("wait", request))
            await gate.wait()

            if end == "close":
                await service.close()
                assert (await pending).wait == "unavailable"
                assert process.kill.called and not service._pending
                return

            if end == "cancel":
                pending.cancel()

                with pytest.raises(asyncio.CancelledError):
                    await pending

            elif end == "broken":
                stream.feed_eof()
                assert (await pending).wait == "unavailable"
                await service.close()
                assert process.kill.called and not service._pending
                return

            else:
                first = await pending
                assert first.wait == "timeout"
                assert first.status == "UNAVAILABLE" and first.state == "unknown"

            if end == "watchdog":
                await asyncio.gather(*service._pending)
                assert process.kill.called and not service._pending
                await service.close()
                return

            assert not process.kill.called
            assert requests == [(1, 1)]
            stream.feed_data(process.reply)
            second = await service.execution_request(
                "wait", api.Wait(session_id="s", until="paused")
            )
            assert second.wait == "met" and second.state == "paused"
            assert requests == [(1, 1), (1, 2)]
            process.returncode = 0
            await service.close()
            assert not service._pending and not process.kill.called

    asyncio.run(asyncio.wait_for(check(), 2))


@pytest.mark.parametrize("budget", [1, 10, 40, 100, 500, 3000])
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_deadline_edge(budget: int, offset: int) -> None:
    """Only accept replies strictly before the monotonic deadline."""
    clock = Mock(return_value=0.0)

    async def sample() -> api.Result:
        clock.return_value = budget / 1000 + offset / 1000000
        return api.Result(operation="wait", status="observed", state="ready", dispatched=False)

    with patch.object(api, "monotonic", clock):
        result = asyncio.run(api.monitor(sample, api.Wait(session_id="s", timeout_ms=budget), None))

    assert result.wait == ("met" if offset < 0 else "timeout")
    assert result.state == ("ready" if offset < 0 else "unknown")
    assert result.status == ("observed" if offset < 0 else "UNAVAILABLE")


@pytest.mark.parametrize("op", ["wait", "run", "resume"])
def test_identity_between_samples(op: api.Operation) -> None:
    """Keep the last verified observation without crediting a different document."""
    initial = None
    request: api.Wait | api.Run | api.Resume = api.Wait(session_id="s")

    if op != "wait":
        initial = api.Result(
            operation=op,
            status="requested",
            dispatched=True,
            before="ready" if op == "run" else "paused",
            state="running",
            activity_observed=True,
        )
        request = (
            api.Run(session_id="s", wait_ms=1000)
            if op == "run"
            else api.Resume(session_id="s", target="current", wait_ms=1000)
        )

    sample = AsyncMock(
        side_effect=[
            api.Result(operation="wait", status="observed", state="stopping", dispatched=False),
            api.Result(operation="wait", status="TARGET_CHANGED", dispatched=False),
        ]
    )

    with patch.object(api, "_INTERVAL_S", 0):
        result = asyncio.run(api.monitor(sample, request, initial))

    assert result.state == "stopping" and result.wait == "unavailable"
    assert result.activity_observed == (op != "wait")
    assert result.status == ("TARGET_CHANGED" if op == "wait" else "requested")


def test_queued_wait() -> None:
    """A second wait can expire before acquiring the lock without sending a frame."""

    async def check() -> None:
        scanner = AsyncMock()
        sessions = Sessions(scanner)
        sessions._bindings["s"] = Session(_TARGET, None)
        gate = asyncio.Event()
        release = asyncio.Event()

        async def scan(command: Navigation) -> Scan:
            gate.set()
            await release.wait()
            return Scan(
                execution=api.Result(
                    operation="wait", status="observed", state="ready", dispatched=False
                )
            )

        scanner.scan.side_effect = scan
        first = asyncio.create_task(sessions.execution_request("wait", api.Wait(session_id="s")))
        await gate.wait()
        second = await sessions.execution_request("wait", api.Wait(session_id="s", timeout_ms=1))
        assert second.wait == "timeout" and second.status == "UNAVAILABLE"
        release.set()
        assert (await first).wait == "met"
        scanner.scan.assert_awaited_once()
        await sessions.close()
        assert not sessions._pending

    asyncio.run(asyncio.wait_for(check(), 2))


def test_private_evidence() -> None:
    """Transport uncertainty and unverified samples cannot originate in the adapter."""
    for result in (
        api.Result(operation="run", status="EFFECT_UNKNOWN", dispatched=None),
        api.Result(operation="resume", status="EFFECT_UNKNOWN", before="ready", dispatched=True),
        api.Result(operation="wait", status="UNAVAILABLE", state="ready", dispatched=False),
    ):
        assert not result.compatible(result.operation)


@pytest.mark.parametrize("state", ["ready", "paused", "running", "unknown"])
@pytest.mark.parametrize("control", ["enabled", "disabled", "missing", "conflict", "transition"])
def test_capabilities(state: api.State, control: str) -> None:
    """A status query never invokes a control or mistakes Start for Resume."""
    root = Mock()
    button = Mock(CurrentIsEnabled=control != "disabled")
    stop = Mock(CurrentIsEnabled=(state != "ready") != (control == "conflict"))

    def find(uia: object, lib: object, parent: object, op: str) -> Mock:
        if control == "missing":
            raise native.Impediment("CONTROL_NOT_FOUND")

        return stop if op == "stop" else button

    with (
        patch.object(native, "_bar"),
        patch.object(
            native, "read", side_effect=[state, "unknown" if control == "transition" else state]
        ),
        patch.object(native, "_button", side_effect=find),
    ):
        result = native.capabilities(Mock(), Mock(), root, state, "Main", 100)

    button.GetCurrentPattern.return_value.QueryInterface.return_value.Invoke.assert_not_called()
    stop.GetCurrentPattern.return_value.QueryInterface.return_value.Invoke.assert_not_called()
    root.SetFocus.assert_not_called()

    if state == "unknown" or control == "transition":
        assert set(result.model_dump().values()) == {"unknown"}
        return

    assert result.run_from_here == ("unknown" if state == "ready" else "unavailable")
    assert (result.run == "available") == (state == "ready" and control == "enabled")
    assert (result.resume == "available") == (state == "paused" and control == "enabled")
    assert (result.pause == "available") == (
        state == "running" and control in ("enabled", "conflict")
    )

    if control == "missing":
        assert result.stop == ("unavailable" if state == "ready" else "unknown")


@pytest.mark.parametrize(
    "fault", ["none", "hidden", "recycled", "missing", "unknown", "outside", "gap", "size"]
)
def test_virtual_start(fault: str) -> None:
    """Verify a logical margin with an unrelated cached row and no terminal evidence."""
    ui = Mock()
    ui.total.return_value = 100
    ui.choose.return_value = ui.selected.return_value = [55]
    ui.uncertain_blocks = set()
    ui.fingerprint.return_value = "revision"

    rows = {
        n: Mock(ordinal=n, visible=n != 1, action=Mock(position=n, block=None))
        for n in (1, 54, 55, 56)
    }
    frame = Mock(indexed=True, size=100, total=None, foreground=True, rows=rows)
    ui.observe.return_value = ui.bound_frame.return_value = frame

    if fault == "hidden":
        rows[55].visible = False

    elif fault == "missing":
        del rows[55]

    elif fault == "unknown":
        rows[55].ordinal = None

    elif fault == "outside":
        ui.total.return_value = 54

    elif fault == "gap":
        rows[1].visible = True

    menu = Mock(CurrentIsOffscreen=False)
    ui.context_popup.return_value = ui.current_menu.return_value = menu
    ui.uia.GetFocusedElement.return_value = menu
    ui.uia.CompareElements.side_effect = lambda a, b: a is b
    item = Mock(
        CurrentControlType=ui.lib.UIA_MenuItemControlTypeId,
        CurrentIsEnabled=True,
        CurrentIsOffscreen=False,
        CurrentClassName="MenuItem",
    )
    ui.by_id.return_value = [item]
    submit = ui.invoke.return_value
    job = Navigation(
        target=_TARGET,
        name=None,
        execution="run",
        start_from=api.Start(subflow="Main", position=55),
    )

    def recheck() -> None:
        if fault == "recycled":
            rows[55].ordinal = 56

        if fault == "size":
            canvas = object.__new__(Canvas)
            items = [Mock(size=99 if n == 55 else 100, row=row) for n, row in rows.items()]

            with (
                patch.object(canvas, "_property", side_effect=lambda item, key: item.size),
                patch.object(canvas, "_row", side_effect=lambda item: item.row),
            ):
                frame.rows, frame.size = canvas._index(items)

    with patch.object(native, "enabled_state", return_value=True):
        if fault == "none":
            native._from_here(ui, job, recheck)()
            submit.assert_called_once_with()

        else:
            with pytest.raises(native.Impediment) as failed:
                native._from_here(ui, job, recheck)

            assert failed.value.reason == (
                "POSITION_UNAVAILABLE" if fault == "outside" else "POSITION_UNCONFIRMED"
            )
            submit.assert_not_called()

    if fault == "outside":
        ui.choose.assert_not_called()


@pytest.mark.parametrize(
    "op,initial,changed",
    [
        ("run", "ready", "paused"),
        ("resume", "paused", "ready"),
        ("stop", "running", "ready"),
        ("pause", "running", "paused"),
    ],
)
def test_toolbar_final_state(op: api.Operation, initial: str, changed: str) -> None:
    """The last button lookup may outlive the verified execution state."""
    button = Mock(CurrentIsEnabled=True)
    provider = button.GetCurrentPattern.return_value.QueryInterface.return_value
    state = initial
    lookups = 0

    def resolve(uia: object, lib: object, root: object, key: str) -> Mock:
        nonlocal lookups, state

        if key != op:
            return Mock(CurrentIsEnabled=op == "resume")

        lookups += 1

        if lookups == 2:
            state = changed

        return button

    command = Navigation(target=_TARGET, name=None, execution=op)

    with (
        patch.object(native, "_inspect", return_value=Scan(windows=[_WINDOW])),
        patch.object(native, "_bar", return_value=Mock()),
        patch.object(native, "_button", side_effect=resolve),
        patch.object(native, "read", side_effect=lambda *args: state),
    ):
        result = native.execute(Mock(), Mock(), command, Mock(), Mock()).execution

    assert result and result.status == "STATE_CONFLICT" and result.dispatched is False
    assert result.reason == "STATE_CHANGED" and provider.Invoke.call_count == 0
