"""Identify the console launcher associated with the running package."""

import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import site
import sys
import sysconfig
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

COMMAND = "power-automate-mcp"
_ENTRY_POINT = "power_automate_mcp.__main__:main"
_REINSTALL = (
    "Install the wheel persistently and run python -m power_automate_mcp with that interpreter."
)
_MAX_LAUNCHER_BYTES = 1024 * 1024


class InstallationError(ValueError):
    """Report a sanitized launcher discovery or setup failure."""


def same_file(first: Path, second: Path) -> bool:
    """Compare file identity without treating broken links as matches."""
    try:
        return first.samefile(second)

    except OSError:
        return False


def worker_environment() -> dict[str, str]:
    """Keep operator configuration in the parent across worker restarts."""
    environment = os.environ.copy()
    environment.pop("POWER_AUTOMATE_MCP_POLICY", None)
    return environment


def isolated_module_args(module: str) -> tuple[str, ...]:
    """Keep worker isolation while allowing the package's active user site."""
    if not site.ENABLE_USER_SITE:
        return "-I", "-m", module

    user_site = Path(site.getusersitepackages())

    if not user_site.is_absolute() or not Path(__file__).resolve().is_relative_to(
        user_site.resolve()
    ):
        return "-I", "-m", module

    # Use normal site initialization with the parent-verified user site.
    # -I still excludes the working directory and ignores PYTHONPATH.
    return (
        "-I",
        "-S",
        "-c",
        "import runpy, site, sys;"
        "site.USER_SITE = sys.argv.pop(1);"
        "site.ENABLE_USER_SITE = True;"
        "site.main();"
        "runpy.run_module(sys.argv.pop(1), run_name='__main__', alter_sys=True)",
        str(user_site),
        module,
    )


def path_launcher(entries: str | None = None) -> Path | None:
    """Find the first launcher in PATH order without implicit CWD lookup."""
    if entries is None:
        entries = os.environ.get("PATH")

    if entries is None:
        return None

    for entry in entries.split(os.pathsep):
        if not entry and os.name == "nt":
            continue

        directory = Path(entry.strip('"') if os.name == "nt" else entry)
        found = shutil.which(str(directory.absolute() / COMMAND))

        if found:
            return Path(found)

    return None


def _launcher(path: Path) -> bool:
    return (
        path.is_absolute()
        and path.is_file()
        and os.access(path, os.X_OK)
        and 0 < path.stat().st_size <= _MAX_LAUNCHER_BYTES
    )


def _bound_to_python(path: Path) -> bool:
    """Recognize pip and uv entry-point launchers without running them."""
    try:
        payload = path.read_bytes()

        if os.name == "nt":
            if not payload.startswith(b"MZ"):
                return False

            with ZipFile(path) as archive:
                entry = archive.getinfo("__main__.py")

                if entry.file_size > _MAX_LAUNCHER_BYTES:
                    return False

                script = archive.read(entry)

            # distlib places its shebang before the ZIP. uv records it in the script.
            marker = payload.rfind(b"#!", 0, entry.header_offset)
            header = (
                script.splitlines()[0]
                if script.startswith(b"#!")
                else (payload[marker : entry.header_offset].splitlines()[0] if marker >= 0 else b"")
            )

        else:
            script = payload
            header = script.splitlines()[0]

        if b"from power_automate_mcp.__main__ import main" not in script or not header.startswith(
            b"#!"
        ):
            return False

        interpreter = header[2:].decode("utf-8").strip().strip('"')

        if interpreter == "/bin/sh":
            # distlib and uv use a shell trampoline for long paths or spaces.
            line = script.splitlines()[1].decode("utf-8")
            words = shlex.split(line)

            if len(words) < 4 or words[0] != "exec" or words[-2:] != ["$0", "$@"]:
                return False

            interpreter = words[1]

        python = Path(sys.executable)
        target = Path(interpreter)
        # A launcher can embed the Windows short spelling of the same venv.
        return (
            target.is_absolute()
            and same_file(target.parent, python.parent)
            and same_file(target, python)
        )

    except (OSError, ValueError, IndexError, KeyError, BadZipFile, RuntimeError):
        return False


def _temporary() -> bool:
    prefix = Path(sys.prefix).resolve()
    parts = tuple(part.casefold() for part in prefix.parts)

    # uv tool run uses the archive cache, and uv run --isolated uses a
    # temporary directory inside the builds cache.
    if any(re.fullmatch(r"archive-v\d+", part) for part in parts) or any(
        re.fullmatch(r"builds-v\d+", parent) and child.startswith(".tmp")
        for parent, child in zip(parts, parts[1:], strict=False)
    ):
        return True

    # pipx run stores hashed environments below its dedicated cache.
    pipx_home = os.environ.get("PIPX_HOME")
    pipx_cache = Path(pipx_home).resolve() / ".cache" if pipx_home else None
    return (pipx_cache is not None and prefix.is_relative_to(pipx_cache)) or any(
        parent.name == ".cache"
        and ("pipx" in parts or re.fullmatch(r"[0-9a-f]{15}(?:-[0-9a-f]{8})?", child.name))
        for child, parent in zip((prefix, *prefix.parents), prefix.parents, strict=False)
    )


def resolve_executable() -> Path:
    """Return an absolute, usable launcher tied to the current distribution."""
    name = COMMAND + (".exe" if os.name == "nt" else "")
    failure = f"Cannot verify the installed launcher. {_REINSTALL}"

    try:
        if _temporary():
            raise InstallationError(f"Temporary tool environment. {_REINSTALL}")

        package = distribution(COMMAND)
        origin = Path(__file__).absolute()
        packaged = Path(str(package.locate_file("power_automate_mcp/installation.py")))

        if not same_file(packaged, origin):
            direct = json.loads(package.read_text("direct_url.json") or "{}")
            url = urlsplit(direct.get("url", ""))
            source = unquote(url.path)

            if os.name == "nt" and re.match(r"^/[A-Za-z]:", source):
                source = source[1:]

            if url.netloc:
                source = f"//{url.netloc}{source}"

            if not (
                url.scheme == "file"
                and direct.get("dir_info", {}).get("editable") is True
                and Path(source).is_absolute()
                and same_file(Path(source) / "src/power_automate_mcp/installation.py", origin)
            ):
                raise InstallationError(failure)

        if not any(
            entry.group == "console_scripts"
            and entry.name == COMMAND
            and entry.value == _ENTRY_POINT
            for entry in package.entry_points
        ):
            raise InstallationError(failure)

        records = [record for record in package.files or () if record.name == name]
        candidates: list[Path] = []

        for record in records:
            path = Path(os.path.abspath(str(package.locate_file(record))))

            if not _launcher(path) or (
                record.size is not None and record.size != path.stat().st_size
            ):
                continue

            if record.hash is not None:
                digest = hashlib.new(record.hash.mode, path.read_bytes())
                encoded = base64.urlsafe_b64encode(digest.digest()).decode("ascii").rstrip("=")

                if encoded != record.hash.value:
                    continue

            if _bound_to_python(path):
                candidates.append(path)

        if not records:
            # Associate the scripts scheme with the metadata location before
            # considering a launcher whose RECORD entry is missing.
            root = Path(str(package.locate_file(""))).resolve()

            for scheme in (sysconfig.get_default_scheme(), sysconfig.get_preferred_scheme("user")):
                paths = sysconfig.get_paths(scheme)

                if root in {Path(paths[key]).resolve() for key in ("purelib", "platlib")}:
                    path = Path(paths["scripts"]) / name

                    if _launcher(path) and _bound_to_python(path):
                        candidates.append(path)

        if candidates and all(same_file(candidates[0], path) for path in candidates):
            return candidates[0]

    except (
        AttributeError,
        PackageNotFoundError,
        OSError,
        TypeError,
        ValueError,
        RuntimeError,
    ) as error:
        if isinstance(error, InstallationError):
            raise

        raise InstallationError(failure) from None

    raise InstallationError(failure)


def matches_launcher(candidate: Path, installed: Path) -> bool:
    """Recognize links and byte-identical manager copies of a bound launcher."""
    try:
        return _launcher(candidate) and (
            same_file(candidate, installed) or candidate.read_bytes() == installed.read_bytes()
        )

    except OSError:
        return False
