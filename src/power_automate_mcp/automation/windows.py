"""Verify the Designer identity and own navigation on the worker MTA thread."""

import re
import sys
from importlib import import_module
from pathlib import Path
from time import monotonic, sleep
from typing import Any, Final, Literal

from ..console import Job
from ..designer import ENGLISH_ANCHORS, DesignerControl
from ..environment import Evidence
from ..sessions import Identity, Navigation, Scan, Window
from ..subflows import UnsafeView
from ..view import Panels, UpdateView, ViewEvidence, ViewUpdateResult
from .canvas import Canvas
from .navigation import NativeSurface, tab_name, tabs
from .runtime import Runtime
from .uia import POPUP_CLASS, UiaError, child_windows

_EXECUTABLE: Final = "pad.designer.exe"
_WINDOW_CLASS_PREFIX: Final = "HwndWrapper[PAD.Designer;"
_WINDOW_CLASS: Final = "WinAutomationWindow"
_TITLE_PREFIX: Final = "Power Automate"
_TITLE_SEPARATOR: Final = " | "

# comtypes reads this flag during its own import, before its constants are available.
_COINIT_MULTITHREADED: Final = 0


def _status_counts(labels: list[str]) -> tuple[int | None, int | None, int | None]:
    """Read exact English status labels and reject contradictory observations."""
    groups: dict[str, set[int]] = {"selected": set(), "actions": set(), "subflows": set()}
    for label in labels:
        match = re.fullmatch(r"(\d+) (Selected actions?|Actions?|Subflows?)", label)

        if not match:
            continue

        count = int(match[1])
        unit = match[2]
        singular = not unit.endswith("s")

        if singular != (count == 1):
            continue

        key = (
            "selected"
            if unit.startswith("Selected")
            else "actions"
            if unit.startswith("Action")
            else "subflows"
        )
        groups[key].add(count)

    def single(key: str) -> int | None:
        values = groups[key]
        return next(iter(values)) if len(values) == 1 else None

    return single("selected"), single("actions"), single("subflows")


def _view_evidence(uia: Any, library: Any, root: Any, *, panels_only: bool = False) -> ViewEvidence:
    """Read independent status controls without changing the Designer."""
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

    try:
        panel = find("RightSidePanel")
        states: list[tuple[str, str, str | None, int, bool]] = []
        candidates = (
            ("VariablesSidePanelItem", "Variables", "variables"),
            ("ControlsRepoSidePanelItem", "UI elements", "ui_elements"),
            ("ImagesRepoSidePanelItem", "Images", "images"),
            ("CopilotSidePanelItem", "Copilot", None),
            ("VersionsHistorySidePanelItem", "Version history", None),
        )

        for key, name, public in candidates:
            condition = uia.CreatePropertyCondition(library.UIA_AutomationIdPropertyId, key)
            item = panel.FindFirst(library.TreeScope_Children, condition) if panel else None

            if not item:
                raise ValueError("Incomplete sidebar controls")

            raw = item.GetCurrentPattern(library.UIA_SelectionItemPatternId)
            selected = raw.QueryInterface(library.IUIAutomationSelectionItemPattern)
            raw = item.GetCurrentPattern(library.UIA_ExpandCollapsePatternId)
            expanded = raw.QueryInterface(library.IUIAutomationExpandCollapsePattern)
            states.append(
                (key, name, public, expanded.CurrentExpandCollapseState, selected.CurrentIsSelected)
            )

        opened = [state for state in states if state[3] == library.ExpandCollapseState_Expanded]

        if panel and all(state[3] == library.ExpandCollapseState_Collapsed for state in states):
            if not find("SidePanelCollapseButton"):
                sidebar = "closed"

        elif len(opened) == 1 and panel:
            _, name, public, _, selected = opened[0]

            if selected and panel.CurrentName == name:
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
        status_bar = find("StatusBar")

        if status_bar:
            items = status_bar.FindAll(library.TreeScope_Descendants, uia.CreateTrueCondition())
            labels = [items.GetElement(i).CurrentName or "" for i in range(items.Length)]
            selected_actions, total_actions, total_subflows = _status_counts(labels)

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

        from ..designer import WORKSPACE, Control

        ready = find(Control.FLOW_STATUS_READY.value)

        if ready and not ready.CurrentIsOffscreen and ready.CurrentName == WORKSPACE["ready"]:
            execution_status = "ready"

        elif (errors := find(Control.FLOW_STATUS_ERRORS.value)) and not errors.CurrentIsOffscreen:
            execution_status = "errors"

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
    labels = {}

    for key in ENGLISH_ANCHORS:
        condition = uia.CreatePropertyCondition(lib.UIA_AutomationIdPropertyId, key.value)
        node = root.FindFirst(lib.TreeScope_Descendants, condition)

        if node:
            labels[key.value] = str(node.CurrentName)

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

                def guard(target: Identity = identity, process: Any = handle) -> Any:
                    window = target.hwnd
                    expected_title = _TITLE_PREFIX + _TITLE_SEPARATOR + target.flow
                    current = (
                        uia.root(window, target.pid, target.created)
                        if isinstance(uia, Runtime)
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

                    if blocked_window(window, current):
                        raise UnsafeView("DESIGNER_BLOCKED")

                    return current

                if request.exploration:
                    from .worker import cancellation_name
                    from .workspace import Workspace

                    events = import_module("win32event")
                    event = events.CreateEvent(
                        None, True, False, cancellation_name(api.GetCurrentProcessId())
                    )

                    def active_root(events: Any = events, event: Any = event) -> Any:
                        if events.WaitForSingleObject(event, 0) == events.WAIT_OBJECT_0:
                            raise UnsafeView("VIEW_CHANGED")

                        return guard()

                    try:
                        workspace = Workspace(uia, library, active_root, hwnd, pid, "")
                        workspace.environment = identity.environment_name
                        explored = workspace.run_job(request.exploration)
                        if _environment_name(uia, library, guard()) != identity.environment_name:
                            return Scan(failure="TARGET_CHANGED")

                    finally:
                        event.Close()

                    return Scan(exploration=explored)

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
            view = (
                _view_evidence(uia, library, root)
                if status_only and not blocked
                else ViewEvidence()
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

        result = _operate(uia, library, request.command)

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
