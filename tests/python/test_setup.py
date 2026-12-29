"""Exercise launcher resolution and PATH setup without touching user settings."""

import json
import os
import site
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import BinaryIO
from unittest.mock import MagicMock, Mock, call

import pytest

from power_automate_mcp import config_export, doctor, installation, path_setup
from power_automate_mcp.modes import Mode, Settings


def test_installed_launcher_is_independent_of_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep foreign and copied PATH launchers separate from the installed launcher."""
    installed = installation.resolve_executable()
    canary = tmp_path / installed.name
    canary.write_bytes(b"foreign launcher")
    canary.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))

    assert installation.path_launcher() == canary
    assert installation.resolve_executable() == installed
    assert not installation.matches_launcher(canary, installed)
    assert installed.is_absolute() and ".." not in installed.parts

    canary.write_bytes(installed.read_bytes())
    assert installation.matches_launcher(canary, installed)
    assert installation.resolve_executable() == installed


def test_temporary_and_unrelated_metadata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Reject ephemeral tool caches and a checkout shadowing an installation."""
    with monkeypatch.context() as isolated:
        isolated.setattr(sys, "prefix", str(tmp_path / "cache" / "archive-v0" / "tool"))

        with pytest.raises(installation.InstallationError, match="Temporary tool environment"):
            installation.resolve_executable()

        isolated.setattr(sys, "prefix", str(tmp_path / "cache" / "builds-v0" / ".tmpTool"))

        with pytest.raises(installation.InstallationError, match="Temporary tool environment"):
            installation.resolve_executable()

        isolated.setattr(sys, "prefix", str(tmp_path / "pipx" / ".cache" / "abc" / "venv-tool"))

        with pytest.raises(installation.InstallationError, match="Temporary tool environment"):
            installation.resolve_executable()

    monkeypatch.setattr(installation, "__file__", str(tmp_path / "installation.py"))

    with pytest.raises(installation.InstallationError, match="Cannot verify"):
        installation.resolve_executable()


def test_user_site_worker_retains_isolation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Start a worker module from its user site while ignoring cwd and PYTHONPATH."""
    user_site = tmp_path / "user site"
    user_site.mkdir()
    module = "setup_probe"
    (user_site / f"{module}.py").write_text("print('user site loaded')", encoding="utf-8")
    (tmp_path / f"{module}.py").write_text("raise SystemExit('shadowed')", encoding="utf-8")
    monkeypatch.setattr(site, "ENABLE_USER_SITE", True)
    monkeypatch.setattr(site, "getusersitepackages", lambda: str(user_site))
    monkeypatch.setattr(
        installation, "__file__", str(user_site / "power_automate_mcp/installation.py")
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("PYTHONNOUSERSITE", "1")

    args = installation.isolated_module_args(module)
    python = getattr(sys, "_base_executable", sys.executable)
    result = subprocess.run(
        [python, *args], cwd=tmp_path, capture_output=True, timeout=10, check=True
    )
    assert result.stdout.splitlines() == [b"user site loaded"] and not result.stderr

    monkeypatch.setattr(site, "ENABLE_USER_SITE", False)
    assert installation.isolated_module_args(module) == ("-I", "-m", module)


def test_ensure_path_conflict_precedes_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Check precedence before writing files or opening the registry."""
    executable = installation.resolve_executable()
    foreign = tmp_path / executable.name
    foreign.write_bytes(b"foreign")
    foreign.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    persist = Mock()
    monkeypatch.setattr(path_setup, "_registry_plan", persist)
    monkeypatch.setattr(path_setup, "_profile_plan", persist)

    with pytest.raises(installation.InstallationError, match="takes precedence"):
        path_setup.ensure_path(executable)

    persist.assert_not_called()
    assert list(tmp_path.iterdir()) == [foreign]


def test_use_verified_manager_alias(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Reuse the executable directory chosen by a persistent tool manager."""
    installed = installation.resolve_executable()
    prefix = tmp_path / "tool"
    prefix.mkdir()
    canonical = prefix / installed.name
    canonical.write_bytes(installed.read_bytes())
    canonical.chmod(0o755)
    manager_bin = tmp_path / "programs"
    manager_bin.mkdir()
    alias = manager_bin / installed.name
    alias.write_bytes(canonical.read_bytes())
    alias.chmod(0o755)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setenv("PIPX_BIN_DIR", str(manager_bin))
    monkeypatch.setenv("PATH", str(manager_bin))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    persist = Mock(return_value=nullcontext((True, lambda: None)) if os.name == "nt" else ([], b""))
    monkeypatch.setattr(path_setup, "_registry_plan", persist)
    monkeypatch.setattr(path_setup, "_profile_plan", persist)

    assert (
        path_setup.ensure_path(canonical) == "The launcher is available on PATH in this terminal."
    )
    assert persist.call_args.args[0] == manager_bin
    assert not alias.is_symlink()


@pytest.mark.parametrize("target", list(config_export.ConfigFormat))
@pytest.mark.parametrize("complete", [False, True])
def test_export_round_trip(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    target: config_export.ConfigFormat,
    complete: bool,
) -> None:
    """Check equivalent fields after parsing each client's structured output."""
    # Windows filenames cannot contain double quotes or a backslash component.
    name = "ação 한글 it's.exe" if os.name == "nt" else "ação 한글 \"it's\\bin"
    command = tmp_path / name
    command.touch()
    monkeypatch.setattr(config_export, "resolve_executable", lambda: command)
    monkeypatch.setenv("UNRELATED_SECRET", "do-not-serialize")
    settings = Settings(Mode.READ_ONLY, complete, "pt-BR")

    text = config_export.export_config(settings, target, complete=complete)
    parsed = (
        tomllib.loads(text) if target == config_export.ConfigFormat.CODEX_TOML else json.loads(text)
    )
    env = (
        {"POWER_AUTOMATE_MCP_LOCALE": "pt-BR"}
        if complete
        else {"POWER_AUTOMATE_MCP_DESKTOP": "disabled"}
    )

    expected: dict[str, object] = {
        "command": str(command),
        "args": ["--mode", "read-only"],
        "env": env,
    }

    if target == config_export.ConfigFormat.VSCODE_JSON:
        expected["type"] = "stdio"

    assert parsed == {target.value: {"power-automate": expected}}
    assert "do-not-serialize" not in text


def test_shell_profiles_keep_existing_bytes_and_are_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Preserve both bash profiles across repeated writes under an isolated home."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.delenv("BASH_ENV", raising=False)
    profile = tmp_path / ".bash_profile"
    profile.write_bytes(b"# existing setup\nexport PATH=/existing:$PATH\n")
    directory = Path("/example/launcher's directory")

    pending, suffix = path_setup._profile_plan(directory, writable=True)
    assert len(pending) == 2
    path_setup._append_profiles(pending, suffix)
    before = {file: file.read_bytes() for file in (profile, tmp_path / ".bashrc")}
    assert before[profile].startswith(b"# existing setup\nexport PATH=/existing:$PATH\n")
    assert not path_setup._profile_plan(directory, writable=True)[0]
    assert all(file.read_bytes() == content for file, content in before.items())

    with pytest.raises(installation.InstallationError, match="different launcher"):
        path_setup._profile_plan(Path("/example/other"), writable=True)


def test_registry_preserves_type_and_retries_without_duplication(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep registry expansion syntax and avoid duplicate writes before restart."""
    directory = tmp_path / "new"
    directory.mkdir()
    launcher = installation.resolve_executable()
    current = ["%Existing%", 2]
    system = [""]
    user = MagicMock()
    machine = MagicMock()
    user.__enter__.return_value = user
    machine.__enter__.return_value = machine

    def read(key: object, name: str) -> tuple[object, object]:
        return (current[0], current[1]) if key is user else (system[0], 1)

    def write(key: object, name: str, reserved: int, kind: int, value: str) -> None:
        current[:] = [value, kind]

    registry = SimpleNamespace(
        KEY_QUERY_VALUE=1,
        KEY_SET_VALUE=2,
        REG_EXPAND_SZ=2,
        REG_SZ=1,
        HKEY_CURRENT_USER=1,
        HKEY_LOCAL_MACHINE=2,
        OpenKey=lambda root, *args: user if root == 1 else machine,
        QueryValueEx=read,
        SetValueEx=Mock(side_effect=write),
        ExpandEnvironmentStrings=lambda value: value.replace("%Existing%", str(tmp_path)),
    )
    broadcast = Mock()
    constants = SimpleNamespace(HWND_BROADCAST=0, WM_SETTINGCHANGE=1, SMTO_ABORTIFHUNG=2)
    imports = {
        "winreg": registry,
        "win32con": constants,
        "win32gui": SimpleNamespace(SendMessageTimeout=broadcast),
    }
    monkeypatch.setattr(path_setup, "import_module", imports.__getitem__)

    with path_setup._registry_plan(directory, launcher, writable=False) as (already, _):
        assert not already

    with path_setup._registry_plan(directory, launcher, writable=True) as (already, persist):
        assert not already
        persist()

    with path_setup._registry_plan(directory, launcher, writable=True) as (already, persist):
        assert already
        persist()

    assert current == ["%Existing%" + os.pathsep + str(directory), 2]
    registry.SetValueEx.assert_called_once()
    broadcast.assert_called_once()

    registry.SetValueEx.side_effect = PermissionError

    with (
        path_setup._registry_plan(tmp_path / "other", launcher, writable=True) as (_, persist),
        pytest.raises(installation.InstallationError, match="Could not update"),
    ):
        persist()

    assert current == ["%Existing%" + os.pathsep + str(directory), 2]

    missing = tmp_path / "missing" / "bin"
    current[:] = [str(missing), 2]

    with path_setup._registry_plan(missing, launcher, writable=True) as (already, _):
        assert already

    system[0] = str(directory)
    current[:] = ["", 2]

    with path_setup._registry_plan(directory, launcher, writable=False) as (already, _):
        assert already

    foreign = directory / launcher.name
    foreign.write_bytes(b"foreign")
    foreign.chmod(0o755)
    assert not foreign.samefile(launcher)

    with (
        pytest.raises(installation.InstallationError, match="takes precedence"),
        path_setup._registry_plan(missing, launcher, writable=False),
    ):
        pytest.fail("Read-only probe missed a machine PATH conflict")


def test_registry_probe_only_requests_query_access(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Diagnose PATH with query access and require write access only for updates."""
    launcher = installation.resolve_executable()
    directory = tmp_path / "bin"
    machine_key, user_key = MagicMock(), MagicMock()
    machine_key.__enter__.return_value = machine_key
    user_key.__enter__.return_value = user_key
    machine_root, user_root = object(), object()
    query_value, set_value = 1, 2
    user_path = ""
    machine_subkey = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"

    def open_key(root: object, subkey: str, reserved: int, access: int) -> MagicMock:
        if access != query_value:
            raise PermissionError("Registry access denied")

        return machine_key if root is machine_root else user_key

    registry = SimpleNamespace(
        HKEY_LOCAL_MACHINE=machine_root,
        HKEY_CURRENT_USER=user_root,
        KEY_QUERY_VALUE=query_value,
        KEY_SET_VALUE=set_value,
        REG_SZ=1,
        REG_EXPAND_SZ=2,
        OpenKey=Mock(side_effect=open_key),
        QueryValueEx=lambda key, name: (user_path if key is user_key else "", 1),
        SetValueEx=Mock(),
        CreateKeyEx=Mock(),
    )
    monkeypatch.setattr(path_setup, "import_module", lambda name: registry)
    assert not directory.exists()

    with path_setup._registry_plan(directory, launcher, writable=False) as (already, persist):
        assert not already
        persist()

    query_calls = [
        call(machine_root, machine_subkey, 0, query_value),
        call(user_root, "Environment", 0, query_value),
    ]
    assert registry.OpenKey.call_args_list == query_calls
    registry.OpenKey.reset_mock()

    with (
        pytest.raises(PermissionError, match="Registry access denied"),
        path_setup._registry_plan(directory, launcher, writable=True),
    ):
        pytest.fail("Write preflight should fail before exposing a launcher")

    assert registry.OpenKey.call_args_list == [
        *query_calls,
        call(user_root, "Environment", 0, query_value | set_value),
    ]
    registry.OpenKey.reset_mock()
    user_path = str(directory)

    with path_setup._registry_plan(directory, launcher, writable=True) as (already, persist):
        assert already
        persist()

    assert registry.OpenKey.call_args_list == query_calls
    registry.SetValueEx.assert_not_called()
    registry.CreateKeyEx.assert_not_called()
    assert not directory.exists()


@pytest.mark.parametrize("unsafe_shell", [True, False])
def test_shell_preflight_checks_every_destination(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unsafe_shell: bool
) -> None:
    """Reject unsupported shells and multiply linked profiles before any writes."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("SHELL", "/bin/fish" if unsafe_shell else "/bin/bash")
    monkeypatch.delenv("BASH_ENV", raising=False)
    rc = tmp_path / ".bashrc"
    rc.write_bytes(b"original\n")
    profile = tmp_path / ".profile"

    if not unsafe_shell:
        profile.write_bytes(b"linked\n")
        os.link(profile, tmp_path / "second name")

    message = "supported shell" if unsafe_shell else "independent regular file"

    with pytest.raises(installation.InstallationError, match=message):
        path_setup._profile_plan(Path("/example/bin"), writable=True)

    assert rc.read_bytes() == b"original\n"

    if not unsafe_shell:
        assert profile.read_bytes() == b"linked\n"


@pytest.mark.skipif(sys.platform != "linux", reason="Uses real Linux shell paths and symlinks")
@pytest.mark.parametrize("shell", ["fish", "bash"])
def test_ensurepath_preflight_leaves_venv_untouched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, shell: str
) -> None:
    """Exercise the complete Linux command with a failure before link creation."""
    monkeypatch.setenv("SHELL", f"/bin/{shell}")
    monkeypatch.delenv("BASH_ENV", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    executable = installation.resolve_executable()
    link = home / ".local/share/power-automate-mcp/bin" / executable.name
    monkeypatch.setattr(path_setup, "_exposure", lambda _: (link, True))
    rc = home / ".bashrc"
    rc.write_bytes(b"original\n")

    if shell == "bash":
        profile = home / ".profile"
        profile.write_bytes(b"linked\n")
        os.link(profile, home / "second name")

    with pytest.raises(installation.InstallationError):
        path_setup.ensure_path(executable)

    assert not (home / ".local").exists()
    assert rc.read_bytes() == b"original\n"


@pytest.mark.parametrize("concurrent", [False, True])
def test_profile_rollback_preserves_concurrent_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, concurrent: bool
) -> None:
    """Roll back exact appends and leave concurrently changed files intact."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.delenv("BASH_ENV", raising=False)
    rc, profile = tmp_path / ".bashrc", tmp_path / ".profile"
    rc.write_bytes(b"original")
    profile.write_bytes(b"login")
    plan, suffix = path_setup._profile_plan(Path("/example/bin"), writable=True)
    original_open = path_setup._open_profile

    def fail(data: bytes) -> int:
        assert rc.read_bytes() == b"original" + suffix

        if concurrent:
            with rc.open("ab") as stream:
                stream.write(b"concurrent")

        raise PermissionError

    def open_profile(path: Path, flags: int, mode: str) -> BinaryIO:
        stream = original_open(path, flags, mode)

        if path == profile:
            monkeypatch.setattr(stream, "write", fail)

        return stream

    monkeypatch.setattr(path_setup, "_open_profile", open_profile)
    message = "may be partial" if concurrent else "Could not update"

    with pytest.raises(installation.InstallationError, match=message):
        path_setup._append_profiles(plan, suffix)

    expected = b"original" + suffix + b"concurrent" if concurrent else b"original"
    assert rc.read_bytes() == expected and profile.read_bytes() == b"login"


@pytest.mark.parametrize(
    ("partial", "now_persisted"), [(False, False), (True, False), (False, True)]
)
def test_new_launcher_cleanup_after_persistence_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, partial: bool, now_persisted: bool
) -> None:
    """Remove a new link after a clean failure and keep it for uncertain persistence."""
    executable = installation.resolve_executable()
    alias = tmp_path / "dedicated" / "bin" / executable.name
    monkeypatch.setattr(
        Path, "symlink_to", lambda self, target: self.write_bytes(b"link surrogate")
    )
    monkeypatch.setattr(path_setup, "path_persisted", lambda _: now_persisted)
    error = path_setup._PartialSetup if partial else installation.InstallationError
    message = "partial" if now_persisted else "persist"

    with pytest.raises(error, match=message):
        with path_setup._link_for_setup(alias, executable, needed=True):
            raise error("Could not persist PATH")

    assert alias.exists() == (partial or now_persisted)
    assert (tmp_path / "dedicated").exists() == (partial or now_persisted)


def test_simultaneous_ensurepath_stops_before_preflight(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Serialize concurrent PATH setup without touching the registry or profiles."""
    from uuid import uuid4

    # Windows scopes the mutex by command and SID, independently of Path.home.
    monkeypatch.setattr(path_setup, "COMMAND", f"test-{uuid4().hex}")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    mutate = Mock()
    monkeypatch.setattr(path_setup, "_ensure_path", mutate)

    with path_setup._setup_lock(), ThreadPoolExecutor(max_workers=1) as threads:
        result = threads.submit(path_setup.ensure_path, tmp_path / "launcher")

        with pytest.raises(installation.InstallationError, match="in progress"):
            result.result(timeout=10)

    mutate.assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("state", "status", "advice"),
    [
        (path_setup.PathState.READY, "info", "Restart"),
        (path_setup.PathState.MISSING, "warning", "broken"),
        (path_setup.PathState.UNCONFIGURED, "info", "ensurepath"),
        (path_setup.PathState.CONFLICT, "warning", "conflict"),
        (path_setup.PathState.MANUAL, "warning", "settings"),
    ],
)
def test_doctor_path_advice(
    monkeypatch: pytest.MonkeyPatch, state: path_setup.PathState, status: str, advice: str
) -> None:
    """Diagnose persisted state separately from current launcher availability."""
    monkeypatch.setattr(installation, "path_launcher", lambda: None)
    monkeypatch.setattr(path_setup, "path_state", lambda *args, **kwargs: state)
    _, check = doctor._launcher_checks()
    assert check.status == status and check.remedy and advice in check.remedy


def test_persisted_directory_with_absent_launcher(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Require the launcher as well as its saved PATH entry."""
    executable = installation.resolve_executable()
    alias = tmp_path / "dedicated" / "bin" / executable.name
    monkeypatch.setattr(path_setup, "_exposure", lambda _: (alias, True))
    monkeypatch.setattr(
        path_setup, "_registry_plan", lambda *args, **kwargs: nullcontext((True, lambda: None))
    )
    monkeypatch.setattr(path_setup, "_profile_plan", lambda *args, **kwargs: ([], b""))
    assert path_setup.path_state(executable) == path_setup.PathState.MISSING
    assert not path_setup.path_persisted(executable)
    assert path_setup._contains(str(alias.parent), alias.parent)
    assert not alias.parent.exists()

    alias.parent.mkdir(parents=True)
    alias.write_bytes(b"foreign")
    assert path_setup.path_state(executable) == path_setup.PathState.CONFLICT


def test_output_permission_and_publish_race(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Retain existing files if publication loses a race and clean up staging files."""
    destination = tmp_path / "config.json"

    def conflict(*args: object) -> None:
        destination.write_bytes(b"concurrent")
        raise FileExistsError

    with monkeypatch.context() as probe:
        if os.name == "nt":
            probe.setattr(Path, "rename", conflict)

        else:
            probe.setattr(os, "link", conflict)

        with pytest.raises(installation.InstallationError, match="Output already exists"):
            config_export.write_config(destination, b"new")

    assert destination.read_bytes() == b"concurrent"
    assert list(tmp_path.iterdir()) == [destination]
    destination.unlink()

    with monkeypatch.context() as probe:
        probe.setattr(os, "fsync", Mock(side_effect=OSError))

        with pytest.raises(installation.InstallationError, match="Cannot save"):
            config_export.write_config(destination, b"unpublished")

    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(config_export, "NamedTemporaryFile", Mock(side_effect=PermissionError))

    with pytest.raises(installation.InstallationError, match="Cannot save"):
        config_export.write_config(destination, b"new")

    assert not list(tmp_path.iterdir())
