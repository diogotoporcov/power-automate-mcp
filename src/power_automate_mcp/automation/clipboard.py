"""Copy once and restore supported clipboard data under Windows ownership checks."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import import_module
from time import monotonic, sleep
from typing import Final

from ..explore import Result
from .panels import Refused, require

_TIMEOUT_S: Final = 1.5
_POLL_S: Final = 0.02


class Clipboard:
    """Keep clipboard bytes only for the duration of a copy transaction."""

    def __init__(self, pid: int) -> None:
        """Resolve Windows APIs only in the isolated worker."""
        self.pid = pid
        self.ct = import_module("ctypes")
        self.kernel = self.ct.windll.kernel32
        self.kernel.GlobalAlloc.restype = self.ct.c_void_p
        self.kernel.GlobalLock.restype = self.ct.c_void_p
        self.owner = self.ct.windll.user32.GetClipboardOwner
        self.owner.restype = self.ct.c_void_p
        self.handles: dict[int, int] = {}
        self.cb = import_module("win32clipboard")
        self.gui = import_module("win32gui")
        self.proc = import_module("win32process")
        self.safe = {
            self.cb.CF_UNICODETEXT,
            self.cb.CF_TEXT,
            self.cb.CF_OEMTEXT,
            self.cb.CF_LOCALE,
            self.cb.CF_DIB,
            self.cb.CF_DIBV5,
            *(
                self.cb.RegisterClipboardFormat(name)
                for name in (
                    "UniformResourceLocator",
                    "UniformResourceLocatorW",
                    "PNG",
                    "HTML Format",
                    "Rich Text Format",
                    "CanIncludeInClipboardHistory",
                    "CanUploadToCloudClipboard",
                )
            ),
        }

    @contextmanager
    def _lock(self) -> Iterator[None]:
        deadline = monotonic() + _TIMEOUT_S

        while True:
            try:
                self.cb.OpenClipboard(self.handle)
                break

            except self.cb.error:
                require(monotonic() < deadline, "CLIPBOARD_BUSY")
                sleep(_POLL_S)

        try:
            yield

        finally:
            self.cb.CloseClipboard()

    def _mark(self) -> tuple[int, int]:
        return self.cb.GetClipboardSequenceNumber(), self.owner() or 0

    def _snapshot(self) -> dict[int, bytes]:
        data = {}
        key = 0

        while key := self.cb.EnumClipboardFormats(key):
            if key in self.safe:
                data[key] = self.cb.GetGlobalMemory(self.cb.GetClipboardDataHandle(key))

        return data

    def _backup(self, prior: dict[int, bytes]) -> None:
        if not prior:
            return

        movable = import_module("win32con").GMEM_MOVEABLE

        for key, data in prior.items():
            handle = self.kernel.GlobalAlloc(movable, self.ct.c_size_t(len(data)))
            require(handle, "BACKUP_FAILED")
            self.handles[key] = handle
            pointer = self.kernel.GlobalLock(self.ct.c_void_p(handle))
            require(pointer, "BACKUP_FAILED")

            try:
                self.ct.memmove(pointer, data, len(data))

            finally:
                self.kernel.GlobalUnlock(self.ct.c_void_p(handle))

    def _restore(self, mark: tuple[int, int], prior: dict[int, bytes], complete: bool) -> str:
        with self._lock():
            if self._mark() != mark:
                return "external"

            if not prior and not complete:
                return "partial"

            self.cb.EmptyClipboard()

            for key in prior:
                self.cb.SetClipboardData(key, self.handles[key])
                del self.handles[key]

        with self._lock():
            if self._mark()[1] != self.handle:
                return "external"

            if self._snapshot() != prior:
                return "failed"

        return "restored" if complete else "partial"

    def unchanged(self) -> None:
        """Check the generation again at the final input boundary."""
        require(self.before == self._mark(), "CLIPBOARD_CHANGED")

    def copy(
        self, prepare: Callable[[], Callable[[], object]], confirm: Callable[[str], None]
    ) -> Result:
        """Require a new stable PAD-owned Unicode generation, even for identical text."""
        self.handle = self.gui.CreateWindow("STATIC", "", 0, 0, 0, 0, 0, 0, 0, 0, None)

        try:
            return self._transaction(prepare, confirm)

        finally:
            for handle in self.handles.values():
                self.kernel.GlobalFree(self.ct.c_void_p(handle))

            self.handles.clear()
            self.gui.DestroyWindow(self.handle)

    def _transaction(
        self, prepare: Callable[[], Callable[[], object]], confirm: Callable[[str], None]
    ) -> Result:
        with self._lock():
            before = self._mark()
            prior = self._snapshot()
            complete = len(prior) == self.cb.CountClipboardFormats()
            require(before == self._mark(), "CLIPBOARD_CHANGED")

        self._backup(prior)
        action = prepare()
        self.before = before
        require(before == self._mark(), "CLIPBOARD_CHANGED")

        try:
            action()

        except Refused:
            raise

        except Exception:
            # A provider may have accepted Copy before reporting failure.
            pass

        deadline = monotonic() + _TIMEOUT_S

        while self._mark()[0] == before[0]:
            if monotonic() >= deadline:
                return Result(status="COPY_TIMEOUT", clipboard="unknown")

            sleep(_POLL_S)

        sleep(_POLL_S)
        mark = self._mark()

        if not mark[1] or self.proc.GetWindowThreadProcessId(mark[1])[1] != self.pid:
            return Result(status="CLIPBOARD_CHANGED", clipboard="external")

        result = Result(status="COPY_UNCONFIRMED")
        restoration = "failed"

        try:
            with self._lock():
                require(mark == self._mark(), "CLIPBOARD_CHANGED")
                require(
                    self.cb.IsClipboardFormatAvailable(self.cb.CF_UNICODETEXT), "FORMAT_UNAVAILABLE"
                )
                text = self.cb.GetClipboardData(self.cb.CF_UNICODETEXT)
                require(isinstance(text, str) and text and mark == self._mark(), "COPY_UNCONFIRMED")

            confirm(text)
            require(mark == self._mark(), "CLIPBOARD_CHANGED")
            result = Result(status="copied", robin=text)

        except Refused as error:
            result = Result(status=str(error))

        except Exception:
            result = Result(status="COPY_UNCONFIRMED")

        finally:
            try:
                restoration = self._restore(mark, prior, complete)

            except Exception:
                restoration = "failed"

        if restoration == "external":
            result = Result(status="CLIPBOARD_CHANGED")

        return result.model_copy(update={"clipboard": restoration})

    def generation(self) -> tuple[int, int]:
        """Return generation and owner without reading user content."""
        return self._mark()

    def copied(self, before: tuple[int, int], name: str) -> tuple[int, int]:
        """Confirm a stable, complete PAD definition without restoring explicit Copy."""
        from ..robin import definition_matches

        self.handle = 0
        deadline = monotonic() + _TIMEOUT_S

        while self._mark()[0] == before[0]:
            require(monotonic() < deadline, "COPY_TIMEOUT")
            sleep(_POLL_S)

        with self._lock():
            mark = self._mark()
            require(
                mark[1] and self.proc.GetWindowThreadProcessId(mark[1])[1] == self.pid,
                "CLIPBOARD_CHANGED",
            )
            require(
                self.cb.IsClipboardFormatAvailable(self.cb.CF_UNICODETEXT), "FORMAT_UNAVAILABLE"
            )
            text = self.cb.GetClipboardData(self.cb.CF_UNICODETEXT)
            require(isinstance(text, str) and definition_matches(text, name), "COPY_UNCONFIRMED")
            require(mark == self._mark(), "CLIPBOARD_CHANGED")

        return mark
