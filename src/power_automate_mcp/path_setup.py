"""Expose the launcher explicitly through per-user PATH configuration."""

import os
import re
import shlex
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from enum import StrEnum
from importlib import import_module
from pathlib import Path
from typing import BinaryIO, cast

from .installation import COMMAND, InstallationError, matches_launcher, path_launcher, same_file

_MANUAL = "Use the absolute path from 'where' or configure your user PATH manually."
_CONFLICT = f"Another launcher takes precedence on PATH. Resolve the conflict first. {_MANUAL}"
_PROFILE_MARKER = f"# {COMMAND} ensurepath"
_PROFILE_ERROR = f"Shell startup file is not an independent regular file. {_MANUAL}"
_BUSY = "Another PATH setup is in progress. Run ensurepath again when it finishes."


class PathState(StrEnum):
    """Describe the saved startup configuration and its launcher."""

    READY = "ready"
    MISSING = "missing"
    CONFLICT = "conflict"
    UNCONFIGURED = "unconfigured"
    MANUAL = "manual"


class _Conflict(InstallationError):
    """An existing launcher must be resolved by the user."""


class _PartialSetup(InstallationError):
    """A mutation could not safely be rolled back."""


def _contains(entries: str, directory: Path) -> bool:
    for entry in entries.split(os.pathsep):
        if entry:
            path = Path(entry.strip('"') if os.name == "nt" else entry)

            if same_file(path, directory) or (
                path.is_absolute() and Path(os.path.abspath(path)) == directory
            ):
                return True

    return False


def _check_precedence(entries: str | None, executable: Path) -> None:
    found = path_launcher(entries)

    if found and not matches_launcher(found, executable):
        raise _Conflict(_CONFLICT)


def _notify_windows() -> None:
    try:
        win32con = import_module("win32con")
        win32gui = import_module("win32gui")
        win32gui.SendMessageTimeout(
            win32con.HWND_BROADCAST,
            win32con.WM_SETTINGCHANGE,
            0,
            "Environment",
            win32con.SMTO_ABORTIFHUNG,
            1000,
        )

    except (Exception, KeyboardInterrupt):
        # Persistence succeeds even when an existing shell misses the notification.
        pass


@contextmanager
def _registry_plan(
    directory: Path, executable: Path, *, writable: bool
) -> Iterator[tuple[bool, Callable[[], None]]]:
    winreg = import_module("winreg")

    def read(key: object) -> tuple[str, int]:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")

        except FileNotFoundError:
            return "", winreg.REG_EXPAND_SZ

        if not isinstance(value, str) or kind not in {winreg.REG_SZ, winreg.REG_EXPAND_SZ}:
            raise InstallationError(f"Unsupported registry PATH value. {_MANUAL}")

        return value, kind

    def expand(value: str, kind: int) -> str:
        return winreg.ExpandEnvironmentStrings(value) if kind == winreg.REG_EXPAND_SZ else value

    with ExitStack() as stack:
        machine = stack.enter_context(
            winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
                0,
                winreg.KEY_QUERY_VALUE,
            )
        )
        machine_value = read(machine)

        try:
            user = stack.enter_context(
                winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_QUERY_VALUE)
            )

        except FileNotFoundError:
            user = None

        original = read(user) if user is not None else ("", winreg.REG_EXPAND_SZ)
        expanded = expand(*original)
        machine_path = expand(*machine_value)
        combined = os.pathsep.join(filter(None, (machine_path, expanded)))

        if combined:
            _check_precedence(combined, executable)

        already = _contains(expanded, directory) or _contains(machine_path, directory)

        if already:
            yield already, lambda: None
            return

        value, kind = original

        if ";" in str(directory) or (kind == winreg.REG_EXPAND_SZ and "%" in str(directory)):
            raise InstallationError(
                f"Launcher directory cannot be represented in the registry PATH. {_MANUAL}"
            )

        if user is None:
            raise InstallationError(f"The user Environment registry key is missing. {_MANUAL}")

        if not writable:
            yield False, lambda: None
            return

        write_key = stack.enter_context(
            winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                "Environment",
                0,
                winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
            )
        )

        updated = value + os.pathsep + str(directory) if value else str(directory)

        def persist() -> None:
            if read(write_key) != original or read(machine) != machine_value:
                raise InstallationError("Registry PATH changed during setup. Run ensurepath again.")

            try:
                winreg.SetValueEx(write_key, "Path", 0, kind, updated)

            except (OSError, KeyboardInterrupt):
                try:
                    unchanged = read(write_key) == original

                except (OSError, InstallationError):
                    unchanged = False

                if not unchanged:
                    raise _PartialSetup(
                        f"Registry PATH may have changed. Review your user PATH. {_MANUAL}"
                    ) from None

                raise InstallationError(
                    "Could not update your user PATH in the registry."
                ) from None

            _notify_windows()

        yield False, persist


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _unchanged_path(path: Path, info: os.stat_result) -> bool:
    try:
        return _identity(path.lstat()) == _identity(info)

    except OSError:
        return False


def _require_regular(info: os.stat_result) -> None:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise InstallationError(_PROFILE_ERROR)


def _open_profile(path: Path, flags: int, mode: str) -> BinaryIO:
    if sys.platform == "linux":
        flags |= os.O_NOFOLLOW | os.O_NONBLOCK

    return cast(BinaryIO, os.fdopen(os.open(path, flags, 0o600), mode, buffering=0))


@dataclass(frozen=True)
class _Profile:
    path: Path
    info: os.stat_result | None
    content: bytes


def _profile_plan(directory: Path, *, writable: bool) -> tuple[list[_Profile], bytes]:
    home = Path.home()
    shell = Path(os.environ.get("SHELL", "")).name
    profiles: tuple[Path, ...]

    if shell == "bash" and not os.environ.get("BASH_ENV"):
        login = next(
            (
                home / name
                for name in (".bash_profile", ".bash_login")
                if os.path.lexists(home / name)
            ),
            home / ".profile",
        )
        profiles = (home / ".bashrc", login)

    elif shell == "zsh" and not os.environ.get("ZDOTDIR"):
        profiles = (home / ".zshrc",)

    elif shell in {"sh", "dash"}:
        profiles = (home / ".profile",)

    else:
        raise InstallationError(f"Cannot determine a supported shell startup file. {_MANUAL}")

    if any(char in str(directory) for char in ":\r\n"):
        raise InstallationError(
            f"Launcher directory cannot be represented in shell PATH. {_MANUAL}"
        )

    quoted = shlex.quote(str(directory))
    block = (
        f"{_PROFILE_MARKER}\n"
        'if ! ( remaining="${PATH-}:"; while [ -n "$remaining" ]; do\n'
        "    entry=${remaining%%:*}; remaining=${remaining#*:}\n"
        f'    if [ -n "$entry" ] && [ "$entry" -ef {quoted} ]; then exit 0; fi\n'
        "  done; exit 1 ); then\n"
        f'  export PATH="${{PATH:+$PATH:}}"{quoted}\n'
        "fi\n"
    ).encode()
    pending = []

    for profile in profiles:
        try:
            info = profile.lstat()

        except FileNotFoundError:
            info = None

        content = b""

        if info is not None:
            _require_regular(info)

            with _open_profile(profile, os.O_RDONLY, "rb") as stream:
                opened = os.fstat(stream.fileno())
                _require_regular(opened)

                if _identity(info) != _identity(opened):
                    raise InstallationError("Shell startup file changed during setup.")

                content = stream.read()

        if block in content:
            continue

        if re.search(rb"(?m)^" + re.escape(_PROFILE_MARKER.encode()) + rb"\r?$", content):
            raise _Conflict(f"A different launcher directory is already configured. {_MANUAL}")

        target = profile if info is not None else home
        access = os.W_OK if info is not None else os.W_OK | os.X_OK

        if not os.access(target, access):
            raise InstallationError(f"Shell startup file is not writable. {_MANUAL}")

        if writable and info is not None:
            with _open_profile(profile, os.O_RDWR, "r+b") as stream:
                if _identity(os.fstat(stream.fileno())) != _identity(info):
                    raise InstallationError("Shell startup file changed during setup.")

        pending.append(_Profile(profile, info, content))

    return pending, b"\n" + block


def _lock_profile(stream: BinaryIO) -> None:
    if sys.platform == "linux":
        import fcntl

        fcntl.flock(stream, fcntl.LOCK_EX)


def _remove_empty_profiles(created: list[tuple[Path, os.stat_result]]) -> bool:
    clean = True

    for path, original in reversed(created):
        try:
            current = path.lstat()

            if (
                _identity(current) != _identity(original)
                or current.st_size
                or current.st_nlink != 1
            ):
                clean = False
                continue

            path.unlink()

        except OSError:
            clean = False

    return clean


def _append_profiles(profiles: list[_Profile], suffix: bytes) -> None:
    created: list[tuple[Path, os.stat_result]] = []
    modified: list[tuple[_Profile, BinaryIO, int]] = []
    partial = False

    try:
        with ExitStack() as stack:
            opened = []

            try:
                # Lock and revalidate all existing files before creating new ones.
                for profile in sorted(profiles, key=lambda item: (item.info is None, item.path)):
                    flags = os.O_RDWR | os.O_APPEND

                    if profile.info is None:
                        flags |= os.O_CREAT | os.O_EXCL

                    stream = stack.enter_context(_open_profile(profile.path, flags, "a+b"))
                    info = os.fstat(stream.fileno())

                    if profile.info is None:
                        created.append((profile.path, info))

                    _lock_profile(stream)
                    _require_regular(info)
                    stream.seek(0)

                    if (
                        not _unchanged_path(profile.path, info)
                        or (profile.info is not None and _identity(info) != _identity(profile.info))
                        or stream.read() != profile.content
                    ):
                        raise InstallationError("Shell startup file changed during setup.")

                    opened.append((profile, stream, info))

                for profile, stream, info in opened:
                    stream.seek(0)

                    if not _unchanged_path(profile.path, info) or stream.read() != profile.content:
                        raise InstallationError("Shell startup file changed during setup.")

                    try:
                        count = stream.write(suffix)

                    except (OSError, KeyboardInterrupt):
                        try:
                            stream.seek(0)
                            partial = stream.read() != profile.content

                        except OSError:
                            partial = True

                        raise

                    modified.append((profile, stream, count))

                    if count != len(suffix):
                        raise OSError("Short profile write")

            except (OSError, InstallationError, KeyboardInterrupt):
                for profile, stream, count in reversed(modified):
                    try:
                        info = os.fstat(stream.fileno())
                        stream.seek(0)

                        if (
                            info.st_nlink != 1
                            or not _unchanged_path(profile.path, info)
                            or stream.read() != profile.content + suffix[:count]
                        ):
                            partial = True
                            continue

                        stream.truncate(len(profile.content))

                    except OSError:
                        partial = True

                if sys.platform == "linux":
                    partial = not _remove_empty_profiles(created) or partial
                    created.clear()

                raise

    except (OSError, InstallationError, KeyboardInterrupt) as error:
        partial = not _remove_empty_profiles(created) or partial

        if partial:
            raise _PartialSetup(
                f"Shell setup may be partial. Review your shell startup files. {_MANUAL}"
            ) from None

        if isinstance(error, InstallationError):
            raise

        raise InstallationError("Could not update your shell startup files.") from None


def _exposure(executable: Path) -> tuple[Path, bool]:
    prefix = Path(sys.prefix).resolve()

    if sys.prefix == sys.base_prefix or not executable.parent.resolve().is_relative_to(prefix):
        return executable, False

    user_bin = Path.home() / ".local" / "bin"

    for directory in (
        Path(os.environ.get("PIPX_BIN_DIR", user_bin)),
        Path(os.environ.get("UV_TOOL_BIN_DIR", user_bin)),
    ):
        alias = directory / executable.name

        if not directory.is_absolute() or not matches_launcher(alias, executable):
            continue

        resolved = directory.resolve()

        if not any((parent / "pyvenv.cfg").is_file() for parent in (resolved, *resolved.parents)):
            return alias, False

    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")

        if not Path(local).is_absolute():
            raise InstallationError(
                f"Cannot identify the per-user application directory. {_MANUAL}"
            )

        directory = Path(local) / COMMAND / "bin"

    else:
        directory = Path.home() / ".local" / "share" / COMMAND / "bin"

    return directory / executable.name, True


def _dedicated_link(exposed: Path, executable: Path) -> bool:
    if any(
        path.is_symlink() or path.is_junction() for path in (exposed.parent, exposed.parent.parent)
    ):
        raise InstallationError(f"The launcher directory is redirected. {_MANUAL}")

    if not os.path.lexists(exposed):
        return False

    if (
        exposed.is_symlink()
        and matches_launcher(exposed, executable)
        and same_file(exposed, executable)
    ):
        return True

    if exposed.is_symlink() and not exposed.exists():
        raise InstallationError(
            "The dedicated launcher link is broken. Remove it before retrying. " + _MANUAL
        )

    raise _Conflict(f"The dedicated launcher conflicts with this installation. {_MANUAL}")


def path_state(executable: Path, *, check_current: bool = False) -> PathState:
    """Inspect the persisted PATH and its launcher without changing either."""
    try:
        exposed, dedicated = _exposure(executable)

        if dedicated and exposed.is_symlink() and not exposed.exists():
            return PathState.MISSING

        valid = (
            _dedicated_link(exposed, executable)
            if dedicated
            else matches_launcher(exposed, executable)
        )

        if os.name == "nt":
            with _registry_plan(exposed.parent, executable, writable=False) as (configured, _):
                pass

        else:
            pending, _ = _profile_plan(exposed.parent, writable=False)
            configured = not pending

        if not configured:
            return PathState.UNCONFIGURED

        if not valid:
            return PathState.MISSING

        if check_current and _contains(os.environ.get("PATH", ""), exposed.parent):
            # The caller found no command even though its directory is already
            # visible. A custom PATHEXT can cause this on Windows.
            return PathState.MANUAL

        return PathState.READY

    except _Conflict:
        return PathState.CONFLICT

    except (InstallationError, OSError, RuntimeError):
        return PathState.MANUAL


def path_persisted(executable: Path) -> bool:
    """Return whether the saved PATH exposes the verified launcher."""
    return path_state(executable) == PathState.READY


@contextmanager
def _link_for_setup(exposed: Path, executable: Path, *, needed: bool) -> Iterator[None]:
    created_dirs: list[tuple[Path, os.stat_result]] = []
    link_info = None

    try:
        if needed:
            missing = []
            parent = exposed.parent

            while not os.path.lexists(parent):
                missing.append(parent)
                parent = parent.parent

            if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
                raise InstallationError(f"The launcher directory cannot be created. {_MANUAL}")

            for directory in reversed(missing):
                directory.mkdir()
                created_dirs.append((directory, directory.lstat()))

            try:
                exposed.symlink_to(executable)
                link_info = exposed.lstat()

            except FileExistsError:
                if not _dedicated_link(exposed, executable):
                    raise

        yield

    except _PartialSetup:
        # The surviving PATH changes may still need the link.
        raise

    except (OSError, InstallationError, KeyboardInterrupt) as error:
        try:
            if link_info is not None:
                if not _unchanged_path(exposed, link_info):
                    raise OSError("Launcher changed")

                if path_persisted(executable):
                    raise OSError("Launcher is already exposed by persisted PATH")

                exposed.unlink()

            for directory, info in reversed(created_dirs):
                if not _unchanged_path(directory, info):
                    raise OSError("Launcher directory changed")

                directory.rmdir()

        except OSError:
            raise _PartialSetup(
                f"Setup may be partial. Review the dedicated launcher directory. {_MANUAL}"
            ) from None

        if isinstance(error, InstallationError):
            raise

        raise InstallationError(
            f"Could not create or update the dedicated launcher. {_MANUAL}"
        ) from None


@contextmanager
def _setup_lock() -> Iterator[None]:
    if sys.platform == "linux":
        import fcntl

        # The home directory provides a stable lock without leaving a setup file.
        descriptor = os.open(Path.home(), os.O_RDONLY | os.O_DIRECTORY)

        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)

            except BlockingIOError:
                raise InstallationError(_BUSY) from None

            yield

        finally:
            os.close(descriptor)

    elif os.name == "nt":
        api = import_module("win32api")
        constants = import_module("win32con")
        events = import_module("win32event")
        security = import_module("win32security")
        token = security.OpenProcessToken(api.GetCurrentProcess(), constants.TOKEN_QUERY)

        try:
            sid, _ = security.GetTokenInformation(token, security.TokenUser)
            name = "Global\\" + COMMAND + "-path-" + security.ConvertSidToStringSid(sid)

        finally:
            token.Close()

        mutex = events.CreateMutex(None, False, name)

        try:
            result = events.WaitForSingleObject(mutex, 0)

            if result not in {events.WAIT_OBJECT_0, events.WAIT_ABANDONED}:
                raise InstallationError(_BUSY)

            try:
                yield

            finally:
                events.ReleaseMutex(mutex)

        finally:
            mutex.Close()

    else:
        yield


def _ensure_path(executable: Path) -> str:
    exposed, dedicated = _exposure(executable)
    current = os.environ.get("PATH")
    _check_precedence(current, executable)
    needs_link = dedicated and not _dedicated_link(exposed, executable)
    plan: AbstractContextManager[tuple[bool, Callable[[], None]]]

    if os.name == "nt":
        plan = _registry_plan(exposed.parent, executable, writable=True)

    else:
        profiles, suffix = _profile_plan(exposed.parent, writable=True)
        plan = nullcontext((not profiles, lambda: _append_profiles(profiles, suffix)))

    with plan as (already, persist), _link_for_setup(exposed, executable, needed=needs_link):
        persist()

    visible = path_launcher(current)

    if visible is not None and matches_launcher(visible, executable):
        return "The launcher is available on PATH in this terminal."

    if already:
        return "The launcher directory is already configured. Restart your terminal to reload PATH."

    return "Updated your user PATH. Restart your terminal to reload PATH."


def ensure_path(executable: Path) -> str:
    """Check all destinations before adding the launcher and persisting PATH."""
    with _setup_lock():
        return _ensure_path(executable)
