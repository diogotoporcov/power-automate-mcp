"""Load the wheel library in a disposable process without installing the package."""

import ctypes
import sys
from pathlib import Path


def check_abi(path: Path) -> None:
    """Require both native exports and the supported cdecl ABI version."""
    library = ctypes.CDLL(str(path))
    _ = library.pad_regex_run
    abi = library.pad_regex_abi
    abi.argtypes = []
    abi.restype = ctypes.c_int32

    if abi() != 1:
        raise ValueError("Unexpected ABI")


if __name__ == "__main__":
    check_abi(Path(sys.argv[1]))
