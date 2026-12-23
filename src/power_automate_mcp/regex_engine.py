"""Load the packaged Native AOT library only inside the private regex interpreter."""

import ctypes
import json
import sys
import sysconfig
from pathlib import Path
from typing import Final

from pydantic import Field

from .models import Contract
from .regex_tools import _MAX_REPLY_BYTES, TOOLS, Diagnostic, Match, Replace, Result, Validate

_ABI: Final[int] = 1
_CONTRACT_VERSION: Final[int] = 1
_BUFFER_TOO_SMALL: Final[int] = 2

# The native encoder may escape non-ASCII text. Apply the pipe budget after normalization.
_BUFFER_BYTES: Final[int] = 4 * _MAX_REPLY_BYTES


class _Reply(Contract):
    version: int = Field(ge=_CONTRACT_VERSION, le=_CONTRACT_VERSION)
    response: Result


def library_path() -> Path:
    """Verify the platform and packaged file without loading native code."""
    names = {"win-amd64": "PadRegex.dll", "linux-x86_64": "PadRegex.so"}
    name = names.get(sysconfig.get_platform())
    package = Path(__file__).resolve().parent

    if name is None or ctypes.sizeof(ctypes.c_void_p) != 8:
        raise OSError("Unsupported regex platform")

    path = (package / name).resolve(strict=True)

    if path.parent != package or path.name != name:
        raise OSError("Unexpected regex library path")

    return path


class Engine:
    """Keep a cdecl library and a caller-owned output buffer for one serial worker."""

    def __init__(self) -> None:
        """Verify the ABI before passing any pointers to the library."""
        self._library = ctypes.CDLL(str(library_path()))
        abi = self._library.pad_regex_abi
        abi.argtypes = []
        abi.restype = ctypes.c_int32

        if abi() != _ABI:
            raise OSError("Unsupported regex ABI")

        self._execute = self._library.pad_regex_run
        self._execute.argtypes = [
            ctypes.c_char_p,
            ctypes.c_int32,
            ctypes.POINTER(ctypes.c_char),
            ctypes.c_int32,
            ctypes.POINTER(ctypes.c_int32),
        ]
        self._execute.restype = ctypes.c_int32
        self._buffer = ctypes.create_string_buffer(_BUFFER_BYTES)

    def run(self, request: Validate) -> Result:
        """Exchange length-delimited JSON without retrying an expensive operation."""
        operation = "validate"

        if isinstance(request, Replace):
            operation = "replace"
        elif isinstance(request, Match):
            operation = "match"

        data = {"version": _CONTRACT_VERSION, "operation": operation, **request.model_dump()}
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()

        written = ctypes.c_int32()
        code = self._execute(
            payload, len(payload), self._buffer, _BUFFER_BYTES, ctypes.byref(written)
        )

        if code == _BUFFER_TOO_SMALL:
            return _response_limit()

        if code or not 0 < written.value <= _BUFFER_BYTES:
            raise ValueError("Native regex transport failure")

        reply = _Reply.model_validate_json(ctypes.string_at(self._buffer, written.value))
        result = reply.response
        expected_valid = result.status != "INVALID_PATTERN"

        if result.valid != expected_valid or (result.status == "OK") != (result.error is None):
            raise ValueError("Inconsistent native regex response")

        return result


def _response_limit() -> Result:
    return Result(
        status="LIMIT",
        valid=True,
        error=Diagnostic(type="ResponseLimit", message="Serialized result too large."),
    )


def main() -> None:
    """Exchange one validated JSON line at a time on private binary pipes."""
    try:
        engine = Engine()

    except (OSError, AttributeError):
        engine = None

    for line in sys.stdin.buffer:
        name, payload = line.split(b" ", 1)
        request = TOOLS[name.decode()].model_validate_json(payload)

        if engine is None:
            result = Result(
                status="UNAVAILABLE",
                error=Diagnostic(
                    type="RuntimeUnavailable",
                    message="Check the packaged regex library and its system dependencies.",
                ),
            )

        else:
            result = engine.run(request)

        reply = result.model_dump_json(exclude_none=True).encode()

        if len(reply) >= _MAX_REPLY_BYTES:
            reply = _response_limit().model_dump_json(exclude_none=True).encode()

        sys.stdout.buffer.write(reply + b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
