"""Inspect a wheel from its isolated runtime interpreter."""

import sys
import sysconfig
from importlib import import_module
from importlib.metadata import distribution
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch


def check_installation(root: Path) -> Path:
    """Require the consumer interpreter and its own platform package."""
    if not sys.flags.isolated or Path(sys.prefix).resolve() != root:
        raise ValueError("Expected the isolated consumer interpreter")

    import power_automate_mcp

    package = Path(power_automate_mcp.__file__).resolve().parent
    expected = Path(sysconfig.get_path("platlib")) / "power_automate_mcp"

    if not package.is_relative_to(root) or package != expected.resolve():
        raise ValueError("Package imported outside the consumer installation")

    return package


def check_dependencies() -> None:
    """Check platform markers and reject test or managed runtime dependencies."""
    for module in ("pytest", "pythonnet", "clr_loader"):
        if find_spec(module) is not None:
            raise ValueError(f"Unexpected consumer dependency: {module}")

    for module in ("comtypes", "win32gui"):
        if (find_spec(module) is not None) != (sys.platform == "win32"):
            raise ValueError(f"Incorrect platform dependency: {module}")


def check_metadata(package: Path, license_file: Path) -> None:
    """Bind license checks to the distribution supplying the imported package."""
    dist = distribution("power-automate-mcp")

    if Path(str(dist.locate_file("power_automate_mcp"))).resolve() != package:
        raise ValueError("Distribution and package locations disagree")

    if dist.metadata["License-Expression"] != "GPL-3.0-only":
        raise ValueError("Incorrect license expression")

    if dist.metadata.get_all("License-File") != [
        "LICENSE",
        "licenses/dotnet-license.txt",
        "licenses/dotnet-third-party-notices.txt",
    ]:
        raise ValueError("Incorrect distribution license inventory")

    if dist.read_text("licenses/LICENSE") != license_file.read_text(encoding="utf-8"):
        raise ValueError("Installed license differs from source")


def check_portable_imports(root: Path) -> None:
    """Block Windows dependencies before the first package import."""
    blocked = (
        "comtypes",
        "win32api",
        "win32con",
        "win32gui",
        "win32process",
        "win32service",
        "win32ts",
        "winerror",
    )

    with patch.dict("sys.modules", dict.fromkeys(blocked)):
        check_installation(root)

        from power_automate_mcp import catalog, console

        for module in ("environment", "sessions", "subflows"):
            import_module(f"power_automate_mcp.{module}")

        for module in (
            "commands",
            "environments",
            "library",
            "interaction",
            "navigation",
            "windows",
            "worker",
        ):
            import_module(f"power_automate_mcp.automation.{module}")

        catalog.load_catalog()

        if len(console.TOOLS) != 15:
            raise ValueError("Unexpected Console tool inventory")


def main() -> None:
    """Run one import scenario in a fresh interpreter."""
    root, scenario = sys.argv[1:]
    environment = Path(root).resolve()

    if scenario == "--without-windows":
        check_portable_imports(environment)
        return

    package = check_installation(environment)
    check_dependencies()
    check_metadata(package, Path(scenario))

    sys.stdout.buffer.write(str(package).encode("utf-8"))


if __name__ == "__main__":
    main()
