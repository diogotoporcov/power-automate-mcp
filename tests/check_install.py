"""Run protocol tests against a fresh installation of the built wheel."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> None:
    """Install only the wheel and its runtime dependencies outside the checkout."""
    (wheel,) = Path("dist").glob("power_automate_mcp-*.whl")

    with TemporaryDirectory(prefix="wheel check ") as directory:
        env = Path(directory) / "install"
        subprocess.run(["uv", "venv", "--python", sys.executable, env], check=True)
        subprocess.run(["uv", "pip", "install", "--python", env, wheel], check=True)
        subprocess.run(["uv", "pip", "check", "--python", env], check=True)

        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        subprocess.run(
            [
                python,
                "-I",
                "-c",
                "import sys; from importlib.util import find_spec; "
                "assert all((find_spec(m) is not None) == (sys.platform == 'win32') "
                "for m in ('comtypes', 'win32gui'))",
            ],
            check=True,
        )

        subprocess.run(
            [
                python,
                "-I",
                "-c",
                """
import sys

for module in (
    "comtypes", "win32api", "win32con", "win32gui", "win32process", "win32service",
    "win32ts", "winerror",
):
    sys.modules[module] = None

from power_automate_mcp import catalog, console, environment, sessions, subflows
from power_automate_mcp.automation import commands, environments, library
from power_automate_mcp.automation import interaction, navigation, windows, worker

catalog.load_catalog()
assert len(console.TOOLS) == 13
""",
            ],
            check=True,
        )

        subprocess.run(
            [
                python,
                "-I",
                "-c",
                """
from importlib.metadata import distribution
from pathlib import Path

package = distribution("power-automate-mcp")
assert package.metadata["License-Expression"] == "GPL-3.0-only"
assert package.metadata.get_all("License-File") == ["LICENSE"]
assert package.read_text("licenses/LICENSE") == Path("LICENSE").read_text(encoding="utf-8")
""",
            ],
            check=True,
        )

        executable = env / (
            "Scripts/power-automate-mcp.exe" if os.name == "nt" else "bin/power-automate-mcp"
        )

        if not executable.is_file():
            raise FileNotFoundError(executable)

        subprocess.run(
            [sys.executable, "-m", "pytest", "tests/test_stdio.py"],
            env={**os.environ, "POWER_AUTOMATE_MCP_EXECUTABLE": str(executable)},
            check=True,
        )


if __name__ == "__main__":
    main()
