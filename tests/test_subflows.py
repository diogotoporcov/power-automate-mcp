"""Use synthetic Designer views with independent inventory and selection evidence."""

import pytest

from power_automate_mcp.subflows import Dropdown, Entry, Observation, Tab, navigate, reconcile


def _observe(
    names: tuple[str, ...] = ("Main", "Review", "Hidden", "Check", "End"),
    tabs: tuple[str, ...] = ("Main", "Check", "Review", "End"),
    active: tuple[str, ...] = ("Main",),
) -> Observation:
    return Observation(
        entries=[Entry(name=n, display=n) for n in names],
        expected_count=len(names),
        tabs=[Tab(display=n, selected=n in active) for n in tabs],
        tabs_complete=True,
        selection=list(active),
    )


class Fake:
    """Collect dispatch attempts separately from the next native observation."""

    def __init__(self, before: Observation, after: Observation | None = None) -> None:
        """Configure one stable view or a transition."""
        self.before = before
        self.after = after or before
        self.actions: list[str] = []
        self.restored = False

    def observe(self) -> Observation:
        """Read the initial view."""
        return self.before

    def activate(self, name: str, before: Observation) -> None:
        """Record one dispatch."""
        self.actions.append(name)

    def readback(self, before: Observation) -> Observation:
        """Observe the result independently."""
        return self.after

    def restore(self) -> Dropdown:
        """Record cleanup."""
        self.restored = True

        return "restored"


def test_inventory_order() -> None:
    """Keep five entries and the independent ordering of four tabs."""
    view = reconcile(_observe())

    assert not view.diagnostics and view.current == "Main"
    assert [item.name for item in view.items] == ["Main", "Review", "Hidden", "Check", "End"]
    assert [item.tab_index for item in view.items] == [0, 2, None, 1, 3]
    assert view.items[2].available and view.items[2].open is False
    assert view.items[1].open and not view.items[1].active

    none = reconcile(_observe(active=()))
    assert none.selection == "none" and all(item.active is False for item in none.items)


@pytest.mark.parametrize(
    ("active", "diagnostic"),
    [(("Main", "Check"), "MULTIPLE_ACTIVE_SUBFLOWS"), (("Hidden",), "ACTIVE_SUBFLOW_CLOSED")],
)
def test_conflicts(active: tuple[str, ...], diagnostic: str) -> None:
    """Keep contradictory observations non-actionable."""
    surface = Fake(_observe(active=active))
    outcome = navigate(surface, "Review", 0)

    assert diagnostic in outcome.view.diagnostics
    assert outcome.view.selection == "inconsistent" and outcome.view.current is None
    assert all(item.active is None for item in outcome.view.items)
    assert not surface.actions and surface.restored


def test_unknown() -> None:
    """A virtualized list or missing strip cannot prove absence."""
    raw = _observe().model_copy(update={"expected_count": 10, "tabs_complete": False})
    raw.tabs[0] = Tab(display="Main", selected=None)
    surface = Fake(raw)
    result = navigate(surface, "Missing", 0)

    assert result.status == "INCOMPLETE_VIEW"
    assert not result.view.inventory_complete and result.view.items[2].open is None
    assert result.view.selection == "unknown"
    assert not surface.actions


def test_names() -> None:
    """Resolve decorations only with a matching logical and accessible name pair."""
    name = "  São, Paulo!  "
    label = name + ", Local, Has error"
    raw = _observe((name,), (label,), (label,))
    raw.entries[0] = Entry(name=name, display=label)

    assert reconcile(raw).current == name
    assert navigate(Fake(raw), name, 0).status == "already_selected"

    raw.entries.append(Entry(name="Another", display=label))
    assert navigate(Fake(raw), name, 0).status == "AMBIGUOUS_SUBFLOW"


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("Main", "already_selected"),
        ("Missing", "SUBFLOW_NOT_FOUND"),
        ("Review", "selected"),
        ("Hidden", "selected"),
    ],
)
def test_selection(name: str, status: str) -> None:
    """Confirm open and closed targets and avoid unnecessary dispatch."""
    tabs: tuple[str, ...] = ("Main", "Check", "Review", "End")

    if name == "Hidden":
        tabs += ("Hidden",)

    surface = Fake(_observe(), _observe(tabs=tabs, active=(name,)))
    result = navigate(surface, name, 0)

    assert result.status == status and result.previous == "Main"
    assert result.changed is (status == "selected")
    assert surface.actions == ([name] if result.changed else [])
    assert surface.restored

    if result.changed:
        assert result.view.current == name


@pytest.mark.parametrize("after", ["Main", "End"])
def test_uncertain(after: str) -> None:
    """Failure and interference never trigger another dispatch."""
    surface = Fake(_observe(), _observe(active=(after,)))
    result = navigate(surface, "Review", 0)

    assert result.status == "SELECTION_UNCERTAIN" and result.changed is None
    assert result.view.current == after and surface.actions == ["Review"]
