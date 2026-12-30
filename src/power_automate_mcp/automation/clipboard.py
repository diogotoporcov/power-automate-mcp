"""Use the clipboard under generation and ownership checks without backing up prior data."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import import_module
from threading import Event, Thread
from time import monotonic, sleep
from typing import Final, Literal

from .. import deadlines
from ..explore import Result
from .panels import Refused, dispatch, require

_TIMEOUT_S: Final[float] = 1.5
_POLL_S: Final[float] = 0.02


class Clipboard:
    """Capture fresh Designer text into private memory."""

    outcome: Literal["unused", "published", "external", "failed", "unknown"]
    initial: tuple[int, int] | None = None

    def __init__(self, pid: int) -> None:
        """Resolve Windows APIs only in the isolated worker."""
        self.pid = pid
        ct = import_module("ctypes")
        self.owner = ct.windll.user32.GetClipboardOwner
        self.owner.restype = ct.c_void_p
        self.opener = ct.windll.user32.GetOpenClipboardWindow
        self.opener.restype = ct.c_void_p
        self.cb = import_module("win32clipboard")
        self.gui = import_module("win32gui")
        self.proc = import_module("win32process")
        self.initial = self._mark()

    @contextmanager
    def _lock(self, publication: float | None = None) -> Iterator[None]:
        deadline = monotonic() + _TIMEOUT_S
        self._check_time(publication)

        if publication is not None:
            deadline = min(deadline, publication)

        while True:
            try:
                self.cb.OpenClipboard(self.handle)
                break

            except self.cb.error:
                require(monotonic() < deadline, "CLIPBOARD_BUSY")
                sleep(_POLL_S)
                if publication is not None:
                    require(not deadlines.expired(), "COPY_TIMEOUT")

                # Use one local time sample for the next lock attempt.
                require(monotonic() < deadline, "CLIPBOARD_BUSY")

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
        self._expired_mark = None

        self.before = self.initial or self._mark()
        self.initial = None

        with self.owner_window():
            try:
                with self._lock():
                    self.unchanged()

                yield

            finally:
                final = self._mark()

                if final != self.before and final != self._expired_mark:
                    self.outcome = "external"

    _expired_mark: tuple[int, int] | None = None

    @staticmethod
    def _check_time(deadline: float | None) -> None:
        if deadline is not None:
            require(monotonic() < deadline and not deadlines.expired(), "COPY_TIMEOUT")

    def _read(self, mark: tuple[int, int], deadline: float | None) -> str:
        """Keep the same generation through format checks, rendering and release."""
        with self._lock(deadline):
            require(mark == self._mark(), "CLIPBOARD_CHANGED")

            if deadline is not None:
                require(
                    self.proc.GetWindowThreadProcessId(mark[1])[1] == self.pid, "CLIPBOARD_CHANGED"
                )
                self._check_time(deadline)

            available = self.cb.IsClipboardFormatAvailable(self.cb.CF_UNICODETEXT)

            if deadline is not None:
                require(mark == self._mark(), "CLIPBOARD_CHANGED")
                self._check_time(deadline)

            require(available, "FORMAT_UNAVAILABLE")
            value = self.cb.GetClipboardData(self.cb.CF_UNICODETEXT)
            require(mark == self._mark(), "CLIPBOARD_CHANGED")

        if deadline is not None:
            require(mark == self._mark(), "CLIPBOARD_CHANGED")
            self._check_time(deadline)

        require(isinstance(value, str) and value, "COPY_UNCONFIRMED")

        return str(value)

    def text(self) -> str:
        """Read only the generation already established by the transaction."""
        return self._read(self.before, None)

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

    def _publication(self, before: tuple[int, int], deadline: float) -> tuple[int, int]:
        """Pin the first fresh generation outside a Designer write in progress."""
        writer = None

        while True:
            mark = self._mark()
            owner = mark[1]

            if writer is not None:
                require(owner == writer, "CLIPBOARD_CHANGED")

            if mark[0] != before[0]:
                require(
                    owner and self.proc.GetWindowThreadProcessId(owner)[1] == self.pid,
                    "CLIPBOARD_CHANGED",
                )
                # PAD publishes several formats under one open clipboard. Once
                # released, no subsequent generation can replace this evidence.
                released = self.opener() != owner

                # A late Designer publication is not an external edit. Keep its
                # identity for cleanup only, never as a receipt for Paste.
                try:
                    self._check_time(deadline)

                except Refused:
                    self._expired_mark = mark
                    raise

                if released:
                    return mark

                writer = owner

            else:
                self._check_time(deadline)

            sleep(_POLL_S)

    def capture(self, action: Callable[[], object]) -> str:
        """Wait for a fresh Designer generation after a single Copy."""
        self.unchanged()
        require(not deadlines.expired(), "COPY_TIMEOUT")
        action()

        self.outcome = "unknown"
        deadline = monotonic() + _TIMEOUT_S
        self.before = self._publication(self.before, deadline)
        text = self._read(self.before, deadline)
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
        mark = self._publication(before, deadline)
        text = self._read(mark, deadline)
        require(definition_matches(text, name), "COPY_UNCONFIRMED")
        require(mark == self._mark(), "CLIPBOARD_CHANGED")
        self._check_time(deadline)

        return mark
