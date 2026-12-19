"""Isolate synchronous MTA operations in a short-lived child."""

import asyncio
import subprocess
import sys
from contextlib import suppress
from typing import Final

from ..console import Job
from ..sessions import Navigation, Scan

_CHILD_EXIT_TIMEOUT_S: Final = 1.0


class Worker:
    """One private pipe per operation. Only the parent can change session state."""

    def __init__(self, *, enabled: bool = True) -> None:
        """Allow hosts to disable live access without affecting the catalog."""
        self.enabled = enabled

    async def scan(self, request: Navigation | Job | None = None) -> Scan:
        """Return typed data only and terminate our helper on cancellation."""
        if not self.enabled:
            return Scan(failure="AUTOMATION_DISABLED")

        if sys.platform != "win32":
            return Scan(failure="UNSUPPORTED_PLATFORM")

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            "power_automate_mcp.automation.windows",
            *(["--console"] if isinstance(request, Job) else []),
            stdin=asyncio.subprocess.PIPE if request else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

        try:
            if request:
                partial_view = isinstance(request, Navigation) and request.update is not None
                payload = request.model_dump_json(exclude_unset=partial_view).encode()
                output, _ = await process.communicate(payload)

            else:
                output, _ = await process.communicate()

        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()

                with suppress(TimeoutError):
                    await asyncio.wait_for(process.wait(), timeout=_CHILD_EXIT_TIMEOUT_S)

        if process.returncode:
            return Scan(failure="AUTOMATION_UNAVAILABLE")

        return Scan.model_validate_json(output)
