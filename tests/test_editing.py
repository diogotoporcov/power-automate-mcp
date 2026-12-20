"""Exercise authoring with synthetic Designer evidence."""

from unittest.mock import Mock, patch

import pytest

from power_automate_mcp.automation.clipboard import Clipboard
from power_automate_mcp.automation.panels import Refused


def test_unsupported() -> None:
    """Refuse any temporary mutation before preparing a partial snapshot."""
    clip = Clipboard.__new__(Clipboard)
    clip.cb = Mock()
    clip.gui = Mock()
    clip.handles = {}
    clip.owner = Mock(return_value=1)
    clip.cb.EnumClipboardFormats.return_value = 0
    clip.cb.CountClipboardFormats.return_value = 1
    prepare = Mock()

    with pytest.raises(Refused, match="BACKUP_FAILED"):
        clip.copy(prepare, Mock())

    prepare.assert_not_called()
    clip.gui.DestroyWindow.assert_called_once()
    clip.cb.EmptyClipboard.assert_not_called()


def fake_clipboard() -> Clipboard:
    """Pump a fake owner while preserving a text-only initial image."""
    clip = Clipboard.__new__(Clipboard)
    clip.cb = Mock()
    clip.gui = Mock()
    clip.gui.CreateWindow.return_value = 8
    clip.handles = {}
    clip.owner = Mock(return_value=8)
    clip.cb.GetClipboardSequenceNumber.return_value = 1
    clip.cb.GetClipboardData.return_value = "# X"
    clip.cb.EnumClipboardFormats.return_value = 0
    clip.cb.CountClipboardFormats.return_value = 0
    clip.cb.error = OSError
    return clip


def test_closed_generation() -> None:
    """Attribute the extra Windows generation created by closing a Unicode writer."""
    clip = fake_clipboard()
    clip.cb.GetClipboardSequenceNumber.side_effect = [1, 1, 1, 2, 2, 2, 2, 3]

    with clip.transaction():
        clip.put("# X")
        assert clip.before == (2, 8)

    assert clip.outcome == "restored"
    assert clip.cb.EmptyClipboard.call_count == 2
    clip.gui.DestroyWindow.assert_called_once_with(8)


@pytest.mark.parametrize("error", [OSError, KeyboardInterrupt])
def test_write_failure(error: type[BaseException]) -> None:
    """Always release the lock, attempt restoration and join the owner."""
    clip = fake_clipboard()
    clip.cb.SetClipboardText.side_effect = error

    with pytest.raises(Refused if error is OSError else error), clip.transaction():
        clip.put("# X")

    assert clip.outcome == "restored"
    assert clip.cb.EmptyClipboard.call_count == 2
    clip.gui.DestroyWindow.assert_called_once()


def test_clipboard_interference() -> None:
    """Do not restore a backup over an external edit between steps."""
    clip = fake_clipboard()

    with pytest.raises(Refused, match="CLIPBOARD_CHANGED"), clip.transaction():
        clip.put("# X")
        clip.cb.GetClipboardSequenceNumber.return_value = 3
        clip.put("# next")

    assert clip.outcome == "external"
    clip.cb.EmptyClipboard.assert_called_once()


def test_busy_and_timeout() -> None:
    """Fail before modification when busy and avoid replay on a missed copy."""
    clip = fake_clipboard()
    clip.cb.OpenClipboard.side_effect = OSError

    with patch("power_automate_mcp.automation.clipboard._TIMEOUT_S", 0):
        with pytest.raises(Refused, match="CLIPBOARD_BUSY"), clip.transaction():
            pytest.fail("Unexpected backup")

        clip.cb.OpenClipboard.side_effect = None
        command = Mock()
        result = clip.copy(lambda: command, Mock())
        assert result.status == "COPY_TIMEOUT" and result.clipboard == "unknown"
        command.assert_called_once()

    clip.cb.EmptyClipboard.assert_not_called()


def test_external_copy_before_send() -> None:
    """A new generation from the same PID does not prove that Copy ran."""
    clip = fake_clipboard()
    clip.pid = 9
    clip.proc = Mock()
    clip.proc.GetWindowThreadProcessId.return_value = (1, 9)
    clip.cb.GetClipboardOwner.return_value = 8
    clip.handle = 8
    clip.before = clip.generation()

    def fail() -> None:
        clip.cb.GetClipboardSequenceNumber.return_value = 2
        raise RuntimeError

    with pytest.raises(RuntimeError):
        clip.capture(fail)
