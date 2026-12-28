"""Check installed commands and failure isolation without touching a desktop."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tomllib
from dataclasses import FrozenInstanceError
from importlib.metadata import PackageNotFoundError, requires, version
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from mcp import MCPError, types
from packaging.requirements import Requirement

from power_automate_mcp import catalog, doctor, policy, regex_engine, server
from power_automate_mcp.automation import diagnostics, windows
from power_automate_mcp.modes import Mode, Settings
from power_automate_mcp.sessions import Sessions

_MARKER = "private_canary_987"
_HEADLESS = Settings(Mode.HEADLESS, False, None)


def _run(
    cwd: Path, *args: str, module: bool = False, overrides: dict[str, str] | None = None, **env: str
) -> subprocess.CompletedProcess[str]:
    binary = Path(sys.executable).with_name(
        "power-automate-mcp.exe" if os.name == "nt" else "power-automate-mcp"
    )
    command = Path(os.environ.get("POWER_AUTOMATE_MCP_EXECUTABLE", binary))
    python = command.with_name("python.exe" if os.name == "nt" else "python")
    argv = [str(python), "-I", "-m", "power_automate_mcp"] if module else [str(command)]
    clean = {
        k: v for k, v in os.environ.items() if not k.startswith(("POWER_AUTOMATE_MCP_", "PYTHON"))
    }

    return subprocess.run(
        [*argv, *args],
        cwd=cwd,
        env=clean | env | (overrides or {}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        input="",
        timeout=20,
    )


@pytest.mark.parametrize("module", [False, True])
def test_commands(tmp_path: Path, module: bool) -> None:
    """Keep executable and module equivalent, including clean server shutdown."""
    help_text = _run(tmp_path, "--help", module=module)
    assert help_text.returncode == 0 and "doctor" in help_text.stdout

    assert "headless" in help_text.stdout and "offline" not in help_text.stdout

    release = _run(tmp_path, "--version", module=module)
    assert release.returncode == 0
    assert release.stdout.strip() == "power-automate-mcp " + version("power-automate-mcp")

    result = _run(tmp_path, module=module, POWER_AUTOMATE_MCP_DESKTOP="disabled")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")

    report = _run(tmp_path, "doctor", "--json", module=module, POWER_AUTOMATE_MCP_MODE="headless")
    assert report.returncode == 0 and not report.stderr and "\x1b" not in report.stdout

    data = json.loads(report.stdout)
    assert (data["format_version"], data["mode"], data["status"]) == (1, "headless", "healthy")
    assert all(set(row) == {"name", "status", "detail", "remedy"} for row in data["checks"])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("module", [False, True])
def test_local_exports(tmp_path: Path, module: bool) -> None:
    """Verify CLI targets, executable identity and clean stdout."""
    found = _run(tmp_path, "where", module=module)
    assert found.returncode == 0 and not found.stderr
    launcher = Path(found.stdout.removesuffix("\n"))
    assert launcher.is_absolute() and launcher.is_file()
    expected: dict[str, object] = {"command": str(launcher), "args": ["--mode", "headless"]}

    def export(*args: str) -> subprocess.CompletedProcess[str]:
        return _run(
            tmp_path,
            "--mode",
            "headless",
            "export",
            "config",
            *args,
            module=module,
            POWER_AUTOMATE_MCP_LOCALE="pt-BR",
            TEST_SECRET=_MARKER,
        )

    default = export()
    assert default.returncode == 0 and not default.stderr
    assert json.loads(default.stdout) == {"mcpServers": {"power-automate": expected}}

    for client in ("claude", "cursor", "jetbrains"):
        result = export("--for", client)
        assert result.returncode == 0 and not result.stderr and result.stdout == default.stdout

    codex = export("--for", "codex", "--all")
    assert codex.returncode == 0 and not codex.stderr
    assert tomllib.loads(codex.stdout) == {"mcp_servers": {"power-automate": expected}}

    vscode = export("--for", "vscode")
    assert vscode.returncode == 0 and not vscode.stderr
    assert json.loads(vscode.stdout) == {
        "servers": {"power-automate": {"type": "stdio", **expected}}
    }

    invalid = export("--for", "unknown")
    assert invalid.returncode == 2 and not invalid.stdout and invalid.stderr
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("client", [None, "codex", "claude", "cursor", "jetbrains", "vscode"])
@pytest.mark.parametrize("module", [False, True])
def test_export_to_file(tmp_path: Path, module: bool, client: str | None) -> None:
    """Write the same UTF-8 bytes as stdout regardless of extension or invocation."""
    options = ["--mode", "headless", "export", "config", "--all"]

    if client is not None:
        options.extend(("--for", client))

    destination = tmp_path / "résumé 한글.config"
    argument = str(destination) if module else destination.name
    policy_file = tmp_path / "São Paulo 漢字.toml"
    policy_file.write_text(f"[flows]\ndeny=['{_MARKER}']", encoding="utf-8-sig")
    env = {"POWER_AUTOMATE_MCP_POLICY": str(policy_file)}

    printed = _run(tmp_path, *options, module=module, overrides=env)
    saved = _run(tmp_path, *options, "--output", argument, module=module, overrides=env)

    assert printed.returncode == 0 and not printed.stderr
    assert (saved.returncode, saved.stdout, saved.stderr) == (0, "", "")
    data = destination.read_bytes()
    assert data == printed.stdout.encode("utf-8")

    if client == "codex":
        config = tomllib.loads(data.decode())["mcp_servers"]["power-automate"]

    else:
        key = "servers" if client == "vscode" else "mcpServers"
        config = json.loads(data)[key]["power-automate"]

    assert config["args"] == ["--mode", "headless"]
    assert config["env"] == env and _MARKER not in printed.stdout


def test_export_destination_errors(tmp_path: Path) -> None:
    """Refuse existing paths, missing parent directories and unapproved options."""
    existing = tmp_path / "present.json"
    existing.write_bytes(b"client configuration")

    for destination, message in (
        (existing, "Output already exists"),
        (tmp_path, "Output already exists"),
        (tmp_path / "absent" / "config.json", "Cannot save the configuration"),
    ):
        result = _run(tmp_path, "export", "config", "--output", str(destination))
        assert result.returncode == 1 and not result.stdout and message in result.stderr

    result = _run(tmp_path, "export", "config", "-o", "config.json")
    assert result.returncode == 2 and not result.stdout and result.stderr
    assert list(tmp_path.iterdir()) == [existing]
    assert existing.read_bytes() == b"client configuration"


def test_setup_import_boundary_and_utf8(tmp_path: Path) -> None:
    """Redirect a non-ASCII launch path despite a legacy Python IO encoding."""
    launcher = tmp_path / "ação 한글.exe"
    launcher.touch()
    script = """
import sys
from pathlib import Path
from power_automate_mcp import __main__, installation
path = Path(sys.argv.pop(1))
installation.resolve_executable = lambda: path
status = __main__.main()
assert "mcp" not in sys.modules and "comtypes" not in sys.modules
assert "power_automate_mcp.automation.worker" not in sys.modules
sys.exit(status)
"""
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("POWER_AUTOMATE_MCP_")
    }
    env["PYTHONIOENCODING"] = "cp1252"

    for args in (["where"], ["export", "config", "--for", "codex"]):
        output = subprocess.run(
            [sys.executable, "-c", script, launcher, *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            check=True,
            timeout=20,
        )
        assert not output.stderr
        text = output.stdout.decode()

        if args == ["where"]:
            assert text == str(launcher) + "\n"

        else:
            assert tomllib.loads(text)["mcp_servers"]["power-automate"]["command"] == str(launcher)

    saved = subprocess.run(
        [sys.executable, "-c", script, launcher, "export", "config", "--output", "result.json"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        check=True,
        timeout=20,
    )
    assert not saved.stdout and not saved.stderr
    assert json.loads((tmp_path / "result.json").read_bytes())["mcpServers"]["power-automate"][
        "command"
    ] == str(launcher)


@pytest.mark.parametrize("mode", [Mode.FULL, Mode.READ_ONLY])
def test_incompatible_mode_guidance(mode: Mode) -> None:
    """Match the corrective action to CLI, environment or both sources."""
    env = {"POWER_AUTOMATE_MCP_MODE": mode}

    with pytest.raises(ValueError, match="Run 'power-automate-mcp --mode headless'"):
        Settings.resolve([mode], {}, windows=False)

    with pytest.raises(ValueError, match="Unset POWER_AUTOMATE_MCP_MODE"):
        Settings.resolve([], env, windows=False)

    with pytest.raises(ValueError, match=r"(?s)Unset POWER_AUTOMATE_MCP_MODE.*Remove --mode"):
        Settings.resolve([mode], env, windows=False)

    with pytest.raises(ValueError, match=r"Conflicting modes.*Unset POWER_AUTOMATE_MCP_MODE"):
        Settings.resolve([Mode.HEADLESS], env, windows=False)


@pytest.mark.parametrize(
    "options",
    [
        "--bad",
        "--mod full",
        "--json",
        "--mode typo",
        "doctor --version",
        "--mode full --mode headless",
        "--mode full",
        "doctor --json --mode read-only",
    ],
)
def test_invalid(tmp_path: Path, options: str) -> None:
    """Reject invalid and conflicting arguments before starting a server."""
    result = _run(tmp_path, *options.split(), POWER_AUTOMATE_MCP_MODE="headless")
    assert result.returncode == 2 and result.stderr and not result.stdout


@pytest.mark.parametrize("cli", [None, *Mode])
@pytest.mark.parametrize("env", [None, *Mode])
@pytest.mark.parametrize("disabled", [False, True])
@pytest.mark.parametrize("windows_host", [False, True])
def test_settings(cli: Mode | None, env: Mode | None, disabled: bool, windows_host: bool) -> None:
    """Exercise every combination, including attempts to revive disabled automation."""
    source: dict[str, str] = {"POWER_AUTOMATE_MCP_LOCALE": "pt-BR"}
    args: list[str] = [cli] if cli else []

    if env:
        source["POWER_AUTOMATE_MCP_MODE"] = env

    if disabled:
        source["POWER_AUTOMATE_MCP_DESKTOP"] = "disabled"

    if cli and env and cli != env:
        with pytest.raises(ValueError):
            Settings.resolve(args, source, windows=windows_host)

        return

    expected = cli or env or (Mode.FULL if windows_host else Mode.HEADLESS)

    if not windows_host and expected != Mode.HEADLESS:
        with pytest.raises(ValueError, match="only supported on Windows"):
            Settings.resolve(args, source, windows=windows_host)

        return

    settings = Settings.resolve(args, source, windows=windows_host)
    source.clear()
    assert settings == Settings(expected, not disabled and expected != Mode.HEADLESS, "pt-BR")

    with pytest.raises(FrozenInstanceError):
        field = "mode"
        setattr(settings, field, expected)


@pytest.mark.parametrize("key", ["MODE", "DESKTOP", "LOCALE"])
def test_invalid_environment(tmp_path: Path, key: str) -> None:
    """Never print invalid configuration values."""
    result = _run(tmp_path, "doctor", "--json", overrides={"POWER_AUTOMATE_MCP_" + key: _MARKER})
    assert result.returncode == 2 and not result.stdout and _MARKER not in result.stderr


@pytest.mark.parametrize(
    ("args", "environment"),
    [
        (["--mode", "offline"], {}),
        ([], {"POWER_AUTOMATE_MCP_MODE": "offline"}),
        (["--mode", "full"], {"POWER_AUTOMATE_MCP_MODE": "offline"}),
        (["--mode", "offline"], {"POWER_AUTOMATE_MCP_MODE": "headless"}),
        (["--mode", _MARKER], {"POWER_AUTOMATE_MCP_MODE": "full"}),
    ],
)
def test_rejected_mode(tmp_path: Path, args: list[str], environment: dict[str, str]) -> None:
    """Reject retired or sensitive mode values before starting stdio."""
    result = _run(tmp_path, *args, overrides=environment)
    assert result.returncode == 2 and not result.stdout
    assert result.stderr and _MARKER not in result.stderr


def test_headless_startup() -> None:
    """Start stdio without constructing any desktop infrastructure."""
    from power_automate_mcp import __main__

    with (
        patch("power_automate_mcp.automation.worker.Worker") as worker,
        patch("power_automate_mcp.sessions.Sessions") as sessions,
        patch.object(catalog, "load_catalog") as load,
        patch.object(server, "serve", new_callable=AsyncMock) as serve,
    ):
        __main__._serve(_HEADLESS)

    worker.assert_not_called()
    sessions.assert_not_called()
    serve.assert_awaited_once_with(load.return_value, None, Mode.HEADLESS)


def test_unknown_tool() -> None:
    """Require exact coverage for new tools even when filtering."""
    tools = server._tools()
    assert len(tools) == len(policy.EFFECTS) == 84
    tools[0].name = "future"

    for mode in Mode:
        with pytest.raises(ValueError):
            policy.advertised(tools, mode)


@pytest.mark.parametrize("mode", [Mode.HEADLESS, Mode.READ_ONLY])
def test_no_dispatch(mode: Mode) -> None:
    """Count every desktop route and reject hidden names before argument validation."""
    sessions = Mock(spec=Sessions)

    async def check() -> None:
        with patch.object(server, "Server") as factory, patch.object(server, "stdio_server") as io:
            io.return_value.__aenter__.return_value = (None, None)
            factory.return_value.run = AsyncMock()
            await server.serve(catalog.load_catalog(), sessions, mode)
            invoke = factory.call_args.kwargs["on_call_tool"]
            sessions.close.assert_awaited_once()
            sessions.reset_mock()

            with patch.dict(os.environ, POWER_AUTOMATE_MCP_MODE="full"):
                for name, effect in policy.EFFECTS.items():
                    if effect.allowed(mode):
                        continue

                    for args in (None, {}, {"mode": "full", _MARKER: True}):
                        params = types.CallToolRequestParams(name=name, arguments=args)

                        with pytest.raises(MCPError):
                            await invoke(None, params)

            assert sessions.mock_calls == []

    asyncio.run(check())


@pytest.mark.parametrize("problem", [ValueError, FileNotFoundError])
def test_catalog_failure(problem: type[Exception], capsys: pytest.CaptureFixture[str]) -> None:
    """Contain missing data, invalid data and import errors in a single report."""
    with (
        patch.object(catalog, "load_catalog", side_effect=problem(_MARKER)),
        patch.object(doctor, "import_module", side_effect=ImportError(_MARKER)),
        patch.object(regex_engine, "library_path", side_effect=FileNotFoundError(_MARKER)),
    ):
        assert doctor.doctor(_HEADLESS, True) == 1

    output = capsys.readouterr()
    assert _MARKER not in output.out and not output.err

    data = json.loads(output.out)
    assert data["status"] == "failed"
    assert {c["name"] for c in data["checks"] if c["status"] == "fail"} == {
        "mcp",
        "pydantic",
        "packaging",
        "tomli-w",
        "Action catalog",
        "Native regex engine",
    }


@pytest.mark.parametrize("status", ["UNAVAILABLE", "TIMEOUT", "ENGINE_ERROR"])
def test_native_failure(status: str) -> None:
    """Treat an unusable installed library as a failure."""
    with patch.object(doctor, "_match", return_value=status):
        assert doctor._regex().status == "fail"


@pytest.mark.parametrize(
    ("installed", "running", "expected"),
    [("Store package", False, "pass"), (None, False, "fail"), (None, True, "inconclusive")],
)
def test_pad(installed: str | None, running: bool, expected: str) -> None:
    """Keep process presence separate from installation evidence."""
    with (
        patch.object(diagnostics, "pad_installation", return_value=installed),
        patch.object(diagnostics, "pad_running", return_value=running),
    ):
        result = doctor._pad()
        assert result.status == expected

        if installed:
            assert "closed" in result.detail


def test_desktop_checks() -> None:
    """Simulate both platforms, disabled automation and inaccessible registration."""
    full = Settings(Mode.FULL, True, None)

    with patch.object(sys, "platform", "linux"):
        assert doctor._desktop(full)[0].status == "fail"

    with (
        patch.object(sys, "platform", "win32"),
        patch.object(windows, "desktop_session", return_value=1) as session,
        patch.object(diagnostics, "uia_available", return_value=True) as uia,
        patch.object(diagnostics, "pad_installation", side_effect=PermissionError(_MARKER)) as pad,
        patch.object(windows, "_inspect") as scan,
    ):
        for mode in Mode:
            expected = "not_applicable" if mode == Mode.HEADLESS else "disabled"
            assert doctor._desktop(Settings(mode, False, None))[0].status == expected

        session.assert_not_called()
        uia.assert_not_called()
        pad.assert_not_called()

        results = doctor._desktop(full)
        assert results[-1].status == "inconclusive"
        assert all(c.status == "pass" for c in results[:-1])
        scan.assert_not_called()
        assert _MARKER not in str(results)


@pytest.mark.parametrize(
    ("package", "installed", "expected"),
    [
        ("mcp", version("mcp"), "pass"),
        ("mcp", "1.29.0", "fail"),
        ("pydantic", "2.0", "fail"),
        ("pydantic", "3.0.0", "fail"),
        ("pydantic", version("pydantic"), "pass"),
        ("mcp", _MARKER, "fail"),
    ],
)
def test_installed_requirements(package: str, installed: str, expected: str) -> None:
    """Use the installed distribution constraints even if imports would succeed."""
    actual = {r.name: r for r in map(Requirement, requires("power-automate-mcp") or [])}

    with patch.object(doctor, "version", return_value=installed):
        check = doctor._dependency(package, actual[package], _HEADLESS)

    assert check.status == expected
    assert _MARKER not in str(check)

    if installed == "1.29.0":
        assert "Incompatible" in check.detail


@pytest.mark.parametrize("package", ["comtypes", "pywin32"])
def test_conditional_dependencies(package: str) -> None:
    """Only probe matching desktop requirements when live access is enabled."""
    full = Settings(Mode.FULL, True, None)
    skipped = Requirement(f"{package}; sys_platform == 'other'")
    applicable = Requirement(f"{package}>=2; sys_platform == '{sys.platform}'")

    with patch.object(doctor, "version", return_value="1") as metadata:
        assert doctor._dependency(package, skipped, full).status == "not_applicable"
        assert doctor._dependency(package, applicable, _HEADLESS).status == "disabled"
        metadata.assert_not_called()

        assert doctor._dependency(package, applicable, full).status == "fail"
        metadata.assert_called_once_with(package)


def test_dependency_failures() -> None:
    """Distinguish a missing package, missing metadata and an import failure."""
    requirement = Requirement("mcp")

    with patch.object(doctor, "version", side_effect=PackageNotFoundError(_MARKER)):
        with patch.object(doctor, "find_spec", return_value=None):
            assert doctor._dependency("mcp", requirement, _HEADLESS).detail == "Dependency missing"

        assert (
            doctor._dependency("mcp", requirement, _HEADLESS).detail
            == "Distribution metadata missing"
        )

    with patch.object(doctor, "import_module", side_effect=ImportError(_MARKER)):
        check = doctor._dependency("mcp", requirement, _HEADLESS)
        assert check.detail == "Installed but import failed"

    for raw in (None, [], ["mcp===" + _MARKER], ["bad @@@ " + _MARKER]):
        with patch.object(doctor, "requires", return_value=raw):
            (check,) = doctor._dependencies(_HEADLESS)
            assert check.status == "fail" and _MARKER not in str(check)


@pytest.mark.parametrize("policies", [0, 1, 2])
def test_policy_inventory(policies: int) -> None:
    """Report validated counts without imposing a second emission requirement."""
    with patch.object(catalog, "load_catalog") as load:
        load.return_value.inventory.return_value = (2, 2, policies)
        definitions, variants = doctor._catalog()

    assert definitions.status == variants.status == "pass"
    assert definitions.detail == "2 definitions"
    assert variants.detail == f"2 signatures, {policies} policies, {2 - policies} descriptive only"


def test_schema_probe() -> None:
    """Verify actual registration without opening stdio or constructing a worker."""
    with (
        patch.object(server, "stdio_server") as transport,
        patch("power_automate_mcp.automation.worker.Worker") as worker,
        patch.object(server, "Server") as sdk,
    ):
        for mode in Mode:
            assert doctor._startup(mode).status == "pass"

        with patch.object(server, "_tools", return_value=[]):
            assert doctor._startup(Mode.FULL).status == "fail"

        transport.assert_not_called()
        worker.assert_not_called()
        sdk.assert_not_called()


@pytest.mark.parametrize(
    ("case", "mode", "disabled", "status", "starts"),
    [
        ("missing-designer", "headless", False, "failed", False),
        ("missing-designer", "full", True, "failed", False),
        ("invalid-designer", "read-only", False, "failed", False),
        ("invalid-designer", "headless", True, "failed", False),
        ("missing-console", "full", False, "failed", True),
        ("missing-console", "read-only", False, "warning", True),
        ("invalid-console", "full", True, "warning", True),
        ("invalid-console", "headless", False, "warning", True),
        ("invalid-console", "full", False, "failed", True),
        ("missing-optional", "full", False, "healthy", True),
        ("invalid-extra-designer", "read-only", False, "failed", True),
        ("invalid-extra-designer", "headless", False, "warning", True),
        ("invalid-extra-console", "read-only", False, "warning", True),
        ("invalid-extra-console", "full", False, "failed", True),
        ("missing-labels", "headless", False, "failed", False),
        ("mixed", "headless", False, "healthy", True),
        ("invalid-policy", "headless", False, "failed", False),
        ("missing-api", "headless", False, "failed", False),
        ("missing-parser", "headless", False, "failed", True),
    ],
)
def test_resource_startup(
    tmp_path: Path, case: str, mode: str, disabled: bool, status: str, starts: bool
) -> None:
    """Use separate interpreters and a private package copy to avoid cached resources."""
    root = tmp_path / "power_automate_mcp"
    shutil.copytree(
        Path(catalog.__file__).parent, root, ignore=shutil.ignore_patterns("__pycache__")
    )
    data = root / "data"
    locales = data / "locales"
    setup = ""

    if case == "missing-api":
        setup = "import mcp.server.stdio, mcp; del mcp.MCPError"

    elif case == "missing-parser":
        setup = "sys.modules['packaging'] = None"

    elif case == "missing-optional":
        for surface in ("designer", "console"):
            (locales / "pt-BR" / f"{surface}.json").unlink()

    elif case == "missing-labels":
        (locales / "en-US/actions/text.json").unlink()

    elif case in {"mixed", "invalid-policy"}:
        path = data / "actions/text/replace_text.json"
        record = json.loads(path.read_bytes())
        variant = record["variants"]["regex"]

        if case == "mixed":
            del variant["emission"]

        else:
            variant["emission"] = {"references": [_MARKER]}

        path.write_text(json.dumps(record), encoding="utf-8")

    else:
        language = "pt-BR" if "extra" in case else "en-US"
        path = locales / language / (case.split("-")[-1] + ".json")

        if case.startswith("missing"):
            path.unlink()

        else:
            path.write_text(json.dumps({_MARKER: []}), encoding="utf-8")

    # Isolate host-specific PAD availability from the resource and startup checks.
    script = f"""
import sys
sys.path.insert(0, sys.argv.pop(1))
{setup}
from power_automate_mcp import doctor
from power_automate_mcp.__main__ import main
from power_automate_mcp.modes import Settings
resolve = Settings.resolve
Settings.resolve = lambda modes, env: resolve(modes, env, windows=True)
doctor._desktop = lambda settings: []
doctor._launcher_checks = lambda: []
sys.exit(main())
"""
    command = [sys.executable, "-I", "-c", script, str(tmp_path), "--mode", mode]
    env = {k: v for k, v in os.environ.items() if not k.startswith("POWER_AUTOMATE_MCP_")}

    if disabled:
        env["POWER_AUTOMATE_MCP_DESKTOP"] = "disabled"

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*command, *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            input="",
            timeout=25,
        )

    report = run("doctor", "--json")
    assert report.returncode == int(status == "failed")
    assert not report.stderr and _MARKER not in report.stdout
    result = json.loads(report.stdout)
    assert result["status"] == status and result["mode"] == mode
    checks = {row["name"]: row for row in result["checks"]}

    if case == "mixed":
        actions, signatures, policies = catalog.load_catalog().inventory()
        assert checks["Action catalog"]["detail"] == f"{actions} definitions"
        assert checks["Robin policies"]["detail"] == (
            f"{signatures} signatures, {policies - 1} policies, "
            f"{signatures - policies + 1} descriptive only"
        )

    elif case == "missing-api":
        assert "API" in checks["Server startup"]["detail"]

    server_result = run()
    assert (server_result.returncode == 0) == starts
    assert not server_result.stdout


def test_operator_file(tmp_path: Path) -> None:
    """Preserve policy location in minimal exports and protect diagnostics."""
    path = tmp_path / "operator.toml"
    env = {"POWER_AUTOMATE_MCP_POLICY": str(path)}
    args = ("--mode", "headless")

    for command in ((), ("doctor", "--json"), ("export", "config")):
        result = _run(tmp_path, *args, *command, overrides=env)
        assert result.returncode and "INVALID_POLICY" in result.stdout + result.stderr
        assert path.name not in result.stdout + result.stderr

    path.write_text(f"[flows]\ndeny=['{_MARKER}']", encoding="utf-8-sig")
    report = _run(tmp_path, *args, "doctor", "--json", overrides=env)
    assert not report.returncode and _MARKER not in report.stdout
    assert path.name not in report.stdout
    export = _run(tmp_path, *args, "export", "config", overrides=env)
    assert _MARKER not in export.stdout
    assert json.loads(export.stdout)["mcpServers"]["power-automate"]["env"] == env

    path.write_bytes(b"\xff")
    failed = _run(tmp_path, *args, overrides=env)
    assert failed.returncode and "INVALID_POLICY" in failed.stderr
    assert path.name not in failed.stderr and "Traceback" not in failed.stderr


def test_invalid_policy_skips_desktop(tmp_path: Path) -> None:
    """Continue independent diagnostics without touching a live session."""
    settings = Settings(Mode.FULL, True, None, str(tmp_path / _MARKER))

    with patch.object(doctor, "_desktop") as desktop, patch.object(doctor, "_regex") as regex:
        regex.return_value = doctor.Check("Regex", "pass", "OK")
        checks = doctor.diagnose(settings)

    desktop.assert_not_called()
    regex.assert_called_once()
    assert any(check.status == "fail" and "INVALID_POLICY" in check.detail for check in checks)
    assert _MARKER not in str(checks)
