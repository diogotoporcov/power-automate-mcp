"""Run protocol tests against a fresh installation of the built wheel."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def check_missing_library(
    wheel: Path, package: Path, env: Path, executable: Path, target: dict[str, str]
) -> None:
    """Verify the installed binary before disabling it for the negative checks."""
    name = "PadRegex.dll" if os.name == "nt" else "PadRegex.so"
    library = package / name

    if not library.resolve().is_relative_to(env.resolve()):
        raise ValueError("Expected the disposable installation")

    with ZipFile(wheel) as archive:
        if library.read_bytes() != archive.read(f"power_automate_mcp/{name}"):
            raise ValueError("Installed library differs from wheel")

    library.rename(library.with_suffix(".disabled"))

    report = subprocess.run(
        [executable, "--mode", "headless", "doctor", "--json"],
        capture_output=True,
        cwd=env.parent,
        timeout=20,
        env=target,
    )

    if report.returncode != 1 or report.stderr:
        raise ValueError("Unexpected doctor response without the native library")

    if not any(
        row["name"] == "Native regex engine" and row["detail"] == "Library missing"
        for row in json.loads(report.stdout)["checks"]
    ):
        raise ValueError("Missing native library was not diagnosed")


def main() -> None:
    """Install only the wheel and its runtime dependencies outside the checkout."""
    helper = Path(__file__).resolve().with_name("check_installed_package.py")
    project = helper.parents[2]
    dist = Path(sys.argv[1]) if len(sys.argv) > 1 else project / "dist"
    (wheel,) = dist.resolve().glob("power_automate_mcp-*.whl")

    with TemporaryDirectory(prefix="wheel check ") as directory:
        env = Path(directory) / "install"
        subprocess.run(["uv", "venv", "--python", sys.executable, env], check=True)
        subprocess.run(["uv", "pip", "install", "--python", env, wheel], check=True)
        subprocess.run(["uv", "pip", "check", "--python", env], check=True)

        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        executable = env / (
            "Scripts/power-automate-mcp.exe" if os.name == "nt" else "bin/power-automate-mcp"
        )

        if not executable.is_file():
            raise FileNotFoundError(executable)

        target = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("POWER_AUTOMATE_MCP_", "PYTHON", "PYTEST_"))
        }
        target["PATH"] = str(executable.parent) + os.pathsep + os.environ.get("PATH", "")
        target["POWER_AUTOMATE_MCP_EXECUTABLE"] = str(executable)

        probe = (python, "-I", helper, env)
        location = subprocess.check_output(
            [*probe, project / "LICENSE"], cwd=directory, env=target, encoding="utf-8"
        )
        subprocess.run([*probe, "--without-windows"], cwd=directory, env=target, check=True)

        pytest = [sys.executable, "-I", "-m", "pytest"]

        subprocess.run(
            [
                *pytest,
                "-m",
                "installed",
                "-n",
                "4",
                "--maxschedchunk=2",
                "tests/python/test_stdio.py",
                "tests/python/test_cli.py",
            ],
            cwd=project,
            env=target,
            check=True,
        )

        check_missing_library(wheel, Path(location), env, executable, target)
        subprocess.run(
            [*pytest, "tests/python/test_stdio.py::test_regex_then_catalog"],
            cwd=project,
            env=target | {"POWER_AUTOMATE_MCP_EXPECT_REGEX": "UNAVAILABLE"},
            check=True,
        )


if __name__ == "__main__":
    main()
