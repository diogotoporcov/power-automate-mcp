"""Read only the verified Designer shell on the worker's main MTA thread."""

import sys
from importlib import import_module
from pathlib import Path
from typing import Any

from .environment import ENGLISH, Evidence
from .sessions import Identity, Scan, Window

# UI Automation property and control IDs from UIAutomationClient.h.
AUTOMATION_ID = 30011
CONTROL_TYPE = 30003
IS_SELECTED = 30079
TAB_ITEM = 50019
WINDOW = 50032
CHILDREN = 2
DESCENDANTS = 4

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


def _elements(parent: Any, scope: int, condition: Any) -> list[Any]:
    found = parent.FindAll(scope, condition)

    return [found.GetElement(i) for i in range(found.Length)]


def _tab(uia: Any, root: Any) -> str | None:
    condition = uia.CreatePropertyCondition(AUTOMATION_ID, "SubflowTabControl")
    strips = _elements(root, DESCENDANTS, condition)

    if len(strips) != 1:
        return None

    tabs = _elements(strips[0], CHILDREN, uia.CreatePropertyCondition(CONTROL_TYPE, TAB_ITEM))
    selected = [tab for tab in tabs if tab.GetCurrentPropertyValue(IS_SELECTED) is True]

    if len(selected) != 1:
        return None

    name = selected[0].CurrentName

    if not isinstance(name, str):
        return None

    return name.partition(",")[0].strip() or None


def _anchors(uia: Any, root: Any) -> dict[str, str]:
    labels = {}

    for key in ENGLISH:
        condition = uia.CreatePropertyCondition(AUTOMATION_ID, key)
        node = root.FindFirst(DESCENDANTS, condition)

        if node:
            labels[key] = str(node.CurrentName)

    return labels


def _inspect(uia: Any) -> Scan:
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
    owners: set[int] = set()

    def collect(hwnd: int, _: object) -> bool:
        if gui.IsWindowVisible(hwnd):
            window_class = gui.GetClassName(hwnd)

            if (
                window_class.startswith("HwndWrapper[PAD.Designer;")
                or window_class == "WinAutomationWindow"
            ):
                handles.append(hwnd)

            owner = gui.GetWindow(hwnd, GW_OWNER)

            if owner:
                owners.add(owner)

        return True

    gui.EnumWindows(collect, None)
    windows = []

    for hwnd in handles:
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
            dialogs = _elements(root, CHILDREN, uia.CreatePropertyCondition(CONTROL_TYPE, WINDOW))
            blocked = (
                hwnd in owners
                or not gui.IsWindowEnabled(hwnd)
                or any(dialog.CurrentClassName != "Popup" for dialog in dialogs)
            )
            tab = None if blocked else _tab(uia, root)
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
                    foreground=gui.GetForegroundWindow() == hwnd,
                    evidence=evidence,
                )
            )
        finally:
            handle.Close()

    return Scan(windows=windows)


def _run() -> Scan:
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
            return _inspect(uia)
        finally:
            del uia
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
    sys.stdout.buffer.write(_run().model_dump_json().encode("utf-8"))
