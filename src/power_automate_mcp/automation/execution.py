"""One guarded Designer toolbar invocation or one passive status sample."""

from collections.abc import Callable
from time import monotonic, sleep
from typing import Any, Final

from ..console import Blocked
from ..designer import Control, designers
from ..execution import (
    Availability,
    Commands,
    Operation,
    Phase,
    Reason,
    Result,
    State,
    Status,
    allowed,
)
from ..explore import Select
from ..sessions import Navigation, Scan
from ..subflows import UnsafeView
from .canvas import matches_margin
from .console import invoke
from .panels import Refused
from .properties import state as enabled_state
from .properties import visible
from .reading import Changed, Inactive
from .uia import elements
from .windows import _execution_status, _inspect, status_marker
from .workspace import Workspace

_PREPARATION_S: Final[float] = 5.0
_POSITIONAL_PREPARATION_S: Final[float] = 12.0
_CONFIRM_S: Final[float] = 2.0
_SAMPLE_S: Final[float] = 0.025


class Impediment(ValueError):
    """Keep diagnostic codes independent of provider messages."""

    def __init__(self, reason: Reason) -> None:
        """Retain only the public reason."""
        self.reason = reason
        super().__init__(reason)


class _StateChanged(Exception):
    """A second verified sample contradicts the initial command state."""


class Attempt:
    """Keep submission evidence even when observation fails."""

    def __init__(self, check: Callable[[], None], *, positional: bool = False) -> None:
        """Start the preparation deadline before inspecting the target."""
        self.sent = False
        self.phase: Phase = "observe"
        self.deadline = monotonic() + (_POSITIONAL_PREPARATION_S if positional else _PREPARATION_S)
        self.check_cancelled: Callable[[], None] | None = check


def dispatch_reason(error: Exception) -> Reason:
    """Distinguish a preparation deadline from provider entry."""
    if isinstance(error, Blocked) and error.status == "LOADING":
        return "PREPARATION_EXPIRED"

    return "DISPATCH_UNCONFIRMED"


def _child(uia: Any, lib: Any, parent: Any, prop: int, value: str) -> Any:
    matches = elements(parent, lib.TreeScope_Children, uia.CreatePropertyCondition(prop, value))

    if len(matches) != 1:
        raise Impediment("CONTROL_AMBIGUOUS" if matches else "CONTROL_NOT_FOUND")

    node = matches[0]

    if node.CurrentProcessId != parent.CurrentProcessId:
        raise Impediment("CONTROL_UNCONFIRMED")

    return node


def _view(uia: Any, lib: Any, root: Any) -> Any:
    return _child(uia, lib, root, lib.UIA_ClassNamePropertyId, "JobDesignerView")


def _bar(uia: Any, lib: Any, root: Any) -> Any:
    view = _view(uia, lib, root)
    bar = _child(uia, lib, view, lib.UIA_AutomationIdPropertyId, Control.STATUS_BAR.value)

    if bar.CurrentControlType != lib.UIA_StatusBarControlTypeId:
        raise ValueError("Unexpected status bar")

    return bar


def read(uia: Any, lib: Any, bar: Any) -> State:
    """Use the same singleton and visibility checks as passive status."""
    nodes = elements(bar, lib.TreeScope_Descendants, uia.CreateTrueCondition())
    return _execution_status(nodes, lib) or "unknown"


def document_status(uia: Any, lib: Any, root: Any) -> tuple[str, str] | None:
    """Read the unique visible marker in the verified Designer status bar."""
    bar = _bar(uia, lib, root)
    marker = status_marker(elements(bar, lib.TreeScope_Descendants, uia.CreateTrueCondition()), lib)

    if not marker or marker.CurrentProcessId != root.CurrentProcessId:
        return None

    return marker.CurrentAutomationId, marker.CurrentName


def receipt(uia: Any, lib: Any, root: Any) -> bool:
    """Allow lifecycle checks during a recognized completion message."""
    status = document_status(uia, lib, root)
    return bool(
        status
        and status[0] == Control.SAVED
        and status[1]
        and any(
            status[1] == pack.workspace.get(key)
            for pack in designers().values()
            for key in ("published", "draft_saved")
        )
    )


def idle(uia: Any, lib: Any, root: Any) -> bool:
    """Reject edits and persistence while execution evidence is ambiguous."""
    return read(uia, lib, _bar(uia, lib, root)) in ("ready", "errors", "runtime_error")


def _button(uia: Any, lib: Any, root: Any, op: Operation) -> Any:
    owner, key = {
        "run": (Control.START, Control.RUN_FLOW),
        "resume": (Control.START, Control.RUN_FLOW),
        "pause": (Control.PAUSE_FLOW, Control.BUTTON),
        "stop": (Control.STOP_FLOW, Control.BUTTON),
    }[op]
    return toolbar_button(uia, lib, root, owner, key)


def toolbar_button(
    uia: Any, lib: Any, root: Any, owner: Control, key: Control = Control.BUTTON
) -> Any:
    """Scope the command to a direct view child, excluding canvas and side panels."""
    view = _view(uia, lib, root)
    parent = _child(uia, lib, view, lib.UIA_AutomationIdPropertyId, owner.value)
    matches = elements(
        parent,
        lib.TreeScope_Descendants,
        uia.CreatePropertyCondition(lib.UIA_AutomationIdPropertyId, key.value),
    )

    if len(matches) != 1:
        raise Impediment("CONTROL_AMBIGUOUS" if matches else "CONTROL_NOT_FOUND")

    node = matches[0]

    if node.CurrentProcessId != root.CurrentProcessId:
        raise Impediment("CONTROL_UNCONFIRMED")

    if node.CurrentControlType != lib.UIA_ButtonControlTypeId or node.CurrentClassName != "Button":
        raise Impediment("CONTROL_UNCONFIRMED")

    if node.CurrentIsOffscreen:
        raise Impediment("CONTROL_OFFSCREEN")

    return node


def _start_role(op: Operation, stop_enabled: bool) -> bool:
    return stop_enabled == (op == "resume")


def _invoker(button: Any, lib: Any) -> Callable[[], object]:
    pattern = button.GetCurrentPattern(lib.UIA_InvokePatternId).QueryInterface(
        lib.IUIAutomationInvokePattern
    )
    action: Callable[[], object] = pattern.Invoke

    if not callable(action):
        raise Impediment("CONTROL_UNCONFIRMED")

    return action


def capabilities(
    uia: Any, lib: Any, root: Any, observed: str | None, tab: str | None, count: int | None
) -> Commands:
    """Probe eligible controls only. Never focus, select or open a contextual menu."""
    unknown = Commands(
        run="unknown", resume="unknown", stop="unknown", pause="unknown", run_from_here="unknown"
    )

    if not observed or observed == "unknown":
        return unknown

    try:
        bar = _bar(uia, lib, root)
        state = read(uia, lib, bar)

        if state != observed:
            return unknown

    except Exception:
        return unknown

    def available(op: Operation) -> Availability:
        if not allowed(op, state):
            return "unavailable"

        try:
            button = _button(uia, lib, root, op)

            if not button.CurrentIsEnabled:
                return "unavailable"

            if op in ("run", "resume"):
                stop = _button(uia, lib, root, "stop")

                if not _start_role(op, bool(stop.CurrentIsEnabled)):
                    return "unavailable"

            _invoker(button, lib)

        except Impediment as error:
            return "unavailable" if error.reason == "CONTROL_OFFSCREEN" else "unknown"

        except Exception:
            return "unknown"

        return "available"

    result = Commands(
        run=available("run"),
        pause=available("pause"),
        resume=available("resume"),
        stop=available("stop"),
        run_from_here="unavailable"
        if state != "ready" or count == 0 or tab not in (None, "Main")
        else "unknown",
    )

    try:
        if read(uia, lib, bar) == state and uia.CompareElements(bar, _bar(uia, lib, root)):
            return result

    except Exception:
        return unknown

    return unknown


def _from_here(
    ui: Workspace, request: Navigation, recheck: Callable[[], None]
) -> Callable[[], object]:
    """Choose an exact active margin and verify it again inside the owned menu."""
    start = request.start_from
    assert start
    ui.environment = request.target.environment_name
    ui.preference = request.preference
    ui.language = request.language
    ui.front()
    ui.flat_only = True

    def verify_canvas(*, bound: bool = False) -> None:
        frame = ui.bound_frame() if bound else ui.observe()
        visible_rows = [n for n, row in frame.rows.items() if row.visible]

        if (
            not frame.indexed
            or not frame.foreground
            or frame.size != total
            or frame.total not in (None, total)
            or start.position not in frame.rows
            or not frame.rows[start.position].visible
            or any(n != visible_rows[0] + offset for offset, n in enumerate(visible_rows))
            or list(frame.rows) != sorted(frame.rows)
            or (frame.total is not None and max(frame.rows) != total)
            or ui.uncertain_blocks
            or wanted != [start.position]
            or any(
                not matches_margin(row, n, total) or row.action.block
                for n, row in frame.rows.items()
            )
        ):
            raise Impediment("POSITION_UNCONFIRMED")

    total = ui.total()

    if start.position > total:
        raise Impediment("POSITION_UNAVAILABLE")

    wanted = ui.choose(
        Select(session_id="local", subflow=start.subflow, mode="single", position=start.position)
    )
    verify_canvas()
    revision = ui.fingerprint()
    ui.unmodified()
    ui._focus_selection()

    try:
        ui.key_message(ui.window.con.VK_APPS)
        menu = ui.context_popup()

    except Refused:
        raise Impediment("MENU_UNCONFIRMED") from None

    item = visible(ui, menu, Control.RUN_HERE)
    enabled = enabled_state(visible(ui, menu, Control.ENABLE_ACTIONS), False)

    if (
        enabled is not True
        or not item
        or item.CurrentControlType != ui.lib.UIA_MenuItemControlTypeId
    ):
        raise Impediment("MENU_UNCONFIRMED")

    if not item.CurrentIsEnabled:
        raise Impediment("COMMAND_DISABLED")

    action = ui.invoke(item)

    if not callable(action):
        raise Impediment("CONTROL_UNCONFIRMED")

    recheck()
    ui.front()
    ui.verify_environment()
    ui._selected()
    ui._bind_canvas(ui.strip, ui.tab)
    verify_canvas(bound=True)

    if (
        ui.total() != total
        or ui.selected() != wanted
        or ui.uncertain_blocks
        or ui.fingerprint() != revision
    ):
        raise Impediment("SELECTION_UNCONFIRMED")

    current = ui.current_menu()

    if not current or current.CurrentIsOffscreen or not ui.uia.CompareElements(menu, current):
        raise Impediment("MENU_UNCONFIRMED")

    command = visible(ui, current, Control.RUN_HERE)
    focus = ui.uia.GetFocusedElement()

    if (
        not command
        or not ui.uia.CompareElements(item, command)
        or not (ui.uia.CompareElements(current, focus) or ui.uia.CompareElements(command, focus))
        or enabled_state(visible(ui, current, Control.ENABLE_ACTIONS), False) is not True
        or not command.CurrentIsEnabled
        or command.CurrentIsOffscreen
    ):
        raise Impediment("MENU_UNCONFIRMED")

    return action


def execute(
    uia: Any, lib: Any, request: Navigation, guard: Callable[[], Any], check: Callable[[], None]
) -> Scan:
    """Resolve the pattern, verify its meaning again and dispatch at most once."""
    op = request.execution
    assert op
    attempt = Attempt(check, positional=request.start_from is not None)
    workspace: Workspace | None = None
    before: State = "unknown"
    state: State = "unknown"

    def finish(status: Status, *, active: bool = False, reason: Reason | None = None) -> Scan:
        return Scan(
            execution=Result(
                operation=op,
                status=status,
                dispatched=attempt.sent,
                before=before,
                state=state,
                activity_observed=active,
                phase=attempt.phase if reason else None,
                reason=reason,
            )
        )

    target = request.target

    def verify_sample(bar: Any) -> Any:
        """Check uniqueness and ownership after reading, before publishing evidence."""
        scan = _inspect(uia, lib, metadata=False)
        matches = [
            w
            for w in scan.windows
            if w.identity.flow == target.flow and w.identity.compatible(target.environment_name)
        ]

        current = guard()

        if (
            scan.failure
            or not target.environment_name
            or len(matches) != 1
            or matches[0].identity != target
        ):
            raise Impediment("DESIGNER_UNCONFIRMED")

        if (
            request.start_from
            and not attempt.sent
            and matches[0].active_tab != request.start_from.subflow
        ):
            raise Impediment("SUBFLOW_CHANGED")

        if not uia.CompareElements(bar, _bar(uia, lib, current)):
            raise Impediment("STATE_UNCONFIRMED")

        return guard()

    try:
        root = guard()
        bar = _bar(uia, lib, root)
        first = read(uia, lib, bar)
        root = verify_sample(bar)
        state = first

        if op == "wait":
            return finish("observed")

        before = state

        if not allowed(op, state):
            return finish(
                "STATE_CONFLICT",
                reason="STATE_UNCONFIRMED" if state == "unknown" else "STATE_INCOMPATIBLE",
            )

        def recheck() -> None:
            nonlocal state
            attempt.phase = "revalidate"
            last = read(uia, lib, bar)
            fresh = verify_sample(bar)
            state = last

            if last == "unknown":
                raise Impediment("STATE_UNCONFIRMED")

            if last != before:
                raise _StateChanged

            if op in ("run", "resume"):
                stop = _button(uia, lib, fresh, "stop")

                if not _start_role(op, bool(stop.CurrentIsEnabled)):
                    raise Impediment("START_ROLE_CONFLICT")

        if request.start_from:
            attempt.phase = "select"
            workspace = Workspace(
                uia, lib, guard, target.hwnd, target.pid, request.start_from.subflow
            )
            action = _from_here(workspace, request, recheck)

        else:
            attempt.phase = "control"
            button = _button(uia, lib, root, op)

            if not button.CurrentIsEnabled:
                return finish("COMMAND_DISABLED", reason="COMMAND_DISABLED")

            action = _invoker(button, lib)
            recheck()
            current = _button(uia, lib, guard(), op)

            if not uia.CompareElements(button, current) or not current.CurrentIsEnabled:
                return finish("STATE_CONFLICT", reason="CONTROL_UNCONFIRMED")

        guard()
        state = read(uia, lib, bar)

        if state != before:
            raise _StateChanged

        attempt.phase = "dispatch"
        invoke(attempt, action, effect=True)
        attempt.phase = "confirm"
        deadline = monotonic() + _CONFIRM_S
        latest: State = "unknown"

        while monotonic() < deadline:
            check()
            latest = read(uia, lib, bar)

            if op in ("run", "resume"):
                if latest == "running" or (op == "run" and latest == "paused"):
                    break

            elif latest in ("ready", "errors", "runtime_error") or (
                op == "pause" and latest == "paused"
            ):
                break

            sleep(_SAMPLE_S)

        verify_sample(bar)
        state = latest

        if op in ("run", "resume"):
            if state == "running" or (op == "run" and state == "paused"):
                return finish("requested", active=True)

            return finish("EFFECT_UNKNOWN", reason="ACTIVITY_UNCONFIRMED")

        settled = state in ("ready", "errors", "runtime_error") or (
            op == "pause" and state == "paused"
        )
        return finish("requested", reason=None if settled else "TRANSITION_UNCONFIRMED")

    except _StateChanged:
        return finish("STATE_CONFLICT", reason="STATE_CHANGED")

    except Exception as error:
        state = "unknown"

        if attempt.sent:
            return finish("EFFECT_UNKNOWN", reason="TRANSITION_UNCONFIRMED")

        if isinstance(error, UnsafeView):
            if error.reason == "DESIGNER_BLOCKED":
                return Scan(failure="DESIGNER_BLOCKED")

            return Scan(failure="TARGET_CHANGED")

        reason: Reason = "OBSERVATION_FAILED"

        if isinstance(error, Impediment):
            reason = error.reason

            if reason in ("MENU_UNCONFIRMED", "COMMAND_DISABLED"):
                attempt.phase = "menu"

        elif isinstance(error, Inactive):
            reason = "SUBFLOW_CHANGED"

        elif isinstance(error, Changed):
            reason = "POSITION_UNCONFIRMED"

        elif attempt.phase == "dispatch":
            reason = dispatch_reason(error)

        elif attempt.phase == "control":
            reason = "CONTROL_UNCONFIRMED"

        elif attempt.phase == "select":
            reason = (
                "POSITION_UNCONFIRMED"
                if isinstance(error, Refused) and str(error) == "POSITION_UNAVAILABLE"
                else "SELECTION_UNCONFIRMED"
            )

        return finish(
            "COMMAND_DISABLED" if reason == "COMMAND_DISABLED" else "UNAVAILABLE", reason=reason
        )

    finally:
        if workspace and not attempt.sent:
            workspace.dismiss()
