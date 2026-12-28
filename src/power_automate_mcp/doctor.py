"""Report bounded installation checks using only safe, locally derived details."""

import asyncio
import json
import platform
import struct
import sys
import sysconfig
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict, dataclass
from importlib import import_module
from importlib.metadata import PackageNotFoundError, requires, version
from importlib.util import find_spec
from io import StringIO
from typing import TYPE_CHECKING, Final, Literal

from .modes import Mode, Settings

if TYPE_CHECKING:
    from packaging.requirements import Requirement

_PACKAGE: Final[str] = "power-automate-mcp"
_MODULES: Final[dict[str, tuple[str, ...]]] = {
    "packaging": ("packaging.requirements", "packaging.version"),
    "mcp": ("mcp", "mcp.server.stdio"),
    "pydantic": ("pydantic",),
    "tomli-w": ("tomli_w",),
    "comtypes": ("comtypes", "comtypes.typeinfo"),
    "pywin32": (
        "win32api",
        "win32con",
        "win32gui",
        "win32process",
        "win32ts",
        "win32service",
        "win32event",
        "winerror",
        "win32file",
        "win32clipboard",
    ),
}
_REINSTALL: Final[str] = "Reinstall the matching x64 wheel and its dependencies."
_DESKTOP: Final[str] = "Use an interactive Windows desktop or select --mode headless."
type Status = Literal[
    "pass", "fail", "info", "warning", "disabled", "not_applicable", "inconclusive"
]


@dataclass(frozen=True)
class Check:
    """One stable diagnostic name, outcome and optional recovery step."""

    name: str
    status: Status
    detail: str
    remedy: str | None = None


def _missing(package: str) -> Check:
    module = _MODULES[package][0].split(".")[0]

    try:
        present = find_spec(module) is not None

    except Exception:
        return Check(package, "fail", "Module discovery failed", _REINSTALL)

    detail = "Distribution metadata missing" if present else "Dependency missing"
    return Check(package, "fail", detail, _REINSTALL)


def _dependency(package: str, requirement: "Requirement", settings: Settings) -> Check:
    from packaging.version import Version

    if requirement.marker and not requirement.marker.evaluate():
        return Check(package, "not_applicable", "Environment marker does not match")

    if package in {"comtypes", "pywin32"} and not settings.desktop:
        return Check(package, "disabled", "Desktop disabled")

    try:
        installed = Version(version(package))

    except PackageNotFoundError:
        return _missing(package)

    except Exception:
        return Check(package, "fail", "Invalid version metadata", _REINSTALL)

    if installed not in requirement.specifier:
        return Check(package, "fail", f"Incompatible version {installed.public}", _REINSTALL)

    try:
        for module in _MODULES[package]:
            import_module(module)

    except Exception:
        return Check(package, "fail", "Installed but import failed", _REINSTALL)

    return Check(package, "pass", f"{installed.public} compatible and importable")


def _dependencies(settings: Settings) -> list[Check]:
    # Keep the CLI and JSON report available even if the requirement parser itself is broken.
    try:
        from packaging.requirements import Requirement
        from packaging.utils import canonicalize_name

    except Exception:
        try:
            version("packaging")

        except PackageNotFoundError:
            return [_missing("packaging")]

        except Exception:
            return [Check("packaging", "fail", "Invalid version metadata", _REINSTALL)]

        return [Check("packaging", "fail", "Installed but import failed", _REINSTALL)]

    try:
        checks = []
        seen = set()

        for raw in requires(_PACKAGE) or ():
            requirement = Requirement(raw)
            name = canonicalize_name(requirement.name)

            if name not in _MODULES:
                raise ValueError

            seen.add(name)
            checks.append(_dependency(name, requirement, settings))

        if seen != _MODULES.keys():
            raise ValueError

    except Exception:
        return [Check("Dependencies", "fail", "Invalid or incomplete Requires-Dist", _REINSTALL)]

    return checks


def _startup(mode: Mode) -> Check:
    # Resolve the server's actual SDK imports and schemas without opening a transport.
    try:
        from .server import serve, tool_list

        if not callable(serve):
            raise ImportError

        if mode != Mode.HEADLESS:
            from .automation.worker import Worker

            if not callable(Worker):
                raise ImportError

        tools = tool_list(mode)

    except ImportError:
        return Check(
            "Server startup", "fail", "Essential server import or API unavailable", _REINSTALL
        )

    except Exception:
        return Check(
            "Server startup",
            "fail",
            "Required API, resource or tool schema unavailable",
            _REINSTALL,
        )

    return Check("Server startup", "pass", f"Imports and {len(tools)} tool schemas ready")


def _catalog() -> list[Check]:
    try:
        from .catalog import load_catalog

        actions, signatures, policies = load_catalog().inventory()

    except Exception:
        return [
            Check("Action catalog", "fail", "Missing or invalid resources", _REINSTALL),
            Check("Robin policies", "inconclusive", "Catalog unavailable"),
        ]

    return [
        Check("Action catalog", "pass", f"{actions} definitions"),
        Check(
            "Robin policies",
            "pass",
            f"{signatures} signatures, {policies} policies, "
            f"{signatures - policies} descriptive only",
        ),
    ]


def _languages(settings: Settings) -> list[Check]:
    preference = settings.locale or "Automatic"
    checks = [Check("Locale preference", "info", preference + " (Designer language unverified)")]

    try:
        from .designer import designer_labels, designers
        from .resources import ENGLISH_LOCALE

        designer_labels(ENGLISH_LOCALE)

    except Exception:
        checks.append(
            Check("Designer resources", "fail", "Cannot load canonical en-US pack", _REINSTALL)
        )
        return checks

    try:
        languages = designers().keys()
        checks.append(Check("Designer resources", "pass", ", ".join(sorted(languages))))

        if settings.locale and settings.locale not in languages:
            checks.append(
                Check(
                    "Language support",
                    "warning",
                    "No matching Designer pack",
                    "Choose an available preference or unset POWER_AUTOMATE_MCP_LOCALE.",
                )
            )

    except Exception:
        # Discovery and status load all installed packs together, even with a preference.
        checks.append(
            Check(
                "Designer resources",
                "fail" if settings.desktop else "warning",
                "Invalid additional Designer pack",
                _REINSTALL,
            )
        )

    try:
        from .automation.console import console_packs

        console = console_packs()

        if ENGLISH_LOCALE not in console:
            raise ValueError

        checks.append(Check("Console resources", "pass", ", ".join(sorted(console))))

    except Exception:
        required = settings.desktop and settings.mode == Mode.FULL
        checks.append(
            Check(
                "Console resources",
                "fail" if required else "warning",
                "Missing or invalid Console pack",
                _REINSTALL,
            )
        )

    return checks


async def _match() -> str:
    from .regex_tools import Match, Runtime

    runtime = Runtime()

    try:
        result = await runtime.run("desktop_regex_match", Match(pattern="^a$", text="a", limit=1))

    finally:
        await runtime.close()

    if result.status == "OK" and not (result.matched and result.match_count == 1):
        return "Unexpected result"

    return result.status


def _regex() -> Check:
    name = "Native regex engine"

    try:
        from .regex_engine import library_path

        library_path()
        status = asyncio.run(_match())

    except FileNotFoundError:
        return Check(name, "fail", "Library missing", _REINSTALL)

    except Exception:
        return Check(name, "fail", "Library or worker unavailable", _REINSTALL)

    if status == "UNAVAILABLE":
        return Check(name, "fail", "Library present but incompatible or unloadable", _REINSTALL)

    if status != "OK":
        return Check(name, "fail", status, _REINSTALL)

    return Check(name, "pass", "Isolated match passed")


def _pad() -> Check:
    name = "Power Automate Desktop"

    try:
        from .automation.diagnostics import pad_installation, pad_running

        installation = pad_installation()

    except Exception:
        return Check(name, "inconclusive", "Detection failed", "Check local PAD registration.")

    try:
        running = pad_running()

    except Exception:
        return Check(
            name,
            "inconclusive",
            (installation or "Unknown installation") + ", process state unknown",
            "Check local PAD processes.",
        )

    if not installation:
        if running:
            return Check(name, "inconclusive", "Process detected without a known installation")

        return Check(
            name,
            "fail",
            "Not found in supported locations",
            "Check the PAD installation or select --mode headless.",
        )

    state = "process detected" if running else "Console and Designer closed"
    return Check(name, "pass", f"{installation}, {state}")


def _desktop(settings: Settings) -> list[Check]:
    if settings.mode == Mode.HEADLESS:
        return [
            Check(name, "not_applicable", "Headless mode")
            for name in ("Desktop automation", "UI Automation", "Power Automate Desktop")
        ]

    if not settings.desktop:
        return [
            Check("Desktop automation", "disabled", "Disabled by configuration"),
            Check("UI Automation", "not_applicable", "Desktop disabled"),
            Check("Power Automate Desktop", "not_applicable", "Desktop disabled"),
        ]

    if sys.platform != "win32":
        return [Check("Desktop automation", "fail", "Requires Windows", _DESKTOP)]

    checks: list[Check] = []

    try:
        from .automation.windows import desktop_session

        interactive = desktop_session()

    except Exception:
        interactive = None

    if interactive:
        checks.append(Check("Desktop automation", "pass", "Interactive input desktop accessible"))

    else:
        checks.append(Check("Desktop automation", "fail", "Input desktop unavailable", _DESKTOP))

    try:
        from .automation.diagnostics import uia_available

        available = uia_available()

    except Exception:
        available = False

    if available:
        checks.append(Check("UI Automation", "pass", "Type library readable, session untested"))

    else:
        checks.append(
            Check(
                "UI Automation",
                "fail",
                "Type library unavailable",
                "Check comtypes and Windows UIAutomationCore.",
            )
        )

    checks.append(_pad())
    return checks


def _launcher_checks() -> list[Check]:
    from .installation import InstallationError, matches_launcher, path_launcher, resolve_executable
    from .path_setup import PathState, path_state

    where = "Run 'python -m power_automate_mcp where' for the absolute path."

    try:
        executable = resolve_executable()

    except InstallationError as error:
        return [Check("Installed launcher", "warning", str(error))]

    checks = [Check("Installed launcher", "pass", "Verified for this installation", where)]
    found = path_launcher()

    if found:
        if matches_launcher(found, executable):
            checks.append(Check("Launcher on PATH", "pass", "Matches this installation"))

        else:
            checks.append(
                Check("Launcher on PATH", "warning", "A different launcher takes precedence", where)
            )

        return checks

    state = path_state(executable, check_current=True)
    detail, remedy = {
        PathState.READY: (
            "Configured PATH has not reached this process",
            "Restart your terminal to reload the configured PATH.",
        ),
        PathState.MISSING: (
            "Dedicated launcher is missing or broken",
            "Remove any broken launcher link, then run 'python -m power_automate_mcp ensurepath'.",
        ),
        PathState.CONFLICT: (
            "Persisted PATH or dedicated launcher conflicts with this installation",
            "Resolve the launcher conflict before running ensurepath.",
        ),
        PathState.UNCONFIGURED: (
            "No managed PATH configuration detected",
            "Run 'python -m power_automate_mcp ensurepath' to set up your user PATH.",
        ),
        PathState.MANUAL: (
            "PATH setup needs manual review",
            "Check your shell startup or user PATH settings. " + where,
        ),
    }[state]
    status: Status = "info" if state in {PathState.READY, PathState.UNCONFIGURED} else "warning"
    checks.append(Check("Launcher on PATH", status, detail, remedy))
    return checks


def _policy(path: str) -> Check:
    try:
        from . import access

    except ImportError:
        return Check("Local policy", "fail", "Policy validator unavailable", _REINSTALL)

    try:
        policy = access.load_policy(path)

    except access.InvalidPolicy as error:
        return Check("Local policy", "fail", str(error))

    restricted = [key for key, enabled in policy.privacy.model_dump().items() if not enabled]
    summary = (
        f"Environments={policy.environments.active}, flows={policy.flows.active}, "
        f"restricted={', '.join(restricted) or 'none'}"
    )

    return Check("Local policy", "pass", summary)


def diagnose(settings: Settings) -> list[Check]:
    """Continue independent probes even after a broken package import."""
    checks = [Check("Operational mode", "info", settings.mode), *_launcher_checks()]
    valid_policy = True

    if settings.policy_path is not None:
        policy = _policy(settings.policy_path)
        checks.append(policy)
        valid_policy = policy.status == "pass"

    try:
        from packaging.version import Version

        release = Version(version(_PACKAGE))
        checks.append(Check("Package version", "pass", release.public))

    except ImportError:
        checks.append(Check("Package version", "inconclusive", "Version parser unavailable"))

    except Exception:
        checks.append(Check("Package version", "fail", "Metadata unavailable", _REINSTALL))

    bits = struct.calcsize("P") * 8
    target = sysconfig.get_platform()
    supported = bits == 64 and (
        target == "win-amd64" or (target == "linux-x86_64" and platform.libc_ver()[0] == "glibc")
    )
    checks.append(Check("Python", "pass", f"{platform.python_version()} ({bits}-bit)"))
    checks.append(
        Check(
            "Platform",
            "pass" if supported else "fail",
            target,
            None if supported else "Use Windows x64 or glibc Linux x64.",
        )
    )
    checks.extend(_dependencies(settings))
    checks.extend(_catalog())
    checks.extend(_languages(settings))
    checks.append(_startup(settings.mode))
    checks.append(_regex())

    if valid_policy:
        checks.extend(_desktop(settings))

    else:
        checks.append(Check("Desktop automation", "not_applicable", "Policy validation failed"))

    return checks


def doctor(settings: Settings, as_json: bool) -> int:
    """Emit one document and fail only for missing operational requirements."""
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
        checks = diagnose(settings)

    states = {item.status for item in checks}
    overall = "healthy"

    if "fail" in states:
        overall = "failed"

    elif states.intersection({"warning", "inconclusive"}):
        overall = "warning"

    if as_json:
        print(
            json.dumps(
                {
                    "format_version": 1,
                    "status": overall,
                    "mode": settings.mode,
                    "checks": [asdict(item) for item in checks],
                }
            )
        )

    else:
        print("Power Automate MCP Doctor\n")

        for item in checks:
            print(f"[{item.status.upper()}] {item.name:<26} {item.detail}")

            if item.remedy:
                print(f"  {item.remedy}")

        print(f"\nOverall status: {overall.title()}")

    return int(overall == "failed")
