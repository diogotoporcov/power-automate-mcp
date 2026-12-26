"""Run protocol tests against a fresh installation of the built wheel."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def main() -> None:
    """Install only the wheel and its runtime dependencies outside the checkout."""
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist")
    (wheel,) = dist.resolve().glob("power_automate_mcp-*.whl")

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
assert len(console.TOOLS) == 15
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
from importlib.util import find_spec
from pathlib import Path

package = distribution("power-automate-mcp")
assert package.metadata["License-Expression"] == "GPL-3.0-only"
assert package.metadata.get_all("License-File") == [
    "LICENSE", "licenses/dotnet-license.txt", "licenses/dotnet-third-party-notices.txt"
]
assert find_spec("pythonnet") is None and find_spec("clr_loader") is None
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
            [
                sys.executable,
                "-m",
                "pytest",
                "tests/python/test_stdio.py",
                "tests/python/test_cli.py",
            ],
            env={
                **os.environ,
                "PATH": str(executable.parent) + os.pathsep + os.environ.get("PATH", ""),
                "POWER_AUTOMATE_MCP_EXECUTABLE": str(executable),
            },
            check=True,
        )

        member = "power_automate_mcp/" + ("PadRegex.dll" if os.name == "nt" else "PadRegex.so")
        location = subprocess.check_output(
            [python, "-I", "-c", "import sysconfig; print(sysconfig.get_path('platlib'))"],
            text=True,
        )
        library = Path(location.strip()) / member

        if not library.resolve().is_relative_to(env.resolve()):
            raise ValueError("Expected the disposable installation")

        with ZipFile(wheel) as archive:
            if library.read_bytes() != archive.read(member):
                raise ValueError("Installed library differs from wheel")

        # Damage only this disposable installation after the positive checks.
        library.rename(library.with_suffix(".disabled"))

        report = subprocess.run(
            [executable, "--mode", "headless", "doctor", "--json"],
            capture_output=True,
            cwd=directory,
            timeout=20,
            env={k: v for k, v in os.environ.items() if not k.startswith("POWER_AUTOMATE_MCP_")},
        )
        assert report.returncode == 1 and not report.stderr
        assert any(
            row["name"] == "Native regex engine" and row["detail"] == "Library missing"
            for row in json.loads(report.stdout)["checks"]
        )

        subprocess.run(
            [sys.executable, "-m", "pytest", "tests/python/test_stdio.py::test_regex_then_catalog"],
            env={
                **os.environ,
                "POWER_AUTOMATE_MCP_EXECUTABLE": str(executable),
                "POWER_AUTOMATE_MCP_EXPECT_REGEX": "UNAVAILABLE",
            },
            check=True,
        )


if __name__ == "__main__":
    main()
