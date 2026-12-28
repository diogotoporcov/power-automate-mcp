"""Check native debugging guards, privacy, transport and session boundaries."""

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

import pytest
from mcp import types
from pydantic import ValidationError
from test_execution import _TARGET, _WINDOW

from power_automate_mcp import debugging as api
from power_automate_mcp import execution, explore, server
from power_automate_mcp.automation import debugging as native
from power_automate_mcp.automation.execution import Attempt, Impediment
from power_automate_mcp.automation.panels import Refused
from power_automate_mcp.automation.worker import Request, Response, frame
from power_automate_mcp.designer import CanvasControl, Control
from power_automate_mcp.sessions import Navigation, Scan, Session, Sessions
from power_automate_mcp.subflows import UnsafeView

_X = api.Selector(name="X", scope="global")
_READ = api.Read(session_id="s", variables=[_X])
_STEP = api.Step(session_id="s", target="current", mode="next")
_SET = api.SetBreakpoint(session_id="s", subflow="Main", position=1, enabled=True)
_ONE = api.Location(position=1, action="Set variable", breakpoint=False)


@pytest.mark.parametrize(
    "job",
    [
        _STEP,
        _SET,
        _READ,
        api.Context(session_id="s"),
        api.Breakpoints(session_id="s", subflow="Main"),
        api.Breakpoints(session_id="s", subflow="Main", scan_from=5000),
    ],
)
def test_routes(job: api.Request) -> None:
    """Round-trip every private command and reject overlapping routes."""
    command = Navigation(target=_TARGET, name=None, debug=job)
    request = Request(generation=1, sequence=1, command=command)
    assert Request.model_validate_json(frame(request)[4:]) == request

    with pytest.raises(ValidationError):
        Navigation(target=_TARGET, name=None, debug=job, execution="wait")

    scan = Scan(debug=api.Result(status="UNAVAILABLE", dispatched=False))
    reply = Response(generation=1, sequence=1, scan=scan)
    assert Response.model_validate_json(frame(reply)[4:]).checked(request) == scan

    invalid = api.Result(
        status="observed",
        dispatched=False,
        variables=[api.Preview(variable=_X, status="protected")],
        execution_status="running",
    )
    with pytest.raises(ValueError):
        Response(generation=1, sequence=1, scan=Scan(debug=invalid)).checked(request)


@pytest.mark.parametrize(
    "item",
    [
        {},
        {"scope": "local", "name": "X"},
        {"scope": "global", "name": "X", "subflow": "Main"},
        {"variable_ref": "v", "name": "X"},
        {"name": False, "scope": "global"},
        {"scope": "global", "name": "X", "expression": "ignored"},
    ],
)
def test_selectors(item: dict[str, object]) -> None:
    """Reject ambiguous scopes, expressions and mixed references."""
    with pytest.raises(ValidationError):
        api.Variables.model_validate(dict(session_id="s", variables=[item]))


def test_limits() -> None:
    """Bound batches and reject cross-tab reads and contradictory data."""
    with pytest.raises(ValidationError):
        api.Read(session_id="s", variables=[_X] * (api.MAX_VARIABLES + 1))

    with pytest.raises(ValidationError):
        api.Read(
            session_id="s", variables=[_X, api.Selector(scope="local", name="X", subflow="Sub")]
        )

    with pytest.raises(ValidationError):
        api.Preview(variable=_X, status="protected", preview="sensitive")

    with pytest.raises(ValidationError):
        api.SetBreakpoint.model_validate(
            dict(session_id="s", subflow="Main", position=True, enabled=1)
        )


@pytest.mark.parametrize(
    "case",
    [
        "moved",
        "unchanged",
        "ready",
        "pausing",
        "lost",
        "changed",
        "disabled",
        "missing",
        "running",
        "error",
    ],
)
def test_step(case: str) -> None:
    """Count provider entries and distinguish a new marker from an unchanged pause."""
    ui = Mock()
    ui.name = "Main"
    ui.invoke.return_value = None if case == "missing" else Mock()
    button = Mock(CurrentIsEnabled=case != "disabled", CurrentIsOffscreen=False)
    initial = "pausing" if case == "pausing" else "paused"
    last = "ready" if case == "changed" else initial
    state = case if case in ("ready", "running") else "paused"
    after = _ONE.model_copy(update={"position": 2}) if case == "moved" else _ONE
    guard = Mock(return_value=Mock())
    command = Navigation(target=_TARGET, name=None, debug=_STEP)
    scans = [Scan(windows=[_WINDOW])] * 3

    if case == "lost":
        scans[-1] = Scan()

    if case == "error":
        ui.invoke.return_value.side_effect = OSError("private")

    with (
        patch.object(native, "_inspect", side_effect=scans),
        patch.object(native, "_tab", return_value=("Main", False)),
        patch.object(native, "Workspace", return_value=ui),
        patch.object(native, "_button", return_value=button),
        patch.object(native, "_state", side_effect=[initial, last, last, state, state]),
        patch.object(native, "_occurrence", return_value=(_ONE, (1,))),
        patch.object(native, "_marker", return_value=after),
        patch.object(native, "sleep"),
        patch.object(native, "monotonic", side_effect=[0, 1, 3]),
    ):
        result = native.execute(Mock(), Mock(), command, guard, Mock()).debug

    assert isinstance(result, api.Result) and result.compatible(_STEP)
    sent = case not in ("pausing", "changed", "disabled", "missing")
    assert result.dispatched is sent

    if ui.invoke.return_value is not None:
        assert ui.invoke.return_value.call_count == int(sent)

    if case == "moved":
        assert result.status == "position_changed"

    elif case == "running":
        assert result.status == "activity_observed"

    elif sent:
        assert result.status == "EFFECT_UNKNOWN"


@pytest.mark.parametrize("case", ["unchanged", "add", "selection", "other", "lost"])
def test_set(case: str) -> None:
    """Preserve other rows and refuse selection drift before a toggle."""
    ui = Mock()
    ui.name = "Main"
    ui.uncertain_blocks = set()
    ui.choose.return_value = [1]
    ui.selected.return_value = [2] if case == "selection" else [1]
    ui.selection_ids = {1: (1,)}
    ui.menu.return_value.CurrentIsOffscreen = False
    ui.menu.return_value.CurrentName = ui._localized.return_value
    ui.menu.return_value.CurrentControlType = ui.lib.UIA_MenuItemControlTypeId
    enabled = _ONE.model_copy(update={"breakpoint": True})
    other = enabled.model_copy(update={"position": 2})
    ids: list[tuple[int, ...]] = [(1,), (2,)]
    rows = [enabled if case == "unchanged" else _ONE, other]
    final = [enabled, other]
    command = Navigation(target=_TARGET, name=None, debug=_SET)

    if case == "lost":
        final = []

    ui._action_total.return_value = 2

    def inventory(
        workspace: object, size: int, target: int | None
    ) -> tuple[list[tuple[int, ...]], list[api.Location]]:
        if ui.invoke.return_value.called:
            return ids, final.copy()

        return (ids if not ui.selected.called or case != "other" else []), rows.copy()

    with (
        patch.object(native, "_inspect", return_value=Scan(windows=[_WINDOW])),
        patch.object(native, "_tab", return_value=("Main", False)),
        patch.object(native, "Workspace", return_value=ui),
        patch.object(native, "_command", return_value=ui.menu.return_value),
        patch.object(native, "_projection", return_value={1: _action(1), 2: _action(2)}),
        patch.object(native, "_inventory", side_effect=inventory),
        patch.object(native, "_state", return_value="ready"),
        patch.object(native, "wait", side_effect=lambda probe: probe()),
    ):
        result = native.execute(Mock(), Mock(), command, Mock(), Mock()).debug

    assert isinstance(result, api.Result) and result.compatible(_SET)
    assert ui.invoke.return_value.call_count == int(case in ("add", "lost"))

    if case == "lost":
        assert result.status == "EFFECT_UNKNOWN"

    elif case in ("add", "unchanged"):
        assert result.breakpoints == final

    else:
        assert result.status == "UNAVAILABLE"


@pytest.mark.parametrize("value", ["00123", "True", "1.234,56", "  a\nb  ", "😀" * 3000, None])
def test_preview(value: str | None) -> None:
    """Gate native property access on Toggle and preserve localized text verbatim."""
    ui = Mock()
    box = Mock(CurrentIsOffscreen=False, CurrentControlType=ui.lib.UIA_CheckBoxControlTypeId)
    ui.by_id.return_value = [box]
    ui.lib.ToggleState_Off = 0
    ui._pattern.return_value.CurrentToggleState = int(value is None)
    text = Mock(CurrentIsPassword=False, CurrentClassName="TextBlock", CurrentIsOffscreen=False)
    access = PropertyMock(return_value=value or "protected-canary")
    type(text).CurrentName = access
    controls = {
        Control.SENSITIVE: box,
        Control.PREVIEW: text,
        Control.VARIABLE_TEXT_BLOCK: Mock(CurrentName="X"),
    }
    ui.one.side_effect = lambda key, parent: controls[key]
    node = Mock(
        CurrentProcessId=ui.pid,
        CurrentAutomationId=Control.VARIABLES_LIST_ITEM,
        CurrentIsOffscreen=False,
    )
    toggle = ui._pattern.return_value
    ui._pattern.side_effect = lambda item, key: toggle if key == "Toggle" else None
    item = native._preview(ui, node, _X)
    result = api.Result(
        status="observed",
        dispatched=False,
        execution_status="paused",
        active_subflow="Main",
        variables=[item],
    )
    assert result.compatible(_READ)
    assert "protected-canary" not in server._success(result, include_nulls=True).model_dump_json()

    if value is None:
        access.assert_not_called()
        assert item.status == "protected"

    else:
        assert item.preview == value[: api.MAX_PREVIEW] and not item.complete


@pytest.mark.parametrize("case", ["selected", "marked", "ambiguous", "collapsed", "offscreen"])
def test_marker(case: str) -> None:
    """Require a unique Running marker and a matching margin even on selected rows."""
    ui = Mock()
    row = Mock(
        CurrentAutomationId="Set variable",
        CurrentName="Set variable" if case == "offscreen" else "Set variable, Breakpoint",
        CurrentItemStatus="" if case == "selected" else "Running",
        CurrentIsOffscreen=case == "offscreen",
    )
    row.GetRuntimeId.return_value = (1,)
    row.PositionInSet = row.SizeOfSet = 1
    ui._property.side_effect = getattr
    ui._row.return_value.ordinal = 1
    ui._row.return_value.action.position = 3 if case == "collapsed" else 1
    rows = [row, row] if case == "ambiguous" else [row]

    with patch.object(native, "_materialized", return_value=rows):
        marker = native._marker(ui)

    if case == "marked":
        assert marker and marker.position == 1 and marker.breakpoint

    elif case == "offscreen":
        assert marker and marker.position == 1 and marker.breakpoint is None

    else:
        assert marker is None


@pytest.mark.parametrize("case", ["duplicate", "foreign", "disabled", "hidden"])
def test_step_button(case: str) -> None:
    """Resolve the nested button under the requested technical owner only."""
    ui = Mock()
    ui.name = "Main"
    ui.pid = 1
    button = Mock(
        CurrentControlType=ui.lib.UIA_ButtonControlTypeId,
        CurrentClassName="Button",
        CurrentProcessId=2 if case == "foreign" else 1,
        CurrentIsEnabled=case != "disabled",
        CurrentIsOffscreen=case == "hidden",
    )
    ui.root.return_value.CurrentProcessId = ui.pid
    owner = Mock(CurrentProcessId=1)
    matches = [button, button] if case == "duplicate" else [button]
    command = Navigation(target=_TARGET, name=None, debug=_STEP)

    with (
        patch.object(native, "Workspace", return_value=ui),
        patch.object(native, "_inspect", return_value=Scan(windows=[_WINDOW])),
        patch.object(native, "_tab", return_value=("Main", False)),
        patch.object(native, "_state", return_value="paused"),
        patch.object(native, "_occurrence", return_value=(_ONE, (1,))),
        patch(
            "power_automate_mcp.automation.execution.elements",
            side_effect=[[owner], [owner], matches],
        ),
    ):
        result = native.execute(Mock(), Mock(), command, Mock(), Mock()).debug

    assert isinstance(result, api.Result) and not result.dispatched
    assert result.status == ("COMMAND_DISABLED" if case == "disabled" else "UNAVAILABLE")
    ui.invoke.assert_not_called()


def test_reference() -> None:
    """Resolve a flow variable only for the session which issued it."""
    sessions = Sessions(AsyncMock())
    job = explore.Job(request=explore.Variables(session_id="s"))
    variable = explore.Variable(name="X", scope="global", group="flow", subflow=None)
    observation = explore.Observation(
        result=explore.Result(status="listed", items=[variable], total=1, complete=True, returned=1)
    )
    row = sessions._explore.publish(job, 0, "", observation).items[0]
    assert isinstance(row, explore.Variable) and row.variable_ref
    request = api.Variables(
        session_id="s", variables=[api.Reference(variable_ref=row.variable_ref)]
    )
    assert sessions._resolve_variables(request).variables == [_X]

    with pytest.raises(explore.Stale):
        sessions._resolve_variables(request.model_copy(update={"session_id": "other"}))


@pytest.mark.parametrize("mode", ["over", "out"])
def test_advanced_guards(mode: str) -> None:
    """Never use advanced controls to start a flow or step out of Main."""
    with pytest.raises(ValidationError):
        api.Step.model_validate(dict(session_id="s", target="new", mode=mode))

    ui = Mock()
    ui.name = "Main"
    job = _STEP.model_copy(update={"mode": mode})

    with (
        patch.object(native, "_state", return_value="paused"),
        patch.object(native, "_occurrence", return_value=(_ONE, (1,))),
        patch.object(native, "_button") as button,
    ):
        result = native._step(ui, job, Attempt(Mock()), Mock())

    assert result.status == "STATE_CONFLICT"
    button.assert_not_called()


@pytest.mark.parametrize("change", ["tab", "state", "session", "none"])
def test_batch(change: str) -> None:
    """Discard the full batch on loss of the verified document or execution state."""
    ui = Mock()
    ui.name = "Main"
    ui.hwnd = ui.gui.GetForegroundWindow.return_value
    ui.find.return_value = [Mock()]
    ui.by_id.return_value = [ui.one.return_value]
    node = Mock()
    provider = Mock()
    provider.FindItemByProperty.side_effect = lambda start, *_: None if start else node
    ui._pattern.side_effect = lambda item, key: None if key == "VirtualizedItem" else provider
    node.CurrentAutomationId = Control.VARIABLES_LIST_ITEM
    node.CurrentProcessId = ui.pid
    ui.one.return_value.CurrentName = "X"
    node.CurrentIsOffscreen = False
    result = api.Preview(variable=_X, status="displayed", preview="synthetic")
    command = Navigation(target=_TARGET, name=None, debug=_READ)
    ending = Scan() if change == "session" else Scan(windows=[_WINDOW])
    states = ["paused"] * 5 + ["running" if change == "state" else "paused"]
    tabs = [("Main", False)] * 6 + [("Other" if change == "tab" else "Main", False)]

    with (
        patch.object(native, "Workspace", return_value=ui),
        patch.object(native, "_inspect", side_effect=[Scan(windows=[_WINDOW]), ending]),
        patch.object(native, "_tab", side_effect=tabs + [("Main", False)]),
        patch.object(native, "_state", side_effect=states + ["paused", "paused"]),
        patch.object(native, "_preview", return_value=result) as preview,
    ):
        scan = native.execute(Mock(), Mock(), command, Mock(), Mock())

    preview.assert_called()
    assert ("synthetic" in scan.model_dump_json()) == (change == "none")


def test_wait_and_step() -> None:
    """Allow Step through the same connection between Wait samples."""

    async def check() -> None:
        scanner = AsyncMock()
        sessions = Sessions(scanner)
        sessions._bindings["s"] = Session(_TARGET, None)
        observed = asyncio.Event()
        invoked = 0

        async def scan(command: Navigation) -> Scan:
            nonlocal invoked

            if command.execution == "wait":
                observed.set()
                return Scan(
                    execution=execution.Result(
                        operation="wait",
                        status="observed",
                        dispatched=False,
                        state="paused" if invoked else "ready",
                    )
                )

            invoked += 1
            assert isinstance(command.debug, api.Step) and command.debug.session_id == "internal"
            return Scan(
                debug=api.Result(
                    status="pause_observed", execution_status="paused", dispatched=True
                )
            )

        scanner.scan.side_effect = scan
        request = execution.Wait(session_id="s", until="paused")

        with patch.object(execution, "_INTERVAL_S", 0):
            task = asyncio.create_task(sessions.execution_request("wait", request))
            await observed.wait()
            result = await sessions.debug_request(
                api.Step(session_id="s", target="new", mode="next")
            )
            assert (
                isinstance(result, api.Result) and result.dispatched and (await task).wait == "met"
            )

        assert invoked == 1
        await sessions.close()

    asyncio.run(asyncio.wait_for(check(), 2))


@pytest.mark.parametrize(
    "job", [_READ, _STEP, api.Inspect(session_id="s", name="X", scope="global")]
)
def test_cancellation(job: api.Request | api.Inspect) -> None:
    """Cancel a blocked worker call without issuing another command."""

    async def check() -> None:
        started = asyncio.Event()
        cancelled = asyncio.Event()
        scanner = AsyncMock()
        sessions = Sessions(scanner)
        sessions._bindings["s"] = Session(_TARGET, None)

        async def blocked(command: Navigation) -> Scan:
            assert command.debug
            started.set()

            try:
                await asyncio.Event().wait()

            finally:
                cancelled.set()

            raise AssertionError

        scanner.scan.side_effect = blocked
        task = asyncio.create_task(sessions.debug_request(job))
        await started.wait()
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        await cancelled.wait()
        await sessions.close()
        scanner.scan.assert_awaited_once()

    asyncio.run(asyncio.wait_for(check(), 2))


def test_timeout() -> None:
    """Never retry a missing worker receipt or claim that an effect was prevented."""

    async def check() -> None:
        scanner = AsyncMock()
        scanner.scan.return_value = Scan(failure="AUTOMATION_TIMEOUT")
        sessions = Sessions(scanner)
        assert (await sessions.debug_request(_STEP)).status == "INVALID_SESSION"
        sessions._bindings["s"] = Session(_TARGET, None)
        result = await sessions.debug_request(_STEP)
        assert (
            isinstance(result, api.Result)
            and result.dispatched is None
            and result.status == "EFFECT_UNKNOWN"
        )
        scanner.scan.assert_awaited_once()
        await sessions.close()

    asyncio.run(check())


def _workspace() -> Mock:
    ui = Mock()
    ui.name = "Child"
    ui.pid = 1
    ui.hwnd = ui.gui.GetForegroundWindow.return_value
    ui.uia.CompareElements.side_effect = lambda left, right: left is right

    return ui


def _action(position: int, name: str = "Set variable") -> Mock:
    row = Mock(
        CurrentAutomationId=name,
        CurrentItemStatus="",
        CurrentName=name,
        CurrentIsOffscreen=False,
        PositionInSet=position,
        SizeOfSet=2,
    )
    row.GetRuntimeId.return_value = (position,)
    row.margin.action.position = position
    row.margin.ordinal = position
    row.margin.visible = True

    return row


@pytest.mark.parametrize("mode", ["next", "over", "out", "toggle"])
@pytest.mark.parametrize(
    "change",
    [
        "main",
        "sibling",
        "document",
        "environment",
        "disabled",
        "hidden",
        "replace",
        "missing",
        "cancel",
        "margin",
        "ordinal",
        "reorder",
        "first",
        "resolve",
        "verify",
        "expired",
        "accepted",
        "success",
    ],
)
def test_dispatch_boundary(mode: str, change: str) -> None:
    """Count actual entries and capture the selection at provider entry."""
    _dispatch(mode, change)


@pytest.mark.parametrize("mode", ["next", "over", "out"])
@pytest.mark.parametrize("change", ["ambiguous", "lost", "remapped", "ended", "marker", "return"])
def test_step_boundary(mode: str, change: str) -> None:
    """Require the same marked occurrence until dispatch, allowing a legitimate return."""
    _dispatch(mode, change)


@pytest.mark.parametrize(
    "change",
    [
        "selection",
        "revision",
        "block",
        "external",
        "other",
        "owner",
        "gone",
        "virtual",
        "incomplete",
        "remove",
        "already_on",
        "already_off",
        "unconfirmed",
    ],
)
def test_breakpoint_boundary(change: str) -> None:
    """Verify requested state against a complete, ordered canvas and owned menu."""
    _dispatch("toggle", change)


def _dispatch(mode: str, change: str) -> None:
    toggle = mode == "toggle"
    ui = _workspace()
    active = ui.name
    document = Scan(windows=[_WINDOW])
    guard = Mock()
    check = Mock()
    ui.uncertain_blocks = set()
    ui.choose.return_value = [1]
    ui.selected.return_value = [1]
    ui.selection_ids = {1: (1,)}
    ui.fingerprint.return_value = "initial"
    ui._action_total.return_value = 2
    first = _action(1, "Run subflow" if mode == "over" else "Set variable")
    second = _action(2)
    rows = [first, second]
    enabled = change not in ("remove", "already_off")

    if toggle:
        ui.name = active = "Main"
        second.CurrentName += ", Breakpoint"

        if change in ("already_on", "remove"):
            first.CurrentName += ", Breakpoint"

        job: api.Request = _SET.model_copy(update={"enabled": enabled})

    else:
        first.CurrentItemStatus = "Running"
        job = _STEP.model_copy(update={"mode": mode})

    owner = Mock(CurrentName="debug", CurrentProcessId=1, CurrentIsOffscreen=False)
    button = Mock(
        CurrentClassName="MenuItem" if toggle else "Button",
        CurrentName="toggle_breakpoint",
        CurrentProcessId=1,
        CurrentControlType=ui.lib.UIA_MenuItemControlTypeId
        if toggle
        else ui.lib.UIA_ButtonControlTypeId,
        CurrentIsOffscreen=False,
        CurrentIsEnabled=True,
    )
    ui._localized.side_effect = str
    ui.menu.return_value = button
    ui.uia.ControlViewWalker.GetParentElement.return_value = owner
    ui._property.side_effect = getattr
    entries: list[int] = []
    states = 0
    current = button
    parent = owner
    selection = 1

    def find(root: Mock, key: str, value: str, **kwargs: object) -> list[Mock]:
        if value == "ListBoxItem":
            return rows

        if root is parent:
            return [current]

        return [parent]

    def read_row(node: Mock) -> Mock:
        nonlocal active

        if change == "marker":
            active = "Main"

        margin: Mock = node.margin

        return margin

    def invoke() -> None:
        nonlocal active
        entries.append(selection)

        if change == "accepted":
            guard.side_effect = RuntimeError
            raise OSError

        if toggle and change != "unconfirmed":
            first.CurrentName = "Set variable, Breakpoint" if enabled else "Set variable"

        if change == "return":
            active = "Main"

    def resolve(node: Mock) -> object:
        nonlocal active

        if change == "resolve":
            active = "Other"

        return None if change == "missing" else invoke

    def inspect(*args: object, **kwargs: object) -> Scan:
        nonlocal active

        if states == 2 and change == "verify":
            active = "Other"

        return document

    def state(workspace: object) -> str:
        nonlocal states, active, document, current, parent, selection
        states += 1

        if entries:
            return "ready" if toggle else "paused" if change == "return" else "running"

        if states == 1 and change == "first":
            active = "Other"

        if states == 2:
            if change in ("main", "sibling"):
                active = "Main" if change == "main" and not toggle else "Other"

            elif change == "document":
                document = Scan()

            elif change == "environment":
                guard.side_effect = UnsafeView("VIEW_CHANGED")

            elif change == "disabled":
                button.CurrentIsEnabled = False

            elif change == "hidden":
                button.CurrentIsOffscreen = True

            elif change == "replace":
                current = Mock(wraps=button)

            elif change == "cancel":
                check.side_effect = RuntimeError

            elif change == "margin":
                first.margin.action.position = 2

            elif change == "ordinal":
                first.PositionInSet = 2

            elif change == "reorder":
                rows.reverse()

            elif change == "lost":
                first.CurrentItemStatus = ""

            elif change == "ambiguous":
                second.CurrentItemStatus = "Running"

            elif change == "remapped":
                first.GetRuntimeId.return_value = (3,)

            elif change == "ended":
                return "ready"

            elif change == "selection":
                selection = 2
                ui.selected.return_value = [2]

            elif change == "revision":
                ui.fingerprint.return_value = "changed"

            elif change == "block":
                ui.uncertain_blocks = {1}

            elif change == "external":
                first.CurrentName += ", Breakpoint"

            elif change == "other":
                second.CurrentName = "Set variable"

            elif change == "owner":
                parent = Mock(CurrentName="Other")

            elif change == "gone":
                ui.find.side_effect = lambda *args, **kwargs: (
                    rows if args[2] == "ListBoxItem" else []
                )

            elif change == "virtual":
                second.CurrentIsOffscreen = True

            elif change == "incomplete":
                second.SizeOfSet = 3

        return "ready" if toggle else "paused"

    ui.find.side_effect = find
    ui._row.side_effect = read_row
    ui.invoke.side_effect = resolve
    command = Navigation(target=_TARGET, name=None, debug=job)

    with (
        patch.object(native, "_inspect", side_effect=inspect),
        patch.object(native, "_tab", side_effect=lambda *_: (active, False)),
        patch.object(native, "Workspace", return_value=ui),
        patch.object(
            native,
            "toolbar_button",
            side_effect=lambda *args: current,
        ),
        patch.object(native, "_state", side_effect=state),
        patch(
            "power_automate_mcp.automation.console.monotonic",
            return_value=float("inf") if change == "expired" else 0,
        ),
        patch.object(native, "wait", side_effect=lambda probe: probe()),
    ):
        scan = native.execute(Mock(), Mock(), command, guard, check)

    sent = change in ("success", "accepted", "return", "remove", "unconfirmed")
    assert entries == ([1] if sent else [])
    result = scan.debug

    if scan.failure:
        assert not sent and change in ("environment", "document")
        return

    assert isinstance(result, api.Result) and result.dispatched is sent and result.compatible(job)

    if change in ("already_on", "already_off"):
        ui.menu.assert_not_called()
        assert result.status == "unchanged"

    elif change in ("accepted", "unconfirmed"):
        assert result.status == "EFFECT_UNKNOWN"

    elif change == "return":
        assert result.status == "position_changed"

    elif sent and toggle:
        assert result.status == "changed"
        assert [x.position for x in result.breakpoints or []] == ([1, 2] if enabled else [2])

    elif sent:
        assert result.status == "activity_observed"


@pytest.mark.parametrize(
    "change",
    [
        "protected",
        "sensitive",
        "late_sensitive",
        "missing",
        "box",
        "pattern",
        "indeterminate",
        "password",
        "during",
        "confirmation",
        "preview",
        "hidden",
        "name",
        "item",
        "virtual",
        "focus",
        "scope",
        "list",
        "panel",
        "tab",
        "document",
        "environment",
        "execution",
        "batch",
        "success",
        "individual",
        "exception",
    ],
)
def test_privacy_boundary(change: str, caplog: pytest.LogCaptureFixture) -> None:
    """Follow a synthetic preview through the worker frame and both MCP projections."""
    ui = _workspace()
    guard = Mock()
    tab = Mock()
    listing = Mock()
    node = Mock(
        CurrentAutomationId=Control.VARIABLES_LIST_ITEM,
        CurrentProcessId=ui.pid,
        CurrentIsOffscreen=False,
        CurrentHasKeyboardFocus=True,
    )
    box = Mock(CurrentControlType=ui.lib.UIA_CheckBoxControlTypeId, CurrentIsOffscreen=False)
    text = Mock(
        CurrentIsPassword=change == "password",
        CurrentIsOffscreen=False,
        CurrentClassName="TextBlock",
    )
    label = Mock(CurrentName="X")
    controls = {
        Control.SENSITIVE: box,
        Control.GLOBAL_TAB: tab,
        Control.VARIABLE_TEXT_BLOCK: label,
        Control.PREVIEW: text,
        Control.VARIABLES_SIDE_PANEL_ITEM: Mock(),
        Control.FLOW_VARIABLES_EXPANDER: Mock(),
    }
    ui.lib.ToggleState_Off = 0
    provider = Mock(CurrentIsSelected=True, CurrentToggleState=int(change == "protected"))
    current = node
    virtual = False
    active = ui.name
    document = Scan(windows=[_WINDOW])
    sentinel = "SYNTHETIC_" + change
    accesses = states = 0
    variables = [_X]

    if change in ("batch", "individual"):
        variables.append(api.Selector(name="Y", scope="global"))

    def content() -> str:
        nonlocal accesses, current, virtual
        accesses += 1

        if change == "sensitive":
            provider.CurrentToggleState = 1

        elif change == "missing":
            controls.pop(Control.SENSITIVE)

        elif change == "box":
            controls[Control.SENSITIVE] = Mock()

        elif change == "during" or (change == "confirmation" and accesses == 2):
            text.CurrentIsPassword = True

        elif change == "preview":
            controls[Control.PREVIEW] = Mock()

        elif change == "hidden":
            text.CurrentIsOffscreen = True

        elif change == "name":
            label.CurrentName = "Other"

        elif change == "item":
            current = Mock()

        elif change == "virtual":
            virtual = True

        elif change == "focus":
            node.CurrentHasKeyboardFocus = False

        elif change == "scope":
            provider.CurrentIsSelected = False

        elif change == "panel":
            controls[Control.VARIABLES_SIDE_PANEL_ITEM] = Mock()

        elif change == "list":
            ui.find.return_value = [Mock()]

        elif change == "exception":
            raise ValueError(sentinel)

        return sentinel

    def state(workspace: object) -> str:
        nonlocal states, document, active
        states += 1

        if states == len(variables) + 4:
            if change == "late_sensitive":
                provider.CurrentToggleState = 1

            elif change == "tab":
                active = "Other"

            elif change in ("document", "batch"):
                document = Scan()

            elif change == "environment":
                guard.side_effect = UnsafeView("VIEW_CHANGED")

            elif change == "execution":
                return "running"

        return "paused"

    def match(start: Mock | None, prop: object, name: str) -> Mock | None:
        if start or (change == "individual" and name == "Y"):
            return None

        label.CurrentName = name
        return current

    def pattern(item: Mock, key: str) -> Mock | None:
        if key == "VirtualizedItem":
            return provider if virtual else None

        if key == "Toggle" and change == "pattern":
            return None

        return provider

    if change == "indeterminate":
        provider.CurrentToggleState = 2

    type(text).CurrentName = PropertyMock(side_effect=content)
    provider.FindItemByProperty.side_effect = match
    ui.variant.side_effect = str
    ui.one.side_effect = lambda key, *_: controls[key]
    ui.by_id.side_effect = lambda key, *_: [controls[key]]
    ui._pattern.side_effect = pattern
    ui.find.return_value = [listing]
    job = api.Read(session_id="s", variables=variables)
    command = Navigation(target=_TARGET, name=None, debug=job)

    with (
        patch.object(native, "Workspace", return_value=ui),
        patch.object(native, "_inspect", side_effect=lambda *args, **kwargs: document),
        patch.object(native, "_tab", side_effect=lambda *_: (active, False)),
        patch.object(native, "_state", side_effect=state),
        patch.object(native, "wait", side_effect=lambda probe: probe()),
    ):
        scan = native.execute(Mock(), Mock(), command, guard, Mock())

    if change in ("protected", "password", "indeterminate", "pattern"):
        assert accesses == 0

    elif change in ("batch", "confirmation"):
        assert accesses == (4 if change == "batch" else 2)

    else:
        assert accesses >= 1

    request = Request(generation=1, sequence=1, command=command)
    reply = Response(generation=1, sequence=1, scan=scan)
    wire = frame(reply)
    checked = Response.model_validate_json(wire[4:]).checked(request)

    async def project() -> tuple[str, str]:
        scanner = AsyncMock()
        scanner.scan.return_value = checked
        sessions = Sessions(scanner)
        sessions._bindings["s"] = Session(_TARGET, None)
        params = types.CallToolRequestParams(
            name="desktop_variable_read", arguments=job.model_dump()
        )
        result = await server.session_call(sessions, params)
        await sessions.close()

        return str(result.content), str(result.structured_content)

    projections = asyncio.run(project())
    allowed = change in ("success", "individual")
    assert sentinel not in caplog.text

    for model in (scan, reply, checked):
        assert sentinel not in str(model) and sentinel not in repr(model)

    for output in (scan.model_dump_json(), str(wire), *projections):
        if (sentinel in output) != allowed:
            pytest.fail("Unexpected preview disclosure or omission", pytrace=False)

    if change == "individual":
        assert isinstance(scan.debug, api.Result) and scan.debug.variables
        assert [v.status for v in scan.debug.variables] == ["displayed", "unavailable"]


@pytest.mark.parametrize(
    "case", ["visible", "cached", "missing", "recycled", "unknown", "duplicate"]
)
def test_virtual_pause(case: str) -> None:
    """Use the marked absolute margin even when identical neighbors are off screen."""
    ui = _workspace()
    rows = [_action(n) for n in (1, 78, 79, 80)]

    for row in rows:
        row.SizeOfSet = 250

    rows[0].CurrentIsOffscreen = True
    marked = rows[2]
    marked.CurrentItemStatus = "Running"
    marked.CurrentIsOffscreen = case == "cached"
    ui.find.return_value = rows
    ui._row.side_effect = lambda x: x.margin
    ui._property.side_effect = getattr

    if case == "missing":
        marked.CurrentItemStatus = ""

    elif case == "recycled":
        marked.GetRuntimeId.side_effect = [(79,), (80,)]

    elif case == "unknown":
        marked.PositionInSet = None

    elif case == "duplicate":
        rows[1].CurrentItemStatus = "Running"

    location = native._marker(ui)
    commands = native._steps("paused", "Main", location, True, True, True)
    assert commands.out == commands.over == "unavailable"

    if case in ("visible", "cached"):
        assert location and location.position == 79
        assert commands.next == "available"

    else:
        assert location is None
        assert commands.next == "unavailable"

    ui.choose.assert_not_called()


def test_unlocated_step() -> None:
    """Explain the missing prerequisite separately from the observed pause."""
    ui = _workspace()

    with (
        patch.object(native, "_state", return_value="paused"),
        patch.object(native, "_occurrence", return_value=None),
    ):
        result = native._step(ui, _STEP, Attempt(Mock()), Mock())

    assert result.status == "STATE_CONFLICT" and result.dispatched is False
    assert result.execution_status == "paused" and result.reason == "LOCATION_UNCONFIRMED"
    ui.invoke.assert_not_called()


@pytest.mark.parametrize(
    "target,mode", [("new", "next"), ("current", "next"), ("current", "over"), ("current", "out")]
)
def test_step_final_state(target: str, mode: str) -> None:
    """A document check may cross into a different execution even with the same button."""
    ui = _workspace()
    state = "ready" if target == "new" else "paused"
    changed = "paused" if target == "new" else "ready"
    button = Mock(CurrentIsEnabled=True, CurrentIsOffscreen=False)
    job = _STEP.model_copy(update={"target": target, "mode": mode})
    mark = _ONE.model_copy(update={"action": "Run subflow"})
    checks = 0

    def inspect(*args: object, **kwargs: object) -> Scan:
        nonlocal checks, state
        checks += 1

        if checks == 2:
            state = changed

        return Scan(windows=[_WINDOW])

    def sample(workspace: object) -> str:
        return "running" if ui.invoke.return_value.called else state

    with (
        patch.object(native, "_inspect", side_effect=inspect),
        patch.object(native, "_tab", return_value=("Child", False)),
        patch.object(native, "Workspace", return_value=ui),
        patch.object(native, "_button", return_value=button),
        patch.object(native, "_state", side_effect=sample),
        patch.object(native, "_occurrence", return_value=(mark, (1,))),
    ):
        result = native.execute(
            Mock(), Mock(), Navigation(target=_TARGET, name=None, debug=job), Mock(), Mock()
        ).debug

    assert isinstance(result, api.Result) and result.compatible(job)
    assert ui.invoke.return_value.call_count == 0
    assert result.status == "STATE_CONFLICT" and result.dispatched is False
    assert result.execution_status == changed and result.reason == "STATE_CHANGED"


@pytest.mark.parametrize(
    "case",
    [
        "full",
        "partial",
        "resume",
        "empty",
        "gap",
        "duplicate",
        "stalled",
        "recycled",
        "changed",
        "lost",
        "ambiguous",
        "remapped",
        "missing",
    ],
)
def test_progressive_breakpoints(case: str) -> None:
    """Verify coverage across overlapping viewports, including a large repeated sequence."""
    ui = _workspace()
    size = 5000
    width = 25
    first = 2501 if case == "resume" else 1
    request = api.Breakpoints(session_id="s", subflow=ui.name, scan_from=first)
    scroll = Mock(
        CurrentVerticalScrollPercent=0.0,
        CurrentVerticalViewSize=width * 100 / size,
        CurrentVerticallyScrollable=True,
    )
    ui._pattern.return_value = scroll
    ui._action_total.return_value = size
    ui._property.side_effect = getattr
    ui._row.side_effect = lambda node: node.margin
    marked = set() if case == "empty" else {1, 25, 2501, size, *range(100, 310)}
    position = 1

    def seek(horizontal: float, percent: float) -> None:
        nonlocal position
        position = 1 + round(percent * (size - width) / 100)
        scroll.CurrentVerticalScrollPercent = percent

    def advance(*args: object) -> None:
        nonlocal position
        position += width - 1

        if case == "changed":
            ui._action_total.return_value = size - 1

        if case == "gap":
            position += 2

        if case == "stalled":
            position = 1

        scroll.CurrentVerticalScrollPercent += 0.1

    def materialize(*args: object) -> list[SimpleNamespace]:
        rows = []

        for n in range(position, min(position + width, size + 1)):
            label = {1: "Comment", 2: "If", 3: "End"}.get(n, "Set variable")
            identifier = n + size if case == "recycled" and n == position == width else n
            row = SimpleNamespace(
                CurrentAutomationId=label,
                CurrentName=label + (", Breakpoint" if n in marked else ""),
                PositionInSet=n,
                SizeOfSet=size,
                CurrentIsOffscreen=False,
                GetRuntimeId=lambda key=identifier: (key,),
                margin=SimpleNamespace(
                    visible=True, ordinal=n, action=SimpleNamespace(position=n, name=label)
                ),
            )
            rows.append(row)

        if case == "duplicate":
            rows.append(rows[-1])

        elif case == "lost":
            rows[2].SizeOfSet = size - 1

        elif case == "ambiguous":
            rows[1].CurrentName = "Unknown"

        elif case == "remapped":
            rows[1].margin.action.position += 1

        elif case == "missing":
            rows[2].CurrentIsOffscreen = True

        return rows

    scroll.SetScrollPercent.side_effect = seek
    scroll.Scroll.side_effect = advance
    command = Navigation(target=_TARGET, name=None, debug=request)

    with (
        patch.object(native, "_inspect", return_value=Scan(windows=[_WINDOW])),
        patch.object(native, "_tab", return_value=(ui.name, False)),
        patch.object(native, "Workspace", return_value=ui),
        patch.object(native, "_materialized", side_effect=materialize),
        patch.object(native, "_state", return_value="ready"),
        patch.object(native, "_SCAN_S", 0 if case == "partial" else 30),
    ):
        result = native.execute(Mock(), Mock(), command, Mock(), Mock()).debug

    assert isinstance(result, api.Result) and result.compatible(request)
    assert result.dispatched is False
    ui.choose.assert_not_called()

    if case in ("partial", "resume"):
        assert result.status == "partial" and result.breakpoints is None
        page = result.breakpoint_page
        assert page and page.first == first and page.total == size
        assert page.last == (width if case == "partial" else size)
        assert [x.position for x in page.items] == sorted(
            n for n in marked if first <= n <= page.last
        )
        assert not result.compatible(request.model_copy(update={"scan_from": first + 1}))

    elif case in ("full", "empty"):
        assert result.status == "observed" and result.breakpoints is not None
        assert [x.position for x in result.breakpoints] == sorted(marked)
        assert scroll.CurrentVerticalScrollPercent == 0

    else:
        assert result.status == "UNAVAILABLE" and result.breakpoints is None
        assert scroll.Scroll.call_count <= (13 if case == "gap" else 3)


@pytest.mark.parametrize("enabled", [True, False])
def test_direct_breakpoint(enabled: bool) -> None:
    """Reacquire only the exact destination without enumerating its predecessors."""
    ui = _workspace()
    ui._action_total.return_value = 5000
    ui._property.side_effect = getattr
    ui._row.side_effect = lambda item: item.margin
    target = _action(4000)
    target.SizeOfSet = 5000
    initial = _action(1)
    initial.SizeOfSet = 5000

    if enabled:
        target.CurrentName += ", Breakpoint"

    ui.find.side_effect = lambda *args, **kw: [target if ui.goto.called else initial]
    request = _SET.model_copy(update={"position": 4000, "enabled": enabled, "subflow": ui.name})

    with patch.object(native, "_state", return_value="ready"):
        result = native._breakpoints(ui, request, Attempt(Mock()), Mock())

    assert result.compatible(request) and result.status == "unchanged"
    assert result.breakpoints is None and result.breakpoint_target
    assert (
        result.breakpoint_target.position == 4000 and result.breakpoint_target.breakpoint is enabled
    )
    ui.goto.assert_called_once_with(4000)
    ui.menu.assert_not_called()
    assert all(call.args[0] is target for call in ui._row.call_args_list)


def test_breakpoint_partial_receipt() -> None:
    """A partial search cannot masquerade as an empty subflow or a Set receipt."""
    job = api.Breakpoints(session_id="s", subflow="Main", scan_from=1)
    page = api.BreakpointPage(first=1, last=99, total=5000, items=[])
    result = api.Result(
        status="partial",
        dispatched=False,
        execution_status="ready",
        active_subflow="Main",
        breakpoint_page=page,
    )
    request = Request(
        generation=1, sequence=2, command=Navigation(target=_TARGET, name=None, debug=job)
    )
    reply = Response(generation=1, sequence=2, scan=Scan(debug=result))
    assert Response.model_validate_json(frame(reply)[4:]).checked(request).debug == result
    assert not result.compatible(_SET)
    assert not result.compatible(job.model_copy(update={"scan_from": None}))

    with pytest.raises(ValidationError):
        api.Result.model_validate({**result.model_dump(), "breakpoints": []})

    with pytest.raises(ValidationError):
        api.BreakpointPage(
            first=2, last=3, total=8, items=[_ONE.model_copy(update={"breakpoint": True})]
        )


@pytest.mark.parametrize(
    "reason", ["POSITION_UNAVAILABLE", "POSITION_UNCONFIRMED", "INVENTORY_INCOMPLETE"]
)
def test_breakpoint_no_target(reason: str) -> None:
    """An incomplete passive projection must never scroll or confirm absence."""
    ui = _workspace()
    ui._action_total.return_value = 120
    ui._property.side_effect = getattr
    row = _action(10)
    row.SizeOfSet = 120
    ui.find.return_value = [row]
    request: api.BreakpointRequest = api.Breakpoints(session_id="s", subflow=ui.name)

    if reason != "INVENTORY_INCOMPLETE":
        request = _SET.model_copy(
            update={
                "subflow": ui.name,
                "position": 121 if reason == "POSITION_UNAVAILABLE" else 110,
            }
        )

    with (
        patch.object(native, "_state", return_value="ready"),
        pytest.raises(Impediment) as failed,
    ):
        native._breakpoints(ui, request, Attempt(Mock()), Mock())

    assert failed.value.reason == reason
    assert ui.goto.call_count == int(reason == "POSITION_UNCONFIRMED")
    ui.menu.assert_not_called()
    ui._pattern.assert_not_called()


@pytest.mark.parametrize("text", ["private-canary", "Run subflow", "secret, Breakpoint"])
def test_comment_identity(text: str) -> None:
    """Never publish a comment ID or use its text as an executable template."""
    ui = _workspace()
    ui._action_total.return_value = 1
    ui._property.side_effect = getattr
    row = _action(1, text)
    row.SizeOfSet = 1
    row.margin.action.name = "Comment"
    ui.find.return_value = [row]
    ui._row.return_value = row.margin
    request = _SET.model_copy(update={"subflow": ui.name})

    with patch.object(native, "_state", return_value="ready"):
        observed = native._breakpoints(
            ui, request.model_copy(update={"enabled": False}), Attempt(Mock()), Mock()
        )
        assert observed.breakpoint_target and observed.breakpoint_target.action == "Comment"
        assert text not in observed.model_dump_json()

        with pytest.raises(Impediment) as failed:
            native._breakpoints(ui, request, Attempt(Mock()), Mock())

    assert failed.value.reason == "BREAKPOINT_UNSUPPORTED"
    ui.menu.assert_not_called()


@pytest.mark.parametrize("template", ["Region", "If", "Loop"])
@pytest.mark.parametrize("enabled", [True, False])
def test_parameterized_template(template: str, enabled: bool) -> None:
    """Recognize a materialized occurrence without disclosing its dynamic expression."""
    ui = _workspace()
    ui._action_total.return_value = 1000
    ui._property.side_effect = getattr
    label = f"{template} private-canary"
    node = _action(437, label)
    node.margin.action.name = template
    node.SizeOfSet = 1000

    if enabled:
        node.CurrentName += ", Breakpoint"

    ui.find.return_value = [node]
    ui._row.return_value = node.margin
    request = _SET.model_copy(update={"subflow": ui.name, "position": 437, "enabled": enabled})

    with patch.object(native, "_state", return_value="ready"):
        result = native._breakpoints(ui, request, Attempt(Mock()), Mock())

    assert result.compatible(request) and result.breakpoint_target
    assert result.breakpoint_target.action == template
    assert "private-canary" not in result.model_dump_json()
    ui.goto.assert_not_called()
    ui.menu.assert_not_called()


@pytest.mark.parametrize("template", ["Loop", "Region", "End region"])
@pytest.mark.parametrize("expanded", [True, False])
def test_structural_breakpoint(template: str, expanded: bool) -> None:
    """Distinguish a visible expanded loop from an unverified or unsupported opener."""
    ui = _workspace()
    ui._action_total.return_value = 500
    ui.lib.ToggleState_On = 1
    ui._property.side_effect = getattr
    node = _action(282, template)
    node.SizeOfSet = 500
    node.margin.action.name = template
    ui.find.return_value = [node]
    ui._row.return_value = node.margin
    ui.uncertain_blocks = {282}
    ui.selection_rows = {282: node.margin}
    ui.selection_peers = [node]
    toggle = Mock(IsOffscreen=False, ToggleToggleState=int(expanded))
    ui._parts.return_value = ({CanvasControl.TOGGLE: toggle}, None)
    ui.choose.return_value = [282]
    request = _SET.model_copy(update={"subflow": ui.name, "position": 282})

    if template == "Loop" and expanded:
        location = api.Location(position=282, action=template, breakpoint=False)
        assert native._verified_selection(ui, location, 500)
        node.margin.ordinal = 283
        assert not native._verified_selection(ui, location, 500)
        return

    with patch.object(native, "_state", return_value="ready"), pytest.raises(Impediment) as failed:
        native._breakpoints(ui, request, Attempt(Mock()), Mock())

    assert failed.value.reason == (
        "SELECTION_UNCONFIRMED" if template == "Loop" else "BREAKPOINT_UNSUPPORTED"
    )
    ui.menu.assert_not_called()


@pytest.mark.parametrize("offset", [0, 1, 5, -6])
def test_breakpoint_seek(offset: int) -> None:
    """Recover the requested margin from the provider's actual viewport."""
    ui = _workspace()
    scroll = Mock()
    target = 392
    first = target + offset
    ui.lib.ScrollAmount_SmallIncrement = 1
    ui.lib.ScrollAmount_SmallDecrement = -1

    def advance(horizontal: int, amount: int) -> None:
        nonlocal first
        first += amount

    def visible(*args: object) -> dict[int, object]:
        return dict.fromkeys(range(first, first + 16), object())

    scroll.Scroll.side_effect = advance

    def move(action: Callable[[], object]) -> None:
        action()

    with patch.object(native, "_visible_projection", side_effect=visible):
        result = native._seek_margin(ui, 500, target, move, scroll, float("inf"))

    assert target in result
    assert scroll.Scroll.call_count == max(0, offset)


@pytest.mark.parametrize("case", ["present", "absent", "identity", "state", "blocked", "rounded"])
def test_resolve_offscreen_marker(case: str) -> None:
    """Read one occurrence while visible and restore the original scroll percentage."""
    ui = _workspace()
    initial = 20.0
    restored = 21.0 if case == "rounded" else initial
    scroll = Mock(CurrentVerticallyScrollable=True, CurrentVerticalScrollPercent=initial)
    row = Mock(SizeOfSet=250)
    item = Mock()
    ui._pattern.side_effect = lambda _, key: scroll if key == "Scroll" else item
    ui._property.side_effect = getattr
    offscreen = api.Location(position=125, action="Set variable", breakpoint=None)

    def sample(workspace: object) -> tuple[api.Location, tuple[int, ...]]:
        visible = scroll.CurrentVerticalScrollPercent == 50.0
        identity = (2,) if visible and case == "identity" else (1,)
        return offscreen.model_copy(
            update={"breakpoint": (case in ("present", "rounded")) if visible else None}
        ), identity

    def reveal() -> None:
        if case != "blocked":
            scroll.CurrentVerticalScrollPercent = 50.0

    def state(*args: object) -> str:
        return (
            "running"
            if case == "state" and scroll.CurrentVerticalScrollPercent != initial
            else "paused"
        )

    item.ScrollIntoView.side_effect = reveal
    scroll.SetScrollPercent.side_effect = lambda *_: setattr(
        scroll, "CurrentVerticalScrollPercent", restored
    )

    def observe(probe: Callable[[], bool]) -> bool:
        if probe():
            return True

        raise Refused

    with (
        patch.object(native, "_materialized", return_value=[row]),
        patch.object(native, "_projection", return_value={125: row}),
        patch.object(native, "_occurrence", side_effect=sample),
        patch.object(native, "_state", side_effect=state),
        patch.object(native, "wait", side_effect=observe),
        patch.object(native, "_seek_margin", side_effect=Impediment("COVERAGE_GAP")),
    ):
        if case in ("identity", "state"):
            with pytest.raises(Impediment) as failed:
                native._resolve_marker(ui, (offscreen, (1,)), Mock())

            assert failed.value.reason == (
                "LOCATION_UNCONFIRMED" if case == "identity" else "STATE_CHANGED"
            )

        else:
            location, reason = native._resolve_marker(ui, (offscreen, (1,)), Mock())
            assert location.breakpoint is (None if case == "blocked" else case != "absent")

            if case == "blocked":
                assert reason == "BREAKPOINT_UNCONFIRMED"

            elif case == "rounded":
                assert reason == "VIEW_RESTORE_UNCONFIRMED"

            else:
                assert reason is None

    if case != "state":
        assert scroll.CurrentVerticalScrollPercent == restored

    if case in ("present", "absent", "rounded", "identity"):
        scroll.SetScrollPercent.assert_called_once_with(-1.0, initial)

    else:
        scroll.SetScrollPercent.assert_not_called()

    ui.choose.assert_not_called()
    ui.invoke.assert_not_called()


@pytest.mark.parametrize("case", ["position", "identity", "same", "passive"])
def test_debug_status_checks_resolved_marker_after_controls(case: str) -> None:
    """Bind the recovered flag to the occurrence that survives the toolbar probes."""
    ui = _workspace()
    button = Mock(CurrentIsEnabled=True)
    original = api.Location(position=125, action="Set variable", breakpoint=None)
    marked = (original, (1,))
    observed = marked
    request = Navigation(
        target=_TARGET,
        name=None,
        debug=api.Context(session_id="s", resolve_breakpoint=case != "passive"),
    )

    def probe(*args: object) -> Mock:
        nonlocal observed

        if case == "position":
            observed = (original.model_copy(update={"position": 126}), (1,))

        elif case == "identity":
            observed = (original, (2,))

        return button

    with (
        patch.object(native, "_inspect", return_value=Scan(windows=[_WINDOW])),
        patch.object(native, "_tab", return_value=(ui.name, False)),
        patch.object(native, "Workspace", return_value=ui),
        patch.object(native, "_state", return_value="paused"),
        patch.object(native, "_occurrence", side_effect=lambda _: observed),
        patch.object(native, "_button", side_effect=probe),
        patch.object(
            native,
            "_resolve_marker",
            return_value=(original.model_copy(update={"breakpoint": True}), None),
        ) as resolve,
    ):
        result = native.execute(Mock(), Mock(), request, Mock(), Mock()).debug

    assert isinstance(result, api.Result)
    assert result.dispatched is False

    if case == "passive":
        resolve.assert_not_called()
        assert result.status == "observed" and result.location == original

    elif case == "same":
        resolve.assert_called_once()
        assert result.status == "observed" and result.execution_status == "paused"
        assert result.location == original.model_copy(update={"breakpoint": True})

    else:
        resolve.assert_called_once()
        assert result.status == "UNAVAILABLE"
        assert result.reason == "LOCATION_UNCONFIRMED" and result.location is None
