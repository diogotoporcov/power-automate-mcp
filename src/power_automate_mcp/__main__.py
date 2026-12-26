"""Parse local commands before importing the MCP server or platform adapters."""

import argparse
import os
from importlib.metadata import PackageNotFoundError, version

from .modes import Mode, Settings


def _serve(settings: Settings) -> None:
    import asyncio

    from .catalog import load_catalog
    from .server import serve

    sessions = None

    if settings.mode != Mode.HEADLESS:
        from .automation.worker import Worker
        from .sessions import Sessions

        worker = Worker(enabled=settings.desktop)
        sessions = Sessions(worker, console_scan=worker.scan, configured=settings.locale)

    asyncio.run(serve(load_catalog(), sessions, settings.mode))


def _parse_mode(value: str) -> str:
    if value not in Mode:
        raise argparse.ArgumentTypeError("Use full, read-only or headless.")

    return value


def main() -> int:
    """Run a local diagnostic or start one stdio connection."""
    parser = argparse.ArgumentParser(
        prog="power-automate-mcp",
        description="Start the MCP stdio server or check the installation.",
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
    parser.add_argument("command", nargs="?", choices=["doctor"], help="Check the installation.")
    parser.add_argument("--json", action="store_true", help="Print doctor results as JSON.")
    args = parser.parse_args()

    if args.version:
        if args.command or args.mode or args.json:
            parser.error("--version must be used alone.")

        try:
            print(parser.prog, version(parser.prog))

        except PackageNotFoundError:
            parser.exit(1, "Package metadata missing. Reinstall the wheel.\n")

        return 0

    if args.json and not args.command:
        parser.error("--json requires doctor.")

    try:
        settings = Settings.resolve(args.mode or [], os.environ)

    except ValueError as error:
        parser.error(str(error))

    if args.command:
        from .doctor import doctor

        return doctor(settings, args.json)

    _serve(settings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
