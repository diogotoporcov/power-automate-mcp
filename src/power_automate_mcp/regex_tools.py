"""Strict .NET regex contracts and one isolated Python runtime per connection."""

import asyncio
import subprocess
import sys
from typing import Final, Literal

from pydantic import Field, model_validator

from .models import Contract

_MAX_PATTERN: Final[int] = 2048
_MAX_REPLACEMENT: Final[int] = 512
_DEFAULT_TIMEOUT_MS: Final[int] = 250
_MAX_TIMEOUT_MS: Final[int] = 1000
_MAX_TEXT: Final[int] = 32768
_MAX_RESULTS: Final[int] = 256
_DEADLINE_S: Final[int] = 5
_MAX_REPLY_BYTES: Final[int] = 512 * 1024


class Validate(Contract):
    """Validate a .NET pattern without a Designer or input text."""

    pattern: str = Field(max_length=_MAX_PATTERN, description="Unmodified .NET regular expression.")
    ignore_case: bool = Field(False, description="Initial IgnoreCase. Inline i can override it.")
    multiline: bool = Field(False, description="Enable line anchors (m).")
    singleline: bool = Field(False, description="Allow dot to match LF (s).")
    explicit_capture: bool = Field(False, description="Capture only explicitly named groups (n).")
    ignore_pattern_whitespace: bool = Field(False, description="Enable free-spacing mode (x).")
    culture_invariant: bool = Field(False, description="Use invariant culture for comparisons.")


class Match(Validate):
    """Find .NET matches without a Designer. Positions use UTF-16 code units."""

    text: str = Field(max_length=_MAX_TEXT, description="Input text, including any line endings.")
    start_at: int = Field(0, ge=0, le=2 * _MAX_TEXT, description="Zero-based UTF-16 start offset.")
    limit: int = Field(
        100, ge=1, le=_MAX_RESULTS, description="Maximum operations. Use 1 for first."
    )
    timeout_ms: int = Field(
        _DEFAULT_TIMEOUT_MS,
        ge=1,
        le=_MAX_TIMEOUT_MS,
        description="Native timeout per search in ms.",
    )

    @model_validator(mode="after")
    def check_offset(self) -> "Match":
        """Accept the end boundary and offsets within a surrogate pair."""
        if self.start_at > len(self.text.encode("utf-16-le")) // 2:
            raise ValueError("Offset beyond input")

        return self


class Replace(Match):
    """Preview .NET replacement with optional PAD escapes and no Designer."""

    replacement: str = Field(
        max_length=_MAX_REPLACEMENT, description="Native substitution such as $1 or ${id}."
    )
    activate_escape_sequences: bool = Field(
        False,
        description="Process PAD replacement escapes before expanding .NET group references.",
    )


class GroupInfo(Contract):
    """Identify a numbered or named group, excluding the whole match."""

    number: int
    name: str


class Capture(Contract):
    """Preserve native code-unit coordinates."""

    value: str
    index: int
    length: int


class Group(GroupInfo, Capture):
    """Include nonparticipating groups and repeated captures."""

    success: bool
    captures: list[Capture]


class Hit(Capture):
    """Describe a whole match and its subgroups."""

    groups: list[Group]


class Diagnostic(Contract):
    """Report native parse details or a fixed operational failure."""

    type: str
    message: str
    position: int | None = None
    code: str | None = None


class Result(Contract):
    """Keep syntax, execution and availability independent."""

    engine: Literal["dotnet"] = Field("dotnet", description="Requested regex engine.")
    status: Literal[
        "OK",
        "INVALID_PATTERN",
        "INVALID_REPLACEMENT",
        "UNAVAILABLE",
        "TIMEOUT",
        "LIMIT",
        "INVALID_UNICODE",
        "ENGINE_ERROR",
    ] = Field(description="Operation outcome.")
    valid: bool | None = Field(None, description="Pattern validity when known.")
    error: Diagnostic | None = Field(None, description="Diagnostic on failure.")
    groups: list[GroupInfo] | None = Field(None, description="Declared groups on validation.")
    matched: bool | None = Field(None, description="Whether execution found any match.")
    match_count: int | None = Field(None, description="Number of returned matches.")
    matches: list[Hit] | None = Field(None, description="Matches in native order.")
    limit_reached: bool | None = Field(
        None, description="Stopped at limit without probing further."
    )
    replacement_count: int | None = Field(None, description="Number of substitutions performed.")
    result: str | None = Field(None, description="Entire text after the requested substitutions.")


TOOLS: Final[dict[str, type[Validate]]] = {
    "desktop_regex_validate": Validate,
    "desktop_regex_match": Match,
    "desktop_regex_replace": Replace,
}


class Runtime:
    """Serialize requests and retire a blocked or interrupted native regex worker."""

    def __init__(self) -> None:
        """Delay startup until the first validated request."""
        self._lock = asyncio.Lock()
        self._process: asyncio.subprocess.Process | None = None

    async def close(self) -> None:
        """Reap the private interpreter, including after cancellation."""
        process, self._process = self._process, None

        if process is not None:
            if process.returncode is None:
                try:
                    process.kill()

                except ProcessLookupError:
                    pass

            await process.wait()

    async def _exchange(self, name: str, request: Validate, deadline: float) -> Result:
        if self._process is None:
            from .installation import isolated_module_args, worker_environment

            creationflags = 0

            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NO_WINDOW

            self._process = await asyncio.create_subprocess_exec(
                sys.executable,
                *isolated_module_args("power_automate_mcp.regex_engine"),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=worker_environment(),
                limit=_MAX_REPLY_BYTES,
                creationflags=creationflags,
            )

        process = self._process
        assert process.stdin and process.stdout
        payload = name.encode() + b" " + request.model_dump_json().encode() + b"\n"

        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError

        process.stdin.write(payload)
        await process.stdin.drain()
        line = await process.stdout.readline()

        return Result.model_validate_json(line)

    async def run(self, name: str, request: Validate) -> Result:
        """Bound queueing, initialization, execution and result conversion together."""
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + _DEADLINE_S

            async with asyncio.timeout_at(deadline), self._lock:
                try:
                    if loop.time() >= deadline:
                        raise TimeoutError

                    result = await self._exchange(name, request, deadline)

                    if loop.time() >= deadline:
                        raise TimeoutError

                    return result

                except BaseException:
                    await self.close()
                    raise

        except TimeoutError:
            return Result(
                status="TIMEOUT",
                error=Diagnostic(type="Deadline", message="Total regex deadline exceeded."),
            )

        except (OSError, ValueError):
            return Result(
                status="ENGINE_ERROR",
                error=Diagnostic(type="HostError", message="Regex host failed."),
            )
