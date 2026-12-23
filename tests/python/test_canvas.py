"""Exercise bounded reads, navigation witnesses and confirmed visual changes."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from time import monotonic
from typing import Any
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from power_automate_mcp.automation.canvas import Canvas, delimit
from power_automate_mcp.automation.reading import Changed, Frame, Inactive, Row, read
from power_automate_mcp.automation.uia import NO_SCROLL_PERCENT, UiaError
from power_automate_mcp.automation.windows import _tab
from power_automate_mcp.automation.worker import Worker
from power_automate_mcp.canvas import (
    Action,
    Block,
    CanvasPage,
    CanvasRequest,
    Interval,
    ReadActions,
)
from power_automate_mcp.designer import CanvasControl, action_count
from power_automate_mcp.environment import Evidence
from power_automate_mcp.sessions import Bind, Discover, Identity, Navigation, Scan, Sessions, Window
from power_automate_mcp.subflows import Tab
from power_automate_mcp.view import DesignerStatusRequest


def _request(start: int = 1, end: int = 5, previous: CanvasPage | None = None) -> CanvasRequest:
    return CanvasRequest(
        interval=Interval(start=start, end=end), previous=previous, deadline=monotonic() + 10
    )


def _row(n: int, ordinal: int, label: str = "Comment", block: Block | None = None) -> Row:
    return Row(Action(position=n, name=label, block=block), ordinal, True)


class Fixture:
    """Model two nested Regions and a distant terminal viewport."""

    def __init__(self) -> None:
        """Start with both Regions closed and no selected rows."""
        self.closed = {1, 2}
        self.spans = {1: 7, 2: 6}
        self.total = 40
        self.window = 10
        self.offset = 0
        self.focus: int | None = 0
        self.foreground = True
        self.unselected = True
        self.tab = 1
        self.calls: list[int] = []
        self.travels: list[int | None] = []
        self.hidden: set[int] = set()
        self.labels: dict[int, str] = {}

    def observe(self) -> Frame:
        """Expose margins independently of projected numbering."""
        visible = [
            n
            for n in range(1, self.total + 1)
            if not any(a < n < self.spans[a] for a in self.closed)
        ]
        records = {}

        for ordinal, n in enumerate(visible, 1):
            if not self.offset < ordinal <= self.offset + self.window or n in self.hidden:
                continue

            if n in self.spans:
                block = Block(
                    expanded=n not in self.closed,
                    action_count=self.spans[n] - n - 1,
                    end_position=None,
                )
                records[n] = _row(n, ordinal, "Region", block)

            elif n in self.spans.values():
                records[n] = _row(n, ordinal, "End region")

            else:
                records[n] = _row(n, ordinal, self.labels.get(n, "Comment"))

        terminal = self.total if self.offset + self.window >= len(visible) else None

        return Frame(
            delimit(records),
            len(visible),
            terminal,
            float(self.offset),
            self.foreground,
            self.focus,
            self.unselected,
            (self.tab,),
            (9,),
        )

    def activate(self) -> None:
        """Honor a single activation."""
        self.foreground = True

    def prepare_toggle(self, position: int) -> Callable[[], None]:
        """Bind a toggle without issuing it."""
        return partial(self.toggle, position)

    def prepare_travel(self, ordinal: int | None) -> Callable[[], None]:
        """Bind the materialization or scroll command."""
        return partial(self.travel, ordinal)

    def prepare_top(self) -> Callable[[], None]:
        """Bind the return scroll."""
        return self.top

    def prepare_focus_canvas(self) -> Callable[[], None]:
        """Bind the focus command."""
        return self.focus_canvas

    def toggle(self, position: int) -> None:
        """Record the actual order of presentation changes."""
        self.calls.append(position)
        self.closed.symmetric_difference_update({position})
        self.focus = position

    def focus_canvas(self) -> None:
        """Return keyboard focus without selecting an action."""
        self.focus = 0

    def travel(self, ordinal: int | None) -> None:
        """Simulate a fractional final scroll position."""
        self.travels.append(ordinal)
        # Bottom is a projected position even when a folded block hides rows.
        target = ordinal if ordinal is not None else self.observe().size
        assert target is not None
        self.offset = max(0, target - self.window)

    def top(self) -> None:
        """Restore the top viewport."""
        self.offset = 0


class Scanner:
    """Exercise the real session and reader with synthetic observations."""

    def __init__(self, fixture: Fixture) -> None:
        """Keep all native identifiers synthetic."""
        self.fixture = fixture
        self.target = Identity(
            pid=1,
            hwnd=2,
            created="now",
            runtime_id=[3],
            executable="private",
            flow="Test",
            desktop_session=1,
        )
        self.delay = 0.0

    async def scan(self, request: Navigation | None = None) -> Scan:
        """Observe a page on the same connection."""
        if request and request.canvas:
            await asyncio.sleep(self.delay)
            command = Navigation.model_validate_json(request.model_dump_json())
            assert command.canvas
            result = Scan(canvas=read(self.fixture, command.canvas))
            return Scan.model_validate_json(result.model_dump_json())

        return Scan(
            windows=[
                Window(
                    identity=self.target,
                    active_tab="Main",
                    blocked=False,
                    foreground=True,
                    evidence=Evidence(),
                )
            ]
        )


async def _bind(service: Sessions) -> str:
    (choice,) = (await service.discover(Discover())).candidates
    token = (await service.bind(Bind(candidate_id=choice.candidate_id))).session_id
    assert token
    return token


def test_designer_status_revalidates_binding() -> None:
    """Passive status reports identity and does not invent unobserved panel states."""

    async def exercise() -> None:
        fixture = Fixture()
        service = Sessions(Scanner(fixture))
        session = await _bind(service)
        result = await service.status(DesignerStatusRequest(session_id=session))

        assert result.status == "observed"
        assert result.flow == "Test" and result.active_subflow == "Main"
        assert result.view and result.view.panels.actions is None
        assert not fixture.calls and not fixture.travels
        assert (await service.status(DesignerStatusRequest(session_id="missing"))).status == (
            "INVALID_SESSION"
        )
        await service.close()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "fields",
    [
        {"start": 0},
        {"end": 4},
        {"start": 3, "end": 2},
        {"start": True},
        {"start": "1"},
        {"end": 1.2},
        {"start": 2, "cursor": "abc"},
        {"end": None, "cursor": "abc"},
        {"cursor": ""},
        {"limit": 25},
        {"subflow": ""},
        {"use_scroll": True},
    ],
)
def test_invalid(fields: dict[str, Any]) -> None:
    """Reject ambiguous and coercible requests."""
    with pytest.raises(ValidationError):
        ReadActions.model_validate({"session_id": "x", "subflow": "Main", **fields})


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(0 Actions)", 0),
        ("(1 Action)", 1),
        ("(2 Actions)", 2),
        ("(202 Actions)", 202),
        ("(1 Actions)", None),
        ("(0 Action)", None),
        ("prefix (3 Actions)", None),
        ("", None),
    ],
)
def test_count(text: str, expected: int | None) -> None:
    """The count is scoped to a complete localized token."""
    assert action_count(text) == expected


def test_block_evidence() -> None:
    """Conflicting, missing and unconfirmed endpoints must not drive expansion."""
    for count, expanded in ((None, False), (2, True), (2, None), (3, False)):
        block = Block(expanded=expanded, action_count=count, end_position=None)
        result = delimit({1: _row(1, 1, "Region", block), 4: _row(4, 2, "End region")})[
            1
        ].action.block
        assert result and result.end_position is None

    closed = Block(expanded=False, action_count=2, end_position=None)
    rows = delimit({1: _row(1, 1, "Region", closed), 4: _row(4, 2, "End")})
    assert rows[1].action.block == Block(expanded=None, action_count=None, end_position=None)
    zero = Block(expanded=False, action_count=0, end_position=None)
    assert delimit({1: _row(1, 1, "Region", zero), 2: _row(2, 2, "End region")})[
        1
    ].action.block == Block(expanded=False, action_count=0, end_position=2)


def test_nested() -> None:
    """Open only ancestors of gaps and preserve initial expansion metadata."""
    f = Fixture()
    f.foreground = False
    outer = read(f, _request(1, 1))
    assert not f.foreground and not f.calls
    assert outer.page and outer.page.items[0].block == Block(
        expanded=False, action_count=5, end_position=7
    )
    result = read(f, _request(1, 7))
    assert result.restoration == "not_restored" and result.page
    assert [a.position for a in result.page.items] == list(range(1, 8))
    assert result.page.items[0].block == outer.page.items[0].block
    assert f.calls == [1, 2] and not f.closed and f.focus == 0

    f.closed = {2}
    f.calls.clear()
    assert read(f, _request(3, 4)).page
    assert f.calls == [2] and not f.closed


def test_passive_partial_and_deadline() -> None:
    """A busy or unconfirmed view cannot authorize a transition."""
    f = Fixture()
    f.unselected = False
    result = read(f, _request())
    assert result.page and [a.position for a in result.page.items] == [1]
    assert not f.calls

    f.unselected = True
    f.focus = None
    assert "FOCUS_REQUIRED" in read(f, _request()).diagnostics
    f.focus = 0
    result = read(
        f, CanvasRequest(interval=Interval(start=3, end=3), previous=None, deadline=monotonic())
    )
    assert result.page and not result.page.items and result.diagnostics == ["BUDGET_EXHAUSTED"]
    assert not f.calls


def test_virtual_and_end() -> None:
    """Confirm endpoint by independent evidence and leave each destination in view."""
    f = Fixture()
    f.closed.clear()
    for a, b in ((9, 13), (38, 40)):
        # The last jump is beyond the projected size on the closed fixture.
        if a == 38:
            f.closed = {1, 2}

        result = read(f, _request(a, b))
        assert result.page and [r.position for r in result.page.items] == list(range(a, b + 1))
        assert result.restoration == "not_restored" and f.offset == (3 if a == 9 else 25)

    assert result.page and result.page.total == 40
    assert f.travels == [13, None]


@pytest.mark.parametrize("start,end", [(26, 32), (26, 33), (26, 50), (317, 321), (1, 321)])
def test_bounded_travel_advances_through_large_intervals(start: int, end: int) -> None:
    """Progress through reachable viewports instead of refusing a distant endpoint."""
    fixture = Fixture()
    fixture.closed.clear()
    fixture.spans.clear()
    fixture.total = 321
    fixture.window = 17

    result = read(fixture, _request(start, end))

    assert result.page
    assert [item.position for item in result.page.items] == list(range(start, end + 1))


@pytest.mark.parametrize("window", [6, 10, 12, 15, 17])
def test_bounded_travel_covers_thirteen_pages(window: int) -> None:
    """Each synthetic page covers its interval without duplicates or omissions."""
    fixture = Fixture()
    fixture.closed.clear()
    fixture.spans.clear()
    fixture.total = 321
    fixture.window = window
    positions: list[int] = []

    for start in range(1, 322, 25):
        result = read(fixture, _request(start, min(start + 24, 321)))
        assert result.page
        positions.extend(item.position for item in result.page.items)

    assert positions == list(range(1, 322))


def test_read_from_scrolled_canvas() -> None:
    """A request above the current viewport moves to the top and reports the change."""
    fixture = Fixture()
    fixture.closed.clear()
    fixture.spans.clear()
    fixture.total = 40
    fixture.offset = 20

    result = read(fixture, _request(1, 5))

    assert result.page
    assert [item.position for item in result.page.items] == list(range(1, 6))
    assert result.restoration == "not_restored"
    assert fixture.offset == 0


def test_cursor_covers_thirteen_pages() -> None:
    """Continue through the session and worker serialization boundaries."""
    asyncio.run(_cursor_covers_thirteen_pages())


async def _cursor_covers_thirteen_pages() -> None:
    fixture = Fixture()
    fixture.closed.clear()
    fixture.spans.clear()
    fixture.total = 321
    fixture.window = 17
    service = Sessions(Scanner(fixture))
    session = await _bind(service)
    request = ReadActions(session_id=session, subflow="Main", start=1, end=321)
    positions: list[int] = []

    for page_number in range(13):
        result = await service.actions(request)
        assert result.complete and not result.gaps
        positions.extend(item.position for item in result.items)

        if page_number < 12:
            assert result.next_cursor
            request = ReadActions(session_id=session, subflow="Main", cursor=result.next_cursor)

        else:
            assert result.next_cursor is None

    assert positions == list(range(1, 322))


def test_delayed_error() -> None:
    """A provider exception may precede the effect. Never replay the toggle."""
    f = Fixture()
    pending = []
    original = f.observe

    toggle = f.toggle

    def dispatch(n: int) -> None:
        if not f.calls:
            pending.extend([n, 0])
            raise RuntimeError("untrusted")

        toggle(n)

    def late() -> Frame:
        if pending:
            position = pending.pop()

            if position:
                toggle(position)

        return original()

    with patch.object(f, "observe", late), patch.object(f, "toggle", dispatch):
        result = read(f, _request(2, 2))

    assert (
        result.page and result.restoration == "not_restored" and f.calls == [1] and f.closed == {2}
    )


@pytest.mark.parametrize("failure", ["selection", "tab", "focus", "collapse", "no_effect"])
def test_interference(failure: str) -> None:
    """Do not overwrite a changed selection or retry an uncertain dispatch."""
    f = Fixture()
    toggle = f.toggle

    def dispatch(n: int) -> None:
        if failure == "no_effect":
            raise RuntimeError("sensitive")

        toggle(n)

        if failure == "selection":
            f.unselected = False

        elif failure == "tab":
            f.tab += 1

        elif failure == "focus":
            f.focus = 8

        elif failure == "collapse":
            f.closed.add(n)

    with (
        patch.object(f, "toggle", side_effect=dispatch) as send,
        patch("power_automate_mcp.automation.reading._SETTLE_S", 0.0),
    ):
        result = read(f, _request(2, 2))

    assert not result.page and result.restoration == "unknown"
    assert "sensitive" not in result.model_dump_json()
    assert send.call_count == 1


def test_unavailable() -> None:
    """Fail closed on a missing or inactive tab and unsupported platforms."""
    surface = Mock()

    for error, reason in (
        (Inactive(), "SELECT_SUBFLOW_FIRST"),
        (Changed(), "VIEW_CHANGED"),
        (RuntimeError("private"), "CANVAS_UNAVAILABLE"),
    ):
        surface.observe.side_effect = error
        result = read(surface, _request())
        assert result.page is None and result.diagnostics == [reason]

    with patch("sys.platform", "linux"):
        assert asyncio.run(Worker().scan()).failure == "UNSUPPORTED_PLATFORM"


def test_pages_and_privacy() -> None:
    """Protect partial pages, duplicates, private labels and scope."""

    async def run() -> None:
        f = Fixture()
        f.window = 60
        f.closed.clear()
        f.hidden = {8}
        f.labels[9] = "private business text"
        service = Sessions(Scanner(f))
        session = await _bind(service)
        request = ReadActions(session_id=session, subflow="Main", start=1, end=60)
        first = await service.actions(request)
        assert first.status == "partial" and first.gaps == [8] and first.next_cursor
        assert first.processed == Interval(start=1, end=25) and len(first.items) == 24
        assert "private" not in first.model_dump_json() and first.items[7].name is None
        assert first.items[7].position == 9 and len({a.ref for a in first.items}) == 24
        assert first.revision == (await service.actions(request)).revision
        cursor = ReadActions(session_id=session, subflow="Main", cursor=first.next_cursor)
        tail = await service.actions(cursor)
        assert tail.processed == Interval(start=26, end=40) and tail.complete
        assert not tail.next_cursor and tail.logical_total == 40
        assert tail.diagnostics == ["END_OF_SUBFLOW"]

        for key, value in (
            ("cursor", "bad"),
            ("subflow", "main"),
            ("session_id", await _bind(service)),
        ):
            assert (
                await service.actions(cursor.model_copy(update={key: value}))
            ).status == "STALE_CURSOR"

        f.hidden.clear()
        assert (await service.actions(cursor)).status == "STALE_CURSOR"
        f.hidden = {8}
        f.labels[10] = "Wait"
        assert (await service.actions(cursor)).status == "STALE_CURSOR"
        await service.close()
        assert (await service.actions(cursor)).status == "INVALID_SESSION"

    asyncio.run(run())


def test_default_empty_and_timeout() -> None:
    """An empty, confirmed range differs from unavailable evidence or a killed worker."""

    async def run() -> None:
        f = Fixture()
        f.closed.clear()
        f.total = 0
        scanner = Scanner(f)
        service = Sessions(scanner, timeout_s=0.15)
        token = await _bind(service)
        request = ReadActions(session_id=token, subflow="Main")
        empty = await service.actions(request)
        assert empty.requested == Interval(start=1, end=25)
        assert (
            empty.logical_total == 0 and not empty.items and empty.complete and not empty.processed
        )

        f.total = 1
        single = await service.actions(request)
        assert single.processed == Interval(start=1, end=1) and single.complete
        outside = await service.actions(ReadActions(session_id=token, subflow="Main", start=2))
        assert outside.requested == Interval(start=2, end=26) and not outside.processed
        scanner.delay = 1
        timed = await service.actions(request)
        assert timed.status == "AUTOMATION_TIMEOUT" and timed.restoration == "unknown"
        task = asyncio.create_task(service.actions(request))
        await asyncio.sleep(0)
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        await service.close()

    asyncio.run(run())


def test_template_witnesses() -> None:
    """Read the WPF count only from the anonymously anchored TextBlock."""
    native = object.__new__(Canvas)
    native.pid = 4
    native.cache = Mock()
    native.buttons = {}
    native.openers = {}
    native.lib = Mock(
        UIA_TextControlTypeId=7,
        ToggleState_On=1,
        ToggleState_Off=0,
        UIA_IsOffscreenPropertyId=1,
        UIA_PositionInSetPropertyId=2,
        UIA_ToggleToggleStatePropertyId=3,
    )
    node = Mock(CurrentProcessId=4)
    node.GetCurrentPropertyValueEx.side_effect = lambda key, skip: (
        {1: False, 2: 3}[key] if skip else None
    )
    margin = Mock(CachedAutomationId=CanvasControl.MARGIN, CurrentName="22")
    count = Mock(
        CachedAutomationId="",
        CachedControlType=7,
        CachedClassName="TextBlock",
        CurrentName="(2 Actions)",
    )
    title = Mock(CachedAutomationId=CanvasControl.TITLE, CurrentName="Region")
    friendly = Mock(CachedAutomationId=CanvasControl.FRIENDLY, CurrentName="Region")
    button = Mock(CachedAutomationId=CanvasControl.TOGGLE)
    button.GetCurrentPropertyValueEx.side_effect = lambda key, skip: {1: False, 3: 0}[key]
    menu = Mock(CachedAutomationId=CanvasControl.MENU)
    children = [margin, count, menu, title, friendly, button]
    cached = node.BuildUpdatedCache.return_value.GetCachedChildren.return_value
    cached.Length = len(children)
    cached.GetElement.side_effect = children.__getitem__

    row = native._row(node)
    assert row and row.action.position == 22 and row.ordinal == 3
    assert row.action.block == Block(expanded=False, action_count=2, end_position=None)
    count.CachedClassName = "unrelated"
    row = native._row(node)
    assert row and row.action.block and row.action.block.action_count is None
    friendly.CurrentName = "private name"
    row = native._row(node)
    assert row and row.action.name is None and row.action.block is None
    native.flat_only = True

    with pytest.raises(Changed):
        native._row(node)

    button.GetCurrentPropertyValueEx.side_effect = lambda key, skip: True
    assert native._row(node)
    native.flat_only = False
    margin.CurrentName = "not a number"
    assert native._row(node) is None

    children.append(margin)
    cached.Length = len(children)

    with pytest.raises(Changed):
        native._row(node)


def test_terminal_requires_independent_evidence() -> None:
    """A fractional scroll can expose the last numbered row only offscreen."""
    native = object.__new__(Canvas)
    native.canvas = Mock()
    native.scroll = Mock(CurrentVerticallyScrollable=True)
    native.variant = Mock()
    provider = Mock()
    rows = {7: _row(7, 2), 8: Row(Action(position=8, name=None, block=None), 3, False)}
    items = [Mock(), Mock()]

    with patch.object(native, "_pattern", return_value=provider):
        provider.FindItemByProperty.return_value = None
        assert native._terminal(items, rows, 3) == 8
        assert native._terminal(items, rows, 0) is None
        assert native._terminal([], {}, None) is None
        native.scroll.CurrentVerticallyScrollable = False
        assert native._terminal([], {}, None) == 0
        provider.FindItemByProperty.return_value = Mock()
        assert native._terminal([], {}, None) is None
        assert native._terminal(items, rows, 3) is None


def test_ambiguous_active_name() -> None:
    """Refuse duplicate and unknown tab names before locating a canvas."""
    native = object.__new__(Canvas)
    native.name = "Main"
    native.key = None
    native.pid = 42
    native.uia = Mock()
    native.lib = Mock()
    active = Mock(CurrentName="Main")
    duplicate = [Tab(display="Main", selected=True), Tab(display="Main", selected=False)]

    with (
        patch.object(native, "_root"),
        patch("power_automate_mcp.automation.canvas.tabs") as tabs,
        patch("power_automate_mcp.automation.canvas.tab_name", return_value=None),
    ):
        tabs.return_value = (Mock(), [active, Mock()], duplicate)

        with pytest.raises(Inactive):
            native._locate()

        native.name = "Main, status"
        active.CurrentName = native.name
        tabs.return_value = (Mock(), [active], [Tab(display=native.name, selected=True)])

        with pytest.raises(Inactive):
            native._locate()


def test_exact_tab_name_uses_unique_native_child() -> None:
    """Decorated accessible names need a unique exact child owned by the Designer."""
    native = object.__new__(Canvas)
    native.name = "Review"
    native.pid = 42
    native.uia = Mock()
    native.lib = Mock()
    tab = Mock(CurrentName="Review, Local,", CurrentProcessId=42)
    child = Mock(
        CurrentName="Review",
        CurrentProcessId=42,
        CurrentClassName="TextBlock",
        CurrentAutomationId="",
    )

    with patch("power_automate_mcp.automation.navigation.elements", return_value=[child]) as find:
        assert native._exact_tab_name(tab)
        find.return_value = [child, child]
        assert not native._exact_tab_name(tab)
        child.CurrentProcessId = 99
        find.return_value = [child]
        assert not native._exact_tab_name(tab)


@pytest.mark.parametrize("name", ["Review", "Local", "Global", "Part, one", "Åção & test"])
def test_tab_identity_excludes_scope_indicator(name: str) -> None:
    """Status and the reader agree on the logical label even when scope has the same text."""
    native = object.__new__(Canvas)
    native.pid = 42
    native.uia = Mock()
    native.lib = Mock()
    node = Mock(CurrentName=f"{name}, Local,", CurrentProcessId=42)
    logical = Mock(
        CurrentName=name, CurrentProcessId=42, CurrentClassName="TextBlock", CurrentAutomationId=""
    )
    scope = Mock(
        CurrentName="Local",
        CurrentProcessId=42,
        CurrentClassName="TextBlock",
        CurrentAutomationId="FunctionLocalIndicator",
    )
    root = Mock(CurrentProcessId=42)
    states = [Tab(display=node.CurrentName, selected=True)]

    with (
        patch("power_automate_mcp.automation.navigation.elements", return_value=[logical, scope]),
        patch("power_automate_mcp.automation.windows.tabs", return_value=(Mock(), [node], states)),
    ):
        assert _tab(native.uia, native.lib, root) == (name, False)
        native.name = name
        assert native._exact_tab_name(node)

        if name != "Local":
            native.name = "Local"
            assert not native._exact_tab_name(node)


def test_ambiguous_undecorated_tab_names_are_rejected() -> None:
    """Two differently decorated tabs with the same exact name cannot identify a target."""
    native = object.__new__(Canvas)
    native.name = "Review"
    native.key = None
    native.pid = 42
    native.uia = Mock()
    native.lib = Mock()
    nodes = [Mock(), Mock()]
    states = [Tab(display="Review, Local,", selected=True), Tab(display="Review", selected=False)]

    with (
        patch.object(native, "_root"),
        patch.object(native, "_exact_tab_name", return_value=True),
        patch("power_automate_mcp.automation.canvas.tab_name", return_value="Review"),
        patch("power_automate_mcp.automation.canvas.tabs", return_value=(Mock(), nodes, states)),
        pytest.raises(Inactive),
    ):
        native._locate()


def test_status_rejects_duplicate_and_unknown_logical_names() -> None:
    """A selected tab does not establish identity when another tab is ambiguous."""
    nodes = [Mock(), Mock()]
    states = [Tab(display="Review, Local,", selected=True), Tab(display="Review", selected=False)]

    for names in (["Review", "Review"], ["Review", None]):
        with (
            patch(
                "power_automate_mcp.automation.windows.tabs", return_value=(Mock(), nodes, states)
            ),
            patch("power_automate_mcp.automation.windows.tab_name", side_effect=names),
        ):
            assert _tab(Mock(), Mock(), Mock(CurrentProcessId=42)) == (None, False)


def test_replay_does_not_skip_or_repeat_travel() -> None:
    """A newly requested row observed during replay needs no second realization."""
    f = Fixture()
    f.closed.clear()
    travel = f.travel

    def materialize(ordinal: int | None) -> None:
        travel(ordinal)

        if ordinal == 12:
            f.offset += 1

    with patch.object(f, "travel", materialize):
        previous = read(f, _request(9, 12)).page
        assert previous
        f.travels.clear()
        next_page = read(f, _request(13, 13, previous))

    assert next_page.page and next_page.page.items[0].position == 13
    assert not f.travels and f.offset == 3

    f.travels.clear()
    f.tab += 1
    assert read(f, _request(13, 13, previous)).diagnostics == ["STALE_CURSOR"]
    assert not f.travels


def test_stale_row_is_local() -> None:
    """Never renumber a missing middle margin or suppress unrelated provider errors."""
    native = object.__new__(Canvas)
    lost = RuntimeError()
    vars(lost)["hresult"] = UiaError.ELEMENT_NOT_AVAILABLE
    items = [Mock(), Mock(), Mock()]

    with (
        patch.object(native, "_property", return_value=3),
        patch.object(native, "_row", side_effect=[_row(7, 1), lost, _row(9, 3)]),
    ):
        rows, size = native._index(items)

    assert list(rows) == [7, 9] and size == 3

    with patch.object(native, "_property", side_effect=RuntimeError()), pytest.raises(RuntimeError):
        native._index(items)


def test_external_expansion_during_lookup() -> None:
    """A failed pattern lookup cannot own an external expansion on the next sample."""
    f = Fixture()
    observe = f.observe
    toggle = f.prepare_toggle
    pending = False

    def lookup(n: int) -> Callable[[], None]:
        nonlocal pending

        if not f.calls and n in f.closed:
            pending = True
            raise RuntimeError("private pattern error")

        return toggle(n)

    def sample() -> Frame:
        nonlocal pending

        if pending:
            pending = False
            f.closed.remove(1)
            f.focus = 1

        return observe()

    with patch.object(f, "prepare_toggle", lookup), patch.object(f, "observe", sample):
        result = read(f, _request(2, 2))
        f.observe()

    assert f.calls == [] and f.closed == {2}
    assert result.page is None and result.restoration == "unnecessary"
    assert result.diagnostics == ["CANVAS_UNAVAILABLE"]


@pytest.mark.parametrize(("end", "low_budget"), [(30, False), (55, True)])
def test_reconfirmed_endpoint(end: int, low_budget: bool) -> None:
    """Keep a fresh endpoint even when rechecking earlier positions consumes the budget."""

    async def run() -> None:
        f = Fixture()
        f.closed.clear()
        f.total = 30
        f.window = 15
        service = Sessions(Scanner(f))
        token = await _bind(service)
        travel = f.travel

        def terminal(ordinal: int | None) -> None:
            travel(ordinal)
            f.offset = 15

        def clock() -> float:
            exhausted = low_budget and len(f.travels) == 1 and f.offset == 0
            return monotonic() + (8 if exhausted else 0)

        with (
            patch.object(f, "travel", terminal),
            patch("power_automate_mcp.automation.reading.monotonic", clock),
        ):
            first = await service.actions(
                ReadActions(session_id=token, subflow="Main", start=1, end=end)
            )
            assert first.complete and first.logical_total == 30 and first.next_cursor
            tail = await service.actions(
                ReadActions(session_id=token, subflow="Main", cursor=first.next_cursor)
            )

        await service.close()
        assert tail.complete and tail.logical_total == 30 and not tail.next_cursor
        assert tail.processed == Interval(start=26, end=30)
        assert [item.position for item in tail.items] == list(range(26, 31))
        assert not tail.gaps and f.travels == [25]
        assert tail.diagnostics == (["END_OF_SUBFLOW"] if end > 30 else [])

    asyncio.run(run())


@pytest.mark.parametrize("position", [18, 40])
def test_external_scroll_during_lookup(position: int) -> None:
    """An external scroll matching the target cannot authorize returning to the top."""
    f = Fixture()

    def failed(ordinal: int | None) -> Callable[[], None]:
        f.offset = (ordinal or f.total) - f.window
        raise RuntimeError("lookup")

    with patch.object(f, "prepare_travel", failed), patch.object(f, "top") as top:
        result = read(f, _request(position, position))

    assert result.page is None and result.restoration == "unnecessary"
    assert result.diagnostics == ["CANVAS_UNAVAILABLE"]
    assert f.travels == [] and top.call_count == 0 and f.offset > 0


@pytest.mark.parametrize("command", ["toggle", "focus_canvas", "travel"])
def test_failed_followup_preparation(command: str) -> None:
    """A prior dispatch never establishes authorship of an external follow-up change."""
    f = Fixture()
    prepare: Callable[..., Callable[[], None]] = getattr(f, "prepare_" + command)

    def lookup(*args: int) -> Callable[[], None]:
        if command == "toggle":
            if not f.calls:
                return prepare(*args)

            f.closed.remove(2)

        elif command == "focus_canvas":
            f.focus = 0

        else:
            f.offset = 1

        raise RuntimeError("lookup")

    with (
        patch.object(f, "prepare_" + command, lookup),
        patch.object(f, "top", wraps=f.top) as top,
        patch.object(f, "focus_canvas", wraps=f.focus_canvas) as focus,
    ):
        result = read(f, _request(1, 25))

    assert result.page is None and result.restoration == "unknown"
    assert result.diagnostics == ["CANVAS_UNAVAILABLE", "RESTORATION_UNCONFIRMED"]
    assert f.calls == ([1, 2] if command == "travel" else [1])
    assert not f.travels and not top.called
    assert focus.call_count == {"toggle": 1, "focus_canvas": 0, "travel": 2}[command]


@pytest.mark.parametrize("command", ["toggle", "focus_canvas", "travel", "top"])
def test_error_after_acceptance(command: str) -> None:
    """Verify applied commands after a provider error without issuing duplicates."""
    f = Fixture()
    original = getattr(f, command)
    position = {"travel": 18, "top": 1}.get(command, 2)
    if command == "top":
        f.offset = 3

    def accepted(*args: int) -> None:
        original(*args)
        raise RuntimeError("provider")

    with patch.object(f, command, side_effect=accepted) as send:
        result = read(f, _request(position, position))

    assert result.page and result.restoration == "not_restored" and not result.diagnostics
    assert send.call_count == 1 and f.focus == 0
    assert f.closed == ({1, 2} if command in ("travel", "top") else {2})
    assert f.offset == (3 if command == "travel" else 0)


def test_visible_margin_does_not_scroll() -> None:
    """A visible request stays passive even with an existing scroll offset."""
    f = Fixture()
    f.closed.clear()
    f.offset = 20
    with patch.object(f, "top", wraps=f.top) as top:
        result = read(f, _request(23, 23))

    assert result.page and [a.position for a in result.page.items] == [23]
    assert not top.called and not f.travels and f.offset == 20
    assert result.restoration == "unnecessary"


@pytest.mark.parametrize("drift", ["scroll", "tab", "label", "projection", "canvas"])
def test_changed_endpoint_precedes_interaction(drift: str) -> None:
    """Validate the saved final viewport before touching a stale target."""
    f = Fixture()
    f.closed.clear()
    previous = read(f, _request(1, 25)).page
    assert previous and f.offset == 15
    f.travels.clear()
    if drift == "scroll":
        f.offset -= 1

    elif drift == "tab":
        f.tab += 1

    elif drift == "label":
        f.labels[22] = "Wait"

    elif drift == "projection":
        f.total += 1

    else:
        previous = previous.model_copy(update={"canvas": [77]})

    with patch.object(f, "top", wraps=f.top) as top:
        result = read(f, _request(26, 40, previous))

    assert result.page is None and result.diagnostics == ["STALE_CURSOR"]
    assert not f.travels and not f.calls and not top.called


@pytest.mark.parametrize("new_total", [80, 81])
def test_start_at_end_rechecks_terminal_evidence(new_total: int) -> None:
    """A read starting at the end can continue after leaving the last viewport."""
    f = Fixture()
    f.spans.clear()
    f.closed.clear()
    f.total = 80
    f.offset = 70
    previous = read(f, _request(1, 25)).page
    assert previous and previous.total == 80 and f.offset < 70
    f.total = new_total
    result = read(f, _request(26, 50, previous))

    if new_total == 80:
        assert result.page and result.page.total == 80
        assert [item.position for item in result.page.items] == list(range(26, 51))

    else:
        assert not result.page and result.diagnostics == ["STALE_CURSOR"]


@pytest.mark.parametrize("drift", [False, True])
def test_revalidate_expanded_page(drift: bool) -> None:
    """Accept our own two expansions but reject a change outside the last viewport."""
    f = Fixture()
    previous = read(f, _request(1, 25)).page
    assert previous and previous.items[0].block and previous.items[0].block.expanded is False
    assert not f.closed and f.calls == [1, 2] and f.offset == 15
    if drift:
        f.labels[8] = "Wait"

    request = _request(26, 40, previous)
    tail = read(f, CanvasRequest.model_validate_json(request.model_dump_json()))
    assert f.calls == [1, 2] and not f.closed
    if drift:
        assert not tail.page and tail.diagnostics == ["STALE_CURSOR"]

    else:
        assert tail.page and [a.position for a in tail.page.items] == list(range(26, 41))
        assert tail.page.total == 40 and f.offset == 30


@pytest.mark.parametrize("change", ["lost", "total", "projection", "tab", "label", "margin"])
def test_endpoint_drift(change: str) -> None:
    """Require fresh, compatible evidence during replay and across the page boundary."""
    f = Fixture()
    f.window = f.total = 30
    f.closed.clear()
    previous = read(f, _request(1, 25)).page
    assert previous and previous.total == 30
    observe = f.observe
    samples = 0

    def changed() -> Frame:
        nonlocal samples
        samples += 1
        frame = observe()

        if change == "lost":
            return replace(frame, total=None)

        if samples <= 2:
            return frame

        if change == "total":
            return replace(frame, total=31)

        if change == "projection":
            return replace(frame, size=31)

        if change == "tab":
            return replace(frame, tab=(2,))

        if change == "margin":
            extra = replace(_row(31, 31), visible=False)
            return replace(frame, rows={**frame.rows, 31: extra}, total=None)

        return replace(frame, rows={**frame.rows, 26: _row(26, 26, "Wait")})

    with patch.object(f, "observe", changed):
        result = read(f, _request(26, 50, previous))

    assert not result.page and not f.calls and not f.travels
    assert result.diagnostics == (
        ["VIEW_CHANGED"] if change in ("tab", "margin") else ["STALE_CURSOR"]
    )


def test_native_preparation_binds_without_dispatch() -> None:
    """Resolve each native method and arguments before handing it to the reader."""
    native = object.__new__(Canvas)
    native.frame = Fixture().observe()
    native.pid = 1
    native.lib = Mock(ToggleState_Off=0)
    native.buttons = {1: Mock(CurrentProcessId=1)}
    native.openers = {1: Mock()}
    native.canvas = Mock()
    native.scroll = Mock()
    native.variant = Mock()
    native.uia = Mock()
    toggle, provider, virtual = Mock(), Mock(), Mock()
    provider.FindItemByProperty.return_value.GetRuntimeId.return_value = [1]

    with (
        patch.object(native, "_guard") as guard,
        patch.object(native, "_pattern", side_effect=[toggle, provider, virtual]),
        patch.object(native, "_property", side_effect=[True, False, 0, True]),
        patch.object(native, "_row", return_value=native.frame.rows[1]),
    ):
        commands = [
            native.prepare_toggle(1),
            native.prepare_travel(1),
            native.prepare_travel(None),
            native.prepare_top(),
            native.prepare_focus_canvas(),
        ]

    assert guard.call_count == len(commands)
    methods = [
        toggle.Toggle,
        virtual.Realize,
        native.scroll.SetScrollPercent,
        native.canvas.SetFocus,
    ]
    assert all(method.call_count == 0 for method in methods)
    del toggle.Toggle, virtual.Realize, native.scroll.SetScrollPercent, native.canvas.SetFocus

    for command in commands:
        command()

    assert [method.call_count for method in methods] == [1, 1, 2, 1]
    assert [call.args for call in methods[2].call_args_list] == [
        (NO_SCROLL_PERCENT, 100.0),
        (NO_SCROLL_PERCENT, 0.0),
    ]


@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize("size", [None, 99, 0, True])
def test_projection_size(index: int, size: int | None) -> None:
    """A readable margin is not authority to dispatch after a conflicting projection."""
    canvas = object.__new__(Canvas)
    items = [Mock(size=100, margin=_row(n, n)) for n in (54, 55, 56)]

    with (
        patch.object(canvas, "_property", side_effect=lambda item, key: item.size),
        patch.object(canvas, "_row", side_effect=lambda item: item.margin),
    ):
        assert canvas._index(items)[1] == 100
        items[index].size = size
        rows, observed = canvas._index(items)
        assert list(rows) == [54, 55, 56] and observed is None

        items[index].size = 100
        items[1].margin = _row(55, 101)
        assert canvas._index(items)[1] is None
