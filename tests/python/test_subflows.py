"""Use synthetic Designer views with independent inventory and selection evidence."""

import asyncio
import sys
from unittest.mock import Mock, call, patch

import pytest

from power_automate_mcp.automation import navigation
from power_automate_mcp.automation.navigation import NativeSurface, _pattern
from power_automate_mcp.automation.worker import Worker
from power_automate_mcp.designer import SubflowControl
from power_automate_mcp.environment import Evidence
from power_automate_mcp.sessions import Bind, Discover, Identity, Navigation, Scan, Sessions, Window
from power_automate_mcp.subflows import (
    Dropdown,
    Entry,
    ListSubflows,
    Observation,
    Outcome,
    SelectSubflow,
    Tab,
    UnsafeView,
    navigate,
    reconcile,
)


def _surface() -> NativeSurface:
    gui = Mock()
    gui.IsIconic.return_value = False

    with patch.object(navigation, "import_module", return_value=gui):
        return NativeSurface(Mock(), Mock(), Mock(), 1, 2)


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

    @property
    def dispatched(self) -> bool:
        """Report whether this synthetic operation reached activation."""
        return bool(self.actions)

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
    assert [item.inventory_index for item in view.items] == list(range(5))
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
    assert all(item.inventory_index is None for item in result.view.items)
    assert "INCOMPLETE_INVENTORY" in result.view.diagnostics
    assert result.view.selection == "unknown"
    assert not surface.actions

    unmatched = reconcile(_observe(tabs=("Main", "Other")))
    assert unmatched.inventory_complete and not unmatched.complete
    assert unmatched.items[-1].available is False
    assert unmatched.items[-1].inventory_index is None


def test_names() -> None:
    """Resolve decorations only with a matching logical and accessible name pair."""
    name = "  SÃƒÂ£o, Paulo!  "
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


@pytest.mark.parametrize("opened", [None, "Wrong"])
def test_unconfirmed_closed_target(opened: str | None) -> None:
    """A highlighted row or an unrelated new tab cannot confirm the requested name."""
    names = ("Main", "Review", "Hidden", "Check", "End", "Wrong")
    initial = _observe(names)
    after = initial

    if opened:
        after = _observe(names, tabs=("Main", "Check", "Review", "End", opened), active=(opened,))

    surface = Fake(initial, after)
    result = navigate(surface, "Hidden", 0)

    assert result.status == "SELECTION_UNCERTAIN" and result.changed is None
    assert "SELECTION_UNCONFIRMED" in result.view.diagnostics
    assert surface.actions == ["Hidden"] and surface.restored


def test_delayed_closed_target() -> None:
    """Wait through tab creation and selection without dispatching a second time."""
    initial = _observe()
    tabs = ("Main", "Check", "Review", "End", "Hidden")
    created = _observe(tabs=tabs)
    selected = _observe(tabs=tabs, active=("Hidden",))
    surface = Fake(initial)

    with (
        patch.object(surface, "readback", side_effect=[initial, created, selected]),
        patch("power_automate_mcp.subflows.sleep"),
        patch("power_automate_mcp.subflows.monotonic", return_value=0.0),
    ):
        result = navigate(surface, "Hidden")

    assert surface.actions == ["Hidden"] and result.status == "selected"
    assert result.view.current == "Hidden" and result.changed


class Adapter:
    """Simulate native operations while checking the supplied private target."""

    def __init__(self) -> None:
        """Set up one synthetic Designer."""
        self.identity = Identity(
            pid=2,
            created="start",
            hwnd=3,
            desktop_session=1,
            executable="example",
            flow="Demo",
            runtime_id=[4],
        )
        self.raw = _observe()
        self.blocked = False
        self.busy = False
        self.delay = 0.0

    async def scan(self, request: Navigation | None = None) -> Scan:
        """Run the same reconciliation code after verifying identity."""
        if request is None or request.inspect:
            return Scan(
                windows=[
                    Window(
                        identity=self.identity,
                        active_tab=None,
                        no_selection=True,
                        foreground=True,
                        blocked=False,
                        evidence=Evidence(),
                    )
                ]
            )

        if request.target != self.identity:
            return Scan(failure="TARGET_CHANGED")

        if self.blocked:
            return Scan(failure="DESIGNER_BLOCKED")

        assert not self.busy
        self.busy = True

        try:
            await asyncio.sleep(self.delay)

            return Scan(outcome=navigate(Fake(self.raw), request.name, 0))

        finally:
            self.busy = False


async def _bind(service: Sessions) -> str:
    (choice,) = (await service.discover(Discover())).candidates
    result = await service.bind(Bind(candidate_id=choice.candidate_id))
    assert result.session_id

    return result.session_id


def test_pages_and_identity() -> None:
    """Authenticate continuations against both the session and a fresh view."""

    async def run() -> None:
        adapter = Adapter()
        service = Sessions(adapter)
        session = await _bind(service)
        other = await _bind(service)
        first = await service.subflows(ListSubflows(session_id=session, limit=2))
        assert first.next_cursor and first.inventory_complete

        query = ListSubflows(session_id=session, cursor=first.next_cursor)
        rest = await service.subflows(query)
        assert len(rest.items) == 3 and rest.next_cursor is None
        assert [item.inventory_index for item in rest.items] == [2, 3, 4]
        assert rest.items[0].tab_index is None
        assert rest.view_revision == first.view_revision
        assert (
            await service.subflows(query.model_copy(update={"session_id": other}))
        ).status == "STALE_CURSOR"

        adapter.raw = _observe(active=("Review",))
        assert (await service.subflows(query)).status == "STALE_CURSOR"
        assert (await service.revalidate(session)).status == "BOUND"

        adapter.blocked = True
        assert (await service.subflows(query)).status == "DESIGNER_BLOCKED"

        adapter.blocked = False
        adapter.identity = adapter.identity.model_copy(update={"created": "restart"})
        assert (await service.subflows(query)).status == "TARGET_CHANGED"
        assert (await service.subflows(query)).status == "INVALID_SESSION"

    asyncio.run(run())


@pytest.mark.parametrize(
    ("before", "after", "status"),
    [
        (6, 7, "STALE_CURSOR"),
        (6, None, "STALE_CURSOR"),
        (None, 6, "STALE_CURSOR"),
        (6, 6, "listed"),
        (None, None, "listed"),
        (6, 5, "STALE_CURSOR"),
        (5, 6, "STALE_CURSOR"),
    ],
)
def test_inventory_count_cursor(before: int | None, after: int | None, status: str) -> None:
    """Authenticate the observed count across the worker JSON boundary with identical rows."""

    async def run() -> None:
        adapter = Adapter()
        service = Sessions(adapter)
        session = await _bind(service)
        rows = _observe()
        scan = adapter.scan

        async def round_trip(request: Navigation) -> Scan:
            result = await scan(request)

            return Scan.model_validate_json(result.model_dump_json().encode("utf-8"))

        with patch.object(adapter, "scan", side_effect=round_trip):
            adapter.raw = rows.model_copy(update={"expected_count": before})
            first = await service.subflows(ListSubflows(session_id=session, limit=2))
            assert first.next_cursor and len(first.items) == 2
            assert (first.view_revision is not None) == (before == len(rows.entries))

            adapter.raw = rows.model_copy(update={"expected_count": after})
            query = ListSubflows(session_id=session, cursor=first.next_cursor)
            page = await service.subflows(query)

        assert page.status == status and page.view_revision is None
        assert "expected_count" not in page.model_dump()

        if status == "listed":
            assert [item.name for item in page.items] == ["Hidden", "Check", "End"]

        else:
            assert not page.items and page.next_cursor is None

    asyncio.run(run())


def test_revision_scope() -> None:
    """Bind cursors to evidence while exposing revisions only for comparable states."""

    async def run() -> None:
        adapter = Adapter()
        service = Sessions(adapter)
        session = await _bind(service)
        query = ListSubflows(session_id=session, limit=2)
        first = await service.subflows(query)
        assert first.view_revision and first.next_cursor

        continuation = ListSubflows(session_id=session, cursor=first.next_cursor)
        observed = navigate(Fake(adapter.raw), None)
        observed.view.diagnostics.append("DROPDOWN_NOT_RESTORED")

        with patch.object(adapter, "scan", return_value=Scan(outcome=observed)):
            page = await service.subflows(continuation)
            assert page.status == "listed" and page.view_revision == first.view_revision
            assert page.diagnostics == ["DROPDOWN_NOT_RESTORED"]

        partial = _observe().model_copy(update={"expected_count": 6})
        adapter.raw = partial
        assert (await service.subflows(continuation)).status == "STALE_CURSOR"

        start = await service.subflows(query)
        assert start.view_revision is None and start.next_cursor
        assert "INCOMPLETE_INVENTORY" in start.diagnostics

        resume = ListSubflows(session_id=session, cursor=start.next_cursor)
        tail = await service.subflows(resume)
        assert tail.status == "listed" and tail.view_revision is None
        assert all(item.inventory_index is None for item in tail.items)

        adapter.raw = partial.model_copy(update={"selection": ["Check"]})
        assert (await service.subflows(resume)).status == "STALE_CURSOR"

        adapter.raw = _observe()
        assert (await service.subflows(resume)).status == "STALE_CURSOR"
        assert (await service.subflows(query)).view_revision == first.view_revision

    asyncio.run(run())


@pytest.mark.parametrize(
    "changed",
    [
        _observe(names=("Main", "Review", "New", "Check", "End")),
        _observe(tabs=("Main", "Check", "Review", "End", "Hidden")),
        _observe(active=()),
        _observe(active=("Review",)),
    ],
)
def test_navigation_revision(changed: Observation) -> None:
    """Membership and selection changes outside the first page also invalidate cursors."""

    async def run() -> None:
        adapter = Adapter()
        service = Sessions(adapter)
        session = await _bind(service)
        query = ListSubflows(session_id=session, limit=1)
        first = await service.subflows(query)
        assert first.next_cursor and first.view_revision

        adapter.raw = changed
        fresh = await service.subflows(query)
        assert fresh.view_revision and fresh.view_revision != first.view_revision

        continuation = ListSubflows(session_id=session, cursor=first.next_cursor)
        assert (await service.subflows(continuation)).status == "STALE_CURSOR"

    asyncio.run(run())


def test_passive_revision() -> None:
    """Compare passive confirmation with a failed read and two equivalent full reads."""

    async def run() -> None:
        adapter = Adapter()
        service = Sessions(adapter)
        session = await _bind(service)
        query = ListSubflows(session_id=session)
        first = await service.subflows(query)
        assert first.view_revision

        surface = _surface()

        raw = _observe().model_copy(update={"entries": [], "expected_count": None})

        with patch.object(navigation, "tabs"), patch.object(surface, "_snapshot", return_value=raw):
            passive = surface.run("Main")

        with patch.object(adapter, "scan", return_value=Scan(outcome=passive)):
            result = await service.subflows(SelectSubflow(session_id=session, name="Main"))
            assert result.status == "already_selected" and result.changed is False
            assert not result.inventory_complete and result.tabs_complete
            assert result.view_revision is None and not result.diagnostics

        assert (await service.subflows(query)).view_revision == first.view_revision

        adapter.raw = raw
        failed = await service.subflows(query)
        assert failed.view_revision is None and not failed.inventory_complete
        assert failed.diagnostics == ["INCOMPLETE_INVENTORY"]

    asyncio.run(run())


def test_inconsistent_revision() -> None:
    """Withhold a public revision when coverage, reconciliation or dispatch is uncertain."""

    async def run() -> None:
        adapter = Adapter()
        service = Sessions(adapter)
        session = await _bind(service)
        query = ListSubflows(session_id=session)

        for raw in (
            _observe().model_copy(update={"tabs_complete": False}),
            _observe(active=("Main", "Review")),
            _observe(tabs=("Main", "Other")),
        ):
            adapter.raw = raw
            assert (await service.subflows(query)).view_revision is None

        uncertain = Outcome(status="SELECTION_UNCERTAIN", view=reconcile(_observe()))

        with patch.object(adapter, "scan", return_value=Scan(outcome=uncertain)):
            result = await service.subflows(SelectSubflow(session_id=session, name="Hidden"))
            assert result.view_revision is None

    asyncio.run(run())


@pytest.mark.parametrize("move_tab", [True, False])
def test_independent_reordering(move_tab: bool) -> None:
    """Reordering either collection invalidates cursors while preserving logical identity."""

    async def run() -> None:
        adapter = Adapter()
        service = Sessions(adapter)
        session = await _bind(service)
        first = await service.subflows(ListSubflows(session_id=session, limit=2))
        assert first.next_cursor

        if move_tab:
            adapter.raw = _observe(tabs=("Check", "Main", "Review", "End"))

        else:
            adapter.raw = _observe(names=("Review", "Main", "Hidden", "Check", "End"))

        stale = await service.subflows(ListSubflows(session_id=session, cursor=first.next_cursor))
        assert stale.status == "STALE_CURSOR"

        fresh = await service.subflows(ListSubflows(session_id=session))
        assert fresh.current == first.current == "Main"
        assert fresh.view_revision != first.view_revision
        assert [item.name for item in fresh.items] == [entry.name for entry in adapter.raw.entries]
        assert [item.inventory_index for item in fresh.items] == list(range(5))
        assert [item.tab_index for item in fresh.items] == (
            [1, 2, None, 0, 3] if move_tab else [2, 0, None, 1, 3]
        )

    asyncio.run(run())


def test_serialized_navigation() -> None:
    """Serialize list and select and abandon cancelled requests without a late commit."""

    async def run() -> None:
        adapter = Adapter()
        service = Sessions(adapter, timeout_s=0.2)
        session = await _bind(service)
        query = ListSubflows(session_id=session)
        select = SelectSubflow(session_id=session, name="Main")
        results = await asyncio.gather(service.subflows(query), service.subflows(select))
        assert [r.status for r in results] == ["listed", "already_selected"]

        adapter.delay = 1
        task = asyncio.create_task(service.subflows(select))

        while not adapter.busy:
            await asyncio.sleep(0)

        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        timeout = await service.subflows(select)
        assert timeout.status == "AUTOMATION_TIMEOUT" and timeout.changed is None
        assert timeout.dropdown == "unknown"
        await service.close()

    asyncio.run(run())


def test_navigation_platform() -> None:
    """Keep unavailable platforms and disabled navigation distinct."""
    request = Navigation(target=Adapter().identity, name=None)
    assert asyncio.run(Worker(enabled=False).scan(request)).failure == "AUTOMATION_DISABLED"

    with patch.object(sys, "platform", "linux"):
        assert asyncio.run(Worker().scan(request)).failure == "UNSUPPORTED_PLATFORM"


def test_virtualized_inventory() -> None:
    """Recover only contiguous pages and avoid scrolling a pre-existing popup."""
    surface = _surface()

    first, second, third = [(e, Mock()) for e in _observe().entries[:3]]
    scroll = Mock(CurrentVerticalScrollPercent=0)
    scroll.Scroll.side_effect = lambda *args: setattr(scroll, "CurrentVerticalScrollPercent", 100)

    with (
        patch.object(navigation, "_pattern", return_value=scroll),
        patch.object(surface, "_popup", return_value=Mock()),
        patch.object(surface, "_guard"),
        patch.object(
            surface,
            "_rows",
            side_effect=[[first, second], [first, second], [second, third], [first, second]],
        ),
    ):
        assert surface._inventory(Mock(), 3) == [first, second, third]
        surface.preexisting = True
        assert surface._inventory(Mock(), 3) == [first, second]
        assert surface.restore() == "unchanged"
        scroll.SetScrollPercent.assert_called_once_with(-1.0, 0.0)
        scroll.Scroll.assert_called_once_with(
            surface.lib.ScrollAmount_NoAmount, surface.lib.ScrollAmount_SmallIncrement
        )


def test_offscreen_tabs() -> None:
    """Keep materialized offscreen tabs and flag incomplete virtualized collections."""
    surface = _surface()

    node = Mock(CurrentIsOffscreen=True)
    node.GetCurrentPropertyValue.side_effect = [1, False, 3, False]
    tab = Tab(display="Main", selected=True)

    with (
        patch.object(navigation, "tabs", return_value=(Mock(), [node], [tab])),
        patch.object(navigation, "_pattern", return_value=None),
    ):
        entry = Entry(name="Main", display="Main")
        assert reconcile(surface._snapshot([entry], 1)).current == "Main"
        assert not reconcile(surface._snapshot([entry], 1)).tabs_complete


@pytest.mark.parametrize("count", [0, 6])
def test_failed_expansion_count(count: int) -> None:
    """Keep button evidence across retries without treating a failed read as an empty list."""
    surface = _surface()

    button = Mock(CurrentName=f"Subflows ({count})")

    with (
        patch.object(navigation, "_one", side_effect=[button, None, button]),
        patch.object(surface, "_popup", return_value=None),
        patch.object(surface, "_toggle", side_effect=UnsafeView("FOCUS_REQUIRED")) as toggle,
        patch.object(navigation, "tabs", return_value=(Mock(), [], _observe().tabs)),
        patch.object(navigation, "_pattern", return_value=None),
    ):
        for _ in range(2):
            raw = surface.observe()
            assert raw.expected_count == count
            assert not reconcile(raw).inventory_complete

    toggle.assert_called_once_with(True)


@pytest.mark.parametrize("count, has_tab", [(0, False), (0, True), (6, False)])
def test_popup_timeout(count: int, has_tab: bool) -> None:
    """An announced count cannot establish coverage without a materialized list."""
    surface = _surface()

    button = Mock(CurrentName=f"Subflows ({count})")
    tabs = [Tab(display="Main", selected=True)] if has_tab else []

    with (
        patch.object(navigation, "_one", side_effect=[button, None, button]),
        patch.object(surface, "_popup", return_value=None),
        patch.object(surface, "_toggle") as toggle,
        patch.object(navigation, "monotonic", side_effect=[0.0, 1.0]),
        patch.object(navigation, "tabs", return_value=(Mock(), [], tabs)),
        patch.object(navigation, "_pattern", return_value=None),
    ):
        raw = surface.observe()
        assert raw.expected_count == count and raw.inventory_read_failed

        result = navigate(surface, None, 0)

    toggle.assert_called_once_with(True)
    assert result.view.expected_count == count and result.view.tabs_complete
    assert not result.view.inventory_complete and not result.view.complete
    assert result.view.diagnostics == ["INCOMPLETE_INVENTORY", "DROPDOWN_NOT_RESTORED"]
    assert result.dropdown == "unknown"


@pytest.mark.parametrize("delayed", [False, True])
def test_empty_popup_materialization(delayed: bool) -> None:
    """Accept an observed empty list even when it first appears after the expansion wait."""
    surface = _surface()

    button = Mock(CurrentName="Subflows (0)")
    box = Mock(GetRuntimeId=lambda: [7])
    controls = [button, None, button] if delayed else [button, None]
    popups = [None, box, box] if delayed else [None, box]
    waits = [None, None] if delayed else [box, None]

    with (
        patch.object(navigation, "_one", side_effect=controls),
        patch.object(surface, "_popup", side_effect=popups),
        patch.object(surface, "_wait_popup", side_effect=waits),
        patch.object(surface, "_toggle") as toggle,
        patch.object(surface, "_rows", return_value=[]) as rows,
        patch.object(navigation, "tabs", return_value=(Mock(), [], [])),
        patch.object(navigation, "_pattern", return_value=None),
    ):
        if delayed:
            assert not reconcile(surface.observe()).complete

        result = navigate(surface, None, 0)

    rows.assert_called_once_with(box)
    assert toggle.call_args_list == [call(True), call(False)]
    assert result.view.complete and not result.view.items
    assert result.dropdown == "restored" and not result.view.diagnostics


def test_passive_idempotency() -> None:
    """Do not expand a dropdown to reselect an unambiguous active tab."""
    surface = _surface()

    raw = _observe().model_copy(update={"entries": [], "expected_count": None})

    with (
        patch.object(navigation, "tabs"),
        patch.object(surface, "_snapshot", return_value=raw),
        patch.object(surface, "_toggle") as toggle,
    ):
        outcome = surface.run("Main")
        assert outcome.status == "already_selected" and outcome.changed is False
        toggle.assert_not_called()


def test_open_tab_pattern() -> None:
    """Reacquire the specific tab and verify the resulting selection."""
    surface = _surface()

    initial = _observe()
    after = _observe(active=("Review",))
    nodes = [Mock() for _ in initial.tabs]
    pattern = Mock()

    with (
        patch.object(surface, "observe", return_value=initial),
        patch.object(surface, "readback", return_value=after),
        patch.object(surface, "_guard"),
        patch.object(
            navigation,
            "tabs",
            return_value=(Mock(), nodes, initial.tabs),
        ),
        patch.object(navigation, "_pattern", return_value=pattern) as resolve,
    ):
        result = navigate(surface, "Review", 0)
        assert result.status == "selected"
        assert resolve.call_args.args[0] is nodes[2]
        pattern.Select.assert_called_once()


def test_dropdown_ownership() -> None:
    """Preserve an existing dropdown and collapse a newly opened one only once."""
    surface = _surface()

    box = Mock(GetRuntimeId=lambda: [1])
    button = Mock(CurrentName="Subflows (1)")
    entry = Entry(name="Main", display="Main")
    raw = _observe(("Main",), ("Main",))

    with (
        patch.object(surface, "_popup", return_value=box),
        patch.object(surface, "_toggle") as toggle,
        patch.object(surface, "_rows", return_value=[(entry, Mock())]),
        patch.object(surface, "_snapshot", return_value=raw),
        patch.object(navigation, "_one", return_value=button),
    ):
        result = navigate(surface, None, 0)
        assert result.dropdown == "unchanged"
        toggle.assert_not_called()

    surface = _surface()

    with (
        patch.object(surface, "_popup", side_effect=[None, box]),
        patch.object(surface, "_wait_popup", side_effect=[box, None]),
        patch.object(surface, "_toggle") as toggle,
        patch.object(surface, "_rows", return_value=[(entry, Mock())]),
        patch.object(surface, "_snapshot", return_value=raw),
        patch.object(navigation, "_one", side_effect=[button, None]),
    ):
        result = navigate(surface, None, 0)
        assert result.dropdown == "restored"
        assert [call.args for call in toggle.call_args_list] == [(True,), (False,)]


def test_closed_row() -> None:
    """Select by exact NameText in the popup and require independent tab readback."""
    surface = _surface()

    initial = _observe()
    after = _observe(tabs=("Main", "Check", "Review", "End", "Hidden"), active=("Hidden",))
    item = Mock(CurrentIsOffscreen=False)

    with (
        patch.object(surface, "observe", return_value=initial),
        patch.object(surface, "readback", side_effect=[initial, after]),
        patch.object(surface, "_guard"),
        patch.object(surface, "_popup", return_value=Mock()),
        patch.object(surface, "_inventory", return_value=[(initial.entries[2], item)]),
        patch.object(navigation, "_pattern", return_value=None),
        patch.object(navigation, "_one", return_value=Mock(CurrentName="Hidden")),
        patch.object(
            surface, "_click", side_effect=lambda *_: setattr(surface, "dispatched", True)
        ) as click,
    ):
        outcome = navigate(surface, "Hidden", 0)
        assert outcome.status == "selected" and outcome.view.current == "Hidden"
        click.assert_called_once()
        assert click.call_args.args[0] is item and click.call_args.args[2] == 2


@pytest.mark.parametrize(
    "case",
    [
        "passive",
        "activated",
        "foreign",
        "focus",
        "menu",
        "sibling",
        "owner",
        "interactive",
        "tip_focus",
        "replaced",
        "tip_pid",
        "popup_focusable",
    ],
)
def test_subflow_hover_popup(case: str) -> None:
    """A nonactivating Designer tooltip must never be mistaken for the inventory."""
    surface = _surface()
    surface.opened = False
    gui = surface.gui
    gui.GetWindow.return_value = 10 if case == "owner" else surface.hwnd
    gui.GetForegroundWindow.return_value = 8 if case == "focus" else surface.hwnd
    gui.GetWindowLong.return_value = 0 if case == "activated" else 4
    constants = Mock(WS_EX_NOACTIVATE=4)
    surface.window.con = constants
    popup = Mock(
        CurrentClassName="Popup",
        CurrentNativeWindowHandle=8,
        CurrentProcessId=3 if case == "foreign" else surface.pid,
        CurrentHasKeyboardFocus=False,
        CurrentIsKeyboardFocusable=case == "popup_focusable",
    )
    tip = Mock(
        CurrentProcessId=99 if case == "tip_pid" else surface.pid,
        CurrentControlType=surface.lib.UIA_ToolTipControlTypeId,
        CurrentClassName="ContextMenu" if case == "menu" else "ToolTip",
        CurrentIsKeyboardFocusable=case == "interactive",
        CurrentHasKeyboardFocus=case == "tip_focus",
    )

    if case == "replaced":
        gui.GetWindow.side_effect = [surface.hwnd, 99]

    popup.FindAll.return_value.Length = 2 if case == "sibling" else 1
    popup.FindAll.return_value.GetElement.return_value = tip

    with (
        patch.object(navigation, "child_windows", return_value=[popup]),
        patch.object(navigation, "_one", return_value=None),
    ):
        if case == "passive":
            assert surface._popup() is None

        else:
            with pytest.raises(UnsafeView, match="DESIGNER_BLOCKED"):
                surface._popup()


def test_popup_dismissed_before_dispatch() -> None:
    """Abort when our popup vanishes after validation, without reopening or clicking."""
    surface = _surface()

    initial = _observe()
    surface.opened = True
    surface.popup_id = [7]

    with (
        patch.object(surface, "observe", return_value=initial),
        patch.object(surface, "readback", return_value=initial),
        patch.object(surface, "_popup", return_value=None),
        patch.object(surface, "_toggle") as toggle,
        patch.object(surface, "_click") as click,
    ):
        outcome = navigate(surface, "Hidden", 0)

    assert outcome.status == "BLOCKED" and outcome.changed is False
    assert outcome.view.diagnostics == ["VIEW_CHANGED"] and not outcome.view.complete
    toggle.assert_not_called()
    click.assert_not_called()


@pytest.mark.parametrize(
    ("foreground", "owner", "process", "restored"),
    [(1, 1, 2, True), (3, 1, 2, False), (1, 4, 2, False), (1, 1, 5, False)],
)
def test_expansion_focus(foreground: int, owner: int, process: int, restored: bool) -> None:
    """Allow expansion to focus only the Designer that owns the new popup."""
    gui = Mock()
    gui.IsIconic.return_value = False
    gui.GetForegroundWindow.return_value = 9
    gui.GetWindow.return_value = owner
    gui.SetForegroundWindow.side_effect = OSError()

    with patch.object(navigation, "import_module", return_value=gui):
        surface = NativeSurface(Mock(), Mock(), Mock(), 1, 2)

    popup = Mock(CurrentClassName="Popup", CurrentNativeWindowHandle=8, CurrentProcessId=process)
    box = Mock(CurrentProcessId=2, GetRuntimeId=lambda: [7])
    button = Mock(CurrentProcessId=2, CurrentName="Subflows (1)")
    pattern = Mock()
    entry = Entry(name="Main", display="Main")
    raw = _observe(("Main",), ("Main",))
    windows: list[Mock] = []

    def expand() -> None:
        gui.GetForegroundWindow.return_value = foreground
        windows.append(popup)

    def control(uia: object, lib: object, parent: object, key: SubflowControl) -> Mock | None:
        if key == SubflowControl.DROPDOWN_BUTTON:
            return button

        if key == SubflowControl.LIST_VIEW and windows:
            return box

        return None

    pattern.Expand.side_effect = expand
    pattern.Collapse.side_effect = windows.clear

    with (
        patch.object(navigation, "child_windows", return_value=windows),
        patch.object(navigation, "_one", side_effect=control),
        patch.object(navigation, "_pattern", return_value=pattern),
        patch.object(surface, "_rows", return_value=[(entry, Mock())]),
        patch.object(surface, "_snapshot", return_value=raw),
    ):
        if restored:
            assert navigate(surface, None, 0).dropdown == "restored"
            pattern.Collapse.assert_called_once()

        elif foreground != 1:
            assert navigate(surface, None, 0).dropdown == "unknown"
            pattern.Collapse.assert_not_called()

        else:
            with pytest.raises(UnsafeView, match="FOCUS_REQUIRED"):
                navigate(surface, None, 0)

            pattern.Collapse.assert_not_called()


@pytest.mark.parametrize("count", [1, 2])
def test_targeted_click(count: int) -> None:
    """Recheck the hit and send one bounded press and release per click."""
    gui = Mock()
    gui.IsIconic.return_value = False
    gui.GetForegroundWindow.return_value = 1
    gui.WindowFromPoint.return_value = 8
    gui.GetAncestor.return_value = 1
    gui.ScreenToClient.return_value = (7, 11)

    proc = Mock()
    proc.GetWindowThreadProcessId.return_value = (9, 2)
    con = Mock()
    api = Mock()
    modules = {"win32gui": gui, "win32con": con, "win32process": proc, "win32api": api}
    label = Mock(CurrentProcessId=2, CurrentIsOffscreen=False)
    label.CurrentBoundingRectangle = Mock(left=10, right=30, top=40, bottom=50)

    with patch.object(navigation, "import_module", side_effect=modules.__getitem__):
        surface = NativeSurface(Mock(), Mock(), Mock(), 1, 2)
        surface._click(label, label, count)

    assert surface.uia.CompareElements.call_count == count
    assert gui.GetAncestor.call_args_list == [call(8, con.GA_ROOTOWNER)] * count
    assert gui.ScreenToClient.call_args_list == [call(8, (20, 45))] * count
    assert api.MAKELONG.call_args_list == [call(7, 11)] * count

    location = api.MAKELONG.return_value
    pair = [
        call(8, con.WM_LBUTTONDOWN, con.MK_LBUTTON, location, con.SMTO_ABORTIFHUNG, 200),
        call(8, con.WM_LBUTTONUP, 0, location, con.SMTO_ABORTIFHUNG, 200),
    ]

    assert gui.SendMessageTimeout.call_args_list == pair * count


def test_lost_focus() -> None:
    """Do not send a window message when the operator has switched applications."""
    gui = Mock()
    gui.IsIconic.return_value = False
    gui.GetForegroundWindow.side_effect = [1, 3]

    with patch.object(navigation, "import_module", return_value=gui):
        surface = NativeSurface(Mock(), Mock(), Mock(), 1, 2)

        with pytest.raises(UnsafeView):
            surface._click(Mock(), Mock(), 2)

    gui.SendMessageTimeout.assert_not_called()


def test_late_materialization() -> None:
    """Rescan a temporary missing tab strip before reporting selection."""
    stable = _observe()
    transient = stable.model_copy(update={"tabs": [], "tabs_complete": False})
    surface = Fake(stable)

    with patch.object(surface, "observe", side_effect=[transient, stable]) as observe:
        result = navigate(surface, None)

    assert result.view.current == "Main" and observe.call_count == 2


def test_dispatch_exception() -> None:
    """A provider failure after dispatch still requires readback, never a second attempt."""
    surface = Fake(_observe(), _observe(active=("Review",)))

    def fail_after_dispatch(name: str, before: Observation) -> None:
        Fake.activate(surface, name, before)
        raise RuntimeError("sensitive")

    with patch.object(surface, "activate", side_effect=fail_after_dispatch) as dispatch:
        outcome = navigate(surface, "Review", 0)

    dispatch.assert_called_once()
    assert outcome.status == "selected" and "sensitive" not in outcome.model_dump_json()


def test_pattern_fallback() -> None:
    """An unavailable pattern permits fallback. A disabled control must stop the attempt."""
    node = Mock()

    class NativeError(Exception):
        """Simulate a COM provider status."""

        hresult = -2147220988

    error = NativeError()
    node.GetCurrentPattern.side_effect = error
    assert _pattern(node, 10000, Mock()) is None

    error.hresult = -2147220992

    with pytest.raises(NativeError):
        _pattern(node, 10000, Mock())


@pytest.mark.parametrize(
    ("started", "current", "status", "changed", "diagnostics"),
    [
        (False, "A", "BLOCKED", False, ["CONTROL_UNAVAILABLE"]),
        (False, "B", "BLOCKED", None, ["CONTROL_UNAVAILABLE", "VIEW_CHANGED"]),
        (False, "C", "BLOCKED", None, ["CONTROL_UNAVAILABLE", "VIEW_CHANGED"]),
        (True, "B", "selected", True, []),
        (True, "A", "SELECTION_UNCERTAIN", None, ["SELECTION_UNCONFIRMED"]),
    ],
)
def test_selection_provider_failure(
    started: bool, current: str, status: str, changed: bool | None, diagnostics: list[str]
) -> None:
    """Preserve dispatch evidence across private serialization and the public session response."""
    surface = _surface()
    labels = ("A", "B") if current != "C" else ("A", "B", "C")
    nodes = [Mock(CurrentName=name, CurrentProcessId=2) for name in labels]
    strip = Mock()
    active = ["A"]
    pattern = Mock()
    target = nodes[1]
    target.GetCurrentPattern.return_value.QueryInterface.return_value = pattern
    selection = strip.GetCurrentPattern.return_value.QueryInterface.return_value

    for i, node in enumerate(nodes):
        node.GetRuntimeId.return_value = [i]
        node.GetCurrentPropertyValue.side_effect = lambda prop: (
            len(labels) if prop is surface.lib.UIA_SizeOfSetPropertyId else False
        )

    def inspect(*args: object) -> tuple[Mock, list[Mock], list[Tab]]:
        chosen = nodes[labels.index(active[0])]
        selection.GetCurrentSelection.return_value = Mock(Length=1, GetElement=lambda i: chosen)

        return strip, nodes, [Tab(display=n.CurrentName, selected=n is chosen) for n in nodes]

    def fail(*args: object) -> None:
        active[0] = current
        raise RuntimeError("private-marker")

    if started:
        pattern.Select.side_effect = fail

    else:
        target.GetCurrentPattern.side_effect = fail

    with (
        patch.object(navigation, "tabs", side_effect=inspect),
        patch.object(navigation, "_tab_items", side_effect=inspect),
        patch.object(surface, "_popup", return_value=None),
        patch("power_automate_mcp.subflows.monotonic", side_effect=[0.0, 1.0]),
    ):
        outcome = surface.run("B")

    target.GetCurrentPattern.assert_called_once_with(surface.lib.UIA_SelectionItemPatternId)
    assert pattern.Select.call_count == int(started)
    assert surface.dispatched is started
    scan = Scan.model_validate_json(Scan(outcome=outcome).model_dump_json())

    async def run() -> None:
        adapter = Adapter()
        service = Sessions(adapter)
        session = await _bind(service)

        with patch.object(adapter, "scan", return_value=scan):
            result = await service.subflows(SelectSubflow(session_id=session, name="B"))

        assert result.previous == "A" and result.current == current
        assert result.status == status
        assert result.changed is changed
        assert result.diagnostics == diagnostics
        assert result.view_revision is None and not result.inventory_complete
        assert "private-marker" not in result.model_dump_json()

    asyncio.run(run())
