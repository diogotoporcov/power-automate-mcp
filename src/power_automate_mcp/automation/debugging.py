"""Observe a bound Designer and dispatch at most one native debugging command."""

from collections.abc import Callable
from contextlib import suppress
from time import monotonic, sleep
from typing import Any, Final, Literal

from .. import debugging as api
from ..designer import ACTION_LABELS, WORKSPACE
from ..designer import Control as C
from ..execution import Availability, Reason, State
from ..explore import Select
from ..sessions import Navigation, Scan
from ..subflows import UnsafeView
from .canvas import matches_margin
from .console import invoke
from .execution import Attempt, Impediment, _bar, dispatch_reason, toolbar_button
from .inspection import Pending, Viewer
from .panels import require, wait
from .uia import elements
from .windows import _execution_status, _inspect, _tab
from .workspace import Workspace

type Observation = State | Literal["pausing"]
_CONFIRM_S: Final = 2.0
_POLL_S: Final = 0.025
_READ_S: Final = 7.0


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


def _rows(ui: Workspace) -> list[Any]:
    """A breakpoint inventory still requires every logical action."""
    rows = _materialized(ui)
    require(len(rows) <= api.MAX_ROWS)

    for i, row in enumerate(rows, 1):
        require(
            not row.CurrentIsOffscreen
            and ui._property(row, "PositionInSet") == i
            and ui._property(row, "SizeOfSet") == len(rows)
        )

    return rows


def _location(row: Any, position: int) -> api.Location:
    label = row.CurrentAutomationId
    action = label if label in ACTION_LABELS else None
    name = row.CurrentName
    flag = None

    if action and name in (action, action + WORKSPACE["breakpoint_suffix"]):
        flag = name != action

    return api.Location(position=position, action=action, breakpoint=flag)


def _occurrence(ui: Workspace) -> tuple[api.Location, tuple[int, ...]] | None:
    try:
        rows = _materialized(ui)
        previous = 0
        markers = []
        size = ui._property(rows[0], "SizeOfSet") if rows else None

        if type(size) is not int or size <= 0:
            return None

        for item in rows:
            index = ui._property(item, "PositionInSet")
            require(type(index) is int and previous < index <= size)
            require(ui._property(item, "SizeOfSet") == size)
            previous = index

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

        return _location(node, ordinal), identity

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


def _inventory(ui: Workspace) -> tuple[list[tuple[int, ...]], list[api.Location]]:
    rows = _rows(ui)
    require(ui._action_total(ui.root()) == len(rows))
    ids = [tuple(row.GetRuntimeId()) for row in rows]
    require(all(ids) and len(set(ids)) == len(rows))
    locations = []

    for ordinal, node in enumerate(rows, 1):
        row = ui._row(node)
        require(row and row.visible and row.ordinal == row.action.position == ordinal)
        location = _location(node, ordinal)
        require(location.breakpoint is not None)
        locations.append(location)

    return ids, locations


def _command(ui: Workspace, root: Any, label: str) -> Any:
    (item,) = [node for node in ui.find(root, "ClassName", "MenuItem") if node.CurrentName == label]
    require(item.CurrentProcessId == ui.pid and not item.CurrentIsOffscreen)

    return item


def _breakpoints(
    ui: Workspace, job: api.Breakpoints, attempt: Attempt, verify: Callable[[], None]
) -> api.Result:
    require(job.subflow == ui.name and _state(ui) == "ready")
    ids, rows = _inventory(ui)
    status: Literal["observed", "changed", "unchanged"] = "observed"

    if isinstance(job, api.SetBreakpoint):
        row = rows[job.position - 1]
        status = "unchanged"

        if row.breakpoint != job.enabled:
            ui.front()
            ui.flat_only = True
            wanted = ui.choose(
                Select(session_id="internal", subflow=ui.name, mode="single", position=job.position)
            )
            require(wanted == [job.position] and not ui.uncertain_blocks)
            revision = ui.fingerprint()
            label = ui._localized("toggle_breakpoint")
            debug = ui._localized("debug")
            parent = _command(ui, ui.root(), debug)
            menu = ui.menu(debug, label)

            try:
                action = ui.invoke(menu)
                require(_state(ui) == "ready")
                verify()
                owner = _command(ui, ui.front(), debug)
                require(ui.uia.CompareElements(parent, owner))
                current = _command(ui, owner, label)
                require(ui.uia.CompareElements(menu, current))
                require(ui.selected() == wanted and ui.fingerprint() == revision)
                require(_inventory(ui) == (ids, rows))
                require(
                    ui.selected() == wanted
                    and ui.fingerprint() == revision
                    and ui.selection_ids == {job.position: ids[job.position - 1]}
                    and not ui.uncertain_blocks
                )
                ui._selected()
                require(
                    current.CurrentName == label
                    and current.CurrentControlType == ui.lib.UIA_MenuItemControlTypeId
                    and not current.CurrentIsOffscreen
                    and current.CurrentIsEnabled
                )

                invoke(attempt, action, effect=True)

            finally:
                if not attempt.sent:
                    with suppress(Exception):
                        require(ui.uia.CompareElements(parent, _command(ui, ui.root(), debug)))
                        ui._pattern(parent, "ExpandCollapse").Collapse()

            rows[job.position - 1] = row.model_copy(update={"breakpoint": job.enabled})
            wait(lambda: _inventory(ui) == (ids, rows))
            status = "changed"

    require(_state(ui) == "ready" and _inventory(ui) == (ids, rows))
    return api.Result(
        status=status,
        dispatched=attempt.sent,
        execution_status="ready",
        active_subflow=ui.name,
        breakpoints=[x for x in rows if x.breakpoint],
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
    deadline = monotonic() + _READ_S
    state = _state(ui)
    owner = job.variables[0].subflow
    require(state in ("paused", "ready", "runtime_error") and owner in (None, ui.name))
    scope = C.LOCAL_TAB if owner else C.GLOBAL_TAB
    panel = ui.one(C.VARIABLES_SIDE_PANEL_ITEM)
    tab = ui.one(scope)
    group = C.LOCAL_VARIABLES_EXPANDER if owner else C.FLOW_VARIABLES_EXPANDER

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

    if not ui.by_id(group, tab):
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
            groups = ui.by_id(group, tab)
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
        container = ui.one(group, tab)

    (listing,) = ui.find(container, "ClassName", "ListBox")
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

        def confirm(root: Any) -> None:
            require(_state(ui, root) == state and _tab(ui.uia, ui.lib, root)[0] == ui.name)
            require(ui.uia.CompareElements(panel, ui.one(C.VARIABLES_SIDE_PANEL_ITEM, root)))
            require(ui.uia.CompareElements(tab, ui.one(scope, root)))
            require(ui._pattern(tab, "SelectionItem").CurrentIsSelected)
            require(ui.uia.CompareElements(container, ui.one(group, tab)))
            (current,) = ui.find(container, "ClassName", "ListBox")
            require(ui.uia.CompareElements(listing, current))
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
                ui, node, job, document, confirm, check, deadline, paused=state == "paused"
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
        require(monotonic() < deadline and ui.gui.GetForegroundWindow() == ui.hwnd)

        return api.Detail(
            status="observed" if content else "protected",
            variable=selector,
            active_subflow=ui.name,
            execution_status=state,
            content=content,
        )

    results = []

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
    attempt = Attempt(check)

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

        elif isinstance(job, api.Breakpoints):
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
            next_enabled, can_step = probe(C.STEP_FLOW)
            over, can_over = probe(C.STEP_OVER)
            out, can_out = probe(C.STEP_OUT)

            result = api.Result(
                status="observed",
                commands=_steps(state, ui.name, location, can_step, can_over, can_out),
                reason="LOCATION_UNCONFIRMED" if state == "paused" and not location else None,
                phase="observe" if state == "paused" and not location else None,
                dispatched=False,
                execution_status=state,
                active_subflow=active,
                location=location,
                next_enabled=next_enabled,
                over_enabled=over,
                out_enabled=out,
            )

            require(_state(ui) == state)

            if location:
                require(_marker(ui) == location)

        verify()
        return Scan(debug=result)

    except Exception as error:
        if isinstance(job, api.Inspection):
            return Scan(
                debug=api.Detail(
                    status="UI_UNCONFIRMED" if isinstance(error, Pending) else "UNAVAILABLE"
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

        if isinstance(job, api.Step):
            reason: Reason = "OBSERVATION_FAILED"

            if isinstance(error, Impediment):
                reason = error.reason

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
