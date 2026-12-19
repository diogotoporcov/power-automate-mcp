"""Verify the Designer identity and own navigation on the worker MTA thread."""

import sys
from importlib import import_module
from pathlib import Path
from typing import Any, Final

from ..console import Job
from ..designer import ENGLISH_ANCHORS, DesignerControl
from ..environment import Evidence
from ..sessions import Identity, Navigation, Scan, Window
from ..subflows import UnsafeView
from .canvas import Canvas
from .navigation import NativeSurface, tab_name, tabs
from .uia import POPUP_CLASS, UiaError, child_windows

_EXECUTABLE: Final = "pad.designer.exe"
_WINDOW_CLASS_PREFIX: Final = "HwndWrapper[PAD.Designer;"
_WINDOW_CLASS: Final = "WinAutomationWindow"
_TITLE_PREFIX: Final = "Power Automate"
_TITLE_SEPARATOR: Final = " | "

# comtypes reads this flag during its own import, before its constants are available.
_COINIT_MULTITHREADED: Final = 0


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

        return bool(owners - popup_handles)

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

            root = uia.ElementFromHandle(hwnd)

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

            if request:
                if identity != request.target:
                    return Scan(failure="TARGET_CHANGED")

                if blocked:
                    return Scan(failure="DESIGNER_BLOCKED")

                def guard(target: Identity = identity, process: Any = handle) -> Any:
                    window = target.hwnd
                    expected_title = _TITLE_PREFIX + _TITLE_SEPARATOR + target.flow
                    current = uia.ElementFromHandle(window)

                    if (
                        proc.GetExitCodeProcess(process) != con.STILL_ACTIVE
                        or proc.GetWindowThreadProcessId(window)[1] != target.pid
                        or gui.GetWindowText(window) != expected_title
                        or current.CurrentProcessId != target.pid
                        or current.CurrentAutomationId != DesignerControl.MAIN_WINDOW
                        or list(current.GetRuntimeId()) != target.runtime_id
                        or _environment_name(uia, library, current) != target.environment_name
                    ):
                        raise UnsafeView("VIEW_CHANGED")

                    if blocked_window(window, current):
                        raise UnsafeView("DESIGNER_BLOCKED")

                    return current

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
            evidence = Evidence(
                build=_build(api, path) if metadata else None,
                anchors=_anchors(uia, library, root) if metadata and not blocked else {},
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
                )
            )

        finally:
            handle.Close()

    if request:
        return Scan(failure="TARGET_CHANGED")

    return Scan(windows=windows)


def _run(request: Navigation | Job | None = None) -> Scan:
    # comtypes also initializes on import. Its own matching release runs at process exit.
    vars(sys)["coinit_flags"] = _COINIT_MULTITHREADED

    try:
        com = import_module("comtypes")
        client: Any = import_module("comtypes.client")
        api = import_module("win32api")
        errors = import_module("winerror")
        client.gen_dir = None
        library = client.GetModule(str(Path(api.GetSystemDirectory()) / "UIAutomationCore.dll"))
        com.CoInitializeEx(com.COINIT_MULTITHREADED)

    except Exception:
        return Scan(failure="AUTOMATION_UNAVAILABLE")

    try:
        try:
            uia = client.CreateObject(library.CUIAutomation, interface=library.IUIAutomation)

        except Exception:
            return Scan(failure="AUTOMATION_UNAVAILABLE")

        try:
            if isinstance(request, Job):
                from .console import operate

                return operate(uia, library, request)

            return _inspect(uia, library, request)

        finally:
            del uia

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
            return Scan(failure="TARGET_CHANGED")

        if code == errors.ERROR_ACCESS_DENIED or hresult == errors.E_ACCESSDENIED:
            return Scan(failure="ACCESS_DENIED")

        return Scan(failure="AUTOMATION_FAILED")

    finally:
        com.CoUninitialize()


if __name__ == "__main__":
    payload = sys.stdin.buffer.read()
    command: Navigation | Job | None

    if "--console" in sys.argv:
        command = Job.model_validate_json(payload)

    else:
        command = Navigation.model_validate_json(payload) if payload else None

    sys.stdout.buffer.write(_run(command).model_dump_json().encode("utf-8"))
