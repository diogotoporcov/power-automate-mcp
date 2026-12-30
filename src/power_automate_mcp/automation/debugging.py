"""Observe a bound Designer and dispatch at most one native debugging command."""

from collections.abc import Callable
from contextlib import suppress
from functools import partial
from time import monotonic, sleep
from typing import Any, Final, Literal

from .. import debugging as api
from ..designer import ACTION_LABELS, WORKSPACE, CanvasControl
from ..designer import Control as C
from ..execution import Availability, Reason, State
from ..explore import Select
from ..sessions import Navigation, Scan
from ..subflows import UnsafeView
from .canvas import matches_margin
from .console import invoke
from .execution import Attempt, Impediment, _bar, dispatch_reason, toolbar_button
from .grids import Unavailable
from .inspection import Pending, Viewer
from .panels import Refused, dispatch, require, wait
from .runtime import Runtime
from .uia import NO_SCROLL_PERCENT, elements
from .windows import _execution_status, _inspect, _tab
from .workspace import Workspace

type Observation = State | Literal["pausing"]
_CONFIRM_S: Final[float] = 2.0
_POLL_S: Final[float] = 0.025
_READ_S: Final[float] = 7.0
_INSPECT_S: Final[float] = 35.0
_SCAN_S: Final[float] = 30.0
_PAGE_BYTES: Final[int] = 1024 * 1024
_PERCENT: Final[float] = 100.0
_SEEK_CORRECTIONS: Final[int] = 12


class _ContextLost(Exception):
    """Invalidate every preview, including those gathered before a transition."""


def _state(ui: Workspace, root: Any = None) -> Observation:
    bar = _bar(ui.uia, ui.lib, root if root is not None else ui.root())
    nodes = elements(bar, ui.lib.TreeScope_Descendants, ui.uia.CreateTrueCondition())
    state = _execution_status(nodes, ui.lib)

    if state:
        return state

    markers = [
        n
        for n in nodes
        if not n.CurrentIsOffscreen and (n.CurrentAutomationId or "").startswith("Flow_status_")
    ]

    if len(markers) == 1:
        marker = markers[0]

        if (
            marker.CurrentAutomationId == C.PAUSING
            and marker.CurrentClassName == "TextBlock"
            and marker.CurrentControlType == ui.lib.UIA_TextControlTypeId
        ):
            return "pausing"

    return "unknown"


def _button(ui: Workspace, owner_id: C) -> Any:
    return toolbar_button(ui.uia, ui.lib, ui.root(), owner_id)


def _materialized(ui: Workspace) -> list[Any]:
    if ui.key:
        ui._selected()
        ui._bind_canvas(ui.strip, ui.tab)

    else:
        ui._locate()

    return ui.find(ui.canvas, "ClassName", "ListBoxItem", direct=True)


def _ordered(ui: Workspace, nodes: list[Any], size: int) -> dict[int, Any]:
    """Check every projected ordinal and size, including cached offscreen peers."""
    rows = {}
    previous = 0

    for node in nodes:
        position = ui._property(node, "PositionInSet")
        count = ui._property(node, "SizeOfSet")

        if (
            type(position) is not int
            or not previous < position <= size
            or type(count) is not int
            or count != size
        ):
            raise Impediment("POSITION_UNCONFIRMED")

        rows[position] = node
        previous = position

    return rows


def _projection(ui: Workspace, size: int) -> dict[int, Any]:
    return _ordered(ui, _materialized(ui), size)


def _location(row: Any, position: int, template: str | None) -> api.Location:
    label = row.CurrentAutomationId
    # Comments and control flow can embed private text in the automation ID.
    # Prefer the agreed title and friendly name. Never publish dynamic labels.
    action = label if label in ACTION_LABELS else None

    if template in ACTION_LABELS:
        action = template

    name = row.CurrentName
    flag = None

    if action and label and name in (label, label + WORKSPACE["breakpoint_suffix"]):
        flag = name != label

    return api.Location(position=position, action=action, breakpoint=flag)


def _occurrence(ui: Workspace) -> tuple[api.Location, tuple[int, ...]] | None:
    try:
        rows = _materialized(ui)
        markers = []
        size = ui._property(rows[0], "SizeOfSet") if rows else None

        if type(size) is not int or size <= 0:
            return None

        for index, item in _ordered(ui, rows, size).items():
            if item.CurrentItemStatus == WORKSPACE["running_marker"]:
                markers.append((index, item))

        ((ordinal, node),) = markers
        identity = tuple(node.GetRuntimeId())
        row = ui._row(node)

        if not row or not matches_margin(row, ordinal, size):
            return None

        require(
            identity
            and tuple(node.GetRuntimeId()) == identity
            and ui._property(node, "PositionInSet") == ordinal
            and ui._property(node, "SizeOfSet") == size
            and node.CurrentItemStatus == WORKSPACE["running_marker"]
        )

        location = _location(node, ordinal, row.action.name)

        if row.visible is False or node.CurrentIsOffscreen is True:
            location = location.model_copy(update={"breakpoint": None})

        return location, identity

    except Exception:
        return None


def _marker(ui: Workspace) -> api.Location | None:
    marked = _occurrence(ui)

    return marked[0] if marked else None


def _context(mode: str, name: str, location: api.Location | None) -> Reason | None:
    if not location:
        return "LOCATION_UNCONFIRMED"

    if (mode == "out" and name.casefold() == WORKSPACE["main"].casefold()) or (
        mode == "over" and location.action != WORKSPACE["run_subflow"]
    ):
        return "STEP_CONTEXT_REQUIRED"

    return None


def _steps(
    state: Observation,
    name: str,
    location: api.Location | None,
    next_enabled: bool | None,
    over: bool | None,
    out: bool | None,
) -> api.Steps:
    def capability(mode: str, enabled: bool | None) -> Availability:
        if enabled is False:
            return "unavailable"

        if state == "unknown":
            return "unknown"

        if state == "paused":
            if _context(mode, name, location):
                return "unavailable"

        elif state != "ready" or mode != "next":
            return "unavailable"

        return "available" if enabled else "unknown"

    return api.Steps(
        next=capability("next", next_enabled),
        over=capability("over", over),
        out=capability("out", out),
    )


def _step(ui: Workspace, job: api.Step, attempt: Attempt, verify: Callable[[], None]) -> api.Result:
    def conflict(observed: Observation, reason: Reason) -> api.Result:
        return api.Result(
            status="STATE_CONFLICT",
            dispatched=False,
            execution_status=observed,
            phase="revalidate",
            reason=reason,
        )

    expected = "ready" if job.target == "new" else "paused"
    state = _state(ui)

    if state != expected:
        return api.Result(
            status="STATE_CONFLICT",
            dispatched=False,
            execution_status=state,
            phase="observe",
            reason="STATE_UNCONFIRMED" if state == "unknown" else "STATE_INCOMPATIBLE",
        )

    origin = ui.name
    marked = _occurrence(ui) if job.target == "current" else None
    before = marked[0] if marked else None

    if job.target == "current":
        reason = _context(job.mode, origin, before)

        if reason:
            return api.Result(
                status="STATE_CONFLICT",
                dispatched=False,
                execution_status=state,
                phase="observe",
                reason=reason,
            )

    owner = {"next": C.STEP_FLOW, "over": C.STEP_OVER, "out": C.STEP_OUT}[job.mode]
    attempt.phase = "control"
    button = _button(ui, owner)

    if not button.CurrentIsEnabled:
        return api.Result(
            status="COMMAND_DISABLED",
            dispatched=False,
            execution_status=state,
            phase="control",
            reason="COMMAND_DISABLED",
        )

    action = ui.invoke(button)

    if not callable(action):
        raise Impediment("CONTROL_UNCONFIRMED")

    attempt.phase = "revalidate"
    state = _state(ui)

    if state != expected:
        return conflict(state, "STATE_CHANGED")

    verify()

    if marked and _occurrence(ui) != marked:
        state = _state(ui)

        return conflict(state, "STATE_CHANGED" if state != expected else "LOCATION_UNCONFIRMED")

    current = _button(ui, owner)

    if not ui.uia.CompareElements(button, current):
        raise Impediment("CONTROL_UNCONFIRMED")

    if marked:
        ui._selected()

    if not current.CurrentIsEnabled or current.CurrentIsOffscreen:
        raise Impediment("CONTROL_UNCONFIRMED")

    state = _state(ui)

    if state != expected:
        return conflict(state, "STATE_CHANGED")

    attempt.phase = "dispatch"
    invoke(attempt, action, effect=True)
    attempt.phase = "confirm"
    deadline = monotonic() + _CONFIRM_S

    while monotonic() < deadline:
        state = _state(ui)

        if state == "running":
            return api.Result(status="activity_observed", dispatched=True, execution_status=state)

        if state == "paused":
            tab = _tab(ui.uia, ui.lib, ui.root())[0]

            if tab and tab != ui.name:
                ui.name = tab
                ui.key = None

            after = _marker(ui)

            if job.target == "new" or (
                before and after and (before.position != after.position or origin != ui.name)
            ):
                require(_state(ui) == state and _marker(ui) == after)
                return api.Result(
                    status="pause_observed" if job.target == "new" else "position_changed",
                    dispatched=True,
                    execution_status=state,
                )

        if state in ("runtime_error", "errors"):
            break

        sleep(_POLL_S)

    return api.Result(
        status="EFFECT_UNKNOWN",
        dispatched=True,
        execution_status=_state(ui),
        phase="confirm",
        reason="TRANSITION_UNCONFIRMED",
    )


def _inventory(
    ui: Workspace, size: int, target: int | None = None
) -> tuple[list[tuple[int, ...]], list[api.Location]]:
    """Verify every requested margin, including the row identity after reading its state."""
    projection = _projection(ui, size)

    if target is not None:
        if target not in projection or projection[target].CurrentIsOffscreen:
            raise Impediment("POSITION_UNCONFIRMED")

        projection = {target: projection[target]}

    elif len(projection) != size or any(node.CurrentIsOffscreen for node in projection.values()):
        raise Impediment("INVENTORY_INCOMPLETE")

    return _read_rows(ui, size, projection)


def _read_rows(
    ui: Workspace, size: int, projection: dict[int, Any]
) -> tuple[list[tuple[int, ...]], list[api.Location]]:
    ids = []
    locations = []

    for ordinal, node in projection.items():
        identity = tuple(node.GetRuntimeId())
        row = ui._row(node)

        if not row or not row.visible or not matches_margin(row, ordinal, size):
            raise Impediment("POSITION_UNCONFIRMED")

        location = _location(node, ordinal, row.action.name)

        if (
            not identity
            or node.CurrentIsOffscreen
            or tuple(node.GetRuntimeId()) != identity
            or ui._property(node, "PositionInSet") != ordinal
            or ui._property(node, "SizeOfSet") != size
        ):
            raise Impediment("POSITION_UNCONFIRMED")

        if location.breakpoint is None:
            raise Impediment("BREAKPOINT_UNCONFIRMED")

        ids.append(identity)
        locations.append(location)

    if len(set(ids)) != len(ids):
        raise Impediment("PROJECTION_CHANGED")

    return ids, locations


def _visible_projection(ui: Workspace, size: int) -> dict[int, Any]:
    return {n: node for n, node in _projection(ui, size).items() if not node.CurrentIsOffscreen}


def _seek_margin(
    ui: Workspace,
    size: int,
    target: int,
    move: Callable[[Callable[[], object]], None],
    scroll: Any,
    deadline: float,
) -> dict[int, Any]:
    """Correct native scroll rounding using verified margins and bounded progress."""
    visited: set[tuple[int, int]] = set()
    fine = False

    for correction in range(_SEEK_CORRECTIONS + 1):
        visible = _visible_projection(ui, size)

        if not visible:
            raise Impediment("COVERAGE_GAP")

        first, last = min(visible), max(visible)

        if last - first + 1 != len(visible):
            raise Impediment("COVERAGE_GAP")

        if first <= target <= last:
            return visible

        if monotonic() >= deadline or correction == _SEEK_CORRECTIONS:
            raise Impediment("COVERAGE_GAP")

        region = (first, last)

        if region in visited:
            if fine:
                raise Impediment("NO_SCROLL_PROGRESS")

            fine = True
            visited.clear()

        visited.add(region)
        forward = target > last
        distance = target - last if forward else first - target
        small = fine or distance <= len(visible)
        amount = (
            (ui.lib.ScrollAmount_SmallIncrement if forward else ui.lib.ScrollAmount_SmallDecrement)
            if small
            else (
                ui.lib.ScrollAmount_LargeIncrement
                if forward
                else ui.lib.ScrollAmount_LargeDecrement
            )
        )
        move(partial(scroll.Scroll, ui.lib.ScrollAmount_NoAmount, amount))

    raise Impediment("COVERAGE_GAP")


def _resolve_marker(
    ui: Workspace, marked: tuple[api.Location, tuple[int, ...]], verify: Callable[[], None]
) -> tuple[api.Location, Reason | None]:
    """Resolve one paused marker without selecting or dispatching an execution command."""
    original, identity = marked
    scroll = ui._pattern(ui.canvas, "Scroll")

    if not scroll or not scroll.CurrentVerticallyScrollable:
        return original, "BREAKPOINT_UNCONFIRMED"

    initial = position = scroll.CurrentVerticalScrollPercent
    peers = _materialized(ui)
    size = ui._property(peers[0], "SizeOfSet") if peers else None
    resolved = original
    reason: Reason | None = "BREAKPOINT_UNCONFIRMED"

    def guard() -> None:
        verify()
        ui.verify_canvas()

        if _state(ui) != "paused":
            raise Impediment("STATE_CHANGED")

        if position != scroll.CurrentVerticalScrollPercent:
            raise Impediment("PROJECTION_CHANGED")

    def current() -> api.Location:
        guard()
        sample = _occurrence(ui)

        if not sample or sample[1] != identity or sample[0].position != original.position:
            raise Impediment("LOCATION_UNCONFIRMED")

        if _state(ui) != "paused":
            raise Impediment("STATE_CHANGED")

        return sample[0]

    def move(action: Callable[[], object], *, destination: float | None = None) -> None:
        nonlocal position
        guard()
        dispatch(action)

        try:
            if destination is None:
                wait(lambda: scroll.CurrentVerticalScrollPercent != position)

            else:
                wait(lambda: scroll.CurrentVerticalScrollPercent == destination)

        finally:
            position = scroll.CurrentVerticalScrollPercent

    if type(size) is not int or size < original.position:
        return original, reason

    try:
        peer = _projection(ui, size).get(original.position)
        item = ui._pattern(peer, "ScrollItem") if peer else None

        if item:
            with suppress(Refused):
                move(item.ScrollIntoView)

        if current().breakpoint is None:
            _seek_margin(ui, size, original.position, move, scroll, monotonic() + _CONFIRM_S)

        resolved = current()
        reason = None if resolved.breakpoint is not None else reason

    except Refused:
        current()

    except Impediment as error:
        if error.reason not in ("COVERAGE_GAP", "NO_SCROLL_PROGRESS"):
            raise

        current()

    finally:
        if position != initial:
            try:
                move(
                    lambda: scroll.SetScrollPercent(NO_SCROLL_PERCENT, initial),
                    destination=initial,
                )

                if position != initial:
                    reason = "VIEW_RESTORE_UNCONFIRMED"

            except (Refused, Impediment):
                reason = "VIEW_RESTORE_UNCONFIRMED"

    current()
    return resolved, reason


def _scan_breakpoints(
    ui: Workspace, first: int, size: int, attempt: Attempt, verify: Callable[[], None]
) -> api.Result:
    """Scroll only on explicit request. Never infer flags from virtual peers."""
    if first > size:
        raise Impediment("POSITION_UNAVAILABLE")

    deadline = monotonic() + _SCAN_S
    ui._locate()
    scroll = ui._pattern(ui.canvas, "Scroll")

    if not scroll:
        raise Impediment("INVENTORY_INCOMPLETE")

    original = scroll.CurrentVerticalScrollPercent
    position = original
    cursor = first
    items: list[api.Location] = []
    previous: dict[int, tuple[tuple[int, ...], api.Location]] = {}
    payload = 0
    restored = True

    def guard() -> None:
        if attempt.check_cancelled:
            attempt.check_cancelled()

        ui.verify_canvas()

        if ui._action_total(ui.root()) != size:
            raise Impediment("PROJECTION_CHANGED")

        if _state(ui) != "ready":
            raise Impediment("STATE_CHANGED")

        if scroll.CurrentVerticalScrollPercent != position:
            raise Impediment("PROJECTION_CHANGED")

    def move(action: Callable[[], object]) -> None:
        nonlocal position
        guard()
        dispatch(action)

        try:
            wait(lambda: scroll.CurrentVerticalScrollPercent != position)

        except Refused:
            raise Impediment("NO_SCROLL_PROGRESS") from None

        position = scroll.CurrentVerticalScrollPercent

    try:
        if scroll.CurrentVerticallyScrollable:
            # Use the provider's view fraction only to seek. Margins prove coverage.
            span = size * (_PERCENT - scroll.CurrentVerticalViewSize) / _PERCENT
            require(span > 0)
            hint = min(_PERCENT, (first - 1) * _PERCENT / span)

            if hint != original and first not in {
                n for n, node in _projection(ui, size).items() if not node.CurrentIsOffscreen
            }:
                try:
                    move(lambda: scroll.SetScrollPercent(NO_SCROLL_PERCENT, hint))

                except Impediment as error:
                    if error.reason != "NO_SCROLL_PROGRESS":
                        raise

        while cursor <= size:
            guard()
            visible = _seek_margin(ui, size, cursor, move, scroll, deadline)
            guard()

            ids, rows = _read_rows(ui, size, visible)
            current = {row.position: (key, row) for key, row in zip(ids, rows, strict=True)}
            guard()

            if any(previous[n] != current[n] for n in previous.keys() & current.keys()):
                raise Impediment("PROJECTION_CHANGED")

            previous = current

            for row in rows:
                if row.position >= cursor and row.breakpoint:
                    items.append(row)
                    payload += len(row.model_dump_json().encode()) + 1

            cursor = max(visible) + 1

            if cursor > size or monotonic() >= deadline or payload >= _PAGE_BYTES:
                break

            move(
                lambda: scroll.Scroll(
                    ui.lib.ScrollAmount_NoAmount, ui.lib.ScrollAmount_LargeIncrement
                )
            )

        verify()
        guard()

    finally:
        if position != original:
            restored = False

            with suppress(Exception):
                guard()
                dispatch(lambda: scroll.SetScrollPercent(NO_SCROLL_PERCENT, original))
                restored = bool(wait(lambda: scroll.CurrentVerticalScrollPercent == original))

    complete = first == 1 and cursor == size + 1

    return api.Result(
        status="observed" if complete else "partial",
        dispatched=False,
        execution_status="ready",
        active_subflow=ui.name,
        breakpoints=items if complete else None,
        breakpoint_page=None
        if complete
        else api.BreakpointPage(first=first, last=cursor - 1, total=size, items=items),
        reason=None if restored else "VIEW_RESTORE_UNCONFIRMED",
    )


def _command(ui: Workspace, root: Any, label: str) -> Any:
    (item,) = [node for node in ui.find(root, "ClassName", "MenuItem") if node.CurrentName == label]
    require(item.CurrentProcessId == ui.pid and not item.CurrentIsOffscreen)

    return item


def _verified_selection(ui: Workspace, row: api.Location, size: int) -> bool:
    """Authorize an expanded loop header without treating it as an editable range."""
    if not ui.uncertain_blocks:
        return True

    if row.action != WORKSPACE["loop"] or ui.uncertain_blocks != {row.position}:
        return False

    selected = ui.selection_rows[row.position]
    (peer,) = ui.selection_peers
    toggle = ui._parts(peer)[0].get(CanvasControl.TOGGLE)

    return bool(
        selected.visible
        and selected.action.name == row.action
        and matches_margin(selected, row.position, size)
        and toggle
        and ui._property(toggle, "IsOffscreen") is False
        and ui._property(toggle, "ToggleToggleState") == ui.lib.ToggleState_On
    )


def _breakpoints(
    ui: Workspace, job: api.BreakpointRequest, attempt: Attempt, verify: Callable[[], None]
) -> api.Result:
    if job.subflow != ui.name:
        raise Impediment("SUBFLOW_CHANGED")

    if _state(ui) != "ready":
        raise Impediment("STATE_INCOMPATIBLE")

    size = ui._action_total(ui.root())

    if size is None:
        raise Impediment("POSITION_UNCONFIRMED")

    if isinstance(job, api.Breakpoints) and job.scan_from is not None:
        if size:
            return _scan_breakpoints(ui, job.scan_from, size, attempt, verify)

        if job.scan_from != 1:
            raise Impediment("POSITION_UNAVAILABLE")

    target = None

    if isinstance(job, api.SetBreakpoint):
        if job.position > size:
            raise Impediment("POSITION_UNAVAILABLE")

        attempt.phase = "select"
        projection = _projection(ui, size)

        if len(projection) != size or any(node.CurrentIsOffscreen for node in projection.values()):
            target = job.position
            node = projection.get(target)

            if node is None or node.CurrentIsOffscreen:
                ui.front()

                try:
                    ui.goto(target)

                except Refused:
                    raise Impediment("POSITION_UNCONFIRMED") from None

                verify()

                if _state(ui) != "ready":
                    raise Impediment("STATE_CHANGED")

    def inspect() -> tuple[list[tuple[int, ...]], list[api.Location]]:
        if ui._action_total(ui.root()) != size:
            raise Impediment("PROJECTION_CHANGED")

        return _inventory(ui, size, target)

    ids, rows = inspect()
    selected = None
    status: Literal["observed", "changed", "unchanged"] = "observed"

    if isinstance(job, api.SetBreakpoint):
        index = 0 if target else job.position - 1
        row = rows[index]
        status = "unchanged"

        if row.breakpoint != job.enabled:
            if row.action in (WORKSPACE["comment"], WORKSPACE["region"], WORKSPACE["end_region"]):
                raise Impediment("BREAKPOINT_UNSUPPORTED")

            ui.front()
            wanted = ui.choose(
                Select(session_id="internal", subflow=ui.name, mode="single", position=job.position)
            )
            if wanted != [job.position] or not _verified_selection(ui, row, size):
                raise Impediment("SELECTION_UNCONFIRMED")
            revision = ui.fingerprint()
            label = ui._localized("toggle_breakpoint")
            debug = ui._localized("debug")
            parent = _command(ui, ui.root(), debug)
            attempt.phase = "menu"
            menu = ui.menu(debug, label)

            try:
                attempt.phase = "revalidate"
                action = ui.invoke(menu)
                require(_state(ui) == "ready")
                verify()
                owner = _command(ui, ui.front(), debug)
                require(ui.uia.CompareElements(parent, owner))
                current = _command(ui, owner, label)
                require(ui.uia.CompareElements(menu, current))
                require(ui.selected() == wanted and ui.fingerprint() == revision)
                require(inspect() == (ids, rows))
                require(
                    ui.selected() == wanted
                    and ui.fingerprint() == revision
                    and ui.selection_ids == {job.position: ids[index]}
                    and _verified_selection(ui, row, size)
                )
                ui._selected()
                require(
                    current.CurrentName == label
                    and current.CurrentControlType == ui.lib.UIA_MenuItemControlTypeId
                    and not current.CurrentIsOffscreen
                    and current.CurrentIsEnabled
                )

                if _state(ui) != "ready":
                    raise Impediment("STATE_CHANGED")

                attempt.phase = "dispatch"
                invoke(attempt, action, effect=True)
                attempt.phase = "confirm"

            finally:
                if not attempt.sent:
                    with suppress(Exception):
                        require(ui.uia.CompareElements(parent, _command(ui, ui.root(), debug)))
                        ui._pattern(parent, "ExpandCollapse").Collapse()

            rows[index] = row.model_copy(update={"breakpoint": job.enabled})
            require(wait(lambda: inspect() == (ids, rows)))
            status = "changed"

        selected = rows[index]

    require(_state(ui) == "ready" and inspect() == (ids, rows))
    return api.Result(
        status=status,
        dispatched=attempt.sent,
        execution_status="ready",
        active_subflow=ui.name,
        breakpoints=None if target else [x for x in rows if x.breakpoint],
        breakpoint_target=selected,
    )


def _access(ui: Workspace, item: Any, selector: api.Selector) -> Callable[[], Any] | None:
    item.SetFocus()
    check = wait(lambda: ui.by_id(C.SENSITIVE, item) if item.CurrentHasKeyboardFocus else None)
    (box,) = check
    require(
        box.CurrentControlType == ui.lib.UIA_CheckBoxControlTypeId and not box.CurrentIsOffscreen
    )
    if ui._pattern(box, "Toggle").CurrentToggleState != ui.lib.ToggleState_Off:
        return None

    text = ui.one(C.PREVIEW, item)

    def authorized() -> Any:
        require(
            item.CurrentProcessId == ui.pid
            and item.CurrentAutomationId == C.VARIABLES_LIST_ITEM
            and not item.CurrentIsOffscreen
            and not ui._pattern(item, "VirtualizedItem")
            and ui.one(C.VARIABLE_TEXT_BLOCK, item).CurrentName == selector.name
            and ui.uia.CompareElements(text, ui.one(C.PREVIEW, item))
            and ui.uia.CompareElements(box, ui.one(C.SENSITIVE, item))
            and not box.CurrentIsOffscreen
            and box.CurrentControlType == ui.lib.UIA_CheckBoxControlTypeId
            and ui._pattern(box, "Toggle").CurrentToggleState == ui.lib.ToggleState_Off
            and item.CurrentHasKeyboardFocus
            and text.CurrentClassName == "TextBlock"
            and not text.CurrentIsOffscreen
            and not text.CurrentIsPassword
        )

        return text

    return authorized


def _preview(ui: Workspace, item: Any, selector: api.Selector) -> api.Preview:
    authorized = _access(ui, item, selector)

    if authorized is None:
        return api.Preview(variable=selector, status="protected")

    text = authorized()
    value = text.CurrentName
    authorized()
    require(value and text.CurrentName == value)
    authorized()

    return api.Preview(variable=selector, status="displayed", preview=value[: api.MAX_PREVIEW])


def _variables(
    ui: Workspace,
    job: api.Read | api.Inspection,
    verify: Callable[[], None],
    document: Callable[[], Any] | None = None,
    check: Callable[[], None] | None = None,
) -> api.Result | api.Detail:
    deadline = monotonic() + (_INSPECT_S if isinstance(job, api.Inspection) else _READ_S)
    state = _state(ui)
    owner = job.variables[0].subflow
    require(state in ("paused", "ready", "runtime_error") and owner in (None, ui.name))
    scope = C.LOCAL_TAB if owner else C.GLOBAL_TAB
    panel = ui.one(C.VARIABLES_SIDE_PANEL_ITEM)
    tab = ui.one(scope)
    group = C.LOCAL_VARIABLES_EXPANDER if owner else C.FLOW_VARIABLES_EXPANDER

    if isinstance(job, api.Inspection):
        if job.group == "input":
            group = C.LOCAL_INPUT_ARGUMENTS_EXPANDER if owner else C.INPUT_ARGUMENTS_EXPANDER

        elif job.group == "output":
            group = C.LOCAL_OUTPUT_ARGUMENTS_EXPANDER if owner else C.OUTPUT_ARGUMENTS_EXPANDER

    def stable() -> None:
        try:
            require(ui.gui.GetForegroundWindow() == ui.hwnd)
            require(_state(ui) == state and ui._pattern(tab, "SelectionItem").CurrentIsSelected)
            require(_tab(ui.uia, ui.lib, ui.root())[0] == ui.name)

        except UnsafeView:
            raise

        except Exception:
            raise _ContextLost from None

    stable()

    def groups_for_tab() -> list[Any]:
        if isinstance(job, api.Inspection) and isinstance(ui.uia, Runtime):
            direct = ui.find(tab, "AutomationId", group.value, direct=True)

            if direct:
                return direct

        return ui.by_id(group, tab)

    groups = groups_for_tab()

    if not groups:
        # WPF may retain an expanded panel with no tab content after a reload.
        pattern = ui._pattern(panel, "ExpandCollapse")
        require(pattern.CurrentExpandCollapseState == ui.lib.ExpandCollapseState_Expanded)
        stable()
        pattern.Collapse()
        wait(lambda: pattern.CurrentExpandCollapseState == ui.lib.ExpandCollapseState_Collapsed)
        require(_state(ui) == state and ui.gui.GetForegroundWindow() == ui.hwnd)
        require(ui.uia.CompareElements(panel, ui.one(C.VARIABLES_SIDE_PANEL_ITEM)))
        pattern.Expand()
        tab = None

        def materialized() -> Any:
            # WPF can expose the selected tab before its variable group.
            nonlocal tab

            if check:
                check()

            require(monotonic() < deadline)
            require(_state(ui) == state and ui.gui.GetForegroundWindow() == ui.hwnd)
            (current_panel,) = ui.by_id(C.VARIABLES_SIDE_PANEL_ITEM)
            require(ui.uia.CompareElements(panel, current_panel))
            tabs = ui.by_id(scope)

            if not tabs and tab is None:
                return False

            (current_tab,) = tabs
            require(tab is None or ui.uia.CompareElements(tab, current_tab))
            tab = current_tab
            stable()
            require(pattern.CurrentExpandCollapseState == ui.lib.ExpandCollapseState_Expanded)
            groups = groups_for_tab()
            require(len(groups) <= 1)

            return groups[0] if groups else None

        observed = wait(materialized)

        if check:
            check()

        stable()
        require(monotonic() < deadline)
        require(ui.uia.CompareElements(panel, ui.one(C.VARIABLES_SIDE_PANEL_ITEM)))
        require(ui.uia.CompareElements(tab, ui.one(scope)))
        require(ui.uia.CompareElements(observed, ui.one(group, tab)))
        container = observed

    else:
        (container,) = groups

    def variable_list() -> Any:
        if isinstance(job, api.Inspection) and isinstance(ui.uia, Runtime):
            direct = ui.find(container, "ClassName", "ListBox", direct=True)

            if direct:
                (current,) = direct
                return current

        (current,) = ui.find(container, "ClassName", "ListBox")
        return current

    listing = variable_list()
    provider = ui._pattern(listing, "ItemContainer")
    require(provider)

    def matching(selector: api.Selector) -> Any:
        prop = ui.lib.UIA_NamePropertyId
        name = ui.variant(selector.name)
        match = provider.FindItemByProperty(None, prop, name)
        require(match and not provider.FindItemByProperty(match, prop, name))

        return match

    def locate(selector: api.Selector) -> Any:
        node = matching(selector)
        virtual = ui._pattern(node, "VirtualizedItem")

        if virtual:
            virtual.Realize()
            wait(lambda: not ui._pattern(node, "VirtualizedItem"))
            stable()

        require(
            node.CurrentAutomationId == C.VARIABLES_LIST_ITEM
            and node.CurrentProcessId == ui.pid
            and ui.one(C.VARIABLE_TEXT_BLOCK, node).CurrentName == selector.name
        )

        if node.CurrentIsOffscreen:
            ui._pattern(node, "ScrollItem").ScrollIntoView()
            wait(lambda: not node.CurrentIsOffscreen)
            stable()

        return node

    if isinstance(job, api.Inspection):
        assert document and check and state in ("paused", "ready", "runtime_error")
        selector = job.variable
        node = locate(selector)

        if job.operation == "properties":
            from ..explore import Variables
            from .variables import Panel, configuration

            require(state == "ready")
            verify()
            query = Variables(session_id=job.session_id, scope=selector.scope, subflow=owner)
            ui.modal_document = document
            scoped = Panel(ui, query)
            row = scoped.row(selector.name, job.group)
            require(ui.uia.CompareElements(node, row))
            check()
            pinned = ui._pattern(ui.one(C.PIN_CHECK_BOX, row), "Toggle").CurrentToggleState
            require(pinned in (ui.lib.ToggleState_On, ui.lib.ToggleState_Off))
            form = scoped.edit(row, job.group, selector.name)
            title = form.CurrentName

            try:
                scoped.check(modal=True)
                config = configuration(ui, form, row)
                require(config == configuration(ui, form, row))
                require(ui.uia.CompareElements(form, scoped.dialog(title)))

            finally:
                require(ui.uia.CompareElements(form, scoped.dialog(title)))
                cancel = C.VARIABLE_CANCEL if job.group == "flow" else C.ARGUMENT_CANCEL
                dispatch(ui.invoke(ui.one(cancel, form)))
                wait(lambda: ui.gui.GetForegroundWindow() == ui.hwnd)

            verify()
            stable()
            require(ui.uia.CompareElements(node, matching(selector)))

            return api.Detail(
                status="observed",
                variable=selector,
                active_subflow=ui.name,
                execution_status=state,
                content=config.model_copy(update={"pinned": pinned == ui.lib.ToggleState_On}),
                group=job.group,
            )

        listing_id = listing.CurrentAutomationId

        def confirm(root: Any, *, modal: bool = False) -> None:
            require(_state(ui, root) == state and _tab(ui.uia, ui.lib, root)[0] == ui.name)

            # Repeat full discovery at both boundaries. While navigating the owned
            # dialogs, verify the pinned controls against their live ancestors.
            if modal and isinstance(ui.uia, Runtime):
                require(ui.uia.attached(panel, root, ui.pid, C.VARIABLES_SIDE_PANEL_ITEM))
                require(ui.uia.attached(tab, panel, ui.pid, scope))
                require(ui.uia.attached(container, tab, ui.pid, group))
                require(listing.CurrentClassName == "ListBox")
                require(ui.uia.attached(listing, container, ui.pid, listing_id))

            else:
                require(ui.uia.CompareElements(panel, ui.one(C.VARIABLES_SIDE_PANEL_ITEM, root)))
                require(ui.uia.CompareElements(tab, ui.one(scope, root)))
                (current_group,) = groups_for_tab()
                require(ui.uia.CompareElements(container, current_group))
                require(ui.uia.CompareElements(listing, variable_list()))

            require(ui._pattern(tab, "SelectionItem").CurrentIsSelected)
            require(ui.uia.CompareElements(node, matching(selector)))
            require(ui.one(C.VARIABLE_TEXT_BLOCK, node).CurrentName == selector.name)
            current_preview = ui.one(C.PREVIEW, node)
            require(
                ui.uia.CompareElements(preview, current_preview)
                and current_preview.CurrentClassName == "TextBlock"
                and not current_preview.CurrentIsOffscreen
                and not current_preview.CurrentIsPassword
            )

        stable()
        access = _access(ui, node, selector)
        renewed = None
        content = None

        if access:
            preview = access()
            confirm(document())
            verify()
            viewer = Viewer(
                ui,
                node,
                job,
                document,
                partial(confirm, modal=True),
                check,
                deadline,
                paused=state == "paused",
            )
            content = viewer.read(access)
            require(node.CurrentHasKeyboardFocus)
            renewed = _access(ui, node, selector)

            if not renewed:
                raise _ContextLost

        # The inventory scan can outlive the selection seen before it.
        verify()

        if renewed:
            confirm(document())
            renewed()

        stable()
        check()

        if renewed:
            renewed()

        require(monotonic() < deadline and ui.gui.GetForegroundWindow() == ui.hwnd)

        return api.Detail(
            status="observed" if content else "protected",
            variable=selector,
            active_subflow=ui.name,
            execution_status=state,
            content=content,
            group=job.group,
            path=job.path if content else None,
        )

    results = []
    displayed: list[tuple[api.Preview, Any]] = []

    for selector in job.variables:
        if monotonic() >= deadline:
            results.append(api.Preview(variable=selector, status="unavailable"))
            continue

        stable()

        try:
            node = locate(selector)
            item = _preview(ui, node, selector)
            current = matching(selector)
            require(ui.uia.CompareElements(node, current))

        except (_ContextLost, UnsafeView):
            raise

        except Exception:
            item = api.Preview(variable=selector, status="unavailable")

        if item.status == "displayed":
            displayed.append((item, node))

        results.append(item)

    stable()
    require(_state(ui) == state)
    verify()
    stable()
    require(ui.uia.CompareElements(panel, ui.one(C.VARIABLES_SIDE_PANEL_ITEM)))
    require(ui.uia.CompareElements(tab, ui.one(scope)))
    require(ui._pattern(tab, "SelectionItem").CurrentIsSelected)
    require(ui.uia.CompareElements(container, ui.one(group, tab)))
    (current_list,) = ui.find(container, "ClassName", "ListBox")
    require(ui.uia.CompareElements(listing, current_list))
    require(ui.gui.GetForegroundWindow() == ui.hwnd)

    # A later focus change can invalidate an earlier preview. Reacquire
    # the exact selector and discard the batch on any disagreement.
    for result, original in displayed:
        require(monotonic() < deadline)
        node = locate(result.variable)
        require(ui.uia.CompareElements(node, original))
        require(_preview(ui, node, result.variable) == result)
        require(ui.uia.CompareElements(node, matching(result.variable)))

    stable()
    require(ui.uia.CompareElements(listing, variable_list()))
    require(ui.uia.CompareElements(panel, ui.one(C.VARIABLES_SIDE_PANEL_ITEM)))

    return api.Result(
        status="observed",
        dispatched=False,
        execution_status=state,
        active_subflow=ui.name,
        variables=results,
    )


def execute(
    uia: Any,
    lib: Any,
    request: Navigation,
    guard: Callable[[], Any],
    check: Callable[[], None],
    document: Callable[[], Any] | None = None,
) -> Scan:
    """Revalidate the document and discard incompatible observations as a unit."""
    job = request.debug
    assert job
    target = request.target
    attempt = Attempt(check, positional=isinstance(job, api.SetBreakpoint))
    resolved_marker = None

    def verify() -> None:
        scan = _inspect(uia, lib, metadata=False)
        matches = [
            w.identity
            for w in scan.windows
            if w.identity.flow == target.flow and w.identity.compatible(target.environment_name)
        ]

        if scan.failure or not target.environment_name or matches != [target]:
            raise UnsafeView("VIEW_CHANGED")

        if _tab(uia, lib, guard())[0] != ui.name:
            raise Impediment("SUBFLOW_CHANGED")

    try:
        active = _tab(uia, lib, guard())[0]
        require(active)
        ui = Workspace(uia, lib, guard, target.hwnd, target.pid, active or "")
        ui.environment = target.environment_name
        ui.preference = request.preference
        ui.language = request.language
        verify()

        if isinstance(job, api.Step):
            result = _step(ui, job, attempt, verify)

        elif isinstance(job, api.BreakpointRequest):
            result = _breakpoints(ui, job, attempt, verify)

        elif isinstance(job, api.Read | api.Inspection):
            return Scan(debug=_variables(ui, job, verify, document, check))

        else:
            state = _state(ui)

            def probe(owner: C) -> tuple[bool | None, bool | None]:
                enabled = None

                try:
                    button = _button(ui, owner)
                    enabled = bool(button.CurrentIsEnabled)

                    if enabled and not callable(ui.invoke(button)):
                        return enabled, None

                except Exception:
                    return enabled, None

                return enabled, enabled

            location = _marker(ui) if state in ("running", "paused") else None
            marker_reason: Reason | None = None

            if (
                job.resolve_breakpoint
                and state == "paused"
                and location
                and location.breakpoint is None
            ):
                marked = _occurrence(ui)

                if not marked or marked[0] != location:
                    raise Impediment("LOCATION_UNCONFIRMED")

                location, marker_reason = _resolve_marker(ui, marked, verify)
                resolved_marker = marked

            next_enabled, can_step = probe(C.STEP_FLOW)
            over, can_over = probe(C.STEP_OVER)
            out, can_out = probe(C.STEP_OUT)

            result = api.Result(
                status="observed",
                commands=_steps(state, ui.name, location, can_step, can_over, can_out),
                reason="LOCATION_UNCONFIRMED"
                if state == "paused" and not location
                else marker_reason,
                phase="observe" if marker_reason or (state == "paused" and not location) else None,
                dispatched=False,
                execution_status=state,
                active_subflow=active,
                location=location,
                next_enabled=next_enabled,
                over_enabled=over,
                out_enabled=out,
            )

            require(_state(ui) == state)

            if location and resolved_marker is None:
                require(_marker(ui) == location)

        verify()

        if resolved_marker is not None:
            sample = _occurrence(ui)
            original, identity = resolved_marker

            # Restoring the viewport can hide the flag again without changing the marker.
            if not sample or sample[1] != identity or sample[0].position != original.position:
                raise Impediment("LOCATION_UNCONFIRMED")

            if _state(ui) != "paused":
                raise Impediment("STATE_CHANGED")

        return Scan(debug=result)

    except Exception as error:
        if isinstance(job, api.Inspection):
            return Scan(
                debug=api.Detail(
                    status="UI_UNCONFIRMED" if isinstance(error, Pending) else "UNAVAILABLE",
                    reason=error.reason if isinstance(error, Unavailable) else None,
                )
            )

        if attempt.sent:
            return Scan(
                debug=api.Result(
                    status="EFFECT_UNKNOWN",
                    dispatched=True,
                    phase="confirm",
                    reason="TRANSITION_UNCONFIRMED",
                )
            )

        if isinstance(error, UnsafeView):
            return Scan(
                failure="DESIGNER_BLOCKED"
                if error.reason == "DESIGNER_BLOCKED"
                else "TARGET_CHANGED"
            )

        if isinstance(job, api.Step | api.BreakpointRequest | api.Context):
            reason: Reason = "OBSERVATION_FAILED"

            if isinstance(error, Impediment):
                reason = error.reason

            elif isinstance(error, Refused) and str(error) == "COMMAND_DISABLED":
                reason = "COMMAND_DISABLED"

            elif attempt.phase == "dispatch":
                reason = dispatch_reason(error)

            elif attempt.phase == "control":
                reason = "CONTROL_UNCONFIRMED"

            return Scan(
                debug=api.Result(
                    status="UNAVAILABLE", dispatched=False, phase=attempt.phase, reason=reason
                )
            )

        return Scan(debug=api.Result(status="UNAVAILABLE", dispatched=False))
