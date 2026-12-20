"""Exercise authoring with synthetic Designer evidence."""

from unittest.mock import Mock, patch

import pytest

from power_automate_mcp import explore as e
from power_automate_mcp.automation.clipboard import Clipboard
from power_automate_mcp.automation.panels import Panels, Refused
from power_automate_mcp.designer import Control


@pytest.mark.parametrize(
    "marker",
    [
        "Flow_status_ready",
        "Flow_status_errors",
        "Flow_status_running",
        "Flow_status_debug",
        "unknown",
        "",
    ],
)
def test_idle(marker: str) -> None:
    """Admit only a single positive idle observation."""
    ui = Mock()
    ui.find.return_value = [Mock(CurrentAutomationId=marker, CurrentIsOffscreen=False)]

    if marker in {Control.FLOW_STATUS_READY, Control.FLOW_STATUS_ERRORS}:
        assert Panels.idle(ui, Mock()) == marker

    else:
        with pytest.raises(Refused):
            Panels.idle(ui, Mock())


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


def test_status_transition() -> None:
    """A ready-to-errors transition keeps the inspection route available."""
    ui = Mock()
    ui.window.minimized.return_value = False
    ui.gui.GetForegroundWindow.return_value = ui.hwnd
    ui.idle.side_effect = lambda root: Panels.idle(ui, root)
    ui.find.side_effect = [
        [Mock(CurrentAutomationId=marker, CurrentIsOffscreen=False)]
        for marker in (Control.FLOW_STATUS_READY, Control.FLOW_STATUS_ERRORS)
    ]
    assert Panels.front(ui) == ui.root.return_value
    assert Panels.search_root(ui) == ui._root.return_value


@pytest.mark.parametrize("filtered", [False, True])
def test_virtual_diagnostics(filtered: bool) -> None:
    """Open an idle error panel and materialize missing rows without assuming filter state."""
    ui = Mock()
    ui.pid = 5
    ui.idle.return_value = Control.FLOW_STATUS_ERRORS
    ui.lib.ToggleState_Off = 0
    panel = Mock(CurrentName="Errors list", CurrentIsOffscreen=False)
    grid = Mock(CurrentAutomationId=Control.ERRORS_GRID, CurrentIsOffscreen=False)
    pattern = Mock(CurrentRowCount=2, CurrentToggleState=0)
    ui._pattern.return_value = pattern
    rows = [Mock(CurrentClassName="DataGridRow", CurrentProcessId=5) for _ in range(2)]
    ui.uia.ControlViewWalker.GetParentElement.side_effect = rows
    ui.by_id.side_effect = [[Mock(CurrentIsEnabled=True)], [Mock(CurrentIsEnabled=filtered)]]

    def find(parent: Mock, prop: str, key: str) -> list[Mock]:
        if key == "SidePanel":
            return [panel] if pattern.Toggle.called else []

        if key == "DataGrid":
            return [grid]

        if key == "DataGridColumnHeader":
            return [Mock(CurrentName=x) for x in ("Type", "Description", "Subflow", "Line")]

        if key == "DataGridCell":
            return [Mock(CurrentName=x) for x in ("Error", "", "Main", str(rows.index(parent) + 1))]

        return []

    ui.find.side_effect = find
    response = Panels.diagnostics(ui, e.Errors(session_id="s", subflow="Main"))
    assert [hit.position for hit in response.items if isinstance(hit, e.Hit)] == [1, 2]
    assert response.complete is not filtered
    pattern.Toggle.assert_called_once()
    assert pattern.GetItem.call_count == 2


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
