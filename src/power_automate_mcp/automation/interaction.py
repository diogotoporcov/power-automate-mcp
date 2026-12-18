"""Bound window transitions to one verified Designer and one worker operation."""

from collections.abc import Callable
from time import monotonic, sleep
from typing import Any, Final

from ..subflows import UnsafeView

_TRANSITION_TIMEOUT_S: Final = 0.7
_TRANSITION_POLL_S: Final = 0.04


class WindowInteraction:
    """Validate identity around each native transition without forcing Windows focus policy."""

    def __init__(self, gui: Any, con: Any, hwnd: int, root: Callable[[], Any]) -> None:
        """Keep the live identity guard and operation-local attempt budget."""
        self.gui = gui
        self.con = con
        self.hwnd = hwnd
        self.root = root
        self.restored = False
        self.requested = False

    def minimized(self) -> bool:
        """Check the native window independently of UIA offscreen properties."""
        return bool(self.gui.IsIconic(self.hwnd))

    def _wait(self, ready: Callable[[], bool]) -> None:
        deadline = monotonic() + _TRANSITION_TIMEOUT_S

        while True:
            self.root()

            if ready():
                return

            if monotonic() >= deadline:
                raise UnsafeView("FOCUS_REQUIRED")

            sleep(_TRANSITION_POLL_S)

    def restore(self) -> bool:
        """Restore at most once. The caller must discard pre-restore selection evidence."""
        if not self.minimized():
            return False

        if self.restored:
            raise UnsafeView("FOCUS_REQUIRED")

        self.root()
        self.restored = True
        self.gui.ShowWindow(self.hwnd, self.con.SW_RESTORE)
        self._wait(lambda: not self.minimized())

        return True

    def acquire(self) -> None:
        """Request foreground once and verify the actual result, including Windows refusal."""
        self.root()

        if self.minimized():
            raise UnsafeView("FOCUS_REQUIRED")

        if self.gui.GetForegroundWindow() == self.hwnd:
            return

        if self.requested:
            raise UnsafeView("FOCUS_REQUIRED")

        self.requested = True

        try:
            self.gui.SetForegroundWindow(self.hwnd)

        except Exception as error:
            self.root()

            if self.gui.GetForegroundWindow() != self.hwnd:
                raise UnsafeView("FOCUS_REQUIRED") from error

        self._wait(lambda: self.gui.GetForegroundWindow() == self.hwnd and not self.minimized())
