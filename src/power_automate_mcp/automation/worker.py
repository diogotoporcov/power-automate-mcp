"""Own one lazy, serialized Windows helper and a bounded private binary pipe."""

import asyncio
import subprocess
import sys
from contextlib import suppress
from importlib import import_module
from struct import Struct
from typing import Final

from pydantic import Field

from .. import deadlines
from ..console import Job
from ..models import Contract
from ..sessions import Navigation, Scan

_CHILD_EXIT_TIMEOUT_S: Final[float] = 1.0
_CLEANUP_TIMEOUT_S: Final[float] = 2.5
_MAX_FRAME_BYTES: Final[int] = 16 * 1024 * 1024
_LENGTH: Final[Struct] = Struct("!I")


class Correlation(Contract):
    """Identify exactly one exchange on one generation of the pipe."""

    generation: int = Field(ge=1)
    sequence: int = Field(ge=1)


class Request(Correlation):
    """Use null only for discovery."""

    command: Navigation | Job | None
    expires_at: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class Response(Correlation):
    """Only a matching response can publish observations."""

    scan: Scan

    def checked(self, request: Request) -> Scan:
        """Reject unexpected routes even when the payload is individually well typed."""
        if self.generation != request.generation or self.sequence != request.sequence:
            raise ValueError("Uncorrelated response")

        command = request.command
        scan = self.scan
        routes = {
            key
            for key in (
                "console",
                "debug",
                "execution",
                "lifecycle",
                "update",
                "canvas",
                "exploration",
                "outcome",
            )
            if getattr(scan, key) is not None
        }
        expected: set[str] = set()

        if not scan.failure:
            if isinstance(command, Job):
                expected = {"console"}

            elif command is not None and not command.inspect:
                if command.debug:
                    expected = {"debug"}

                elif command.execution:
                    expected = {"execution"}

                elif command.lifecycle:
                    expected = {"lifecycle"}

                elif command.exploration:
                    expected = {"exploration"}

                elif command.canvas:
                    expected = {"canvas"}

                elif command.update:
                    expected = {"update"}

                else:
                    expected = {"outcome"}

        if routes != expected or (scan.windows and (scan.failure or expected - {"console"})):
            raise ValueError("Unexpected worker route")

        if isinstance(command, Job) and not scan.matches_console(command):
            raise ValueError("Unexpected Console response")

        if isinstance(command, Navigation) and command.debug and scan.debug:
            if not scan.debug.compatible(command.debug):
                raise ValueError("Unexpected debugging response")

        if isinstance(command, Navigation) and command.execution and scan.execution:
            if not scan.execution.compatible(command.execution):
                raise ValueError("Unexpected execution response")

        if isinstance(command, Navigation) and command.lifecycle and scan.lifecycle:
            if not scan.lifecycle.compatible(command.lifecycle):
                raise ValueError("Unexpected lifecycle response")

        if isinstance(command, Navigation) and command.exploration and scan.exploration:
            if not scan.exploration.compatible(command.exploration):
                raise ValueError("Unexpected exploration response")

        return scan


def frame(message: Request | Response) -> bytes:
    """Encode a bounded UTF-8 frame without changing nested omission semantics."""
    partial = (
        isinstance(message, Request)
        and isinstance(message.command, Navigation)
        and message.command.update is not None
    )
    data = message.model_dump_json(exclude_unset=partial).encode()

    if len(data) > _MAX_FRAME_BYTES:
        raise ValueError("Private message too large")

    return _LENGTH.pack(len(data)) + data


def _length(header: bytes) -> int:
    size = int(_LENGTH.unpack(header)[0])

    if not 0 < size <= _MAX_FRAME_BYTES:
        raise ValueError("Invalid frame size")

    return size


def receive() -> Request | None:
    """Read one complete request or clean EOF on the worker thread."""
    header = sys.stdin.buffer.read(_LENGTH.size)

    if not header:
        return None

    size = _length(header)
    data = sys.stdin.buffer.read(size)

    if len(data) != size:
        raise EOFError

    return Request.model_validate_json(data)


def cancellation_name(pid: int) -> str:
    """Name a worker-local Windows cancellation event for its lifetime."""
    return f"Local\\PowerAutomateMcpCancel-{pid}"


async def _read(stream: asyncio.StreamReader) -> bytes:
    header = await stream.readexactly(_LENGTH.size)
    return await stream.readexactly(_length(header))


class _Expired(Exception):
    """The pipe has not been touched."""


async def _exchange(process: asyncio.subprocess.Process, payload: bytes) -> bytes:
    assert process.stdin and process.stdout
    task = asyncio.current_task()

    if task and task.cancelling():
        raise _Expired

    deadline = deadlines.current.get()

    if deadlines.expired():
        raise _Expired

    if deadline:
        deadline.undispatched = False

    process.stdin.write(payload)
    communication = asyncio.create_task(_read(process.stdout))

    try:
        await process.stdin.drain()
        return await asyncio.shield(communication)

    except asyncio.CancelledError:
        # Allow bounded cleanup before retiring this entire generation.
        with suppress(Exception):
            events = import_module("win32event")
            con = import_module("win32con")
            event = events.OpenEvent(con.EVENT_MODIFY_STATE, False, cancellation_name(process.pid))

            try:
                events.SetEvent(event)
                await asyncio.wait_for(asyncio.shield(communication), timeout=_CLEANUP_TIMEOUT_S)

            finally:
                event.Close()

        raise

    finally:
        if not communication.done():
            communication.cancel()

        with suppress(Exception, asyncio.CancelledError):
            await communication


class Worker:
    """Serialize requests and retire a compromised generation without replaying effects."""

    def __init__(self, *, enabled: bool = True) -> None:
        """Allocate no native resources until the first Windows operation."""
        self.enabled = enabled
        self._closed = False
        self._lock = asyncio.Lock()
        self._process: asyncio.subprocess.Process | None = None
        self.generation = 0
        self._sequence = 0

    async def _start(self) -> asyncio.subprocess.Process:
        if self._process is not None and self._process.returncode is None:
            return self._process

        from ..installation import isolated_module_args, worker_environment

        await self._stop()
        self.generation += 1
        self._sequence = 0
        # Bypass the Windows venv redirector so kill and cancellation address the MTA host.
        executable = getattr(sys, "_base_executable", None) or sys.executable
        environment = worker_environment()
        if executable != sys.executable:
            environment["__PYVENV_LAUNCHER__"] = sys.executable

        creationflags = 0

        if sys.platform == "win32":
            creationflags = subprocess.CREATE_NO_WINDOW

        self._process = await asyncio.create_subprocess_exec(
            executable,
            *isolated_module_args("power_automate_mcp.automation.windows"),
            env=environment,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=creationflags,
        )

        return self._process

    async def _stop(self, *, graceful: bool = False) -> None:
        process = self._process

        if not process:
            return

        if process.stdin:
            with suppress(OSError):
                process.stdin.close()

        if graceful and process.returncode is None:
            with suppress(TimeoutError):
                await asyncio.wait_for(process.wait(), timeout=_CHILD_EXIT_TIMEOUT_S)

        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()

            # Resume a paused reader after killing a child in the middle of a large frame.
            if isinstance(process.stdout, asyncio.StreamReader):
                with suppress(TimeoutError, OSError):
                    await asyncio.wait_for(process.stdout.read(), timeout=_CHILD_EXIT_TIMEOUT_S)

            await asyncio.wait_for(process.wait(), timeout=_CHILD_EXIT_TIMEOUT_S)

        self._process = None

    async def scan(self, request: Navigation | Job | None = None) -> Scan:
        """Perform one request. Never resubmit after a broken pipe or cancellation."""
        if not self.enabled:
            return Scan(failure="AUTOMATION_DISABLED")

        if sys.platform != "win32":
            return Scan(failure="UNSUPPORTED_PLATFORM")

        deadline = deadlines.current.get()

        if deadline:
            deadline.undispatched = True

        async with self._lock:
            if deadlines.expired():
                return Scan(failure="AUTOMATION_TIMEOUT")

            if self._closed:
                return Scan(failure="AUTOMATION_UNAVAILABLE")

            try:
                process = await self._start()

                if deadlines.expired():
                    return Scan(failure="AUTOMATION_TIMEOUT")

                message = Request(
                    generation=self.generation,
                    sequence=self._sequence + 1,
                    command=request,
                    expires_at=deadline.expires_at if deadline else None,
                )
                output = await _exchange(process, frame(message))
                result = Response.model_validate_json(output).checked(message)
                self._sequence = message.sequence

                # The child reserves this failure for rejection before native work.
                if deadline and result.failure == "AUTOMATION_TIMEOUT":
                    deadline.undispatched = True

                return result

            except _Expired:
                return Scan(failure="AUTOMATION_TIMEOUT")

            except asyncio.CancelledError:
                await self._stop()
                raise

            except Exception:
                await self._stop()
                return Scan(failure="AUTOMATION_FAILED")

    async def close(self) -> None:
        """Send EOF and reap the child, even if its COM shutdown stalls."""
        self._closed = True

        async with self._lock:
            await self._stop(graceful=True)
