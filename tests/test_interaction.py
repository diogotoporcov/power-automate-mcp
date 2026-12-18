"""Exercise native navigation without importing Windows dependencies."""

from unittest.mock import Mock, patch

import pytest

from power_automate_mcp.automation import interaction, navigation
from power_automate_mcp.automation.navigation import NativeSurface
from power_automate_mcp.subflows import Entry, Observation, Tab, UnsafeView


def _surface() -> tuple[NativeSurface, Mock]:
    gui = Mock()
    gui.GetForegroundWindow.return_value = 9
    gui.IsIconic.return_value = False

    with patch.object(navigation, "import_module", return_value=gui):
        return NativeSurface(Mock(), Mock(), Mock(), 1, 2), gui


def _plain(*labels: str) -> Observation:
    return Observation(
        entries=[],
        expected_count=None,
        tabs_complete=True,
        selection=[labels[0]],
        tabs=[Tab(display=label, selected=i == 0) for i, label in enumerate(labels)],
    )


def test_passive_minimized() -> None:
    """A foreground change and iconic state require no action for passive confirmation."""
    surface, gui = _surface()
    gui.IsIconic.return_value = True
    gui.GetForegroundWindow.return_value = 3

    with (
        patch.object(navigation, "tabs"),
        patch.object(surface, "_snapshot", return_value=_plain("A")),
    ):
        result = surface.run("A")

    assert result.status == "already_selected" and result.changed is False
    gui.ShowWindow.assert_not_called()
    gui.SetForegroundWindow.assert_not_called()


@pytest.mark.parametrize("restore", [True, False])
def test_transition_timeout(restore: bool) -> None:
    """A window that ignores a request cannot consume another attempt."""
    surface, gui = _surface()
    gui.IsIconic.return_value = restore
    transition = surface.window.restore if restore else surface.window.acquire

    with patch.object(interaction, "monotonic", side_effect=[0.0, 2.0]):
        for _ in range(2):
            with pytest.raises(UnsafeView, match="FOCUS_REQUIRED"):
                transition()

    assert gui.ShowWindow.call_count == int(restore)
    assert gui.SetForegroundWindow.call_count == int(not restore)


@pytest.mark.parametrize("restore", [True, False])
def test_replaced_during_transition(restore: bool) -> None:
    """Identity divergence during a window transition stops navigation."""
    surface, gui = _surface()
    gui.IsIconic.return_value = restore

    with patch.object(surface.window, "root", side_effect=[Mock(), UnsafeView("VIEW_CHANGED")]):
        with pytest.raises(UnsafeView, match="VIEW_CHANGED"):
            if restore:
                surface.window.restore()

            else:
                surface.window.acquire()

    gui.SendMessageTimeout.assert_not_called()


def test_foreground_denied() -> None:
    """Map a refused activation to a bounded diagnostic without exposing native text."""
    surface, gui = _surface()
    gui.SetForegroundWindow.side_effect = OSError("private")

    with pytest.raises(UnsafeView, match="FOCUS_REQUIRED"):
        surface.window.acquire()

    gui.SetForegroundWindow.assert_called_once_with(1)
    gui.SendMessageTimeout.assert_not_called()


def _inventory() -> Observation:
    return _plain("A").model_copy(
        update={
            "entries": [Entry(name=s, display=s) for s in ("A", "B")],
            "expected_count": 2,
        }
    )


@pytest.mark.parametrize("changed", [True, False])
def test_recover_before_dispatch(changed: bool) -> None:
    """Acquire once, then compare the full view and reacquire the exact row."""
    surface, gui = _surface()
    before = _inventory()
    new = before.model_copy(update={"expected_count": 3}) if changed else before
    gui.GetForegroundWindow.return_value = 3
    first, second = Mock(), Mock()
    button = Mock(CurrentName="B")

    def focus(hwnd: int) -> None:
        gui.GetForegroundWindow.return_value = hwnd

    gui.SetForegroundWindow.side_effect = focus

    with (
        patch.object(surface, "observe", side_effect=[before, new]) as observe,
        patch.object(surface, "readback", return_value=before),
        patch.object(surface, "_popup", return_value=Mock()),
        patch.object(
            surface,
            "_inventory",
            side_effect=[[(before.entries[1], first)], [(before.entries[1], second)]],
        ),
        patch.object(navigation, "_one", return_value=button),
        patch.object(navigation, "_pattern", return_value=None),
        patch.object(surface, "_click") as click,
    ):
        for item in (first, second):
            item.CurrentIsOffscreen = False
            item.CurrentProcessId = 2

        if changed:
            with pytest.raises(UnsafeView, match="VIEW_CHANGED"):
                surface.activate("B", before)

            click.assert_not_called()

        else:
            surface.activate("B", before)
            click.assert_called_once_with(second, button, 2)

    assert observe.call_count == 2
    gui.SetForegroundWindow.assert_called_once_with(1)


def test_materialized_inventory_stays_minimized() -> None:
    """Use a complete passive collection even after a change of foreground."""
    surface, gui = _surface()
    gui.IsIconic.return_value = True
    gui.GetForegroundWindow.return_value = 3
    raw = _inventory()

    with (
        patch.object(surface, "_popup", return_value=None),
        patch.object(navigation, "_one", side_effect=[Mock(CurrentName="Subflows (2)"), Mock()]),
        patch.object(surface, "_rows", return_value=[(item, Mock()) for item in raw.entries]),
        patch.object(surface, "_snapshot", return_value=raw),
        patch.object(surface, "_toggle") as toggle,
    ):
        outcome = surface.run(None)

    assert outcome.view.inventory_complete and outcome.status == "listed"
    toggle.assert_not_called()
    gui.ShowWindow.assert_not_called()
    gui.SetForegroundWindow.assert_not_called()


def test_expansion_exception_after_acceptance() -> None:
    """Observe an accepted expansion once even if its provider subsequently raises."""
    surface, gui = _surface()
    raw = _inventory()
    button = Mock(CurrentName="Subflows (2)", CurrentProcessId=2)
    box = Mock(GetRuntimeId=lambda: [1])
    action = Mock(side_effect=TimeoutError)

    with (
        patch.object(surface, "_popup", side_effect=[None, None, box]),
        patch.object(navigation, "_one", side_effect=[button, None, button]),
        patch.object(surface, "_button_action", return_value=action),
        patch.object(surface, "_rows", return_value=[(item, Mock()) for item in raw.entries]),
        patch.object(surface, "_snapshot", return_value=raw),
    ):
        assert surface.observe() == raw

    action.assert_called_once()
    assert surface.opened and surface.popup_id == [1]
    gui.SendMessageTimeout.assert_not_called()


def test_focus_changes_during_button_lookup() -> None:
    """Reacquire the button after activation and dispatch only the fresh pattern."""
    surface, gui = _surface()
    stale, fresh = Mock(), Mock()
    buttons = [Mock(CurrentProcessId=2), Mock(CurrentProcessId=2)]

    def resolve(node: Mock, expand: bool) -> Mock:
        if node is buttons[0]:
            gui.GetForegroundWindow.return_value = 5

            return stale

        return fresh

    gui.SetForegroundWindow.side_effect = lambda hwnd: setattr(
        gui.GetForegroundWindow, "return_value", hwnd
    )

    with (
        patch.object(navigation, "_one", side_effect=buttons),
        patch.object(surface, "_popup", return_value=None),
        patch.object(surface, "_button_action", side_effect=resolve),
    ):
        surface._toggle(True)

    gui.SetForegroundWindow.assert_called_once_with(1)
    stale.assert_not_called()
    fresh.assert_called_once()
