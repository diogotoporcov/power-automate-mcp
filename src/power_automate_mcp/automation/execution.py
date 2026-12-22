"""One guarded Designer toolbar invocation or one passive status sample."""

from collections.abc import Callable
from time import monotonic, sleep
from typing import Any, Final

from ..designer import Control
from ..execution import Operation, Result, State, Status, allowed
from ..explore import Select
from ..sessions import Navigation, Scan
from ..subflows import UnsafeView
from .console import invoke
from .properties import state as enabled_state
from .properties import visible
from .uia import elements
from .windows import _execution_status, _inspect
from .workspace import Workspace

_PREPARATION_S: Final = 5.0
_CONFIRM_S: Final = 2.0
_SAMPLE_S: Final = 0.025


class _StateChanged(Exception):
    """A second verified sample contradicts the initial command state."""


class Attempt:
    """Keep submission evidence even when observation fails."""

    def __init__(self, check: Callable[[], None]) -> None:
        """Start the preparation deadline before inspecting the target."""
        self.sent = False
        self.deadline = monotonic() + _PREPARATION_S
        self.check_cancelled: Callable[[], None] | None = check


def _one(uia: Any, lib: Any, parent: Any, key: Control) -> Any:
    matches = elements(
        parent,
        lib.TreeScope_Descendants,
        uia.CreatePropertyCondition(lib.UIA_AutomationIdPropertyId, str(key)),
    )
    (node,) = matches
    return node


def _bar(uia: Any, lib: Any, root: Any) -> Any:
    parent = root

    for prop, value in (
        (lib.UIA_ClassNamePropertyId, "JobDesignerView"),
        (lib.UIA_AutomationIdPropertyId, Control.STATUS_BAR.value),
    ):
        condition = uia.CreatePropertyCondition(prop, value)
        (parent,) = elements(parent, lib.TreeScope_Children, condition)

        if parent.CurrentProcessId != root.CurrentProcessId:
            raise ValueError("Foreign status control")

    bar = parent

    if bar.CurrentControlType != lib.UIA_StatusBarControlTypeId:
        raise ValueError("Unexpected status bar")

    return bar


def read(uia: Any, lib: Any, bar: Any) -> State:
    """Use the same singleton and visibility checks as passive status."""
    nodes = elements(bar, lib.TreeScope_Descendants, uia.CreateTrueCondition())
    return _execution_status(nodes, lib) or "unknown"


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
    node = _one(uia, lib, _one(uia, lib, root, owner), key)

    if (
        node.CurrentControlType != lib.UIA_ButtonControlTypeId
        or node.CurrentIsOffscreen
        or node.CurrentClassName != "Button"
    ):
        raise ValueError("Unexpected toolbar button")

    return node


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

        if (
            not frame.indexed
            or not frame.foreground
            or frame.size != total
            or frame.total != total
            or len(frame.rows) != total
            or ui.uncertain_blocks
            or wanted != [start.position]
            or any(
                n < 1
                or n > total
                or row.ordinal != n
                or row.action.position != n
                or not row.visible
                or row.action.block
                for n, row in frame.rows.items()
            )
        ):
            raise ValueError("Unverified canvas structure")

    wanted = ui.choose(
        Select(session_id="local", subflow=start.subflow, mode="single", position=start.position)
    )
    total = ui.total()
    verify_canvas()
    revision = ui.fingerprint()
    ui.unmodified()
    ui._focus_selection()
    ui.key_message(ui.window.con.VK_APPS)
    menu = ui.context_popup()
    item = visible(ui, menu, Control.RUN_HERE)
    enabled = enabled_state(visible(ui, menu, Control.ENABLE_ACTIONS), False)

    if (
        enabled is not True
        or not item
        or item.CurrentControlType != ui.lib.UIA_MenuItemControlTypeId
    ):
        raise ValueError("Unverified starting action")

    action = ui.invoke(item)

    if not callable(action):
        raise ValueError("Missing context invocation")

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
        raise ValueError("Starting action changed")

    current = ui.current_menu()

    if not current or current.CurrentIsOffscreen or not ui.uia.CompareElements(menu, current):
        raise ValueError("Context menu changed")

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
        raise ValueError("Context command changed")

    return action


def execute(
    uia: Any, lib: Any, request: Navigation, guard: Callable[[], Any], check: Callable[[], None]
) -> Scan:
    """Resolve the pattern, verify its meaning again and dispatch at most once."""
    op = request.execution
    assert op
    attempt = Attempt(check)
    workspace: Workspace | None = None
    before: State = "unknown"
    state: State = "unknown"

    def finish(status: Status, *, active: bool = False) -> Scan:
        return Scan(
            execution=Result(
                operation=op,
                status=status,
                dispatched=attempt.sent,
                before=before,
                state=state,
                activity_observed=active,
            )
        )

    target = request.target

    def verify_sample(bar: Any) -> Any:
        """Check uniqueness and ownership after reading, before publishing evidence."""
        scan = _inspect(uia, lib, metadata=False)
        matches = [
            w.identity
            for w in scan.windows
            if w.identity.flow == target.flow and w.identity.compatible(target.environment_name)
        ]

        current = guard()

        if scan.failure or not target.environment_name or matches != [target]:
            raise ValueError("Ambiguous Designer")

        if not uia.CompareElements(bar, _bar(uia, lib, current)):
            raise ValueError("Status bar changed")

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
            return finish("STATE_CONFLICT")

        def recheck() -> None:
            nonlocal state
            last = read(uia, lib, bar)
            fresh = verify_sample(bar)
            state = last

            if last == "unknown":
                raise ValueError("Missing execution evidence")

            if last != before:
                raise _StateChanged

            if op in ("run", "resume"):
                stop = _button(uia, lib, fresh, "stop")

                if bool(stop.CurrentIsEnabled) != (op == "resume"):
                    raise ValueError("Conflicting Start role")

        if request.start_from:
            workspace = Workspace(
                uia, lib, guard, target.hwnd, target.pid, request.start_from.subflow
            )
            action = _from_here(workspace, request, recheck)

        else:
            button = _button(uia, lib, root, op)

            if not button.CurrentIsEnabled:
                return finish("COMMAND_DISABLED")

            pattern = button.GetCurrentPattern(lib.UIA_InvokePatternId).QueryInterface(
                lib.IUIAutomationInvokePattern
            )
            action = pattern.Invoke
            recheck()
            current = _button(uia, lib, guard(), op)

            if not uia.CompareElements(button, current) or not current.CurrentIsEnabled:
                return finish("STATE_CONFLICT")

        guard()
        invoke(attempt, action, effect=True)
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

            return finish("EFFECT_UNKNOWN")

        return finish("requested")

    except _StateChanged:
        return finish("STATE_CONFLICT")

    except Exception as error:
        state = "unknown"

        if attempt.sent:
            return finish("EFFECT_UNKNOWN")

        if isinstance(error, UnsafeView):
            if error.reason == "DESIGNER_BLOCKED":
                return Scan(failure="DESIGNER_BLOCKED")

            return Scan(failure="TARGET_CHANGED")

        return finish("UNAVAILABLE")

    finally:
        if workspace and not attempt.sent:
            workspace.dismiss()
