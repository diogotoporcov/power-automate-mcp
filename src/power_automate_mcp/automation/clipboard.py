"""Copy once and restore supported clipboard data under Windows ownership checks."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import import_module
from threading import Event, Thread
from time import monotonic, sleep
from typing import Final

from ..explore import Result
from .panels import Refused, dispatch, require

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
            self.before = self._mark()

            if self.before[1] != self.handle:
                return "external"

            if self._snapshot() != prior or self.cb.CountClipboardFormats() != len(prior):
                return "failed"

        return "restored" if complete else "partial"

    def unchanged(self) -> None:
        """Check the generation again at the final input boundary."""
        require(self.before == self._mark(), "CLIPBOARD_CHANGED")

    @contextmanager
    def owner_window(self) -> Iterator[None]:
        """Pump ownership requests independently of the worker's blocking COM calls."""
        ready = Event()
        stop = Event()
        self.handle = 0

        def pump() -> None:
            try:
                self.handle = self.gui.CreateWindow("STATIC", "", 0, 0, 0, 0, 0, 0, 0, 0, None)

            except Exception:
                return

            finally:
                ready.set()

            try:
                while not stop.wait(_POLL_S):
                    self.gui.PumpWaitingMessages()

            finally:
                self.gui.DestroyWindow(self.handle)

        thread = Thread(target=pump, name="clipboard-owner")
        thread.start()

        try:
            ready.wait()
            require(self.handle, "BACKUP_FAILED")
            yield

        finally:
            stop.set()
            thread.join()

            for handle in self.handles.values():
                self.kernel.GlobalFree(self.ct.c_void_p(handle))

            self.handles.clear()

    def backup(self) -> dict[int, bytes]:
        """Prepare every format before allowing any temporary write."""
        with self._lock():
            self.before = self._mark()

            try:
                prior = self._snapshot()

            except Exception:
                raise Refused("BACKUP_FAILED") from None

            require(len(prior) == self.cb.CountClipboardFormats(), "BACKUP_FAILED")
            self.unchanged()

        try:
            self._backup(prior)

        except Exception:
            raise Refused("BACKUP_FAILED") from None

        return prior

    @contextmanager
    def transaction(self, *, explicit: bool = False) -> Iterator[None]:
        """Track each attributable generation across an entire compound operation."""
        self.outcome = "unused"
        self.dirty = False
        self.published = False

        with self.owner_window():
            if explicit:
                self.before = self._mark()
                prior = {}

            else:
                prior = self.backup()

            try:
                yield

            finally:
                if self.dirty and not explicit and not self.published:
                    try:
                        self.outcome = self._restore(self.before, prior, True)

                    except Exception:
                        self.outcome = "failed"

                elif self.dirty and self.before != self._mark():
                    self.outcome = "external"

                elif self.dirty and self.published:
                    self.outcome = "published"

    def text(self) -> str:
        """Read only the generation already established by the transaction."""
        with self._lock():
            self.unchanged()
            require(
                self.cb.IsClipboardFormatAvailable(self.cb.CF_UNICODETEXT), "FORMAT_UNAVAILABLE"
            )
            value = self.cb.GetClipboardData(self.cb.CF_UNICODETEXT)
            require(isinstance(value, str) and value, "COPY_UNCONFIRMED")
            self.unchanged()

            return str(value)

    def put(self, text: str, *, before_write: Callable[[], object] | None = None) -> None:
        """Install plain Unicode and verify readback before releasing it to PAD."""
        wrote = False

        try:
            with self._lock():
                empty = self.cb.EmptyClipboard
                require(callable(empty), "CLIPBOARD_WRITE_FAILED")
                self.unchanged()

                if before_write:
                    before_write()

                empty()
                self.dirty = wrote = True
                self.cb.SetClipboardText(text, self.cb.CF_UNICODETEXT)

        except self.cb.error:
            raise Refused("CLIPBOARD_WRITE_FAILED") from None

        finally:
            # Windows may synthesize additional formats when the writer closes.
            if wrote:
                published = self._mark()

                if published[1] == self.handle:
                    self.before = published

        require(published[1] == self.handle, "CLIPBOARD_CHANGED")
        require(self.text() == text, "CLIPBOARD_WRITE_FAILED")

    def capture(self, action: Callable[[], object]) -> str:
        """Wait for a fresh Designer generation after a single Copy."""
        self.unchanged()

        action()

        deadline = monotonic() + _TIMEOUT_S

        while self._mark()[0] == self.before[0]:
            if monotonic() >= deadline:
                self.outcome = "unknown"
                raise Refused("COPY_TIMEOUT")

            sleep(_POLL_S)

        sleep(_POLL_S)
        mark = self._mark()

        if not mark[1] or self.proc.GetWindowThreadProcessId(mark[1])[1] != self.pid:
            self.outcome = "external"
            raise Refused("CLIPBOARD_CHANGED")

        self.before = mark
        self.dirty = True
        self.outcome = "unknown"

        return self.text()

    def copy(
        self,
        prepare: Callable[[], Callable[[], object]],
        confirm: Callable[[str], None],
        *,
        perform: Callable[[Callable[[], object]], None] = dispatch,
    ) -> Result:
        """Require a fresh stable Designer generation, even for identical text."""
        with self.transaction():
            action = prepare()

            try:
                text = self.capture(lambda: perform(action))
                confirm(text)
                self.unchanged()
                result = Result(status="copied", robin=text)

            except Refused as error:
                result = Result(status=str(error))

            except Exception:
                result = Result(status="COPY_UNCONFIRMED")

        if self.outcome == "external":
            result = Result(status="CLIPBOARD_CHANGED")

        return result.model_copy(update={"clipboard": self.outcome})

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
