"""Use the clipboard under generation and ownership checks without backing up prior data."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import import_module
from threading import Event, Thread
from time import monotonic, sleep
from typing import Final

from .. import deadlines
from ..explore import Result
from .panels import Refused, dispatch, require

_TIMEOUT_S: Final = 1.5
_POLL_S: Final = 0.02


class Clipboard:
    """Capture fresh Designer text into private memory."""

    initial: tuple[int, int] | None = None

    def __init__(self, pid: int) -> None:
        """Resolve Windows APIs only in the isolated worker."""
        self.pid = pid
        ct = import_module("ctypes")
        self.owner = ct.windll.user32.GetClipboardOwner
        self.owner.restype = ct.c_void_p
        self.cb = import_module("win32clipboard")
        self.gui = import_module("win32gui")
        self.proc = import_module("win32process")
        self.initial = self._mark()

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
            require(self.handle, "CLIPBOARD_WRITE_FAILED")
            yield

        finally:
            stop.set()
            thread.join()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Track changes without inspecting or restoring the initial clipboard."""
        self.outcome = "unused"

        self.before = self.initial or self._mark()
        self.initial = None

        with self.owner_window():
            try:
                with self._lock():
                    self.unchanged()

                yield

            finally:
                if self.before != self._mark():
                    self.outcome = "external"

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

    def put(
        self,
        text: str,
        *,
        before_write: Callable[[], object] | None = None,
        begin_write: Callable[[], float] | None = None,
    ) -> None:
        """Install plain Unicode and verify readback before releasing it to PAD."""
        wrote = False

        try:
            with self._lock():
                empty = self.cb.EmptyClipboard
                require(callable(empty), "CLIPBOARD_WRITE_FAILED")
                self.unchanged()

                if before_write:
                    before_write()

                require(not deadlines.expired(), "BUDGET_EXHAUSTED")

                # Nothing may reject publication after the editor records dispatch.
                if begin_write:
                    begin_write()

                empty()
                wrote = True
                self.outcome = "failed"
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
        self.outcome = "published"

    def capture(self, action: Callable[[], object]) -> str:
        """Wait for a fresh Designer generation after a single Copy."""
        self.unchanged()
        require(not deadlines.expired(), "COPY_TIMEOUT")
        action()

        deadline = monotonic() + _TIMEOUT_S

        while (mark := self._mark())[0] == self.before[0]:
            if monotonic() >= deadline:
                self.outcome = "unknown"
                raise Refused("COPY_TIMEOUT")

            sleep(_POLL_S)

        if not mark[1] or self.proc.GetWindowThreadProcessId(mark[1])[1] != self.pid:
            self.outcome = "external"
            raise Refused("CLIPBOARD_CHANGED")

        self.before = mark
        self.outcome = "unknown"
        text = self.text()
        self.outcome = "published"

        return text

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
        """Confirm a stable, complete PAD definition after explicit Copy."""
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
