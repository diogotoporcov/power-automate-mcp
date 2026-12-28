"""Parse local commands before importing the MCP server or platform adapters."""

import argparse
import os
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from .modes import Mode, Settings

_TARGETS = {
    "claude": "mcpServers",
    "cursor": "mcpServers",
    "jetbrains": "mcpServers",
    "codex": "mcp_servers",
    "vscode": "servers",
}


def _serve(settings: Settings) -> None:
    import asyncio

    from .access import load_policy
    from .catalog import load_catalog
    from .server import serve

    policy = load_policy(settings.policy_path)
    sessions = None

    if settings.mode != Mode.HEADLESS:
        from .automation.worker import Worker
        from .sessions import Sessions

        worker = Worker(enabled=settings.desktop)
        sessions = Sessions(
            worker, policy=policy, console_scan=worker.scan, configured=settings.locale
        )

    asyncio.run(serve(load_catalog(), sessions, settings.mode))


def _parse_mode(value: str) -> str:
    if value not in Mode:
        raise argparse.ArgumentTypeError("Use full, read-only or headless.")

    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="power-automate-mcp",
        description="Start the MCP stdio server or manage local setup.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--version", action="store_true", help="Show the installed version and exit."
    )
    parser.add_argument(
        "--mode",
        choices=list(Mode),
        type=_parse_mode,
        action="append",
        help="Select the access mode (default: full on Windows, headless elsewhere).",
    )
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command")
    doctor = commands.add_parser("doctor", help="Check the installation.", allow_abbrev=False)
    doctor.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print doctor results as JSON.",
    )
    doctor.add_argument(
        "--mode",
        dest="doctor_modes",
        choices=list(Mode),
        type=_parse_mode,
        action="append",
        help="Select the mode to diagnose.",
    )
    commands.add_parser("where", help="Print the installed launcher path.", allow_abbrev=False)
    commands.add_parser(
        "ensurepath", help="Add the launcher to your user PATH.", allow_abbrev=False
    )
    export = commands.add_parser(
        "export", help="Print local client configuration.", allow_abbrev=False
    )
    exports = export.add_subparsers(dest="export_command", required=True)
    config = exports.add_parser(
        "config",
        help="Print stdio configuration.",
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "default   JSON mcpServers (including VS Code Copilot .mcp.json)\n"
            "claude    claude_desktop_config.json or Claude Code .mcp.json\n"
            "cursor    Cursor mcp.json\n"
            "jetbrains JetBrains Air in IDEs mcp.json\n"
            "codex     Codex config.toml\n"
            "vscode    editor-managed .vscode/mcp.json (servers)"
        ),
    )
    config.add_argument("--for", dest="target", choices=_TARGETS, help="Use the client's format.")
    config.add_argument("--all", action="store_true", help="Include applicable optional settings.")
    config.add_argument(
        "--output", type=Path, metavar="PATH", help="Write to a new file instead of stdout."
    )
    return parser


def _setup_command(args: argparse.Namespace, settings: Settings | None = None) -> None:
    from .installation import InstallationError, resolve_executable

    try:
        if args.command == "where":
            sys.stdout.buffer.write(f"{resolve_executable()}\n".encode())

        elif args.command == "ensurepath":
            from .path_setup import ensure_path

            print(ensure_path(resolve_executable()))

        else:
            from .config_export import ConfigFormat, export_config, write_config

            assert settings is not None
            target = ConfigFormat(_TARGETS.get(args.target, "mcpServers"))
            content = export_config(settings, target, complete=args.all).encode()

            if args.output is None:
                sys.stdout.buffer.write(content)

            else:
                write_config(args.output, content)

    except ImportError:
        raise InstallationError("Local setup dependencies are unavailable. Run 'doctor'.") from None

    except (OSError, UnicodeError):
        raise InstallationError(
            "Local setup failed. Check permissions or use the launcher's absolute path."
        ) from None


def main() -> int:
    """Run local setup or start one stdio connection."""
    parser = _parser()
    args = parser.parse_args()

    if args.version:
        if args.command or args.mode or args.json:
            parser.error("--version must be used alone.")

        try:
            print(parser.prog, version(parser.prog))

        except PackageNotFoundError:
            parser.exit(1, "Package metadata missing. Reinstall the wheel.\n")

        return 0

    if args.json and args.command != "doctor":
        parser.error("--json requires doctor.")

    if args.command in {"where", "ensurepath"}:
        from .installation import InstallationError

        if args.mode:
            parser.error("--mode requires server startup, doctor or export config.")

        try:
            _setup_command(args)

        except InstallationError as error:
            parser.exit(1, f"Error: {error}\n")

        return 0

    try:
        modes = (args.mode or []) + (getattr(args, "doctor_modes", None) or [])
        settings = Settings.resolve(modes, os.environ)

    except ValueError as error:
        parser.error(str(error))

    if args.command == "doctor":
        from .doctor import doctor

        return doctor(settings, args.json)

    from .access import InvalidPolicy

    try:
        if args.command == "export":
            from .installation import InstallationError

            try:
                _setup_command(args, settings)

            except InstallationError as error:
                parser.exit(1, f"Error: {error}\n")

        else:
            _serve(settings)

    except InvalidPolicy as error:
        parser.error(str(error))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
