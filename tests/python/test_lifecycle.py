"""Exercise Designer document transitions with a counted native boundary."""

import asyncio
import json
from collections.abc import Callable
from time import monotonic
from unittest.mock import AsyncMock, Mock, patch

import pytest
from mcp import types
from pydantic import ValidationError
from test_console import CONTEXT, FLOW, WINDOW, _desk, _visible

from power_automate_mcp.automation import commands, execution, windows
from power_automate_mcp.automation import lifecycle as native
from power_automate_mcp.automation.console import Desktop
from power_automate_mcp.automation.uia import UiaError
from power_automate_mcp.automation.worker import Request, Response, frame
from power_automate_mcp.designer import Control
from power_automate_mcp.environment import Language
from power_automate_mcp.lifecycle import Close, Command, Operation, Persistence, Result, SaveAs
from power_automate_mcp.server import session_call
from power_automate_mcp.sessions import Navigation, Scan, Session, Sessions
from power_automate_mcp.view import DesignerStatusRequest

_TARGET = WINDOW.identity.model_copy(update={"environment_name": CONTEXT.environment})
_WINDOW = WINDOW.model_copy(update={"identity": _TARGET})
_CLEAN = Persistence(save_state="saved", has_unsaved_changes=False)
_DIRTY = Persistence(save_state="modified", has_unsaved_changes=True)


def _navigation(job: Command) -> Navigation:
    return Navigation(target=_TARGET, name=None, lifecycle=job, language=Language(observed="en-US"))


@pytest.mark.parametrize("replacement", [False, True])
def test_close_stale_observation(replacement: bool) -> None:
    """Reconcile a stale post-close scan without closing a replacement window."""
    d = _desk()
    d.gui.IsWindow.side_effect = [True, False, False, False]
    operation = native._Lifecycle(d, _navigation(Command(operation="close")), Mock())

    class Stale(OSError):
        hresult = UiaError.ELEMENT_NOT_AVAILABLE

    after = Scan(windows=[_WINDOW] if replacement else [])

    with (
        patch.object(operation, "state", return_value=_CLEAN),
        patch.object(native, "_inspect", side_effect=[Stale(), after]) as inspect,
    ):
        try:
            result = operation.close()

        except Exception as error:
            result = operation.failure(error)

    assert result.status == ("EFFECT_UNKNOWN" if replacement else "closed")
    assert result.dispatched and inspect.call_count == 2
    d.pattern.return_value.Close.assert_called_once()


@pytest.mark.parametrize("case", ["reuse", "incomplete", "late"])
def test_close_after_disappearance(case: str) -> None:
    """Do not trust a replacement handle or an incomplete or late scan."""
    d = _desk()
    d.gui.IsWindow.side_effect = [True, False, True, False]
    operation = native._Lifecycle(d, _navigation(Command(operation="close")), Mock())

    def scan(*args: object, **kwargs: object) -> Mock:
        if case == "reuse":

            class Stale(OSError):
                hresult = UiaError.ELEMENT_NOT_AVAILABLE

            raise Stale

        if case == "late":
            d.deadline = monotonic()
            d.gui.IsWindow.side_effect = None
            d.gui.IsWindow.return_value = False

        return Mock(failure=case == "incomplete", windows=[])

    with (
        patch.object(operation, "state", return_value=_CLEAN),
        patch.object(native, "_inspect", side_effect=scan),
    ):
        try:
            result = operation.close()

        except Exception as error:
            result = operation.failure(error)

    assert result.status == "EFFECT_UNKNOWN" and result.dispatched
    d.pattern.return_value.Close.assert_called_once()
    d.gui.IsWindowEnabled.assert_not_called()


@pytest.mark.parametrize("label", ["", "   ", " leading", "trailing ", "x" * 101])
def test_exact_name(label: str) -> None:
    """Never trim or generate a destination."""
    with pytest.raises(ValidationError):
        SaveAs(session_id="s", name=label)


@pytest.mark.parametrize("state", ["unknown", "saving", "saved", "modified"])
def test_consistency(state: str) -> None:
    """Reject false certainty and inconsistent states."""
    with pytest.raises(ValidationError):
        Persistence.model_validate(dict(save_state=state, has_unsaved_changes=state != "modified"))


@pytest.mark.parametrize(
    "case",
    [
        "hidden",
        "saving",
        "empty",
        "modified",
        "stale",
        "missing",
        "duplicate",
        "virtual",
        "hidden_row",
    ],
)
def test_history(case: str) -> None:
    """A saved marker, a missing row and a blank list each need independent evidence."""
    lib = Mock()
    marker = _visible("Status")
    marker.CurrentClassName = "TextBlock"
    marker.CurrentControlType = lib.UIA_TextControlTypeId
    marker.CurrentAutomationId = Control.SAVED if case == "stale" else Control.FLOW_STATUS_READY

    if case == "saving":
        marker.CurrentAutomationId = Control.SAVING

    versions = _visible("History")
    versions.CurrentControlType = lib.UIA_ListControlTypeId
    pending = _visible("Pending")
    pending.CurrentIsOffscreen = case == "hidden_row"
    pending.CurrentControlType = lib.UIA_TextControlTypeId
    discard = _visible("Discard")
    discard.CurrentControlType = lib.UIA_ButtonControlTypeId
    dirty = case in ("modified", "stale", "missing", "duplicate", "hidden_row")
    nodes = [pending] if dirty else []

    if case == "duplicate":
        nodes.append(pending)

    actions = [discard] if dirty and case != "missing" else []
    banner = [_visible("There are no other versions")] if case == "empty" else []

    with patch.object(windows, "elements", side_effect=[[versions], nodes, actions, banner, []]):
        result = windows._persistence(Mock(), lib, Mock(), [marker], case != "hidden")

    expected = {
        "empty": _CLEAN,
        "modified": _DIRTY,
        "stale": _DIRTY,
        "saving": Persistence(save_state="saving"),
    }
    assert result == expected.get(case, Persistence())


@pytest.mark.parametrize(
    ("job", "case", "status", "effects", "closes"),
    [
        (Command(operation="close"), "dirty", "UNSAVED_CHANGES", 0, 0),
        (Command(operation="save"), "clean", "already_saved", 0, 0),
        (Command(operation="discard_changes"), "clean", "no_changes", 0, 0),
        (Command(operation="save"), "stale", "STATE_UNKNOWN", 0, 0),
        (Command(operation="save"), "disabled", "COMMAND_DISABLED", 0, 0),
        (Command(operation="save"), "dirty", "saved", 1, 0),
        (Command(operation="discard_changes"), "dirty", "discarded", 1, 0),
        (Command(operation="close"), "clean", "closed", 0, 1),
        (Command(operation="close", on_unsaved="save"), "dirty", "closed", 1, 1),
        (Command(operation="close", on_unsaved="discard"), "dirty", "closed", 1, 1),
        (Command(operation="close", on_unsaved="save"), "changed", "EFFECT_UNKNOWN", 1, 0),
        (Command(operation="close", on_unsaved="save"), "replacement", "EFFECT_UNKNOWN", 1, 1),
        (Command(operation="close", on_unsaved="save"), "lookup", "EFFECT_UNKNOWN", 1, 0),
        (Command(operation="close", on_unsaved="discard"), "lookup", "EFFECT_UNKNOWN", 1, 0),
        (Command(operation="close"), "minimized", "DESIGNER_BLOCKED", 0, 0),
        (Command(operation="close"), "duplicate", "UNAVAILABLE", 0, 0),
        (Command(operation="close"), "unknown", "STATE_UNKNOWN", 0, 0),
    ],
)
def test_transition(job: Command, case: str, status: str, effects: int, closes: int) -> None:
    """Exercise dispatch, provider errors, fresh confirmation and close sequencing."""
    d = _desk()
    d.gui.IsIconic.return_value = case == "minimized"
    d.gui.IsWindow.side_effect = [True, False, False]
    d.check_cancelled = None
    d.dispatch.side_effect = lambda *a, **kw: Desktop.dispatch(d, *a, **kw)
    button = _visible("Save draft")
    button.CurrentIsEnabled = case != "disabled"
    button.CurrentControlType = d.lib.UIA_ButtonControlTypeId
    button.CurrentProcessId = _TARGET.pid
    d.required.side_effect = lambda _, key: (
        _visible("History") if key == Control.HISTORY else button
    )
    pattern = d.pattern.return_value
    pattern.CurrentExpandCollapseState = d.lib.ExpandCollapseState_Expanded
    pattern.Invoke.side_effect = OSError
    pattern.Close.side_effect = OSError

    if case == "lookup":
        d.pattern.side_effect = lambda _, kind: object() if kind == "Window" else pattern

    d.find.side_effect = lambda *_: button if pattern.Invoke.called or case == "stale" else None
    operation = native._Lifecycle(d, _navigation(job), Mock())
    observed = [_CLEAN] if case == "clean" else [_DIRTY, _DIRTY, _CLEAN]

    if case == "unknown":
        observed = [Persistence()]
        d.deadline = monotonic()

    observed.append(_DIRTY if case == "changed" else _CLEAN)
    scan = Scan(windows=[_WINDOW] * (2 if case == "duplicate" else 1))
    after = scan if case == "replacement" else Scan()

    with (
        patch.object(native, "_inspect", side_effect=[scan, after]),
        patch.object(native, "_tab", return_value=("Main", False)),
        patch.object(
            execution, "document_status", return_value=(Control.SAVED, "Status: Saved draft")
        ),
        patch.object(operation, "state", side_effect=observed),
    ):
        try:
            result = operation.run()

        except Exception as error:
            result = operation.failure(error)

    assert result.status == status and result.compatible(job)
    assert pattern.Invoke.call_count == effects
    assert pattern.Close.call_count == closes

    if case == "lookup":
        assert result.dispatched is True
        assert result.completed_before_close == (
            "saved" if job.on_unsaved == "save" else "discarded"
        )

    if case in ("replacement", "changed"):
        assert result.completed_before_close == "saved"


@pytest.mark.parametrize("phase", ["window", "row"])
def test_open_transient(phase: str) -> None:
    """Only passive read failures may be retried after Edit."""
    d = _desk()
    lib = Mock(desk=d)
    editing = FLOW.model_copy(update={"state": "editing"})

    class Stale(OSError):
        hresult = UiaError.ELEMENT_NOT_AVAILABLE

    failure = Stale()
    lib.current.side_effect = [failure, editing] if phase == "row" else [editing]
    scans = [[], failure, [_WINDOW]] if phase == "window" else [[], [_WINDOW], [_WINDOW]]

    with (
        patch.object(commands, "_designer_scan", side_effect=scans),
        patch.object(commands, "_command"),
        patch("power_automate_mcp.automation.console.sleep"),
    ):
        assert commands._edit(lib, FLOW) == (_WINDOW, True)

    d.dispatch.assert_called_once()
    d.designer_starting.assert_called_once()


@pytest.mark.parametrize("operation", ["save", "close", "discard_changes"])
def test_route(operation: Operation) -> None:
    """Serialize private operands and reject a conflicting result or injected binding."""
    job = Command(operation=operation)
    request = Request(command=_navigation(job), generation=1, sequence=2)
    assert Request.model_validate_json(frame(request)[4:]) == request

    for receipt in [
        Result(status="created", dispatched=True),
        Result(status="closed", dispatched=False),
        Result(status="EFFECT_UNKNOWN", dispatched=True, completed_before_close="discarded"),
        Result(status="saved", dispatched=True, session_id="injected"),
    ]:
        reply = Response(generation=1, sequence=2, scan=Scan(lifecycle=receipt))

        with pytest.raises(ValueError):
            reply.checked(request)

    with pytest.raises(ValidationError):
        Navigation(target=_TARGET, name="Main", lifecycle=job)


@pytest.mark.parametrize("destination", [None, 4, 7])
def test_save_as_identity(destination: int | None) -> None:
    """Fresh discovery can bind the copy, including a retitled HWND, without token reuse."""

    async def scenario() -> None:
        worker = Mock(scan=AsyncMock())
        service = Sessions(worker)
        service._bindings["source"] = Session(_TARGET, None)
        service._bindings["other"] = Session(_TARGET.model_copy(update={"hwnd": 11}), None)
        service._console.context = CONTEXT
        service._choices["old"] = _WINDOW
        target = _TARGET.model_copy(update={"hwnd": destination, "flow": "Copy"})
        fresh = Scan(
            windows=[_WINDOW.model_copy(update={"identity": target})] if destination else []
        )
        worker.scan.side_effect = [
            Scan(
                lifecycle=Result(status="created", dispatched=True),
                save_as_before=[_TARGET, service._bindings["other"].target],
            ),
            fresh,
        ]
        result = await service.lifecycle_request(
            "save_as", SaveAs(session_id="source", name="Copy")
        )

        assert result.status == "created" and bool(result.session_id) == bool(destination)
        assert "source" not in service._bindings and "other" in service._bindings
        assert not service._choices and worker.scan.await_count == 2

        if result.session_id:
            assert service._bindings[result.session_id].target == target

        await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel", [False, True])
def test_lost_reply(cancel: bool) -> None:
    """Refuse stale tokens after a lost close response without replay."""

    async def scenario() -> None:
        started = asyncio.Event()

        async def delayed(command: Navigation) -> Scan:
            started.set()
            await asyncio.Event().wait()
            return Scan()

        worker = Mock(scan=AsyncMock(side_effect=delayed))
        service = Sessions(worker, timeout_s=0.05)
        service._bindings["s"] = Session(_TARGET, None)
        operation = asyncio.create_task(service.lifecycle_request("close", Close(session_id="s")))
        await started.wait()

        if cancel:
            operation.cancel()

            with pytest.raises(asyncio.CancelledError):
                await operation

        else:
            assert (await operation).status == "EFFECT_UNKNOWN"

        await asyncio.sleep(0)
        assert (
            await service.status(DesignerStatusRequest(session_id="s"))
        ).status == "INVALID_SESSION"
        worker.scan.assert_awaited_once()
        await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("case", "status", "invocations"),
    [
        ("collision", "NAME_CONFLICT", 0),
        ("window", "NAME_CONFLICT", 0),
        ("ambiguous", "NAME_CONFLICT", 0),
        ("late", "NAME_CONFLICT", 0),
        ("elsewhere", "created", 2),
        ("template", "STATE_UNKNOWN", 0),
        ("lost", "EFFECT_UNKNOWN", 1),
        ("created", "created", 2),
        ("unlisted", "SAVED_UNLISTED", 2),
        ("console", "SAVED_UNLISTED", 1),
        ("lookup", "SAVED_UNLISTED", 1),
        ("invoke", "SAVED_UNLISTED", 2),
        ("persistent", "SAVED_UNLISTED", 2),
        ("timeout", "SAVED_UNLISTED", 1),
        ("other", "EFFECT_UNKNOWN", 1),
        ("owner", "EFFECT_UNKNOWN", 1),
        ("hidden", "EFFECT_UNKNOWN", 1),
        ("saving", "EFFECT_UNKNOWN", 1),
        ("cancel", "EFFECT_UNKNOWN", 1),
        ("disabled", "EFFECT_UNKNOWN", 1),
        ("wrong_type", "EFFECT_UNKNOWN", 1),
        ("noncallable", "STATE_UNKNOWN", 0),
    ],
)
def test_flow_submission(case: str, status: str, invocations: int) -> None:
    """Submit exactly once with the verified Flow choice and require a fresh receipt."""
    from power_automate_mcp.automation.library import View

    d = _desk()
    d.language = "en-US"
    d.discover.return_value = CONTEXT.hwnd
    d.ready.return_value = "flows"
    d.dispatch.side_effect = lambda *a, **kw: Desktop.dispatch(d, *a, **kw)
    d.gui.GetWindow.return_value = _TARGET.hwnd
    d.gui.IsWindowVisible.side_effect = [case != "lost", True, case in ("persistent", "invoke")]

    def observe(read: Callable[[], object], *args: object) -> object:
        result = read()

        if result is None:
            raise TimeoutError

        return result

    d.wait.side_effect = observe
    job = Command(operation="save_as", name="Copy", context=CONTEXT)
    operation = native._Lifecycle(d, _navigation(job), Mock())
    modal = Mock(CurrentAutomationId=Control.DIALOG_WINDOW, CurrentProcessId=_TARGET.pid)
    button = _visible("Save draft")
    button.CurrentControlType = d.lib.UIA_ButtonControlTypeId
    d.required.return_value = button
    pattern = d.pattern.return_value
    pattern.CurrentValue = "Copy"
    pattern.CurrentIsReadOnly = False
    pattern.CurrentExpandCollapseState = d.lib.ExpandCollapseState_Collapsed
    selection = pattern.GetCurrentSelection.return_value
    selection.Length = 1
    selection.GetElement.return_value.CurrentName = commands._SAVE_AS_OPTION
    d.nodes.return_value = [_visible("Template" if case == "template" else "Flow")]
    progress = _visible("Saved")
    progress.CurrentControlType = d.lib.UIA_TextControlTypeId
    progress.CurrentProcessId = _TARGET.pid
    close = _visible("Close")
    close.CurrentControlType = d.lib.UIA_ButtonControlTypeId
    close.CurrentProcessId = _TARGET.pid
    d.find.side_effect = lambda _, aid: progress if aid == commands.Control.SAVE_PROGRESS else close

    attempts = pattern.Invoke

    if case == "noncallable":
        pattern.Invoke = None

    elif case == "console":
        d.root.side_effect = OSError

    elif case == "lookup":
        d.pattern.side_effect = lambda node, kind: (
            object() if kind == "Invoke" and node is close else pattern
        )

    elif case == "invoke":
        attempts.side_effect = [None, OSError()]

    elif case == "timeout":
        d.root.side_effect = TimeoutError

    elif case == "other":
        d.uia.CompareElements.side_effect = [True, True, False]

    elif case == "hidden":
        progress.CurrentIsOffscreen = True

    elif case == "saving":
        progress.CurrentName = "Saving"

    elif case == "cancel":
        close.CurrentName = "Cancel"

    elif case == "disabled":
        close.CurrentIsEnabled = False

    elif case == "wrong_type":
        progress.CurrentControlType = d.lib.UIA_ButtonControlTypeId

    environments = {"elsewhere": "Another", "ambiguous": None}
    prior = _TARGET.model_copy(
        update={
            "hwnd": 99,
            "flow": "COPY",
            "environment_name": environments.get(case, CONTEXT.environment),
        }
    )
    windows_before = [_WINDOW]

    if case in ("window", "ambiguous", "elsewhere", "late"):
        windows_before.append(_WINDOW.model_copy(update={"identity": prior}))

    first = [_WINDOW] if case == "late" else windows_before
    source = FLOW.model_copy(update={"state": "editing"})
    copy = FLOW.model_copy(update={"name": "Copy"})
    before = View([source, copy] if case == "collision" else [source], True)
    library = Mock()
    library.read.side_effect = (
        [before, OSError()]
        if case == "unlisted"
        else [before, View([copy], True), View([source], True)]
    )

    with (
        patch.object(native, "Library", return_value=library),
        patch.object(native, "_view_evidence", return_value=Mock(execution_status="ready")),
        patch.object(commands, "_designer_scan", side_effect=[first, windows_before]),
        patch.object(commands, "_save_as_dialog", return_value=modal),
        patch.object(commands, "_owned", return_value=modal) as owned,
    ):
        if case == "owner":
            owned.side_effect = [modal, modal, None]

        try:
            result = operation.save_as()

        except Exception as error:
            result = operation.failure(error)

    assert result.status == status and result.compatible(job)
    assert attempts.call_count == invocations
    assert operation.copy.saved == (status in ("created", "SAVED_UNLISTED"))

    if case == "noncallable":
        assert result.dispatched is False
        return
    assert sum(call.kwargs.get("effect", False) for call in d.dispatch.call_args_list) == int(
        result.dispatched is True
    )


@pytest.mark.parametrize("case", ["cancel", "owner", "unexpected", "hidden"])
def test_close_prompt(case: str) -> None:
    """Only the same verified unsaved modal may receive a single Cancel."""
    d = _desk()
    d.gui.IsWindow.return_value = True
    d.gui.IsWindowEnabled.side_effect = [False, True]
    d.required.return_value = _visible(
        "Other" if case == "unexpected" else "You have unsaved changes"
    )
    cancel = _visible("Cancel")
    d.nodes.return_value = [cancel, _visible("Save draft"), _visible("Don't save")]
    modal = Mock(CurrentAutomationId=Control.DIALOG_WINDOW)
    d.uia.CompareElements.return_value = case != "owner"
    operation = native._Lifecycle(d, _navigation(Command(operation="close")), Mock())

    def observe(read: Callable[[], Result | None], *args: object) -> Result:
        result = read()

        if result is None:
            raise TimeoutError

        return result

    d.wait.side_effect = observe

    with (
        patch.object(operation, "state", return_value=_CLEAN),
        patch.object(commands, "_owned", return_value=None if case == "hidden" else modal),
    ):
        try:
            result = operation.close()

        except Exception as error:
            result = operation.failure(error)

    d.pattern.return_value.Close.assert_called_once()

    if case == "cancel":
        assert result.status == "CLOSE_CANCELLED"
        d.dispatch.assert_called_once_with(cancel)

    else:
        assert result.status == "EFFECT_UNKNOWN"
        d.dispatch.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        "no_pattern",
        "attribute",
        "os",
        "not_callable",
        "guard",
        "cancel",
        "expired",
        "changed",
        "external",
        "external_lookup",
        "success",
        "accepted",
        "open",
    ],
)
def test_close_boundary(case: str) -> None:
    """An external disappearance cannot turn a lookup failure into our Close."""
    d = _desk()
    attempt = Mock(side_effect=OSError if case == "accepted" else None)
    guard = Mock()

    class Pattern:
        @property
        def Close(self) -> Callable[[], None] | None:
            if case in ("attribute", "external_lookup"):
                raise AttributeError

            if case == "os":
                raise OSError

            return None if case == "not_callable" else attempt

    d.pattern.return_value = None if case == "no_pattern" else Pattern()
    d.gui.IsWindow.side_effect = [
        case not in ("external", "external_lookup"),
        case == "open",
        False,
    ]

    if case == "guard":
        guard.side_effect = [Mock(), Mock(), OSError()]

    elif case == "cancel":
        d.check_cancelled = Mock(side_effect=InterruptedError)

    elif case == "expired":
        d.deadline = monotonic()

    elif case == "open":
        d.gui.IsWindowEnabled.side_effect = TimeoutError

    job = Command(operation="close")
    operation = native._Lifecycle(d, _navigation(job), guard)

    with (
        patch.object(operation, "state", return_value=_DIRTY if case == "changed" else _CLEAN),
        patch.object(native, "_inspect", return_value=Scan()) as inspect,
    ):
        try:
            result = operation.close()

        except Exception as error:
            result = operation.failure(error)

    sent = case in ("success", "accepted", "open")
    assert result.compatible(job) and result.dispatched is sent
    assert attempt.call_count == int(sent)

    if case in ("success", "accepted"):
        assert result.status == "closed"
        inspect.assert_called_once()

    else:
        assert result.status in (("EFFECT_UNKNOWN",) if sent else ("UNAVAILABLE", "STATE_UNKNOWN"))
        inspect.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        "bound",
        "unbound",
        "foreign",
        "unknown",
        "ambiguous",
        "pid",
        "hwnd",
        "runtime",
        "missing",
        "failure",
        "timeout",
        "unlisted",
        "retitled",
        "new",
    ],
)
def test_copy_evidence(case: str) -> None:
    """Keep the receipt through discovery failure and expose only verified tokens."""

    async def scenario() -> None:
        worker = AsyncMock()
        service = Sessions(Mock(scan=worker), timeout_s=0.05 if case == "timeout" else 2)
        service._console.context = CONTEXT
        service._bindings["source"] = Session(_TARGET, None)
        other = _TARGET.model_copy(
            update={
                "flow": "Copy" if case in ("bound", "unbound", "foreign", "ambiguous") else "Other",
                "hwnd": 10,
                "pid": 3,
                "runtime_id": [10],
                "environment_name": "Other" if case == "foreign" else CONTEXT.environment,
            }
        )

        if case != "unbound":
            service._bindings["other"] = Session(other, None)

        target = _TARGET.model_copy(update={"flow": "Copy", "hwnd": 8, "runtime_id": [8]})

        if case in ("bound", "unbound"):
            target = other

        elif case == "unknown":
            target = target.model_copy(update={"environment_name": None})

        elif case == "pid":
            target = target.model_copy(update={"pid": 3, "created": "later"})

        elif case == "hwnd":
            target = target.model_copy(update={"hwnd": 10, "pid": 7})

        elif case in ("runtime", "retitled"):
            target = _TARGET.model_copy(update={"flow": "Copy"})

            if case == "runtime":
                target = target.model_copy(update={"runtime_id": [99]})

        result = Result(
            status="SAVED_UNLISTED" if case == "unlisted" else "created", dispatched=True
        )
        status = result.status
        prior = None if case in ("missing", "unlisted") else [_TARGET, other]
        scan = Scan(lifecycle=result, save_as_before=prior)
        fresh = Scan(windows=[_WINDOW.model_copy(update={"identity": target})])

        if case in ("ambiguous", "foreign"):
            fresh.windows.append(_WINDOW.model_copy(update={"identity": other}))

        async def observe(command: Navigation | None = None) -> Scan:
            if command:
                request = Request(command=command, generation=1, sequence=5)
                response = Response(scan=scan, generation=1, sequence=5)
                decoded = Response.model_validate_json(frame(response)[4:])
                return decoded.checked(Request.model_validate_json(frame(request)[4:]))

            if case == "failure":
                raise OSError

            if case == "timeout":
                try:
                    await asyncio.Event().wait()

                except asyncio.CancelledError:
                    return fresh

            return fresh

        worker.side_effect = observe
        reply = await session_call(
            service,
            types.CallToolRequestParams(
                name="desktop_designer_save_as", arguments={"session_id": "source", "name": "Copy"}
            ),
        )
        await asyncio.sleep(0)
        data = reply.structured_content
        assert data and isinstance(reply.content[0], types.TextContent)
        assert json.loads(reply.content[0].text) == data
        outcome = Result.model_validate(data)
        assert outcome.status == status and outcome.dispatched is True
        assert bool(outcome.session_id) == (case in ("foreign", "retitled", "new"))
        assert worker.await_count == 1 + int(prior is not None)
        assert "source" not in service._bindings

        if case != "unbound":
            assert service._bindings["other"].target == other

        assert len(service._bindings) == int(case != "unbound") + int(bool(outcome.session_id))

        if outcome.session_id:
            assert service._bindings[outcome.session_id].target == target

        await service.close()

    asyncio.run(scenario())


def test_wrong_inventory_route() -> None:
    """Reject private identity evidence sent on a different route."""
    with pytest.raises(ValidationError):
        Scan(lifecycle=Result(status="saved", dispatched=True), save_as_before=[_TARGET])

    scan = Scan(lifecycle=Result(status="created", dispatched=True), save_as_before=[_TARGET])
    request = Request(command=_navigation(Command(operation="save")), generation=1, sequence=1)

    with pytest.raises(ValueError):
        Response(scan=scan, generation=1, sequence=1).checked(request)


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("direct", "published"),
        ("late", "published"),
        ("repeat", "published"),
        ("stale", "EFFECT_UNKNOWN"),
        ("wrong", "EFFECT_UNKNOWN"),
        ("disabled", "COMMAND_DISABLED"),
        ("template", "STATE_UNKNOWN"),
        ("modal", "EFFECT_UNKNOWN"),
    ],
)
def test_publication(case: str, expected: str) -> None:
    """Only a new matching native receipt confirms one publication."""
    desk = _desk()
    desk.dispatch.side_effect = lambda *a, **kw: Desktop.dispatch(desk, *a, **kw)
    desk.pattern.return_value.Invoke.side_effect = OSError("late provider failure")
    title = f"Power Automate | {_TARGET.flow}, Type: Flow"
    root = Mock(CurrentName=title if case != "template" else "Template")
    guard = Mock(return_value=root)

    if case == "modal":
        guard.side_effect = [root, root, OSError()]

    job = Command(operation="publish")
    operation = native._Lifecycle(desk, _navigation(job), guard)
    button = Mock(CurrentIsEnabled=case != "disabled", CurrentName="Publish")
    receipt = (Control.SAVED, "Status: Published")
    before = receipt if case in ("repeat", "stale") else (Control.FLOW_STATUS_READY, "Ready")
    samples = [before]

    if case in ("late", "repeat"):
        samples.append((Control.SAVING, "Status: Publishing flow..."))

    samples.append((Control.SAVED, "Status: Saved draft") if case == "wrong" else receipt)

    with (
        patch.object(execution, "toolbar_button", return_value=button),
        patch.object(execution, "document_status", side_effect=samples),
    ):
        try:
            result = operation.publish()

        except Exception as error:
            result = operation.failure(error)

    assert result.status == expected and result.compatible(job)
    assert desk.pattern.return_value.Invoke.call_count == int(result.dispatched is True)

    if expected == "published":
        assert not result.compatible(Command(operation="save"))


def test_populated_history_is_not_clean_evidence() -> None:
    """A materialized or virtualized version can coexist with the empty banner."""
    lib = Mock()
    marker = _visible("Status: Published")
    marker.CurrentAutomationId = Control.SAVED
    marker.CurrentClassName = "TextBlock"
    marker.CurrentControlType = lib.UIA_TextControlTypeId
    versions = _visible("History")
    versions.CurrentControlType = lib.UIA_ListControlTypeId
    banner = _visible("There are no other versions")

    with patch.object(windows, "elements", side_effect=[[versions], [], [], [banner], [Mock()]]):
        assert windows._persistence(Mock(), lib, Mock(), [marker], True) == Persistence()

    marker.CurrentAutomationId = Control.SAVING
    marker.CurrentName = "Status: Publishing flow..."
    assert windows._persistence(Mock(), lib, None, [marker], False).save_state == "publishing"
