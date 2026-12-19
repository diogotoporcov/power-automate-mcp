"""Start the installed stdio server."""

import asyncio
import os

from .automation.worker import Worker
from .catalog import load_catalog
from .server import serve
from .sessions import Sessions


def main() -> None:
    """Load packaged data once and run the asynchronous transport."""
    worker = Worker(enabled=os.getenv("POWER_AUTOMATE_MCP_DESKTOP") != "disabled")
    sessions = Sessions(
        worker, console_scan=worker.scan, configured=os.getenv("POWER_AUTOMATE_MCP_LOCALE")
    )

    asyncio.run(serve(load_catalog(), sessions))


if __name__ == "__main__":
    main()
