"""Exercise CLI startup in fresh interpreters with controlled launch conditions."""

import sys
from functools import partial
from importlib import import_module
from pathlib import Path
from unittest.mock import patch


def setup(launcher: Path) -> int:
    """Substitute only the launcher and detect eager server or desktop imports."""
    if sys.stdout.encoding != "cp1252":
        raise RuntimeError("Expected the legacy output encoding")

    from power_automate_mcp import __main__, installation

    with patch.object(installation, "resolve_executable", return_value=launcher):
        status = __main__.main()

    for module in ("mcp", "comtypes", "power_automate_mcp.automation.worker"):
        if module in sys.modules:
            raise RuntimeError(f"Unexpected setup import: {module}")

    return status


def startup(root: Path, case: str) -> int:
    """Load only the test's modified package and simulate a Windows host."""
    sys.path.insert(0, str(root))

    if case == "missing-api":
        import_module("mcp.server.stdio")
        delattr(import_module("mcp"), "MCPError")

    from power_automate_mcp import __main__, doctor
    from power_automate_mcp.modes import Settings

    if Path(doctor.__file__).resolve().parent != root / "power_automate_mcp":
        raise RuntimeError("Expected the modified package copy")

    with (
        patch.object(Settings, "resolve", partial(Settings.resolve, windows=True)),
        patch.object(doctor, "_desktop", return_value=[]),
        patch.object(doctor, "_launcher_checks", return_value=[]),
    ):
        return __main__.main()


def main() -> int:
    """Consume the scenario arguments and leave the remaining arguments for the CLI."""
    case = sys.argv.pop(1)
    path = Path(sys.argv.pop(1))

    if case == "setup":
        return setup(path)

    if case == "missing-parser":
        with patch.dict("sys.modules", {"packaging": None}):
            return startup(path.resolve(), case)

    return startup(path.resolve(), case)


if __name__ == "__main__":
    sys.exit(main())
