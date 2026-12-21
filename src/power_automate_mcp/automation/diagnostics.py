"""Inspect local installation evidence without creating a UI Automation client."""

import re
from importlib import import_module
from pathlib import Path


def uia_available() -> bool:
    """Read the system type library without registration or wrapper generation."""
    api = import_module("win32api")
    types = import_module("comtypes.typeinfo")
    path = Path(api.GetSystemDirectory()) / "UIAutomationCore.dll"

    return bool(types.LoadTypeLibEx(str(path), types.REGKIND_NONE).GetTypeInfoCount())


def pad_installation() -> str | None:
    """Return only a fixed source label and a validated numeric version."""
    from .console import entry_point, store_package
    from .windows import _build

    build: str | None
    package = store_package()

    if package:
        source = "Store package"
        build = package.split("_")[1]

    else:
        entry = entry_point(local_only=True)

        if not entry or entry[1]:
            return None

        source = "Console executable"
        build = _build(import_module("win32api"), entry[0])

    if build and re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){3}", build):
        return f"{source} {build}"

    return source


def pad_running() -> bool:
    """Check process names in this session without inspecting windows or flows."""
    from .console import _CONSOLE
    from .windows import _EXECUTABLE

    terminal = import_module("win32ts")
    session = terminal.ProcessIdToSessionId(import_module("win32api").GetCurrentProcessId())
    rows = terminal.WTSEnumerateProcesses(terminal.WTS_CURRENT_SERVER_HANDLE)

    return any(
        owner == session and name and name.casefold() in {_CONSOLE, _EXECUTABLE}
        for owner, _, name, _ in rows
    )
