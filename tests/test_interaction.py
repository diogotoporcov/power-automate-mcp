"""Exercise native navigation without importing Windows dependencies."""

from unittest.mock import Mock, patch

import pytest

from power_automate_mcp.automation import interaction, navigation
from power_automate_mcp.automation.navigation import NativeSurface
from power_automate_mcp.subflows import Entry, Observation, Tab, UnsafeView, navigate


def _surface() -> tuple[NativeSurface, Mock]:
    gui = Mock()
    gui.GetForegroundWindow.return_value = 9
    gui.IsIconic.return_value = False

    with patch.object(navigation, "import_module", return_value=gui):
        return NativeSurface(Mock(), Mock(), Mock(), 1, 2), gui


@pytest.mark.parametrize("minimized", [True, False])
def test_direct_selection(minimized: bool) -> None:
    """Read fresh controls after restoration and never expand for an exact open tab."""
    surface, gui = _surface()
    gui.IsIconic.return_value = minimized
    target = "  Revis\u00e3o! \u03b1 "
    active = ["Main"]
    nodes = [
        Mock(CurrentProcessId=2, CurrentName=s, CurrentIsEnabled=True) for s in active + [target]
    ]
    strip = Mock()
    selection = Mock()
    action = Mock()

    for i, node in enumerate(nodes):
        node.GetRuntimeId.return_value = [i]
        node.GetCurrentPropertyValue.side_effect = lambda prop: (
            2 if prop is surface.lib.UIA_SizeOfSetPropertyId else False
        )

    def inspect(*args: object) -> tuple[Mock, list[Mock], list[Tab]]:
        current = next(n for n in nodes if n.CurrentName == active[0])
        selection.GetCurrentSelection.return_value = Mock(Length=1, GetElement=lambda i: current)

        return strip, nodes, [Tab(display=n.CurrentName, selected=n is current) for n in nodes]

    def switch() -> None:
        assert not gui.IsIconic(1)

        gui.GetForegroundWindow.return_value = 17
        active[0] = target

    def restore(*args: object) -> None:
        gui.IsIconic.return_value = False

    gui.ShowWindow.side_effect = restore
    action.Select.side_effect = switch

    with (
        patch.object(navigation, "tabs", side_effect=inspect) as locate,
        patch.object(navigation, "_tab_items", side_effect=inspect) as scoped,
        patch.object(
            navigation, "_pattern", side_effect=lambda n, *_: selection if n is strip else action
        ),
        patch.object(surface, "_popup", return_value=None),
        patch.object(surface, "observe", side_effect=AssertionError("unexpected inventory")),
    ):
        outcome = surface.run(target)

    assert outcome.status == "selected" and outcome.changed is True
    assert outcome.previous == "Main" and outcome.view.current == target
    assert not outcome.view.inventory_complete and not outcome.view.diagnostics
    assert gui.ShowWindow.call_count == int(minimized)
    assert locate.call_count == (4 if minimized else 2)
    scoped.assert_called_once_with(surface.uia, surface.lib, strip)
    action.Select.assert_called_once()
    gui.SetForegroundWindow.assert_not_called()


def _plain(*labels: str) -> Observation:
    return Observation(
        entries=[],
        expected_count=None,
        tabs_complete=True,
        selection=[labels[0]],
        tabs=[Tab(display=label, selected=i == 0) for i, label in enumerate(labels)],
    )


@pytest.mark.parametrize(
    "names, target",
    [
        (("A", "B"), "Closed"),
        (("A", "B"), "b"),
        (("A", "B", "B"), "B"),
        (("A", "B, Error"), "B"),
        (("A", "B, C"), "B, C"),
        (("A, Error", "B"), "B"),
    ],
)
def test_fallback(names: tuple[str, ...], target: str) -> None:
    """Do not infer absence or strip punctuation from ambiguous display evidence."""
    surface, gui = _surface()

    with (
        patch.object(navigation, "tabs"),
        patch.object(surface, "_snapshot", return_value=_plain(*names)),
        patch.object(navigation, "navigate") as full,
    ):
        surface.run(target)

    full.assert_called_once_with(surface, target)
    gui.ShowWindow.assert_not_called()


@pytest.mark.parametrize("case", ["incomplete", "disagree", "missing", "virtual", "size", "popup"])
def test_insufficient_evidence(case: str) -> None:
    """Keep full reconciliation when the strip cannot independently establish identity."""
    surface, _ = _surface()
    raw = _plain("A", "B")

    if case == "incomplete":
        raw = raw.model_copy(update={"tabs_complete": False})

    elif case == "disagree":
        raw = raw.model_copy(update={"selection": ["B"]})

    elif case == "missing":
        raw = raw.model_copy(update={"selection": None})

    nodes = [Mock(), Mock()]

    for node in nodes:
        node.GetCurrentPropertyValue.side_effect = [3 if case == "size" else 2, case == "virtual"]

    with (
        patch.object(navigation, "_tab_items", return_value=(Mock(), nodes, raw.tabs)),
        patch.object(surface, "_popup", return_value=case == "popup"),
        patch.object(navigation, "_pattern", return_value=None),
    ):
        assert surface._direct("B", raw, (Mock(), nodes, raw.tabs)) is None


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


def test_restore_changes_selection() -> None:
    """Discard the old selection if restoring already reveals the requested tab."""
    surface, gui = _surface()
    gui.IsIconic.return_value = True

    def restore(*args: object) -> None:
        gui.IsIconic.return_value = False

    gui.ShowWindow.side_effect = restore
    after = _plain("B", "A")

    with (
        patch.object(surface, "_popup", return_value=None),
        patch.object(navigation, "tabs"),
        patch.object(surface, "_snapshot", side_effect=[_plain("A", "B"), after, after]),
        patch.object(surface, "_select_tab") as select,
    ):
        result = surface.run("B")

    assert result.status == "already_selected" and result.previous == "B"
    assert result.changed is False
    select.assert_not_called()
    gui.ShowWindow.assert_called_once_with(1, surface.con.SW_RESTORE)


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


@pytest.mark.parametrize("stage", ["before", "after", "missing", "replaced"])
def test_changed_strip(stage: str) -> None:
    """Reject reorder before dispatch and withhold success after contradictory readback."""
    surface, gui = _surface()
    raw = _plain("A", "B")
    first = Mock(CurrentName="A")
    second = Mock(CurrentName="B")
    first.GetRuntimeId.return_value = [1]
    second.GetRuntimeId.return_value = [2]
    strip = Mock()
    controls = (strip, [first, second], raw.tabs)
    swapped = _plain("B", "A")
    after = raw.model_copy(
        update={
            "selection": ["B"],
            "tabs": [Tab(display="A", selected=False), Tab(display="B", selected=True)],
        }
    )
    before = swapped if stage == "before" else raw
    final = swapped if stage == "after" else after

    if stage == "missing":
        final = final.model_copy(update={"selection": None})

    def dispatch(node: Mock) -> None:
        assert node is second
        surface.dispatched = True

        if stage == "replaced":
            second.GetRuntimeId.return_value = [3]

    with (
        patch.object(surface, "_popup", return_value=None),
        patch.object(navigation, "_tab_items", return_value=controls),
        patch.object(navigation, "tabs", return_value=controls),
        patch.object(surface, "_snapshot", side_effect=[before, final]),
        patch.object(surface, "_select_tab", side_effect=dispatch) as select,
        patch("power_automate_mcp.subflows.monotonic", side_effect=[0.0, 1.0]),
    ):
        result = surface._direct("B", raw, controls)

    assert result and result.changed is None
    assert result.status == ("BLOCKED" if stage == "before" else "SELECTION_UNCERTAIN")
    assert select.call_count == int(stage != "before")
    assert (
        "UNKNOWN_SELECTION" if stage == "missing" else "VIEW_CHANGED"
    ) in result.view.diagnostics
    gui.SetForegroundWindow.assert_not_called()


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


@pytest.mark.parametrize(
    ("failure", "confirmed", "calls", "status"),
    [
        ("geometry", True, 0, "BLOCKED"),
        ("send", True, 1, "selected"),
        ("send", False, 1, "SELECTION_UNCERTAIN"),
        ("focus", True, 2, "selected"),
        ("focus", False, 2, "SELECTION_UNCERTAIN"),
    ],
)
def test_interrupted_click(failure: str, confirmed: bool, calls: int, status: str) -> None:
    """Distinguish a failed preflight from an interrupted first press or pair."""
    surface, gui = _surface()
    gui.GetForegroundWindow.return_value = 1
    surface.expected_focus = 1
    gui.WindowFromPoint.return_value = 8
    gui.GetAncestor.return_value = 1
    gui.ScreenToClient.return_value = (4, 5)
    node = Mock(CurrentProcessId=2, CurrentIsOffscreen=False)
    label = Mock(CurrentProcessId=2, CurrentIsOffscreen=False, CurrentName="B")
    label.CurrentBoundingRectangle = Mock(left=0, right=10, top=0, bottom=10)
    process = Mock()
    process.GetWindowThreadProcessId.return_value = (1, 2)
    before = _inventory()
    after = before

    if confirmed:
        after = before.model_copy(
            update={
                "tabs": [Tab(display="A", selected=False), Tab(display="B", selected=True)],
                "selection": ["B"],
            }
        )

    def message(handle: int, code: int, *args: object) -> None:
        if code == surface.con.WM_LBUTTONUP:
            gui.GetForegroundWindow.return_value = 3

    if failure == "geometry":
        gui.ScreenToClient.side_effect = RuntimeError("private-marker")

    elif failure == "send":
        gui.SendMessageTimeout.side_effect = TimeoutError()

    else:
        gui.SendMessageTimeout.side_effect = message

    with (
        patch.object(surface, "observe", return_value=before),
        patch.object(surface, "_popup", return_value=Mock()),
        patch.object(surface, "_inventory", return_value=[(before.entries[1], node)]),
        patch.object(surface, "readback", side_effect=[before, after]),
        patch.object(navigation, "_one", return_value=label),
        patch.object(navigation, "_pattern", return_value=None),
        patch.object(navigation, "import_module", return_value=process),
    ):
        outcome = navigate(surface, "B", 0)

    assert gui.SendMessageTimeout.call_count == calls
    assert surface.dispatched is bool(calls)
    gui.SetForegroundWindow.assert_not_called()
    assert outcome.status == status
    assert outcome.changed is (True if status == "selected" else None)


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


@pytest.mark.parametrize("opened", [True, False])
@pytest.mark.parametrize("started", [True, False])
def test_reconciled_provider_failure(opened: bool, started: bool) -> None:
    """A pattern lookup cannot cause activation even when the target becomes current."""
    surface, gui = _surface()
    available = _inventory()
    tabs = [Tab(display="A", selected=True), Tab(display="B", selected=False)]
    before = available.model_copy(update={"tabs": tabs}) if opened else available
    after = available.model_copy(
        update={
            "tabs": [Tab(display="A", selected=False), Tab(display="B", selected=True)],
            "selection": ["B"],
        }
    )
    node = Mock(CurrentProcessId=2, CurrentIsOffscreen=False)
    pattern = node.GetCurrentPattern.return_value.QueryInterface.return_value
    action = pattern.Select if opened else pattern.Invoke

    if started:
        action.side_effect = RuntimeError("private-marker")

    else:
        node.GetCurrentPattern.side_effect = RuntimeError("private-marker")

    with (
        patch.object(surface, "observe", return_value=before),
        patch.object(surface, "readback", side_effect=[after] if opened else [before, after]),
        patch.object(navigation, "tabs", return_value=(Mock(), [Mock(), node], tabs)),
        patch.object(surface, "_popup", return_value=Mock()),
        patch.object(surface, "_inventory", return_value=[(before.entries[1], node)]),
        patch.object(navigation, "_one", return_value=Mock(CurrentName="B")),
    ):
        result = navigate(surface, "B", 0)

    assert result.previous == "A" and result.view.current == "B"
    assert result.status == ("selected" if started else "BLOCKED")
    assert result.changed is (True if started else None)
    assert result.view.diagnostics == ([] if started else ["CONTROL_UNAVAILABLE", "VIEW_CHANGED"])
    assert pattern.Select.call_count == int(opened and started)
    assert pattern.Invoke.call_count == int(not opened and started)
    gui.SendMessageTimeout.assert_not_called()
