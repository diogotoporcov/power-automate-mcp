"""Contain a synchronous MTA scan in a short-lived, non-interactive child."""

import asyncio
import sys
from contextlib import suppress

from .sessions import Scan


class Worker:
    """One private pipe per scan. Only the parent can change session state."""

    def __init__(self, *, enabled: bool = True) -> None:
        """Allow hosts to disable live access without affecting the catalog."""
        self.enabled = enabled

    async def scan(self) -> Scan:
        """Return typed data only and terminate our helper on cancellation."""
        if not self.enabled:
            return Scan(failure="AUTOMATION_DISABLED")

        if sys.platform != "win32":
            return Scan(failure="UNSUPPORTED_PLATFORM")

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            "power_automate_mcp.windows",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=0x08000000,
        )

        try:
            output, _ = await process.communicate()
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()

                with suppress(TimeoutError):
                    await asyncio.wait_for(process.wait(), timeout=1)

        if process.returncode:
            return Scan(failure="AUTOMATION_UNAVAILABLE")

        return Scan.model_validate_json(output)
