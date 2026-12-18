"""Verify the Designer identity and own navigation on the worker MTA thread."""

import sys
from importlib import import_module
from pathlib import Path
from typing import Any

from .environment import ENGLISH, Evidence
from .navigation import (
    AUTOMATION_ID,
    CHILDREN,
    CONTROL_TYPE,
    DESCENDANTS,
    WINDOW,
    NativeSurface,
    elements,
    tabs,
)
from .sessions import Identity, Navigation, Scan, Window
from .subflows import UnsafeView

GW_OWNER = 4
DESKTOP_READOBJECTS = 1
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
STILL_ACTIVE = 259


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


def _tab(uia: Any, root: Any) -> tuple[str | None, bool]:
    strip, _, records = tabs(uia, root)
    selected = [t.display for t in records if t.selected]

    if not strip or any(t.selected is None for t in records):
        return None, False

    return (selected[0] if len(selected) == 1 else None, not selected)


def _anchors(uia: Any, root: Any) -> dict[str, str]:
    labels = {}

    for key in ENGLISH:
        condition = uia.CreatePropertyCondition(AUTOMATION_ID, key)
        node = root.FindFirst(DESCENDANTS, condition)

        if node:
            labels[key] = str(node.CurrentName)

    return labels


def _inspect(uia: Any, request: Navigation | None = None, library: Any = None) -> Scan:
    api = import_module("win32api")
    gui = import_module("win32gui")
    proc = import_module("win32process")
    terminal = import_module("win32ts")
    service = import_module("win32service")
    session = terminal.ProcessIdToSessionId(api.GetCurrentProcessId())

    if not session:
        return Scan(failure="DESKTOP_UNAVAILABLE")

    try:
        desktop = service.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)

        try:
            current = service.GetThreadDesktop(api.GetCurrentThreadId())

            if service.GetUserObjectInformation(desktop, service.UOI_NAME) != (
                service.GetUserObjectInformation(current, service.UOI_NAME)
            ):
                return Scan(failure="DESKTOP_UNAVAILABLE")

        finally:
            desktop.CloseDesktop()

    except (OSError, api.error):
        return Scan(failure="DESKTOP_UNAVAILABLE")

    handles: list[int] = []

    def collect(hwnd: int, _: object) -> bool:
        if gui.IsWindowVisible(hwnd):
            window_class = gui.GetClassName(hwnd)

            if (
                window_class.startswith("HwndWrapper[PAD.Designer;")
                or window_class == "WinAutomationWindow"
            ):
                handles.append(hwnd)

        return True

    def blocked_window(window: int, element: Any) -> bool:
        if not gui.IsWindowEnabled(window) or not gui.IsWindowVisible(window):
            return True

        dialogs = elements(element, CHILDREN, uia.CreatePropertyCondition(CONTROL_TYPE, WINDOW))

        if any(dialog.CurrentClassName != "Popup" for dialog in dialogs):
            return True

        popup_handles = {dialog.CurrentNativeWindowHandle for dialog in dialogs}
        owners = set()

        def check_owner(child: int, _: object) -> bool:
            if gui.IsWindowVisible(child) and gui.GetWindow(child, GW_OWNER) == window:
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

        handle = api.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)

        try:
            path = proc.GetModuleFileNameEx(handle, 0)

            if Path(path).name.casefold() != "pad.designer.exe":
                continue

            created = proc.GetProcessTimes(handle)["CreationTime"].isoformat()
            title = gui.GetWindowText(hwnd)
            prefix, _, flow = title.partition(" | ")

            if prefix != "Power Automate" or not flow.strip():
                continue

            root = uia.ElementFromHandle(hwnd)

            if root.CurrentAutomationId != "DesignerMainWindow" or root.CurrentProcessId != pid:
                continue

            identity = Identity(
                pid=pid,
                created=created,
                hwnd=hwnd,
                executable=path,
                desktop_session=session,
                flow=flow,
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
                    current = uia.ElementFromHandle(window)

                    if (
                        proc.GetExitCodeProcess(process) != STILL_ACTIVE
                        or proc.GetWindowThreadProcessId(window)[1] != target.pid
                        or gui.GetWindowText(window) != "Power Automate | " + target.flow
                        or current.CurrentProcessId != target.pid
                        or current.CurrentAutomationId != "DesignerMainWindow"
                        or list(current.GetRuntimeId()) != target.runtime_id
                    ):
                        raise UnsafeView("VIEW_CHANGED")

                    if blocked_window(window, current):
                        raise UnsafeView("DESIGNER_BLOCKED")

                    return current

                surface = NativeSurface(uia, library, guard, hwnd, pid)
                outcome = surface.run(request.name)
                guard()

                return Scan(outcome=outcome)

            tab, empty = (None, False) if blocked else _tab(uia, root)
            evidence = Evidence(
                build=_build(api, path), anchors={} if blocked else _anchors(uia, root)
            )

            current_root = uia.ElementFromHandle(hwnd)

            if (
                current_root.CurrentAutomationId != "DesignerMainWindow"
                or current_root.CurrentProcessId != pid
                or proc.GetWindowThreadProcessId(hwnd)[1] != pid
                or gui.GetWindowText(hwnd) != title
                or proc.GetExitCodeProcess(handle) != STILL_ACTIVE
                or list(current_root.GetRuntimeId()) != identity.runtime_id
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


def _run(request: Navigation | None = None) -> Scan:
    # comtypes also initializes on import. Its own matching release runs at process exit.
    vars(sys)["coinit_flags"] = 0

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
        try:
            uia = client.CreateObject(library.CUIAutomation, interface=library.IUIAutomation)

        except Exception:
            return Scan(failure="AUTOMATION_UNAVAILABLE")

        try:
            return _inspect(uia, request, library)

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

        # Invalid window handle or UIA_E_ELEMENTNOTAVAILABLE during a scan.
        if code == 1400 or hresult == -2147220991:
            return Scan(failure="TARGET_CHANGED")

        if code == 5 or hresult == -2147024891:
            return Scan(failure="ACCESS_DENIED")

        return Scan(failure="AUTOMATION_FAILED")

    finally:
        com.CoUninitialize()


if __name__ == "__main__":
    payload = sys.stdin.buffer.read()
    command = Navigation.model_validate_json(payload) if payload else None
    sys.stdout.buffer.write(_run(command).model_dump_json().encode("utf-8"))
