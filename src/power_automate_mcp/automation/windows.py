"""Verify the Designer identity and own navigation on the worker MTA thread."""

import re
import sys
from importlib import import_module
from pathlib import Path
from time import monotonic, sleep
from typing import Any, Final, Literal

from .. import deadlines
from ..console import Job
from ..designer import Control, DesignerControl, anchor_ids, designers
from ..environment import Evidence, Language
from ..execution import State
from ..lifecycle import Persistence
from ..sessions import Identity, Navigation, Scan, Window
from ..subflows import UnsafeView
from ..view import Panels, UpdateView, ViewEvidence, ViewUpdateResult
from .canvas import Canvas
from .navigation import NativeSurface, tab_name, tabs
from .runtime import Runtime
from .uia import POPUP_CLASS, UiaError, child_windows, elements

_EXECUTABLE: Final[str] = "pad.designer.exe"
_WINDOW_CLASS_PREFIX: Final[str] = "HwndWrapper[PAD.Designer;"
_WINDOW_CLASS: Final[str] = "WinAutomationWindow"
_TITLE_PREFIX: Final[str] = "Power Automate"
_TITLE_SEPARATOR: Final[str] = " | "

# comtypes reads this flag during its own import, before its constants are available.
_COINIT_MULTITHREADED: Final[int] = 0


type Counts = tuple[int | None, int | None, int | None]


def _status_counts(labels: list[str]) -> Counts:
    return _read_counts(labels)[0]


def _read_counts(labels: list[str]) -> tuple[Counts, Language]:
    groups: dict[str, set[int]] = {"selected": set(), "actions": set(), "subflows": set()}
    candidates: set[str] | None = None

    for label in labels:
        match = re.fullmatch(r"([0-9]{1,9}) (.+)", label)

        if not match:
            continue

        count = int(match[1])
        units = {
            language: key
            for language, pack in designers().items()
            if (key := pack.counts.get((match[2], count == 1)))
        }

        if not units:
            continue

        if len(set(units.values())) != 1:
            return (None, None, None), Language(conflict=True)

        candidates = set(units) if candidates is None else candidates.intersection(units)
        groups[next(iter(units.values()))].add(count)

    if candidates == set():
        return (None, None, None), Language(conflict=True)

    def single(key: str) -> int | None:
        values = groups[key]
        return next(iter(values)) if len(values) == 1 else None

    language = next(iter(candidates)) if candidates and len(candidates) == 1 else None

    return (single("selected"), single("actions"), single("subflows")), Language(observed=language)


def status_marker(nodes: list[Any], library: Any) -> Any:
    """Reject competing, unknown and incorrectly typed visible status markers."""
    markers = [
        node
        for node in nodes
        if (node.CurrentAutomationId or "").startswith("Flow_status_")
        and not node.CurrentIsOffscreen
    ]

    if len(markers) != 1:
        return None

    marker = markers[0]

    if (
        marker.CurrentClassName != "TextBlock"
        or marker.CurrentControlType != library.UIA_TextControlTypeId
    ):
        return None

    return marker


def _execution_status(nodes: list[Any], library: Any) -> State | None:
    marker = status_marker(nodes, library)

    if not marker:
        return None

    key = marker.CurrentAutomationId

    if key == Control.PARSING:
        return "starting"

    if key == Control.RUNNING:
        return "running"

    if key == Control.PAUSED:
        return "paused"

    if key == Control.STOPPING:
        return "stopping"

    if key == Control.FLOW_STATUS_READY:
        return "ready"

    if key == Control.RUNTIME_ERROR:
        return "runtime_error"

    if key == Control.FLOW_STATUS_ERRORS:
        return "errors"

    return None


def _persistence(
    uia: Any, lib: Any, panel: Any, markers: list[Any], history_open: bool
) -> Persistence:
    """Reuse the scoped sidebar and status nodes. Never open history during observation."""
    marker = status_marker(markers, lib)

    if not marker:
        return Persistence()

    if marker.CurrentAutomationId == Control.SAVING:
        for pack in designers().values():
            if marker.CurrentName == pack.workspace.get("publishing"):
                return Persistence(save_state="publishing")

        return Persistence(save_state="saving")

    if not history_open:
        return Persistence()

    def matches(owner: Any, aid: Control) -> list[Any]:
        condition = uia.CreatePropertyCondition(lib.UIA_AutomationIdPropertyId, aid.value)
        return elements(owner, lib.TreeScope_Descendants, condition)

    lists = matches(panel, Control.VERSIONS)

    if (
        len(lists) != 1
        or lists[0].CurrentIsOffscreen
        or lists[0].CurrentControlType != lib.UIA_ListControlTypeId
    ):
        return Persistence()

    versions = lists[0]
    pending = matches(versions, Control.UNSAVED)
    discard = matches(versions, Control.DISCARD)

    if pending or discard:
        if (
            len(pending) == len(discard) == 1
            and pending[0].CurrentControlType == lib.UIA_TextControlTypeId
            and not pending[0].CurrentIsOffscreen
            and discard[0].CurrentControlType == lib.UIA_ButtonControlTypeId
            and not discard[0].CurrentIsOffscreen
        ):
            return Persistence(save_state="modified", has_unsaved_changes=True)

        return Persistence()

    if marker.CurrentAutomationId not in (Control.FLOW_STATUS_READY, Control.SAVED):
        return Persistence()

    # A blank, filtered or virtualized list alone cannot prove a clean document.
    labels = {pack.workspace.get("history_empty") for pack in designers().values()}
    text = uia.CreatePropertyCondition(lib.UIA_ControlTypePropertyId, lib.UIA_TextControlTypeId)
    visible = [
        n.CurrentName
        for n in elements(panel, lib.TreeScope_Descendants, text)
        if not n.CurrentIsOffscreen
    ]

    if any(label and visible.count(label) == 1 for label in labels) and not elements(
        versions, lib.TreeScope_Children, uia.CreateTrueCondition()
    ):
        return Persistence(save_state="saved", has_unsaved_changes=False)

    return Persistence()


def _view_evidence(
    uia: Any,
    library: Any,
    root: Any,
    *,
    panels_only: bool = False,
    evidence: list[Language] | None = None,
    persistence: list[Persistence] | None = None,
) -> ViewEvidence:
    """Read independent status controls without changing the Designer."""
    history_open = False
    panel = None
    run_delay_ms = None
    execution_status = None
    actions = None
    sidebar: Literal["variables", "ui_elements", "images", "closed"] | None = None
    selected_actions = None
    total_actions = None
    total_subflows = None

    def find(automation_id: str) -> Any:
        condition = uia.CreatePropertyCondition(library.UIA_AutomationIdPropertyId, automation_id)

        def locate() -> Any:
            return root.FindFirst(library.TreeScope_Descendants, condition)

        if isinstance(uia, Runtime):
            return uia.control(root, automation_id, locate)

        return locate()

    try:
        action_panel = find("ActionsSidePanelItem")

        if action_panel:
            raw = action_panel.GetCurrentPattern(library.UIA_ExpandCollapsePatternId)

            if raw:
                pattern = raw.QueryInterface(library.IUIAutomationExpandCollapsePattern)
                state = pattern.CurrentExpandCollapseState

                if state == library.ExpandCollapseState_Expanded:
                    actions = True
                elif state == library.ExpandCollapseState_Collapsed:
                    actions = False

    except Exception:
        pass

    def child(parent: Any, prop: int, value: str) -> Any:
        condition = uia.CreatePropertyCondition(prop, value)
        matches = elements(parent, library.TreeScope_Children, condition)

        if len(matches) != 1 or matches[0].CurrentProcessId != root.CurrentProcessId:
            raise ValueError("Missing or ambiguous Designer control")

        return matches[0]

    def view_child(key: Control) -> Any:
        view = child(root, library.UIA_ClassNamePropertyId, "JobDesignerView")

        return child(view, library.UIA_AutomationIdPropertyId, key.value)

    try:
        panel = view_child(Control.RIGHT_PANEL)
        states: list[tuple[str | None, int, bool]] = []
        candidates = (
            ("VariablesSidePanelItem", "variables"),
            ("ControlsRepoSidePanelItem", "ui_elements"),
            ("ImagesRepoSidePanelItem", "images"),
            ("CopilotSidePanelItem", None),
            (Control.HISTORY, "history"),
        )

        for key, public in candidates:
            item = child(panel, library.UIA_AutomationIdPropertyId, key)

            if item.CurrentClassName != "SidePanelItem":
                raise ValueError("Unexpected sidebar control")

            raw = item.GetCurrentPattern(library.UIA_SelectionItemPatternId)
            selected = raw.QueryInterface(library.IUIAutomationSelectionItemPattern)
            raw = item.GetCurrentPattern(library.UIA_ExpandCollapsePatternId)
            expanded = raw.QueryInterface(library.IUIAutomationExpandCollapsePattern)
            states.append((public, expanded.CurrentExpandCollapseState, selected.CurrentIsSelected))

        opened = [state for state in states if state[1] == library.ExpandCollapseState_Expanded]

        if all(state[1] == library.ExpandCollapseState_Collapsed for state in states):
            if not find("SidePanelCollapseButton"):
                sidebar = "closed"

        elif len(opened) == 1:
            public, _, selected = opened[0]

            if selected and sum(bool(state[2]) for state in states) == 1:
                history_open = public == "history"

                if public == "variables":
                    sidebar = "variables"
                elif public == "ui_elements":
                    sidebar = "ui_elements"
                elif public == "images":
                    sidebar = "images"

    except Exception:
        pass

    if panels_only:
        return ViewEvidence(panels=Panels(actions=actions, sidebar=sidebar))

    try:
        status_bar = view_child(Control.STATUS_BAR)

        if status_bar.CurrentControlType == library.UIA_StatusBarControlTypeId:
            items = status_bar.FindAll(library.TreeScope_Descendants, uia.CreateTrueCondition())
            nodes = [items.GetElement(i) for i in range(items.Length)]
            execution_status = _execution_status(nodes, library)
            labels = [node.CurrentName or "" for node in nodes if not node.CurrentIsOffscreen]
            counts, language = _read_counts(labels)
            selected_actions, total_actions, total_subflows = counts

            if evidence is not None:
                evidence.append(language)

            if persistence is not None:
                persistence.append(_persistence(uia, library, panel, nodes, history_open))

    except Exception:
        pass

    try:
        delay = find("ExecutionDelayEditorDelayNumericUpDown")

        if delay:
            pattern = delay.GetCurrentPattern(library.UIA_RangeValuePatternId)

            if pattern:
                value = pattern.QueryInterface(library.IUIAutomationRangeValuePattern).CurrentValue

                if value >= 0 and value.is_integer():
                    run_delay_ms = int(value)

    except Exception:
        # Missing or inaccessible controls are unknown, not a failed session.
        pass

    return ViewEvidence(
        panels=Panels(actions=actions, sidebar=sidebar),
        selected_actions=selected_actions,
        total_actions=total_actions,
        total_subflows=total_subflows,
        run_delay_ms=run_delay_ms,
        execution_status=execution_status,
    )


def _update_view(
    uia: Any, library: Any, guard: Any, hwnd: int, pid: int, request: UpdateView
) -> ViewUpdateResult:
    """Apply independently confirmed view changes without undoing partial effects."""
    applied: list[str] = []
    refused: list[str] = []
    unknown: list[str] = []

    if request.active_subflow is not None:
        outcome = NativeSurface(uia, library, guard, hwnd, pid).run(request.active_subflow)
        active = outcome.view.current

        if (
            outcome.status not in ("selected", "already_selected")
            or active != request.active_subflow
        ):
            refused.extend(
                f"panels.{name}"
                for name in (request.panels.model_fields_set if request.panels else ())
            )
            unknown.append("active_subflow")
            return ViewUpdateResult(
                status=outcome.status, changed=None, refused=refused, unknown=unknown
            )

        if outcome.changed:
            applied.append("active_subflow")

    evidence = _view_evidence(uia, library, guard(), panels_only=True)
    changes = request.panels

    if changes:
        controls = {
            "variables": "VariablesSidePanelItem",
            "ui_elements": "ControlsRepoSidePanelItem",
            "images": "ImagesRepoSidePanelItem",
        }

        for field in ("actions", "sidebar", "bottom"):
            if field not in changes.model_fields_set:
                continue

            key = f"panels.{field}"
            wanted = getattr(changes, field)
            previous = getattr(evidence.panels, field)

            if previous == wanted:
                continue

            if previous is None or field == "bottom":
                refused.append(key)
                continue

            automation_id = (
                "ActionsSidePanelItem"
                if field == "actions"
                else "SidePanelCollapseButton"
                if wanted == "closed"
                else controls.get(wanted)
            )
            root = guard()
            condition = uia.CreatePropertyCondition(
                library.UIA_AutomationIdPropertyId, automation_id
            )
            item = root.FindFirst(library.TreeScope_Descendants, condition)

            if not item or item.CurrentProcessId != pid or not item.CurrentIsEnabled:
                refused.append(key)
                continue

            try:
                if field == "actions":
                    raw = item.GetCurrentPattern(library.UIA_ExpandCollapsePatternId)
                    pattern = raw.QueryInterface(library.IUIAutomationExpandCollapsePattern)
                    command = pattern.Expand if wanted else pattern.Collapse

                elif wanted == "closed":
                    raw = item.GetCurrentPattern(library.UIA_InvokePatternId)
                    pattern = raw.QueryInterface(library.IUIAutomationInvokePattern)
                    command = pattern.Invoke

                else:
                    raw = item.GetCurrentPattern(library.UIA_ExpandCollapsePatternId)
                    pattern = raw.QueryInterface(library.IUIAutomationExpandCollapsePattern)
                    command = pattern.Expand

            except Exception:
                refused.append(key)
                continue

            checked_root = guard()
            if request.active_subflow is not None:
                current, _ = _tab(uia, library, checked_root)
                if current != request.active_subflow:
                    refused.append(key)
                    continue

            fresh = _view_evidence(uia, library, checked_root, panels_only=True)

            if getattr(fresh.panels, field) != previous:
                refused.append(key)
                evidence = fresh
                continue

            if deadlines.expired():
                refused.append(key)
                continue

            try:
                command()

            except Exception:
                # A provider error can follow acceptance; observe without retrying.
                pass

            deadline = monotonic() + 1.0

            while True:
                evidence = _view_evidence(uia, library, guard(), panels_only=True)

                if getattr(evidence.panels, field) == wanted:
                    applied.append(key)
                    break

                if monotonic() >= deadline:
                    unknown.append(key)
                    break

                sleep(0.05)

    evidence = _view_evidence(uia, library, guard(), panels_only=True)
    active, _ = _tab(uia, library, guard())

    # A later effect or outside interaction can reverse an earlier confirmation.
    def check(key: str, matches: bool) -> None:
        if not matches and key not in refused and key not in unknown:
            if key in applied:
                applied.remove(key)

            unknown.append(key)

    if request.active_subflow is not None:
        check("active_subflow", active == request.active_subflow)

    if changes:
        for field, wanted in changes.model_dump(exclude_unset=True).items():
            check(f"panels.{field}", getattr(evidence.panels, field) == wanted)

    return ViewUpdateResult(
        status="partial" if refused or unknown else "updated" if applied else "unchanged",
        changed=True if applied else None if unknown else False,
        applied=applied,
        refused=refused,
        unknown=unknown,
        active_subflow=active,
        panels=evidence.panels,
    )


def _build(api: Any, path: str) -> str | None:
    try:
        translations = api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")

        for language, codepage in translations:
            key = f"\\StringFileInfo\\{language:04x}{codepage:04x}\\FileVersion"
            value = api.GetFileVersionInfo(path, key)

            if isinstance(value, str) and value:
                return value

    except (OSError, api.error):
        pass

    return None


def _tab(uia: Any, lib: Any, root: Any) -> tuple[str | None, bool]:
    strip, nodes, records = tabs(uia, lib, root)
    selected = [i for i, t in enumerate(records) if t.selected]

    if not strip or any(t.selected is None for t in records):
        return None, False

    if len(selected) != 1:
        return None, not selected

    names = [tab_name(uia, lib, node, root.CurrentProcessId) for node in nodes]
    name = names[selected[0]]

    if name is None or any(item is None for item in names) or names.count(name) != 1:
        return None, False

    return name, False


def _anchors(uia: Any, lib: Any, root: Any) -> dict[str, str]:
    labels: dict[str, str] = {}
    condition = uia.CreatePropertyCondition(
        lib.UIA_AutomationIdPropertyId, Control.ACTION_TREE.value
    )
    trees = elements(root, lib.TreeScope_Descendants, condition)

    if len(trees) != 1 or trees[0].CurrentControlType != lib.UIA_TreeControlTypeId:
        return labels

    for key in anchor_ids():
        condition = uia.CreatePropertyCondition(lib.UIA_AutomationIdPropertyId, key)
        nodes = elements(trees[0], lib.TreeScope_Descendants, condition)

        if len(nodes) == 1 and nodes[0].CurrentControlType == lib.UIA_TreeItemControlTypeId:
            labels[key] = str(nodes[0].CurrentName or "")

    return labels


def desktop_session() -> int | None:
    """Verify that the current thread belongs to the interactive input desktop."""
    api = import_module("win32api")
    con = import_module("win32con")
    terminal = import_module("win32ts")
    service = import_module("win32service")
    session = terminal.ProcessIdToSessionId(api.GetCurrentProcessId())

    if not session:
        return None

    try:
        desktop = service.OpenInputDesktop(0, False, con.DESKTOP_READOBJECTS)

        try:
            current = service.GetThreadDesktop(api.GetCurrentThreadId())

            if service.GetUserObjectInformation(desktop, service.UOI_NAME) != (
                service.GetUserObjectInformation(current, service.UOI_NAME)
            ):
                return None

        finally:
            desktop.CloseDesktop()

    except (OSError, api.error):
        return None

    return int(session)


def _environment_name(uia: Any, library: Any, root: Any) -> str | None:
    """Read the unlabelled title-bar text only between its two known anchors."""
    condition = uia.CreatePropertyCondition(
        library.UIA_AutomationIdPropertyId, DesignerControl.MINIMIZE
    )
    button = root.FindFirst(library.TreeScope_Children, condition)

    if not button or button.CurrentControlType != library.UIA_ButtonControlTypeId:
        return None

    previous = uia.ControlViewWalker.GetPreviousSiblingElement
    text = previous(button)

    if (
        not text
        or text.CurrentAutomationId
        or text.CurrentControlType != library.UIA_TextControlTypeId
        or text.CurrentClassName != "TextBlock"
        or text.CurrentProcessId != root.CurrentProcessId
    ):
        return None

    anchor = previous(text)
    name = text.CurrentName

    if not anchor or anchor.CurrentAutomationId != DesignerControl.PRESENCE:
        return None

    return name if isinstance(name, str) and name.strip() else None


def _inspect(
    uia: Any, library: Any, request: Navigation | None = None, *, metadata: bool = True
) -> Scan:
    api = import_module("win32api")
    gui = import_module("win32gui")
    con = import_module("win32con")
    proc = import_module("win32process")
    terminal = import_module("win32ts")
    session = desktop_session()

    if not session:
        return Scan(failure="DESKTOP_UNAVAILABLE")

    handles: list[int] = []

    def collect(hwnd: int, _: object) -> bool:
        if gui.IsWindowVisible(hwnd):
            window_class = gui.GetClassName(hwnd)

            if window_class.startswith(_WINDOW_CLASS_PREFIX) or window_class == _WINDOW_CLASS:
                handles.append(hwnd)

        return True

    def blocked_window(window: int, element: Any) -> bool:
        if not gui.IsWindowEnabled(window) or not gui.IsWindowVisible(window):
            return True

        dialogs = child_windows(uia, library, element)

        if any(dialog.CurrentClassName != POPUP_CLASS for dialog in dialogs):
            return True

        popup_handles = {dialog.CurrentNativeWindowHandle for dialog in dialogs}
        owners = set()

        def check_owner(child: int, _: object) -> bool:
            if gui.IsWindowVisible(child) and gui.GetWindow(child, con.GW_OWNER) == window:
                owners.add(child)

            return True

        gui.EnumWindows(check_owner, None)

        if owners - popup_handles:
            # Owned WPF popups may appear between the two observations.
            dialogs = child_windows(uia, library, element)
            if any(dialog.CurrentClassName != POPUP_CLASS for dialog in dialogs):
                return True

            popup_handles = {dialog.CurrentNativeWindowHandle for dialog in dialogs}

        return bool(owners - popup_handles)

    if request:
        if gui.IsWindow(request.target.hwnd):
            collect(request.target.hwnd, None)

    else:
        gui.EnumWindows(collect, None)

    windows = []

    for hwnd in handles:
        if request and request.target.hwnd != hwnd:
            continue

        _, pid = proc.GetWindowThreadProcessId(hwnd)

        if terminal.ProcessIdToSessionId(pid) != session:
            continue

        handle = api.OpenProcess(con.PROCESS_QUERY_INFORMATION | con.PROCESS_VM_READ, False, pid)

        try:
            path = proc.GetModuleFileNameEx(handle, 0)

            if Path(path).name.casefold() != _EXECUTABLE:
                continue

            created = proc.GetProcessTimes(handle)["CreationTime"].isoformat()
            title = gui.GetWindowText(hwnd)
            prefix, _, flow = title.partition(_TITLE_SEPARATOR)

            if prefix != _TITLE_PREFIX or not flow.strip():
                continue

            root = (
                uia.root(hwnd, pid, created)
                if isinstance(uia, Runtime)
                else uia.ElementFromHandle(hwnd)
            )

            if (
                root.CurrentAutomationId != DesignerControl.MAIN_WINDOW
                or root.CurrentProcessId != pid
            ):
                continue

            identity = Identity(
                pid=pid,
                created=created,
                hwnd=hwnd,
                executable=path,
                desktop_session=session,
                flow=flow,
                environment_name=_environment_name(uia, library, root),
                runtime_id=list(root.GetRuntimeId()),
            )
            blocked = blocked_window(hwnd, root)

            if request and not request.inspect:
                if identity != request.target:
                    return Scan(failure="TARGET_CHANGED")

                if blocked:
                    return Scan(failure="DESIGNER_BLOCKED")

                def document(target: Identity = identity, process: Any = handle) -> Any:
                    window = target.hwnd
                    expected_title = _TITLE_PREFIX + _TITLE_SEPARATOR + target.flow
                    current = (
                        uia.root(window, target.pid, target.created)
                        if isinstance(uia, Runtime) and not request.execution and not request.debug
                        else uia.ElementFromHandle(window)
                    )

                    if (
                        proc.GetExitCodeProcess(process) != con.STILL_ACTIVE
                        or proc.GetWindowThreadProcessId(window)[1] != target.pid
                        or gui.GetWindowText(window) != expected_title
                        or current.CurrentProcessId != target.pid
                        or current.CurrentAutomationId != DesignerControl.MAIN_WINDOW
                        or list(current.GetRuntimeId()) != target.runtime_id
                        or (
                            not request.exploration
                            and _environment_name(uia, library, current) != target.environment_name
                        )
                    ):
                        raise UnsafeView("VIEW_CHANGED")

                    if request.debug and isinstance(uia, Runtime):
                        # Keep structural lookups warm only after checking a fresh root.
                        cached = uia.root(window, target.pid, target.created)

                        if not uia.CompareElements(current, cached):
                            raise UnsafeView("VIEW_CHANGED")

                        return cached

                    return current

                def guard(target: Identity = identity) -> Any:
                    current = document()

                    if blocked_window(target.hwnd, current):
                        raise UnsafeView("DESIGNER_BLOCKED")

                    return current

                from . import execution

                if (
                    not request.execution
                    and not request.debug
                    and isinstance(uia, Runtime)
                    and not execution.idle(uia, library, root)
                    and not (request.lifecycle and execution.receipt(uia, library, root))
                ):
                    return Scan(failure="DESIGNER_BLOCKED")

                if request.exploration or request.lifecycle or request.execution or request.debug:
                    from .worker import cancellation_name
                    from .workspace import Workspace

                    events = import_module("win32event")
                    event = events.CreateEvent(
                        None, True, False, cancellation_name(api.GetCurrentProcessId())
                    )

                    def check_cancelled(events: Any = events, event: Any = event) -> None:
                        if events.WaitForSingleObject(event, 0) == events.WAIT_OBJECT_0:
                            raise UnsafeView("VIEW_CHANGED")

                    def active_root() -> Any:
                        check_cancelled()
                        return guard()

                    try:
                        if request.debug:
                            from .debugging import execute as debug

                            return debug(
                                uia, library, request, active_root, check_cancelled, document
                            )

                        if request.execution:
                            return execution.execute(
                                uia, library, request, active_root, check_cancelled
                            )

                        if request.lifecycle:
                            from .lifecycle import execute

                            return execute(uia, library, request, active_root, check_cancelled)

                        assert request.exploration

                        def modal_document() -> Any:
                            check_cancelled()

                            return document()

                        workspace = Workspace(uia, library, active_root, hwnd, pid, "")
                        workspace.modal_document = modal_document
                        workspace.environment = identity.environment_name
                        workspace.preference = request.preference
                        workspace.language = request.language
                        explored = workspace.run_job(request.exploration)
                        if _environment_name(uia, library, guard()) != identity.environment_name:
                            return Scan(failure="TARGET_CHANGED")

                    finally:
                        event.Close()

                        if request.lifecycle and isinstance(uia, Runtime):
                            uia.invalidate(hwnd)

                    return Scan(exploration=explored, language=workspace.language)

                if request.update:
                    update = _update_view(uia, library, guard, hwnd, pid, request.update)
                    guard()
                    return Scan(update=update)

                if request.canvas and request.name:
                    canvas = Canvas(uia, library, guard, hwnd, pid, request.name)
                    observation = canvas.run(request.canvas)
                    guard()

                    return Scan(canvas=observation)

                surface = NativeSurface(uia, library, guard, hwnd, pid)
                outcome = surface.run(request.name)
                guard()

                return Scan(outcome=outcome)

            tab, empty = (None, False) if blocked else _tab(uia, library, root)
            status_only = request is not None and request.inspect == "status"
            evidence = Evidence(
                build=_build(api, path) if metadata and not status_only else None,
                anchors=_anchors(uia, library, root)
                if metadata and not blocked and not status_only
                else {},
            )
            languages: list[Language] = []
            persistence: list[Persistence] = []
            view = (
                _view_evidence(uia, library, root, evidence=languages, persistence=persistence)
                if status_only and not blocked
                else ViewEvidence()
            )

            commands = None

            if status_only and not blocked and request and identity == request.target:
                from .execution import capabilities

                commands = capabilities(
                    uia, library, root, view.execution_status, tab, view.total_actions
                )

            current_root = uia.ElementFromHandle(hwnd)

            if (
                current_root.CurrentAutomationId != DesignerControl.MAIN_WINDOW
                or current_root.CurrentProcessId != pid
                or proc.GetWindowThreadProcessId(hwnd)[1] != pid
                or gui.GetWindowText(hwnd) != title
                or proc.GetExitCodeProcess(handle) != con.STILL_ACTIVE
                or list(current_root.GetRuntimeId()) != identity.runtime_id
                or _environment_name(uia, library, current_root) != identity.environment_name
            ):
                return Scan(failure="TARGET_CHANGED")

            windows.append(
                Window(
                    identity=identity,
                    blocked=blocked or not gui.IsWindowEnabled(hwnd),
                    active_tab=tab,
                    no_selection=empty,
                    foreground=gui.GetForegroundWindow() == hwnd,
                    evidence=evidence,
                    language=languages[0] if languages else Language(),
                    persistence=persistence[0] if persistence else Persistence(),
                    commands=commands,
                    view=view,
                )
            )

        finally:
            handle.Close()

    if request and not request.inspect:
        return Scan(failure="TARGET_CHANGED")

    return Scan(windows=windows)


def _operate(uia: Any, library: Any, request: Navigation | Job | None) -> Scan:
    errors = import_module("winerror")

    try:
        if isinstance(request, Job):
            from .console import operate

            return operate(uia, library, request)

        return _inspect(uia, library, request)

    except UnsafeView as problem:
        if problem.reason == "VIEW_CHANGED":
            return Scan(failure="TARGET_CHANGED")

        return Scan(failure="DESIGNER_BLOCKED")

    except ImportError:
        return Scan(failure="AUTOMATION_UNAVAILABLE")

    except Exception as error:
        code = getattr(error, "winerror", None)
        hresult = getattr(error, "hresult", None)

        if code == errors.ERROR_INVALID_WINDOW_HANDLE or hresult == UiaError.ELEMENT_NOT_AVAILABLE:
            if isinstance(request, Navigation) and isinstance(uia, Runtime):
                uia.invalidate(request.target.hwnd)

            return Scan(failure="AUTOMATION_FAILED")

        if code == errors.ERROR_ACCESS_DENIED or hresult == errors.E_ACCESSDENIED:
            return Scan(failure="ACCESS_DENIED")

        return Scan(failure="AUTOMATION_FAILED")


def _serve(uia: Any, library: Any) -> None:
    from .worker import Response, frame, receive

    generation = None
    sequence = 0

    while (request := receive()) is not None:
        if generation is None:
            generation = request.generation

        sequence += 1

        if generation != request.generation or sequence != request.sequence:
            return

        deadline = (
            deadlines.Deadline(request.expires_at) if request.expires_at is not None else None
        )
        token = deadlines.current.set(deadline)

        try:
            if deadlines.expired():
                result = Scan(failure="AUTOMATION_TIMEOUT")

            else:
                result = _operate(uia, library, request.command)

        finally:
            deadlines.current.reset(token)

        if result.failure == "TARGET_CHANGED" and isinstance(request.command, Navigation):
            uia.invalidate(request.command.target.hwnd)

        reply = Response(generation=generation, sequence=sequence, scan=result)

        try:
            data = frame(reply)

        except ValueError:
            if result.exploration:
                from ..explore import Observation, Result

                diagnostic = Result(
                    status="RESPONSE_TOO_LARGE", clipboard=result.exploration.result.clipboard
                )
                fallback = Scan(
                    exploration=Observation(
                        result=diagnostic, command_digest=result.exploration.command_digest
                    )
                )

            else:
                fallback = Scan(failure="AUTOMATION_FAILED")

            data = frame(Response(generation=generation, sequence=sequence, scan=fallback))

        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        del data, reply, result, request


def _run() -> Scan:
    # comtypes also initializes on import and releases that reference at process exit.
    vars(sys)["coinit_flags"] = _COINIT_MULTITHREADED

    try:
        com = import_module("comtypes")
        client: Any = import_module("comtypes.client")
        api = import_module("win32api")
        client.gen_dir = None
        library = client.GetModule(str(Path(api.GetSystemDirectory()) / "UIAutomationCore.dll"))
        com.CoInitializeEx(com.COINIT_MULTITHREADED)

    except Exception:
        return Scan(failure="AUTOMATION_UNAVAILABLE")

    try:
        uia = client.CreateObject(library.CUIAutomation, interface=library.IUIAutomation)

        runtime = Runtime(uia, library)

        try:
            _serve(runtime, library)

        finally:
            runtime.close()
            del runtime, uia

        return Scan()

    finally:
        com.CoUninitialize()


if __name__ == "__main__":
    if _run().failure:
        sys.exit(1)
