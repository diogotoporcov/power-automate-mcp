"""Check Console boundaries without starting PAD or sending desktop input."""

import asyncio
from time import monotonic
from unittest.mock import AsyncMock, Mock, patch

import pytest

from power_automate_mcp.automation import commands, console
from power_automate_mcp.automation.console import Desktop, Shell
from power_automate_mcp.automation.library import Library, View, premium_required, resolve
from power_automate_mcp.console import (
    Blocked,
    Context,
    Job,
    Listing,
    Observation,
    Open,
    Operation,
    References,
    Result,
    Row,
    Target,
)
from power_automate_mcp.environment import Evidence
from power_automate_mcp.sessions import Identity, Scan, Sessions, Window

CONTEXT = Context(hwnd=5, pid=8, created="start", runtime=[5], environment="Lab", account="test")
FLOW = Row(name="Example", group="mine", state="stopped", stamp="one")
RUNNING = FLOW.model_copy(update={"state": "running", "run": "first"})
WINDOW = Window(
    identity=Identity(
        pid=2,
        hwnd=4,
        desktop_session=1,
        created="start",
        executable="test",
        flow="Example",
        runtime_id=[4],
    ),
    active_tab="Main",
    blocked=False,
    foreground=False,
    evidence=Evidence(),
)


def _desk() -> Mock:
    d = Mock(spec=Desktop)
    d.gui = Mock()
    d.api = Mock()
    d.uia = Mock()
    d.proc = Mock()
    d.lib = Mock()
    d.con = Mock()
    d.context = CONTEXT
    d.page = "flows"
    d.sent = False
    d.deadline = monotonic() + 2
    d.wait.side_effect = lambda *args, **kwargs: Desktop.wait(d, *args, **kwargs)
    d.result.side_effect = lambda *args, **kwargs: Desktop.result(d, *args, **kwargs)
    return d


@pytest.mark.parametrize(("visible", "pending"), [(False, False), (False, True), (True, False)])
def test_start(visible: bool, pending: bool) -> None:
    """Exercise a single activation, pending startup and minimized reuse."""
    d = _desk()
    d.discover.side_effect = [5, 5] if visible else [None, None, 5, 5]
    d.pending.return_value = pending
    d.gui.IsIconic.side_effect = [visible, False]
    d.ready.side_effect = [None, "flows"]

    with (
        patch.object(console, "entry_point", return_value=("app", "")),
        patch.object(console, "sleep"),
    ):
        status = Desktop.open(d)

    assert d.page == "flows"
    assert d.gui.ShowWindow.call_count == int(visible)
    assert d.api.ShellExecute.call_count == int(not visible and not pending)
    assert status == ("reused" if visible or pending else "opened")


def test_start_refusals() -> None:
    """Keep ambiguity, missing installation, login and startup delay distinct."""
    d = _desk()
    d.windows.return_value = [5, 6]
    d.proc.GetWindowThreadProcessId.return_value = (1, 8)
    root = d.uia.ElementFromHandle.return_value
    root.CurrentProcessId = 8
    root.CurrentAutomationId = Shell.ROOT

    with pytest.raises(Blocked) as issue:
        Desktop.discover(d)

    assert issue.value.status == "AMBIGUOUS_CONSOLE"
    root.CurrentAutomationId = "Login"

    with pytest.raises(Blocked) as issue:
        Desktop.discover(d)

    assert issue.value.status == "AUTH_REQUIRED"
    d.discover.return_value = None
    d.pending.return_value = False

    with patch.object(console, "entry_point", return_value=None), pytest.raises(Blocked) as issue:
        Desktop.open(d)

    assert issue.value.status == "NOT_INSTALLED"
    d.deadline = 0
    d.pending.return_value = True

    with pytest.raises(Blocked) as issue:
        Desktop.open(d)

    assert issue.value.status == "LOADING"
    d.api.ShellExecute.assert_not_called()


def test_refresh() -> None:
    """A loading transition can complete with unchanged library contents."""
    d = _desk()
    d.root.side_effect = [Mock(), Blocked("LOADING"), Mock()]
    d.active.return_value = "flows"

    with patch.object(console, "sleep"):
        assert Desktop.refresh(d) == "refreshed"

    d.root.side_effect = None
    d.deadline = 0

    with pytest.raises(Blocked) as issue:
        Desktop.refresh(d)

    assert issue.value.status == "REFRESH_UNCONFIRMED"


def test_reference_scope() -> None:
    """Reobserve pages, reject changed contexts and invalidate after refresh."""
    refs = References()
    opened = Observation(result=Result(status="opened"), context=CONTEXT)
    token = refs.project(Job(operation=Operation.OPEN), Open(), opened).console_id
    assert token

    args = Listing(console_id=token, limit=1)
    job = refs.prepare(Operation.FLOWS, args)
    rows = Observation(result=Result(status="listed"), context=CONTEXT, rows=[FLOW, RUNNING])
    result = refs.project(job, args, rows)
    ref = Target(console_id=token, flow_ref=result.items[0].flow_ref)
    assert refs.prepare(Operation.EDIT, ref).expected == FLOW
    continuation = args.model_copy(update={"cursor": result.next_cursor})

    with pytest.raises(Blocked) as issue:
        refs.project(job, continuation, rows.model_copy(update={"rows": [FLOW]}))

    assert issue.value.status == "STALE_CURSOR"
    refs.prepare(Operation.REFRESH, ref)

    with pytest.raises(Blocked) as issue:
        refs.prepare(Operation.RUN, ref)

    assert issue.value.status == "STALE_REFERENCE"
    other = CONTEXT.model_copy(update={"environment": "Other"})
    assert (
        refs.project(job, args, rows.model_copy(update={"context": other})).status
        == "CONTEXT_CHANGED"
    )

    with pytest.raises(Blocked) as issue:
        refs.prepare(Operation.FLOWS, args)

    assert issue.value.status == "INVALID_CONSOLE"


@pytest.mark.parametrize(
    ("view", "status"),
    [
        (View([FLOW, FLOW], True), "AMBIGUOUS_FLOW"),
        (View([FLOW], False), "INCOMPLETE_VIEW"),
        (View([], True), "STALE_REFERENCE"),
        (View([FLOW.model_copy(update={"stamp": "two"})], True), "STALE_REFERENCE"),
    ],
)
def test_target(view: View, status: str) -> None:
    """Only a complete unambiguous view can confirm the exact target."""
    with pytest.raises(Blocked) as issue:
        resolve(view, FLOW.name, FLOW)

    assert issue.value.status == status


def test_virtualization() -> None:
    """Merge overlapping pages by ordinal and report missing ordinals."""
    lib = Mock(spec=Library)
    lib.desk = _desk()
    lib._page.side_effect = [
        ({1: (FLOW, None), 2: (RUNNING, None)}, 3),
        ({2: (RUNNING, None), 3: (FLOW, None)}, 3),
    ]
    scroll = lib._scroll.return_value
    scroll.CurrentVerticalScrollPercent = 0
    scroll.CurrentVerticalViewSize = 50

    with patch("power_automate_mcp.automation.library.sleep"):
        view, _ = Library._collect(lib)

    assert view == View([FLOW, RUNNING, FLOW], True)
    lib._page.side_effect = [({1: (FLOW, None)}, 3)]
    scroll.CurrentVerticallyScrollable = False
    assert not Library._collect(lib)[0].complete


def test_effect_gate() -> None:
    """Do not retry an accepted Invoke when the provider throws."""
    d = _desk()
    invoke = d.pattern.return_value.Invoke
    invoke.side_effect = OSError()
    button = Mock(CurrentIsEnabled=False)

    with pytest.raises(Blocked) as issue:
        Desktop.dispatch(d, button, effect=True)

    assert issue.value.status == "COMMAND_DISABLED" and not d.sent
    button.CurrentIsEnabled = True
    Desktop.dispatch(d, button, effect=True)
    assert d.sent
    invoke.assert_called_once()


def _visible(name: str) -> Mock:
    return Mock(
        CurrentName=name,
        CurrentIsEnabled=True,
        CurrentIsOffscreen=False,
        CurrentBoundingRectangle=Mock(left=1, right=10, top=1, bottom=10),
    )


def test_premium_evidence() -> None:
    """Require a visible title and action within the active upgrade view."""
    d = _desk()
    view = _visible("Upgrade")
    title = _visible("Unlock sharing and collaboration")
    button = _visible("Go premium")
    d.find.side_effect = [view, title, button]
    assert premium_required(d, Mock())

    title.CurrentIsOffscreen = True
    d.find.side_effect = [view, title, button]
    assert not premium_required(d, Mock())

    title.CurrentIsOffscreen = False
    button.CurrentBoundingRectangle.right = 1
    d.find.side_effect = [view, title, button]
    assert not premium_required(d, Mock())

    d.find.side_effect = [None]
    assert not premium_required(d, Mock())


def test_access_denied() -> None:
    """Preserve native access errors without inferring subscription status."""

    async def scenario() -> None:
        denied = AsyncMock(return_value=Scan(failure="ACCESS_DENIED"))
        result = await Sessions(Mock(), console_scan=denied).console(Operation.OPEN, Open())
        assert result.status == "ACCESS_DENIED"

    asyncio.run(scenario())


def test_disappearing_grid_cannot_clear_name_conflict() -> None:
    """Losing a grid after observing a row cannot establish an empty group."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    lib.grid.side_effect = [Mock(), None]
    lib._page.return_value = ({1: (FLOW, None)}, 3)
    scroll = lib._scroll.return_value
    scroll.CurrentVerticalScrollPercent = 0
    scroll.CurrentVerticalViewSize = 50
    d.find.return_value = Mock(CurrentIsOffscreen=True)

    with patch("power_automate_mcp.automation.library.sleep"), pytest.raises(Blocked) as issue:
        view, _ = Library._collect(lib)
        assert view == View([FLOW], False)
        commands._available(view, FLOW.name)

    assert issue.value.status == "NAME_CONFLICT"


@pytest.mark.parametrize("marker", [True, False])
def test_grid_loss_preserves_partial_view(marker: bool) -> None:
    """Even a visible empty marker cannot erase the first window of a grid."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    lib.grid.side_effect = [Mock(), None]
    lib._page.return_value = ({1: (FLOW, None)}, 4)
    scroll = lib._scroll.return_value
    scroll.CurrentVerticalScrollPercent = 0
    scroll.CurrentVerticalViewSize = 50
    d.find.return_value = _visible("No flows found") if marker else None

    with patch("power_automate_mcp.automation.library.sleep"):
        view, _ = Library._collect(lib)

    assert view == View([FLOW], False)

    with pytest.raises(Blocked) as issue:
        commands._available(view, "Another")

    assert issue.value.status == "INCOMPLETE_VIEW"

    with pytest.raises(Blocked) as issue:
        resolve(view, FLOW.name)

    assert issue.value.status == "INCOMPLETE_VIEW"


@pytest.mark.parametrize("state", ["empty", "hidden", "collapsed", "other", "reappeared", "drift"])
def test_empty_grid_evidence(state: str) -> None:
    """Confirm the scoped marker only while the same filter and grid absence persist."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    lib.templates = False
    lib.query = "Missing"
    lib.grid.side_effect = lambda: Library.grid(lib)
    lib.field.return_value.CurrentValue = lib.query
    lib.group = "mine"
    marker = _visible("No templates found" if state == "other" else "No flows found")
    marker.CurrentIsOffscreen = state == "hidden"

    if state == "collapsed":
        marker.CurrentBoundingRectangle.right = marker.CurrentBoundingRectangle.left

    d.find.side_effect = [None, None, marker, Mock() if state == "reappeared" else None]

    if state == "drift":
        lib.field.side_effect = [Mock(CurrentValue="Missing"), Mock(CurrentValue="New")]

        with pytest.raises(Blocked) as issue:
            Library._collect(lib)

        assert issue.value.status == "CONTEXT_CHANGED"
        return

    view, _ = Library._collect(lib)
    assert view == View([], state == "empty")


def test_filter_transition_reobserves_empty() -> None:
    """Wait past a prior query's row before trusting a stable positive empty state."""
    lib = Mock(spec=Library)
    lib.desk = _desk()
    lib.select.return_value = True
    lib._collect.side_effect = [
        (View([FLOW], True), None),
        (View([], True), None),
        (View([], True), None),
    ]

    with (
        patch("power_automate_mcp.automation.library.sleep"),
        patch("power_automate_mcp.automation.library.monotonic", side_effect=[0, 0, 0, 1]),
    ):
        assert Library.read(lib, False, "mine", "Missing") == View([], True)

    assert lib._collect.call_count == 3
