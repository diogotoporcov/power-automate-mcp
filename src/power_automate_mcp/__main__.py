"""Start the installed stdio server."""

import asyncio

from .catalog import load_catalog
from .server import serve


def main() -> None:
    """Load packaged data once and run the asynchronous transport."""
    asyncio.run(serve(load_catalog()))


if __name__ == "__main__":
    main()
