"""Exercise authoring with synthetic Designer evidence."""

from unittest.mock import Mock, patch

import pytest

from power_automate_mcp import explore as e
from power_automate_mcp.automation.clipboard import Clipboard
from power_automate_mcp.automation.panels import Panels, Refused
from power_automate_mcp.automation.reading import Row
from power_automate_mcp.automation.selection import Selection
from power_automate_mcp.canvas import Action
from power_automate_mcp.designer import CanvasControl, Control
from power_automate_mcp.robin import actions, balanced

BLOCK = (
    "**REGION Outer\nIF 1 = 1 THEN\n# Inner\nELSE IF 1 = 2 THEN\n# B\nELSE\n# C\nEND\n**ENDREGION"
)


@pytest.mark.parametrize(
    "text",
    [
        BLOCK,
        "LOOP Index FROM 1 TO 2 STEP 1\nEND",
        "LOOP FOREACH Item IN [1, 2]\nEND",
        "BLOCK B\nON BLOCK ERROR\n THROW ERROR\n END\n# X\nEND",
        "**REGION Test\n**REGION Deep\n**ENDREGION\n**ENDREGION",
        "@@EnableLogging: 'False'\nDISABLE SET Value TO 2 + 3",
        "/# One\nEND\nTwo #/",
        "SET V TO $'''caf?\n   END\n?'''",
        "Some.Module.Action Value: Item",
    ],
)
def test_units(text: str) -> None:
    """Count real margins without trimming literal interiors."""
    rows = actions(text)
    assert balanced(rows) == len(rows)
    assert actions("\r\n   " + text + "\r\n") == rows

    if "THROW" in text:
        assert len(rows) == 3

    if "?" in text:
        assert len(rows) == 1 and "   END" in rows[0]


@pytest.mark.parametrize(
    "text",
    [
        "END",
        "ELSE",
        "IF A THEN\n# swallowed",
        "**REGION X\nEND",
        "FUNCTION Main",
        "@@X: 1",
        "/# missing",
        "BLOCK Bad\nON BLOCK ERROR\nTHROW",
        "IF A THEN\nELSE\nELSE\nEND",
        "SWITCH X",
        "**ENDREGION",
    ],
)
def test_incomplete(text: str) -> None:
    """Reject partial boundaries before destructive commands."""
    with pytest.raises(ValueError):
        balanced(actions(text))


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


def tail_surface(first: int, total: int) -> Mock:
    """Expose a projected list, independent native membership and a logical endpoint."""
    ui = Mock()
    nodes = [Mock() for _ in range(total)]

    for n, item in enumerate(nodes, 1):
        item.GetRuntimeId.return_value = (10 * n,)
        item.row = Row(Action(position=n, name="Comment", block=None), n, True)

    ui.items = nodes
    ui.total.return_value = total
    ui._reveal.return_value = nodes[first - 1]
    ui._row.side_effect = lambda node: node.row
    ui._property.return_value = total
    ui.container.FindItemByProperty.side_effect = [*nodes[first:], None]
    ui._pattern.side_effect = lambda node, name: ui.container if name == "ItemContainer" else None
    ui.selection_ids = {first: (10 * first,)}
    ui.selected_nodes.return_value = [nodes[first - 1]]
    ui.modified.side_effect = lambda modifier, fn: fn()
    ui.key_message.side_effect = lambda key: setattr(
        ui.selected_nodes, "return_value", nodes[first - 1 :]
    )
    ui.check_tail.side_effect = lambda n: Selection.check_tail(ui, n)
    return ui


@pytest.mark.parametrize("first", [1, 3])
def test_projected_readback(first: int) -> None:
    """Use one directed selection command and verify the provider chain."""
    ui = tail_surface(first, 10)
    assert Selection.select_tail(ui, first, 10)
    ui.key_message.assert_called_once_with(ord("A") if first == 1 else ui.window.con.VK_END)
    assert ui.container.FindItemByProperty.call_count == 11 - first
    assert ui.selection_peers == ui.items[first - 1 :]
    assert ui._row.call_count == 2
    assert sorted(ui.selection_ids) == list(range(first, 11))


@pytest.mark.parametrize(
    "fault", ["sparse", "duplicate", "anchor", "last", "size", "extra", "missing"]
)
def test_tail_membership(fault: str) -> None:
    """Reject holes, conflicting ordinals and equal-sized external selections."""
    ui = tail_surface(3, 7)
    nodes = ui.items

    if fault == "sparse":
        ui.key_message.side_effect = lambda key: setattr(
            ui.selected_nodes, "return_value", [nodes[0], *nodes[3:]]
        )

    elif fault == "duplicate":
        nodes[3].GetRuntimeId.return_value = (30,)

    elif fault == "anchor":
        ui.selected_nodes.return_value = [nodes[0]]

    elif fault == "last":
        nodes[6].row = Row(Action(position=8, name="Comment", block=None), 7, True)

    elif fault == "size":
        ui._property.side_effect = [7, 8]

    elif fault == "extra":
        ui.container.FindItemByProperty.side_effect = [*nodes[3:], Mock()]

    else:
        ui.container.FindItemByProperty.side_effect = [None]

    with pytest.raises(Refused):
        Selection.select_tail(ui, 3, 7)

    assert ui.key_message.call_count <= 1


@pytest.mark.parametrize("fault", ["folded", "ordinal", "provider"])
def test_tail_fallback(fault: str) -> None:
    """Fall back before selection when projection cannot prove a flat range."""
    ui = tail_surface(3, 7)

    if fault == "folded":
        ui._property.return_value = 6

    elif fault == "ordinal":
        ui.items[2].row = Row(Action(position=3, name="Comment", block=None), 2, True)

    else:
        ui._pattern.side_effect = None
        ui._pattern.return_value = None

    assert not Selection.select_tail(ui, 3, 7)
    ui.key_message.assert_not_called()


def test_tail_change_after_selection() -> None:
    """Recheck membership even after a valid range has been observed."""
    ui = tail_surface(3, 7)
    assert Selection.select_tail(ui, 3, 7)
    ui.selected_nodes.return_value = [ui.items[0], *ui.items[3:]]

    with pytest.raises(Refused, match="SELECTION_CHANGED"):
        Selection.check_tail(ui, 7)


def test_projection_is_only_a_hint() -> None:
    """A projected ordinal cannot override a contradictory logical margin."""
    ui = Mock()
    node = Mock(CachedIsOffscreen=False, CachedProcessId=ui.pid, CurrentIsOffscreen=False)
    node.GetCachedPropertyValue.return_value = 3
    found = ui.canvas.FindAllBuildCache.return_value
    found.Length = 1
    found.GetElement.return_value = node
    ui._row.return_value = Row(Action(position=7, name="Comment", block=None), 3, True)
    ui._parts.return_value = ({CanvasControl.MARGIN: Mock(CurrentName="7")}, None)

    with pytest.raises(Refused, match="POSITION_UNAVAILABLE"):
        Selection.node(ui, 3)

    assert Selection.node(ui, 7) is node
