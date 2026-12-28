"""Check Console boundaries without starting PAD or sending desktop input."""

import asyncio
from time import monotonic
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pydantic import ValidationError

from power_automate_mcp.automation import commands, console, environments, robot, windows
from power_automate_mcp.automation.console import Desktop, Shell
from power_automate_mcp.automation.library import Library, View, premium_required, resolve
from power_automate_mcp.console import (
    CREATION,
    Blocked,
    Context,
    EnvironmentListing,
    Group,
    Job,
    Listing,
    Observation,
    Open,
    Operation,
    References,
    Rename,
    Result,
    Row,
    RunItem,
    SelectEnvironment,
    Target,
)
from power_automate_mcp.environment import Evidence
from power_automate_mcp.sessions import Bind, Discover, Identity, Scan, Sessions, Window

CONTEXT = Context(hwnd=5, pid=8, created="start", runtime=[5], environment="Lab", account="test")
FLOW = Row(name="Example", group="mine", state="stopped", stamp="one")
RUNNING = FLOW.model_copy(update={"state": "running", "flow_key": "flow", "run": "first"})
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
    d.check_cancelled = None
    d.sent = False
    d.deadline = monotonic() + 2
    d.wait.side_effect = lambda *args, **kwargs: Desktop.wait(d, *args, **kwargs)
    d.result.side_effect = lambda *args, **kwargs: Desktop.result(d, *args, **kwargs)
    return d


@pytest.mark.parametrize(("visible", "pending"), [(False, False), (False, True), (True, False)])
def test_start(visible: bool, pending: bool) -> None:
    """Exercise a single activation, pending startup and minimized reuse."""
    d = _desk()
    d.proc.GetWindowThreadProcessId.return_value = (1, CONTEXT.pid)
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
    opened = Observation(
        result=Result(status="opened", page="home", changed=True, dispatched=True), context=CONTEXT
    )
    token = refs.project(Job(operation=Operation.OPEN), Open(), opened).console_id
    assert token

    args = Listing(console_id=token, limit=1)
    job = refs.prepare(Operation.FLOWS, args)
    rows = Observation(
        result=Result(status="listed", page="flows", complete=True),
        context=CONTEXT,
        rows=[FLOW, RUNNING],
    )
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


def test_designer() -> None:
    """Check existing and new lifetimes before issuing any session token."""
    assert commands.designer([], [WINDOW], FLOW.name, False) == WINDOW
    assert commands.designer([WINDOW], [WINDOW], FLOW.name, True) == WINDOW

    with pytest.raises(Blocked) as issue:
        commands.designer([], [WINDOW, WINDOW], FLOW.name, False)

    assert issue.value.status == "DESIGNER_AMBIGUOUS"
    lib = Mock(spec=Library)
    lib.desk = _desk()
    editing = FLOW.model_copy(update={"state": "editing"})
    lib.current.return_value = editing

    with patch.object(commands, "_designer_scan", return_value=[WINDOW]):
        assert commands._edit(lib, editing) == (WINDOW, False)

    lib.desk.dispatch.assert_not_called()


def test_failed_binding() -> None:
    """A missing Designer in the independent scan invalidates the transition."""

    async def scenario() -> None:
        worker = Mock()
        worker.scan = AsyncMock(return_value=Scan())
        opened = Observation(
            context=CONTEXT,
            result=Result(status="opened", page="home", changed=True, dispatched=True),
        )
        edited = Observation(
            context=CONTEXT,
            result=Result(status="editing", page="flows", changed=True, dispatched=True),
        )
        native = AsyncMock(
            side_effect=[Scan(console=opened), Scan(console=edited, windows=[WINDOW])]
        )
        sessions = Sessions(worker, console_scan=native)
        token = (await sessions.console(Operation.OPEN, Open())).console_id
        assert token
        result = await sessions.console(Operation.EDIT, Target(console_id=token, name=FLOW.name))
        assert result.status == "BIND_FAILED" and result.session_id is None and result.dispatched

    asyncio.run(scenario())


def test_change() -> None:
    """Verify independent copy and rename deltas and the same-name no-op."""
    new = FLOW.model_copy(update={"name": "Other"})
    before = View([FLOW], True)
    after = View([new], True)
    copied = View([FLOW, new], True)
    assert commands.change_evidence(before, after, FLOW, True, new.name) == new
    assert commands.change_evidence(before, after, FLOW, False, None) is None
    assert commands.change_evidence(before, copied, FLOW, False, None) == new
    assert commands.change_evidence(before, View([], True), FLOW, True, new.name) is None

    with pytest.raises(Blocked) as issue:
        commands._available(before, "example")

    assert issue.value.status == "NAME_CONFLICT"
    lib = Mock(spec=Library)
    lib.desk = _desk()
    job = Job(operation=Operation.RENAME, destination=FLOW.name)
    scan = commands._change(lib, job, FLOW, before)
    assert scan.console and scan.console.result.changed is False
    lib.desk.dispatch.assert_not_called()


@pytest.mark.parametrize("template", [None, Row(name="Published", group="mine")])
def test_creation(template: Row | None) -> None:
    """Prepare the correct route once, then require a fresh Designer."""
    lib = Mock(spec=Library)
    lib.desk = _desk()
    lib.read.return_value = View([template] if template else [], True)
    job = Job(operation=Operation.CREATE, destination=FLOW.name, template=template)

    with (
        patch.object(commands, "_designer_scan", side_effect=[[], [WINDOW]]),
        patch.object(commands, "_new") as new,
        patch.object(commands, "_dialog"),
        patch.object(commands, "_creation_dialog"),
        patch.object(commands, "_pick") as pick,
        patch.object(commands, "_submit") as submit,
    ):
        scan = commands._create(lib, job)

    new.assert_called_once_with(
        lib.desk, commands.Control.FROM_TEMPLATE if template else commands.Control.BLANK
    )
    assert pick.call_count == int(template is not None)
    submit.assert_called_once()
    assert scan.console and scan.console.result.saved is None and scan.windows == [WINDOW]


def test_unavailable() -> None:
    """Never guess a mode or template from a missing control."""
    d = _desk()
    d.find.return_value = None
    d.deadline = 0
    d.nodes.return_value = []

    with pytest.raises(Blocked) as issue:
        commands._set_mode(
            d, Mock(), Job(operation=Operation.CREATE, mode="sequence", power_fx=False)
        )

    assert issue.value.status == "MODE_UNAVAILABLE"

    with pytest.raises(Blocked) as issue:
        commands._pick(d, Mock(), FLOW)

    assert issue.value.status == "TEMPLATE_UNAVAILABLE"
    d.dispatch.assert_not_called()


@patch.object(robot, "current", side_effect=["other", None, "first", "first"])
@patch.object(commands, "_flow_key", return_value=None)
@patch.object(commands, "_inputs", return_value=True)
def test_execution(inputs_match: Mock, identity: Mock, observed: Mock) -> None:
    """Distinguish input prompts, short runs, spontaneous ends and witnessed stops."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    lib.started.return_value = None
    run = Job(operation=Operation.RUN)
    stop = Job(operation=Operation.STOP, expected=RUNNING)
    idle = commands._execution(lib, Job(operation=Operation.STOP), FLOW)
    assert idle.console and idle.console.result.status == "already_stopped"
    ended = commands._execution(lib, stop, FLOW)
    assert ended.console and ended.console.result.status == "ended"

    with pytest.raises(Blocked) as issue:
        commands._execution(lib, stop, RUNNING.model_copy(update={"run": "other"}))

    assert issue.value.status == "RUN_CHANGED"

    with pytest.raises(Blocked) as issue:
        commands._execution(lib, stop, RUNNING.model_copy(update={"run": None}))

    assert issue.value.status == "UNKNOWN_STATE"
    d.dispatch.assert_not_called()

    with patch.object(commands, "_command"), patch.object(commands, "_owned") as owned:
        d.find.return_value = None
        owned.return_value = Mock(CurrentName="Input variables")
        inputs = commands._execution(lib, run, FLOW)
        assert inputs.console and inputs.console.result.status == "input_required"
        owned.return_value = None
        stopping = RUNNING.model_copy(update={"state": "stopping"})
        lib.current.side_effect = [RUNNING, stopping, FLOW]
        started = commands._execution(lib, run, FLOW)
        assert started.console and started.console.result.status == "started"
        stopped = commands._execution(lib, stop, RUNNING)
        assert stopped.console and stopped.console.result.status == "stopped"

        d.deadline = 0
        short = commands._execution(lib, run, FLOW)
        assert short.console and short.console.result.status == "EFFECT_UNKNOWN"
        assert d.dispatch.call_count == 4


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


def test_save_guard() -> None:
    """Reject a changed Save as type after the user-supplied name is entered."""
    d = _desk()
    dialog = Mock(CurrentNativeWindowHandle=7, CurrentProcessId=2)
    field = d.pattern.return_value
    field.CurrentIsReadOnly = False
    field.CurrentValue = "New"

    with (
        patch.object(commands, "_label"),
        patch.object(commands, "_owned", return_value=dialog),
        patch.object(commands, "_template_selected", return_value=False),
        pytest.raises(Blocked) as issue,
    ):
        commands._submit(d, dialog, "New", Operation.TEMPLATE, save_as=_in_environment("Lab"))

    assert issue.value.status == "TEMPLATE_UNAVAILABLE"
    d.dispatch.assert_not_called()


@pytest.mark.parametrize("route", ["blank", "direct", "designer"])
def test_template_routes(route: str) -> None:
    """Confirm only the destination template with an independent library read."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    template = Row(name="Draft", group="mine")
    source = FLOW.name if route != "blank" else None
    job = Job(operation=Operation.TEMPLATE, name=source, destination=template.name)
    reads = [View([], True)]

    if source:
        reads.append(View([FLOW], True))

    reads.append(View([template], True))
    lib.read.side_effect = reads
    d.find.return_value = Mock() if route == "direct" else None
    identity = WINDOW.identity.model_copy(update={"flow": template.name, "environment_name": "Lab"})
    draft = WINDOW.model_copy(update={"identity": identity})

    if route == "blank":
        d.required.side_effect = [_visible("Create a template"), Mock(), _visible("Save draft")]
        d.find.side_effect = [None, _visible("Saved")]

    with (
        patch.object(commands, "_designer_scan", side_effect=[[], [draft], [draft]]),
        patch.object(commands, "_new") as new,
        patch.object(commands, "_dialog"),
        patch.object(commands, "_command") as direct,
        patch.object(commands, "_submit", return_value=None) as submit,
        patch.object(commands, "_edit", return_value=(WINDOW, True)),
        patch.object(commands, "_save_template", return_value=True) as save,
    ):
        scan = commands._template(lib, job)

    assert new.call_count == int(route == "blank")
    assert direct.call_count == int(route == "direct")
    assert save.call_count == int(route == "designer")
    assert submit.call_count + save.call_count == 1
    assert scan.console and scan.console.rows == [template]
    assert scan.console.result.listed and scan.console.result.published is None
    assert scan.console.result.saved is (None if route == "direct" else True)
    assert scan.console.result.status == (
        "EFFECT_UNKNOWN" if route == "direct" else "template_created"
    )
    assert scan.console.result.changed is (None if route == "direct" else True)


def test_creation_toggles() -> None:
    """A Power Fx change must not silently invalidate the requested mode."""
    d = _desk()
    job = Job(operation=Operation.CREATE, mode="sequence", power_fx=False)
    on = Mock(CurrentToggleState=d.lib.ToggleState_On)
    off = Mock(CurrentToggleState=d.lib.ToggleState_Off)
    d.pattern.side_effect = [on, off, on, off, off]
    commands._set_mode(d, Mock(), job)
    d.dispatch.assert_not_called()
    d.pattern.side_effect = [on, on, off, on]

    with pytest.raises(Blocked) as issue:
        commands._set_mode(d, Mock(), job)

    assert issue.value.status == "MODE_UNAVAILABLE"
    d.dispatch.assert_called_once()


def test_lost_worker() -> None:
    """Time out an in-flight command without replay and invalidate prior references."""

    async def scenario() -> None:
        opened = Observation(
            context=CONTEXT,
            result=Result(status="opened", page="home", changed=True, dispatched=True),
        )
        listed = Observation(
            context=CONTEXT,
            result=Result(status="listed", page="flows", complete=True),
            rows=[FLOW],
        )
        calls = []

        async def native(job: Job) -> Scan:
            calls.append(job.operation)

            if job.operation == Operation.OPEN:
                return Scan(console=opened)

            if job.operation == Operation.RENAME:
                await asyncio.Event().wait()

            return Scan(console=listed)

        sessions = Sessions(Mock(), console_scan=native, timeout_s=0.05)
        token = (await sessions.console(Operation.OPEN, Open())).console_id
        assert token
        page = await sessions.console(Operation.FLOWS, Listing(console_id=token))
        ref = page.items[0].flow_ref
        result = await sessions.console(
            Operation.RENAME, Rename(console_id=token, flow_ref=ref, new_name="Changed")
        )
        assert result.status == "AUTOMATION_TIMEOUT" and result.dispatched is None
        stale = await sessions.console(Operation.EDIT, Target(console_id=token, flow_ref=ref))
        assert stale.status == "STALE_REFERENCE"
        assert calls == [Operation.OPEN, Operation.FLOWS, Operation.RENAME]
        await sessions.close()

    asyncio.run(scenario())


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
    title.CurrentControlType = d.lib.UIA_TextControlTypeId
    button.CurrentControlType = d.lib.UIA_ButtonControlTypeId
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


@pytest.mark.parametrize(
    ("names", "complete", "status"),
    [
        (["Lab", "Other", "Other"], True, "AMBIGUOUS_ENVIRONMENT"),
        (["Lab", "Lab", "Other"], True, "AMBIGUOUS_ENVIRONMENT"),
        (["Lab", "Other"], False, "INCOMPLETE_VIEW"),
        (["Lab", "Other Test"], True, "NOT_FOUND"),
    ],
)
def test_environment_resolution(names: list[str], complete: bool, status: str) -> None:
    """Never use a substring, duplicate or incomplete observation for a switch."""
    items = environments.entries([(name, True) for name in names], "Lab", complete)
    job = Job(operation=Operation.SWITCH, name="Other")

    with pytest.raises(Blocked) as issue:
        environments.resolve(items, complete, job)

    assert issue.value.status == status


def test_environment_inventory() -> None:
    """Distinguish a missing list, a visible empty marker and incomplete virtualization."""
    d = _desk()
    panel = environments.Panel(d)
    panel.query = ""
    empty = _visible("No environments found")
    box = Mock()
    d.nodes.return_value = []
    d.pattern.return_value = None

    with (
        patch.object(panel, "_panel"),
        patch.object(panel, "_field", return_value=Mock(CurrentValue="")),
    ):
        d.find.side_effect = [box, None, box, empty]
        assert panel._read() is None
        assert panel._read() == ([], True)

        row = _visible("Lab")
        row.GetCurrentPropertyValue.side_effect = [1, 2, 1, 2]
        d.nodes.return_value = [row]
        d.find.side_effect = [box, box]
        items, complete = panel.inventory()
        assert not complete and items[0].active is None

        d.deadline = 0
        d.find.side_effect = [None]

        with pytest.raises(Blocked) as issue:
            panel.inventory()

        assert issue.value.status == "LOADING"


def test_environment_guard() -> None:
    """Respect native availability, pending refresh and disabled rows."""
    d = _desk()
    panel = environments.Panel(d)
    panel.query = ""
    target = environments.entries([("Other", True)], "Lab", True)[0]
    d.nodes.return_value = [_visible("Other")]
    d.find.return_value = Mock(CurrentIsEnabled=False)

    with (
        patch.object(panel, "_panel"),
        patch.object(panel, "_field", return_value=Mock(CurrentValue="")),
    ):
        with pytest.raises(Blocked) as issue:
            panel.switch(target.model_copy(update={"enabled": False}))

        assert issue.value.status == "COMMAND_DISABLED"

        with pytest.raises(Blocked) as issue:
            panel.switch(target)

        assert issue.value.status == "LOADING"
        d.find.return_value = None

        button = d.required.return_value
        button.CurrentIsEnabled = False

        with pytest.raises(Blocked, match="COMMAND_DISABLED"):
            panel.switch(target)

        d.dispatch.assert_not_called()
        button.CurrentIsEnabled = True
        d.selected.return_value = True

        with patch.object(environments, "_key") as key:
            panel.switch(target)

        node = d.nodes.return_value[0]
        d.dispatch.assert_called_once_with(node, "SelectionItem")
        key.assert_called_once_with(d, node, d.con.VK_RETURN, effect=True)


def test_environment_transition() -> None:
    """Only a rechecked page and enabled selector confirm readiness."""
    d = _desk()
    d.check.side_effect = [Blocked("LOADING"), Mock(), Mock(), Mock()]
    assert environments._transition(d, "Other") is None

    with patch.object(environments, "_side", return_value=None):
        d.find.return_value = Mock(CurrentIsEnabled=False)
        assert environments._transition(d, "Other") is None
        d.find.return_value = Mock(CurrentIsEnabled=True)
        d.active.return_value = "home"
        assert environments._transition(d, "Other") is None
        d.context = CONTEXT.model_copy(update={"environment": "Other"})
        assert environments._transition(d, "Other")

    d.root.assert_called_once()


@pytest.mark.parametrize("outcome", ["intentional", "unexpected", "timeout", "dialog"])
def test_environment_lifetime(outcome: str) -> None:
    """Retire Console and Designer capabilities on a changed or uncertain destination."""

    async def scenario() -> None:
        worker = Mock()
        worker.scan = AsyncMock(return_value=Scan(windows=[WINDOW]))
        destination = CONTEXT.model_copy(update={"environment": "Other"})
        results = iter(
            [
                Scan(
                    console=Observation(
                        context=CONTEXT,
                        result=Result(status="opened", page="home", changed=True, dispatched=True),
                    )
                ),
                Scan(
                    console=Observation(
                        context=CONTEXT,
                        result=Result(status="editing", page="flows", changed=False),
                    ),
                    windows=[WINDOW],
                ),
            ]
        )

        async def native(job: Job) -> Scan:
            if job.operation != Operation.SWITCH:
                return next(results)

            if outcome == "timeout":
                await asyncio.Event().wait()

            if outcome == "dialog":
                return Scan(
                    console=Observation(
                        context=CONTEXT, result=Result(status="BLOCKED", dispatched=True)
                    )
                )

            observed = (
                destination
                if outcome == "intentional"
                else destination.model_copy(update={"pid": 739})
            )
            return Scan(
                console=Observation(
                    context=observed,
                    result=Result(status="selected", page="home", changed=True, dispatched=True),
                )
            )

        service = Sessions(worker, console_scan=native, timeout_s=0.1)
        token = (await service.console(Operation.OPEN, Open())).console_id
        assert token
        edit = await service.console(Operation.EDIT, Target(console_id=token, name=FLOW.name))
        assert edit.session_id
        selection = SelectEnvironment(console_id=token, name="Other")
        result = await service.console(Operation.SWITCH, selection)
        assert (
            result.status
            == {
                "intentional": "selected",
                "unexpected": "CONTEXT_CHANGED",
                "timeout": "AUTOMATION_TIMEOUT",
                "dialog": "BLOCKED",
            }[outcome]
        )

        if outcome == "intentional":
            assert result.console_id and result.console_id != token
            assert result.environment == "Other"

        else:
            assert not result.console_id

        assert (await service.console(Operation.SWITCH, selection)).status == "INVALID_CONSOLE"
        assert edit.session_id not in service._bindings
        await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("flow", "run", "identified"),
    [(None, None, False), ("private-flow", None, False), ("private-flow", "private-run", True)],
)
def test_run_reference(flow: str | None, run: str | None, identified: bool) -> None:
    """Project only the association stored behind the exact returned reference."""
    refs = References()
    opened = Observation(context=CONTEXT, result=Result(status="opened", page="home"))
    token = refs.project(Job(operation=Operation.OPEN), Open(), opened).console_id
    assert token

    args = Target(console_id=token, name=FLOW.name)
    row = RUNNING.model_copy(update={"flow_key": flow, "run": run})
    result = Result(status="started", page="flows", changed=True, dispatched=True)
    observation = Observation(context=CONTEXT, result=result, rows=[row])
    job = refs.prepare(Operation.RUN, args)
    projected = refs.project(job, args, observation)
    (item,) = projected.items
    assert isinstance(item, RunItem) and item.execution_identified is identified
    assert "private-" not in projected.model_dump_json()

    target = Target(console_id=token, flow_ref=item.flow_ref)
    expected = refs.prepare(Operation.STOP, target).expected
    assert expected == row and (expected.execution_identity is not None) is identified

    with pytest.raises(ValidationError):
        Target.model_validate(target.model_dump() | {"execution_identified": True})

    if not identified:
        with pytest.raises(Blocked, match="UNKNOWN_STATE"):
            commands._check_run(_desk(), expected)

    refs.invalidate()

    with pytest.raises(Blocked, match="STALE_REFERENCE"):
        refs.prepare(Operation.STOP, target)


def test_running_listing_cannot_authorize_stop() -> None:
    """Listing a running flow never captures the private association from Run."""
    refs = References()
    opened = Observation(context=CONTEXT, result=Result(status="opened", page="home"))
    token = refs.project(Job(operation=Operation.OPEN), Open(), opened).console_id
    assert token

    args = Listing(console_id=token)
    listed = Observation(
        context=CONTEXT,
        result=Result(status="listed", complete=True),
        rows=[FLOW.model_copy(update={"state": "running"})],
    )
    (item,) = refs.project(refs.prepare(Operation.FLOWS, args), args, listed).items
    job = refs.prepare(Operation.STOP, Target(console_id=token, flow_ref=item.flow_ref))
    assert job.expected and job.expected.state == "running"

    with pytest.raises(Blocked, match="UNKNOWN_STATE"):
        commands._check_run(_desk(), job.expected)


def test_scope_rotation() -> None:
    """Invalidate references across libraries and all old continuation pages."""
    refs = References()
    opened = Observation(
        context=CONTEXT, result=Result(status="opened", page="home", changed=True, dispatched=True)
    )
    token = refs.project(Job(operation=Operation.OPEN), Open(), opened).console_id
    assert token

    args = Listing(console_id=token, limit=1)
    listed = Observation(
        context=CONTEXT, result=Result(status="listed", complete=True), rows=[FLOW, RUNNING]
    )
    flow = refs.project(refs.prepare(Operation.FLOWS, args), args, listed)
    template = refs.project(refs.prepare(Operation.TEMPLATES, args), args, listed)

    env = EnvironmentListing(console_id=token, limit=1)
    choices = environments.entries([("Other", True), ("Lab", True)], "Lab", True)
    inventory = Observation(
        context=CONTEXT, result=Result(status="listed", complete=True, environments=choices)
    )
    page = refs.project(refs.prepare(Operation.ENVIRONMENTS, env), env, inventory)

    target = SelectEnvironment(
        console_id=token, environment_ref=page.environments[0].environment_ref
    )
    switch = refs.prepare(Operation.SWITCH, target)
    assert switch.name == "Other" and switch.by_reference

    observed = Observation(
        context=CONTEXT.model_copy(update={"environment": "Other"}),
        result=Result(status="selected", page="home", changed=True, dispatched=True),
    )
    new = refs.project(switch, target, observed)
    assert new.console_id and new.console_id != token
    assert flow.next_cursor and template.next_cursor and page.next_cursor
    assert not refs.pages and not refs.refs and not refs.environments

    with pytest.raises(Blocked) as issue:
        refs.prepare(Operation.SWITCH, target.model_copy(update={"console_id": new.console_id}))

    assert issue.value.status == "STALE_REFERENCE"


def test_access_denied() -> None:
    """Preserve native access errors without inferring subscription status."""

    async def scenario() -> None:
        denied = AsyncMock(return_value=Scan(failure="ACCESS_DENIED"))
        result = await Sessions(Mock(), console_scan=denied).console(Operation.OPEN, Open())
        assert result.status == "ACCESS_DENIED"

    asyncio.run(scenario())


def test_environment_selector_availability() -> None:
    """Distinguish a disabled command on a ready page from a loading workspace."""
    d = _desk()
    d.active.return_value = "flows"
    disabled = Mock(CurrentIsEnabled=False)
    d.find.side_effect = [disabled, disabled, disabled, Mock(CurrentIsEnabled=True)]
    assert Desktop.ready(d, 5) is None
    assert Desktop.ready(d, 5) == "flows"

    panel = environments.Panel(d)
    d.find.side_effect = [disabled, None]

    with patch.object(environments, "_side", return_value=None):
        with pytest.raises(Blocked) as issue:
            panel.open("")

        assert issue.value.status == "COMMAND_DISABLED"

        with pytest.raises(Blocked) as issue:
            panel.open("")

        assert issue.value.status == "UNAVAILABLE"

    d.gui.SendMessageTimeout.assert_not_called()


def test_environment_virtual_pages() -> None:
    """Reconcile overlapping panel rows and reject a conflicting ordinal."""
    d = _desk()
    panel = environments.Panel(d)
    panel.query = ""
    scroll = d.pattern.return_value
    scroll.CurrentVerticalScrollPercent = 0
    scroll.CurrentVerticalViewSize = 50
    first = _visible("Lab")
    second = _visible("Second")
    third = _visible("Third")
    first.GetCurrentPropertyValue.side_effect = [1, 3, 1, 3]
    second.GetCurrentPropertyValue.side_effect = [2, 3, 2, 3, 2, 3]
    third.GetCurrentPropertyValue.side_effect = [3, 3, 2, 3]
    d.nodes.side_effect = [[first, second], [second, third], [first, second], [third]]

    with (
        patch.object(panel, "_panel"),
        patch.object(panel, "_field", return_value=Mock(CurrentValue="")),
        patch.object(environments, "sleep"),
    ):
        assert panel._read() == ([("Lab", True), ("Second", True), ("Third", True)], True)

        with pytest.raises(Blocked) as issue:
            panel._read()

        assert issue.value.status == "CONTEXT_CHANGED"


def test_shared_template_requires_picker_scope() -> None:
    """A unique name in an unscoped picker cannot prove shared ownership."""
    d = _desk()
    picker, card = Mock(), Mock()
    card.CurrentIsEnabled = True
    card.GetCurrentPropertyValue.return_value = 1
    d.nodes.return_value = [card]
    d.selected.return_value = True
    d.uia.CompareElements.side_effect = lambda a, b: a is b

    def find(owner: object, control: str) -> Mock | None:
        if owner is card and control == console.LibraryControl.NAME:
            return Mock(CurrentName="Orders")

        if owner is picker and control == commands.Control.NAME:
            return Mock()

        return None

    d.find.side_effect = find
    target = Row(name="Orders", group="shared", stamp="shared-template")

    with pytest.raises(Blocked) as issue:
        commands._pick(d, picker, target)

    assert issue.value.status == "TEMPLATE_UNAVAILABLE"
    d.dispatch.assert_not_called()


def test_copy_requires_attributable_destination() -> None:
    """An unrelated addition after an uncertain Invoke cannot confirm Copy."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    d.dispatch.side_effect = lambda *a, **kw: Desktop.dispatch(d, *a, **kw)
    d.pattern.return_value.Invoke.side_effect = OSError("Provider failure")
    other = Row(name="Unrelated", group="mine", stamp="other")
    lib.read.side_effect = lambda *_: View([FLOW, other] if d.sent else [FLOW], True)
    job = Job(operation=Operation.COPY, name=FLOW.name, destination="Requested")
    button = Mock(CurrentIsEnabled=True)

    with (
        patch.object(commands, "_command", return_value=button),
        patch.object(commands, "_copy_dialog", return_value=None),
    ):
        scan = commands.execute(lib, job)

    assert scan.console
    assert scan.console.result.status == "EFFECT_UNKNOWN"
    assert scan.console.result.dispatched is True
    assert scan.console.result.changed is None
    assert not scan.console.rows
    d.pattern.return_value.Invoke.assert_called_once()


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


def test_environment_key_preparation_failure() -> None:
    """Preparing Enter must not mark a switch as attempted."""
    d = _desk()
    d.job = Job(operation=Operation.SWITCH, context=CONTEXT, name="Other")
    node = _visible("Other")
    node.CurrentProcessId = CONTEXT.pid
    d.gui.GetForegroundWindow.return_value = CONTEXT.hwnd
    d.uia.GetFocusedElement.return_value = node
    d.uia.CompareElements.return_value = True
    d.selected.return_value = True
    d.con.WM_KEYDOWN = 256
    d.con.WM_KEYUP = 257
    d.con.VK_RETURN = 13
    d.api.MAKELONG.side_effect = OSError("Unable to prepare input")

    with patch.object(environments, "WindowInteraction"), pytest.raises(OSError):
        environments._key(d, node, d.con.VK_RETURN, effect=True)

    d.gui.SendMessageTimeout.assert_not_called()
    assert d.sent is False


def _picker(group: Group, *, tabless: bool = False) -> tuple[Mock, Mock, Mock, Mock]:
    d = _desk()
    picker, scope, card = Mock(), _visible("Group"), _visible("Orders")
    card.GetCurrentPropertyValue.return_value = 1
    ids = console.LibraryControl

    if group == "mine":
        key = ids.CARDS if tabless else ids.TEMPLATES

    else:
        key = ids.SHARED_CARDS if tabless else ids.SHARED_TEMPLATES

    def find(owner: object, control: str) -> Mock | None:
        if owner is picker and control == key:
            return scope

        if owner is picker and control in (commands.Control.NAME, commands.Control.OK):
            return Mock()

        if control == ids.NAME:
            return Mock(CurrentName="Orders")

        return None

    d.find.side_effect = find
    d.nodes.return_value = [card]
    d.selected.return_value = True
    d.uia.CompareElements.side_effect = lambda left, right: left is right

    return d, picker, scope, card


@pytest.mark.parametrize("group", ["mine", "shared"])
@pytest.mark.parametrize("tabless", [True, False])
def test_picker_identity(group: Group, tabless: bool) -> None:
    """Reacquire the same selected card only within its ownership collection."""
    d, picker, scope, card = _picker(group, tabless=tabless)
    template = Row(name="Orders", group=group, selectable=None)
    verify = commands._pick(d, picker, template)
    verify(picker)
    d.dispatch.assert_called_once_with(card, "SelectionItem")
    assert all(call.args == (scope, "ListItem") for call in d.nodes.call_args_list)

    replacement = _visible("Orders")
    replacement.GetCurrentPropertyValue.return_value = 1
    d.nodes.return_value = [replacement]

    with pytest.raises(Blocked) as issue:
        verify(picker)

    assert issue.value.status == "TEMPLATE_UNAVAILABLE"


@pytest.mark.parametrize("reason", ["wrong_group", "duplicate", "ineligible", "partial"])
def test_picker_rejections(reason: str) -> None:
    """Library presence alone cannot authorize selection."""
    d, picker, _, card = _picker("mine")
    target = Row(
        name="Orders",
        group="shared" if reason == "wrong_group" else "mine",
        selectable=False if reason == "ineligible" else None,
    )

    if reason == "duplicate":
        d.nodes.return_value = [card, _visible("Orders")]

    if reason == "partial":
        card.GetCurrentPropertyValue.return_value = 2
        d.deadline = 0

    with pytest.raises(Blocked) as issue:
        commands._pick(d, picker, target)

    assert issue.value.status == "TEMPLATE_UNAVAILABLE"
    d.dispatch.assert_not_called()


@pytest.mark.parametrize("lost", ["group", "selection", "dialog"])
def test_template_transition(lost: str) -> None:
    """Stop before submission if the creation form loses template evidence."""
    d, picker, scope, card = _picker("shared")
    lib = Mock(spec=Library)
    lib.desk = d
    template = Row(name="Orders", group="shared", stamp="verified")
    lib.read.return_value = View([template], True)
    job = Job(operation=Operation.CREATE, template=template, destination="New")

    def transition(*_: object) -> Mock:
        if lost == "dialog":
            return Mock()

        missing = scope if lost == "group" else card
        d.selected.side_effect = lambda node: node is not missing

        return picker

    with (
        patch.object(commands, "_designer_scan", return_value=[]),
        patch.object(commands, "_new"),
        patch.object(commands, "_dialog", return_value=picker),
        patch.object(commands, "_creation_dialog", side_effect=transition),
        patch.object(commands, "_submit") as submit,
        pytest.raises(Blocked) as issue,
    ):
        commands._create(lib, job)

    assert issue.value.status == "TEMPLATE_UNAVAILABLE"
    submit.assert_not_called()
    d.dispatch.assert_called_once_with(card, "SelectionItem")


@pytest.mark.parametrize(
    ("requested", "actual", "dialog", "selected", "confirmed"),
    [
        ("Requested", "Requested", True, False, True),
        (None, "Generated", True, False, True),
        ("Requested", "Requested", False, True, True),
        ("Requested", "Requested", False, False, False),
        (None, "Unrelated", False, True, False),
        ("Requested", None, False, False, False),
        ("Requested", "Unrelated", True, False, False),
    ],
)
def test_copy_confirmation(
    requested: str | None, actual: str | None, dialog: bool, selected: bool, confirmed: bool
) -> None:
    """Reconcile a provider error against the documented or observed destination."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    button = Mock(CurrentIsEnabled=True)
    form = Mock(CurrentProcessId=CONTEXT.pid, CurrentNativeWindowHandle=7)
    d.gui.GetWindow.return_value = CONTEXT.hwnd
    d.gui.IsWindowVisible.return_value = False
    d.dispatch.side_effect = lambda *a, **kw: Desktop.dispatch(d, *a, **kw)
    pattern = d.pattern.return_value
    d.required.return_value.CurrentName = "Create a copy"
    pattern.CurrentValue = requested or "Generated"
    pattern.CurrentIsReadOnly = requested is None
    pattern.Invoke.side_effect = OSError("Late failure")
    d.selected.return_value = selected
    after = [FLOW]

    if actual:
        after.append(Row(name=actual, group="mine", stamp="copy"))

    clock = Mock(return_value=0.0)

    def read(*_: object) -> View:
        if d.sent:
            clock.return_value = d.deadline
            return View(after, True)

        return View([FLOW], True)

    lib.read.side_effect = read
    job = Job(operation=Operation.COPY, name=FLOW.name, destination=requested)

    with (
        patch.object(commands, "_command", return_value=button),
        patch.object(commands, "_copy_dialog", return_value=form if dialog else None),
        patch.object(commands, "_acknowledge_save", return_value=True),
        patch.object(console, "monotonic", clock),
        patch.object(commands, "_owned", return_value=form),
        patch.object(commands, "_label"),
    ):
        scan = commands.execute(lib, job)

    assert scan.console and scan.console.result.dispatched
    result = scan.console.result
    assert d.dispatch.call_args_list[0].args == (button,)
    assert pattern.Invoke.call_count == 1 + int(dialog)

    if not requested:
        pattern.SetValue.assert_not_called()

    if confirmed:
        assert result.status == "copied" and result.changed is True
        assert [r.name for r in scan.console.rows] == [actual]

    else:
        assert result.status == "EFFECT_UNKNOWN" and result.changed is None
        assert not scan.console.rows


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


def _key_target() -> tuple[Mock, Mock]:
    d = _desk()
    d.job = Job(operation=Operation.SWITCH, context=CONTEXT, name="Other")
    node = _visible("Other")
    node.CurrentProcessId = CONTEXT.pid
    d.gui.GetForegroundWindow.return_value = CONTEXT.hwnd
    d.proc.GetWindowThreadProcessId.return_value = (1, CONTEXT.pid)
    d.uia.GetFocusedElement.return_value = node
    d.uia.CompareElements.return_value = True
    d.selected.return_value = True
    d.con.KF_REPEAT = 1
    d.con.KF_UP = 2
    d.con.VK_RETURN = 13
    d.api.MAKELONG.side_effect = [1, 2]

    return d, node


@pytest.mark.parametrize("failure", ["down", "up", "interrupted", "focus", "expired", "panel"])
def test_key_boundary(failure: str) -> None:
    """Prepare both messages before sending, and never replay a possible press."""
    d, node = _key_target()
    sent = []
    effect = failure != "panel"

    def send(*args: object) -> None:
        assert d.api.MAKELONG.call_count == 2 and d.sent is effect
        sent.append(args[1])

        if failure == "interrupted":
            d.gui.IsWindow.return_value = False

        if (failure == "down" and len(sent) == 1) or (failure == "up" and len(sent) == 2):
            raise OSError("Provider error")

    d.gui.SendMessageTimeout.side_effect = send

    if failure == "focus":
        d.uia.CompareElements.return_value = False

    if failure == "expired":
        d.deadline = 0

    with patch.object(environments, "WindowInteraction"):
        if failure in ("focus", "expired", "interrupted"):
            with pytest.raises(Blocked) as issue:
                environments._key(d, node, d.con.VK_RETURN, effect=True)

            assert (
                issue.value.status
                == {
                    "focus": "FOCUS_REQUIRED",
                    "expired": "LOADING",
                    "interrupted": "CONTEXT_CHANGED",
                }[failure]
            )

        else:
            environments._key(d, node, d.con.VK_RETURN if effect else d.con.VK_SPACE, effect=effect)

    if failure in ("focus", "expired"):
        assert not sent and not d.sent

    elif failure == "interrupted":
        assert sent == [d.con.WM_KEYDOWN] and d.sent

    else:
        assert sent == [d.con.WM_KEYDOWN, d.con.WM_KEYUP] and d.sent is effect


@pytest.mark.parametrize("external", [False, True])
def test_key_failure_restoration(external: bool) -> None:
    """An unsent switch permits cleanup and retains only the original verified scope."""
    d, node = _key_target()
    d.api.MAKELONG.side_effect = [1, OSError("Cannot prepare release")]
    refs = References()
    opened = Observation(context=CONTEXT, result=Result(status="reused"))
    token = refs.project(Job(operation=Operation.OPEN), Open(), opened).console_id
    assert token
    args = SelectEnvironment(console_id=token, name="Other")
    job = refs.prepare(Operation.SWITCH, args)
    items = environments.entries([("Lab", True), ("Other", True)], "Lab", True)

    with (
        patch.object(console, "desktop_session", return_value=1),
        patch.object(console, "Desktop", return_value=d),
        patch.object(environments, "Panel") as panel,
        patch.object(environments, "WindowInteraction"),
    ):
        d.discover.return_value = CONTEXT.hwnd
        d.gui.IsIconic.return_value = False
        d.ready.return_value = "home"
        panel.return_value.inventory.return_value = (items, True)
        panel.return_value.switch.side_effect = lambda _: environments._key(
            d, node, d.con.VK_RETURN, effect=True
        )
        panel.return_value.restore.return_value = True

        if external:
            d.root.side_effect = Blocked("CONTEXT_CHANGED")

        scan = console.operate(d.uia, d.lib, job)
        panel.return_value.restore.assert_called_once()

    d.gui.SendMessageTimeout.assert_not_called()
    assert scan.console and scan.console.result.dispatched is False
    result = refs.project(job, args, scan.console)

    if external:
        assert result.status == "CONTEXT_CHANGED" and refs.token is None

    else:
        assert result.status == "AUTOMATION_FAILED" and result.restored
        assert result.console_id == token and refs.prepare(Operation.SWITCH, args) == job


def test_template_selection_during_form_preparation() -> None:
    """Recheck the choice after name and mode controls have been prepared."""
    d, picker, _, card = _picker("shared")
    target = Row(name="Orders", group="shared")
    verify = commands._pick(d, picker, target)
    d.job = Job(operation=Operation.CREATE, destination="New", template=target)
    picker.CurrentProcessId = CONTEXT.pid
    d.gui.GetWindow.return_value = CONTEXT.hwnd
    field = d.pattern.return_value
    field.CurrentIsReadOnly = False
    field.CurrentValue = "New"

    def lose_selection(_: str) -> None:
        d.selected.side_effect = lambda node: node is not card

    field.SetValue.side_effect = lose_selection

    with patch.object(commands, "_owned", return_value=picker), pytest.raises(Blocked) as issue:
        commands._submit(d, picker, "New", Operation.CREATE, verify_template=verify)

    assert issue.value.status == "TEMPLATE_UNAVAILABLE"
    field.SetValue.assert_called_once_with("New")
    d.dispatch.assert_called_once_with(card, "SelectionItem")
    assert not d.sent


@pytest.mark.parametrize("changed", [False, True])
def test_initializing_shell(changed: bool) -> None:
    """Only a provisional context in the same native lifetime may be retried."""
    d = _desk()
    d.context = None
    d.discover.return_value = CONTEXT.hwnd
    d.gui.IsIconic.return_value = False
    d.proc.GetWindowThreadProcessId.return_value = (1, CONTEXT.pid)
    d.process.side_effect = ["start", "replacement" if changed else "start", "start"]
    d.ready.side_effect = [Blocked("CONTEXT_CHANGED"), "home"]

    with patch.object(console, "sleep"):
        if changed:
            with pytest.raises(Blocked, match="CONTEXT_CHANGED"):
                Desktop.open(d)

        else:
            assert Desktop.open(d) == "reused"
            assert d.page == "home"

    d.api.ShellExecute.assert_not_called()


def test_designer_startup_budget() -> None:
    """Extend only a dispatched startup and never stack extensions."""
    d = _desk()
    d.job = Job(operation=Operation.EDIT)
    initial = d.deadline
    d._startup_deadline = initial + 15
    Desktop.designer_starting(d)
    assert d.deadline == initial

    d.sent = True
    Desktop.designer_starting(d)
    Desktop.designer_starting(d)
    assert d.deadline == d._startup_deadline


def test_verified_session_reuse() -> None:
    """A second Edit can reuse a binding only after another independent scan."""

    async def scenario() -> None:
        worker = Mock()
        initial = Evidence(anchors={"Variables": "Variáveis", "LanguageConstructs.Loops": "Loops"})
        partial = Evidence(anchors={"Variables": "Variables"})
        worker.scan = AsyncMock(
            side_effect=[
                Scan(windows=[WINDOW.model_copy(update={"evidence": evidence})])
                for evidence in (initial, partial)
            ]
            + [Scan()]
        )
        opened = Scan(
            console=Observation(
                context=CONTEXT,
                result=Result(status="opened", page="home", changed=True, dispatched=True),
            )
        )
        edited = Scan(
            console=Observation(
                context=CONTEXT, result=Result(status="editing", page="flows", changed=False)
            ),
            windows=[WINDOW],
        )
        native = AsyncMock(side_effect=[opened, edited, edited, edited])
        service = Sessions(worker, console_scan=native)
        token = (await service.console(Operation.OPEN, Open())).console_id
        assert token

        target = Target(console_id=token, name=FLOW.name)
        first = await service.console(Operation.EDIT, target)
        assert first.session_id and service._bindings[first.session_id].language.observed == "pt-BR"
        second = await service.console(Operation.EDIT, target)
        assert service._bindings[first.session_id].language.conflict
        missing = await service.console(Operation.EDIT, target)
        assert first.session_id and second.session_id == first.session_id
        assert missing.status == "BIND_FAILED" and not missing.session_id
        assert worker.scan.await_count == 3
        await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("source", ["blank", "template"])
def test_creation_limit(source: str) -> None:
    """The observed name limit applies to both creation forms."""
    fields = {"console_id": "C", "source": source, "name": "x" * 100}

    if source == "template":
        fields["template_ref"] = "T"

    assert CREATION.validate_python(fields).name == fields["name"]

    with pytest.raises(ValidationError, match="100"):
        CREATION.validate_python({**fields, "name": "x" * 101})


@pytest.mark.parametrize("texts", [["Template"], ["Flow"], [], ["Template", "Flow"]])
def test_save_as_view_model(texts: list[str]) -> None:
    """Read the selected option's own child label while the combo is expanded."""
    d = _desk()
    combo = d.pattern.return_value
    combo.CurrentExpandCollapseState = d.lib.ExpandCollapseState_Collapsed
    selected = combo.GetCurrentSelection.return_value
    selected.Length = 1
    selected.GetElement.return_value.CurrentName = commands._SAVE_AS_OPTION
    d.nodes.return_value = [_visible(text) for text in texts]

    assert commands._template_selected(d, Mock()) == (texts == ["Template"])
    combo.Expand.assert_called_once()
    combo.Collapse.assert_called_once()


@pytest.mark.parametrize("group", ["mine", "shared"])
@pytest.mark.parametrize("case", ["ok", "duplicate", "lost", "partial", "drift"])
def test_owned_picker(group: Group, case: str) -> None:
    """Recheck the ownership tab and retained item after the popup closes."""
    d = _desk()
    form, popup, tab, listing = Mock(), Mock(), Mock(), Mock()
    controls = commands.Control
    group_id = controls.MINE if group == "mine" else controls.SHARED
    list_id = controls.MINE_LIST if group == "mine" else controls.SHARED_LIST
    nodes = {(popup, group_id): tab, (tab, list_id): listing, (popup, controls.SEARCH): Mock()}
    d.find.side_effect = lambda parent, key: nodes.get((parent, key))
    d.required.side_effect = lambda parent, key: (
        _visible("Orders") if key == controls.CONTENT else key
    )
    pattern = d.pattern.return_value
    pattern.CurrentExpandCollapseState = d.lib.ExpandCollapseState_Collapsed
    pattern.CurrentValue = ""

    card = _visible("Orders")
    card.GetCurrentPropertyValue.return_value = 2 if case == "partial" else 1
    d.nodes.return_value = [card, card] if case == "duplicate" else [card]
    d.selected.return_value = True
    d.uia.CompareElements.side_effect = lambda a, b: a is b
    target = Row(name="Orders", group=group)

    d.deadline = monotonic()

    with patch.object(commands, "_owned", side_effect=[popup, None, popup, None]):
        if case in ("duplicate", "partial"):
            with pytest.raises(Blocked, match="TEMPLATE_UNAVAILABLE"):
                commands._dropdown_template(d, form, target)

            d.dispatch.assert_not_called()
            return

        verify = commands._dropdown_template(d, form, target)

        if case == "ok":
            verify(form)
            d.dispatch.assert_called_with(controls.CANCEL_PICKER)

        else:
            d.selected.side_effect = lambda node: node is (card if case == "drift" else tab)

            with pytest.raises(Blocked, match="TEMPLATE_UNAVAILABLE"):
                verify(form)

    assert not d.sent


@pytest.mark.parametrize("case", ["ready", "position", "focus", "old", "value", "provider", "menu"])
def test_inline_rename(case: str) -> None:
    """Allow a new row peer only at the verified location with the exact focused value."""
    library = Mock(spec=Library)
    d = library.desk = _desk()
    original, replacement = Mock(), Mock()
    original.GetCurrentPropertyValue.return_value = 4
    replacement.GetCurrentPropertyValue.return_value = 5 if case == "position" else 4
    editor = _visible("Editor")
    editor.CurrentProcessId = CONTEXT.pid
    d.find.side_effect = lambda parent, key: None if parent is d.root.return_value else editor
    d.selected.return_value = True
    d.proc.GetWindowThreadProcessId.return_value = (1, CONTEXT.pid)
    d.gui.GetForegroundWindow.return_value = CONTEXT.hwnd
    d.uia.GetFocusedElement.return_value = Mock() if case == "focus" else editor
    d.uia.CompareElements.side_effect = lambda a, b: a is b
    d.con.KF_REPEAT, d.con.KF_UP = 1, 2

    value = d.pattern.return_value
    value.CurrentIsReadOnly = False
    value.CurrentValue = "Other" if case == "old" else FLOW.name
    selected = value.GetCurrentSelection.return_value
    selected.Length = 1
    selected.GetElement.return_value = replacement

    def write(name: str) -> None:
        assert d.sent

        if case != "value":
            value.CurrentValue = name

    value.SetValue.side_effect = write

    if case == "provider":
        d.gui.SendMessageTimeout.side_effect = [OSError(), None]

    with (
        patch.object(commands, "WindowInteraction"),
        patch.object(commands, "_select", return_value=original),
        patch.object(commands, "_command"),
        patch.object(commands, "_owned", return_value=Mock() if case == "menu" else None),
        patch.object(commands, "_submit") as submit,
    ):
        if case == "menu":
            commands._rename(library, FLOW, "New")
            submit.assert_called_once()
            value.SetValue.assert_not_called()
            return

        if case in ("position", "old", "focus", "value"):
            reason = "FOCUS_REQUIRED" if case == "focus" else "STALE_REFERENCE"

            with pytest.raises(Blocked, match=reason):
                commands._rename(library, FLOW, "New")

            assert d.sent == (case == "value")
            d.gui.SendMessageTimeout.assert_not_called()
            return

        commands._rename(library, FLOW, "New")
        value.SetValue.assert_called_once_with("New")
        assert [args.args[1] for args in d.gui.SendMessageTimeout.call_args_list] == [
            d.con.WM_KEYDOWN,
            d.con.WM_KEYUP,
        ]
        submit.assert_not_called()


@pytest.mark.parametrize("case", ["label", "icon", "missing", "blank", "other_process"])
def test_designer_environment(case: str) -> None:
    """Only the unlabelled title text between expected controls identifies an environment."""
    uia, lib, root = Mock(), Mock(), Mock(CurrentProcessId=1)
    button = root.FindFirst.return_value
    button.CurrentControlType = lib.UIA_ButtonControlTypeId
    text = Mock(
        CurrentClassName="TextBlock", CurrentName="Lab", CurrentProcessId=1, CurrentAutomationId=""
    )
    text.CurrentControlType = lib.UIA_TextControlTypeId
    anchor = Mock(CurrentAutomationId="CoPresenceControl")

    if case == "icon":
        text.CurrentAutomationId = "PART_IconText"
    elif case == "missing":
        anchor.CurrentAutomationId = ""
    elif case == "blank":
        text.CurrentName = " "
    elif case == "other_process":
        text.CurrentProcessId = 2

    uia.ControlViewWalker.GetPreviousSiblingElement.side_effect = [text, anchor]
    assert windows._environment_name(uia, lib, root) == ("Lab" if case == "label" else None)


def _in_environment(name: str) -> Window:
    identity = WINDOW.identity.model_copy(update={"environment_name": name})
    return WINDOW.model_copy(update={"identity": identity})


def test_flow_environment_scope() -> None:
    """Known mismatches are excluded and unknown same-name windows still count."""
    d = _desk()
    local, remote = _in_environment("Lab"), _in_environment("Elsewhere")

    with patch.object(commands, "_inspect", return_value=Scan(windows=[remote, local])):
        assert commands._designer_scan(d) == [local]

    with patch.object(commands, "_inspect", return_value=Scan(windows=[remote, local, WINDOW])):
        candidates = commands._designer_scan(d)

        with pytest.raises(Blocked, match="DESIGNER_AMBIGUOUS"):
            commands.designer([], candidates, FLOW.name, False)


def test_environment_identity_revalidation() -> None:
    """Preserve a labelled session across a Console switch until the Designer itself changes."""

    async def scenario() -> None:
        local = _in_environment("Lab")
        remote = _in_environment("Other")
        worker = Mock()
        worker.scan = AsyncMock(
            side_effect=[
                Scan(windows=[local]),
                Scan(windows=[local]),
                Scan(windows=[local]),
                Scan(windows=[remote]),
            ]
        )
        destination = CONTEXT.model_copy(update={"environment": "Other"})
        native = AsyncMock(
            side_effect=[
                Scan(
                    console=Observation(
                        context=CONTEXT,
                        result=Result(status="opened", page="home", changed=True, dispatched=True),
                    )
                ),
                Scan(
                    console=Observation(
                        context=destination,
                        result=Result(
                            status="selected", page="home", changed=True, dispatched=True
                        ),
                    )
                ),
            ]
        )
        service = Sessions(worker, console_scan=native)
        token = (await service.console(Operation.OPEN, Open())).console_id
        assert token

        (choice,) = (await service.discover(Discover())).candidates
        assert choice.environment_name == "Lab"
        binding = await service.bind(Bind(candidate_id=choice.candidate_id))
        assert (
            binding.session_id and binding.designer and binding.designer.environment_name == "Lab"
        )

        switched = await service.console(
            Operation.SWITCH, SelectEnvironment(console_id=token, name="Other")
        )
        assert switched.changed
        assert (await service.revalidate(binding.session_id)).status == "BOUND"
        assert (await service.revalidate(binding.session_id)).status == "TARGET_CHANGED"
        assert binding.session_id not in service._bindings
        await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("enabled", [False, True])
def test_editing_run(enabled: bool) -> None:
    """Run during editing follows the verified control and requires a running transition."""
    library = Mock(spec=Library)
    d = library.desk = _desk()
    d.dispatch.side_effect = lambda *a, **kw: Desktop.dispatch(d, *a, **kw)
    button = Mock(CurrentIsEnabled=enabled)
    editing = FLOW.model_copy(update={"state": "editing"})
    library.started.return_value = RUNNING

    with (
        patch.object(commands, "_command", return_value=button),
        patch.object(commands, "_owned", return_value=None),
    ):
        if not enabled:
            with pytest.raises(Blocked, match="COMMAND_DISABLED"):
                commands._execution(library, Job(operation=Operation.RUN), editing)

            assert not d.sent
            d.pattern.assert_not_called()
            return

        result = commands._execution(library, Job(operation=Operation.RUN), editing)
        assert result.console and result.console.result.status == "started"
        d.pattern.return_value.Invoke.assert_called_once()


@pytest.mark.parametrize("visible_title", [True, False])
def test_isolated_environment_premium(visible_title: bool) -> None:
    """An isolated environment can restrict My flows independently of sharing."""
    d = _desk()
    title = _visible("Secure your flows in isolated environments")
    title.CurrentControlType = d.lib.UIA_TextControlTypeId
    title.CurrentIsOffscreen = not visible_title
    controls = {
        console.LibraryControl.PREMIUM_VIEW: _visible("Upgrade"),
        console.LibraryControl.ISOLATED: title,
        console.LibraryControl.PREMIUM_BUTTON: _visible("Go premium"),
    }
    controls[
        console.LibraryControl.PREMIUM_BUTTON
    ].CurrentControlType = d.lib.UIA_ButtonControlTypeId
    d.find.side_effect = lambda parent, key: controls.get(key)
    assert premium_required(d, Mock(), "mine") == visible_title
    assert not premium_required(d, Mock(), "shared")


@pytest.mark.parametrize("changed", [False, True])
def test_panel_opening_context(changed: bool) -> None:
    """Observe transient layout changes without a second Space or hiding drift."""
    d = _desk()
    panel = environments.Panel(d)
    issue = Blocked("CONTEXT_CHANGED" if changed else "LOADING")

    with (
        patch.object(environments, "_side", return_value=None),
        patch.object(environments, "_key") as key,
        patch.object(panel, "_panel", side_effect=[issue, Mock()]),
        patch.object(panel, "_field", return_value=Mock(CurrentValue="")),
        patch.object(console, "sleep"),
    ):
        if changed:
            with pytest.raises(Blocked, match="CONTEXT_CHANGED"):
                panel.open("")

        else:
            panel.open("")
            assert panel.previous == ""

        key.assert_called_once()


@pytest.mark.parametrize(
    "row_enabled,toolbar_enabled", [(True, False), (False, True), (False, False)]
)
def test_native_run_buttons(row_enabled: bool, toolbar_enabled: bool) -> None:
    """Use an available native command only after selection is corroborated."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    node = lib.locate.return_value
    row_button = Mock(CurrentIsEnabled=row_enabled)
    toolbar = Mock(CurrentIsEnabled=toolbar_enabled)
    d.find.side_effect = [row_button, None, None, toolbar]
    d.selected.return_value = True
    d.uia.CompareElements.side_effect = lambda a, b: a is b

    with patch.object(commands, "_select", return_value=node):
        chosen = commands._command(lib, FLOW, Operation.RUN)

    assert chosen is (row_button if row_enabled else toolbar)

    if not row_enabled and not toolbar_enabled:
        with pytest.raises(Blocked, match="COMMAND_DISABLED"):
            Desktop.dispatch(d, chosen, effect=True)

        assert not d.sent
        d.pattern.assert_not_called()


@pytest.mark.parametrize("state", ["running", "paused", "stopping"])
@pytest.mark.parametrize("enabled", [True, False])
def test_no_duplicate_run(state: str, enabled: bool) -> None:
    """Never dispatch a second start regardless of the observed button."""
    library = Mock(spec=Library)
    d = library.desk = _desk()
    row = RUNNING.model_copy(update={"state": state})
    reason = "BLOCKED" if enabled else "COMMAND_DISABLED"

    with (
        patch.object(commands, "_command", return_value=Mock(CurrentIsEnabled=enabled)),
        pytest.raises(Blocked, match=reason),
    ):
        commands._execution(library, Job(operation=Operation.RUN), row)

    d.dispatch.assert_not_called()


@patch.object(robot, "current", side_effect=["new", None, "first", "first"])
def test_paused_execution_requires_same_marker(observed: Mock) -> None:
    """A paused execution can be stopped only while its identity is still known."""
    library = Mock(spec=Library)
    d = library.desk = _desk()
    paused = RUNNING.model_copy(update={"state": "paused"})
    job = Job(operation=Operation.STOP, expected=paused)

    with pytest.raises(Blocked, match="RUN_CHANGED"):
        commands._execution(library, job, paused.model_copy(update={"run": "new"}))

    with pytest.raises(Blocked, match="UNKNOWN_STATE"):
        commands._execution(library, job, paused.model_copy(update={"run": None}))

    ended = commands._execution(library, job, FLOW)
    assert ended.console and ended.console.result.status == "ended"
    d.dispatch.assert_not_called()

    library.current.side_effect = [paused.model_copy(update={"state": "stopping"}), FLOW]

    with patch.object(commands, "_command"), patch.object(commands, "_owned", return_value=None):
        result = commands._execution(library, job, paused)

    assert result.console and result.console.result.status == "stopped"
    d.dispatch.assert_called_once()


@pytest.mark.parametrize("extra", ["Other", "Lab", None])
def test_same_name_during_independent_bind(extra: str | None) -> None:
    """A second window is excludable only with a known different environment."""

    async def scenario() -> None:
        local = _in_environment("Lab")
        other = WINDOW.model_copy(
            update={
                "identity": WINDOW.identity.model_copy(
                    update={"environment_name": extra, "hwnd": 90}
                )
            }
        )
        worker = Mock()
        worker.scan = AsyncMock(return_value=Scan(windows=[other, local]))
        opened = Observation(
            context=CONTEXT,
            result=Result(status="opened", page="home", changed=True, dispatched=True),
        )
        edit = Observation(
            context=CONTEXT, result=Result(status="editing", page="flows", changed=False)
        )
        native = AsyncMock(side_effect=[Scan(console=opened), Scan(console=edit, windows=[local])])
        service = Sessions(worker, console_scan=native)
        token = (await service.console(Operation.OPEN, Open())).console_id
        assert token

        result = await service.console(Operation.EDIT, Target(console_id=token, name=FLOW.name))

        if extra == "Other":
            assert result.status == "editing" and result.session_id

        else:
            assert result.status == "BIND_FAILED" and result.session_id is None

        await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("state", ["empty", "hidden", "wrong"])
def test_template_search_empty_view(state: str) -> None:
    """PAD reuses the flow search message inside the Templates placeholder."""
    library = Mock(spec=Library)
    library.templates = True
    library.grid.return_value = None
    d = library.desk = _desk()
    view = _visible("ViewModel")
    message = _visible("Unexpected" if state == "wrong" else "No results found")
    message.CurrentIsOffscreen = state == "hidden"
    message.CurrentControlType = d.lib.UIA_TextControlTypeId if state != "wrong" else None
    d.find.side_effect = [None, view, message]

    result, _ = Library._collect(library)
    assert result == View([], state == "empty")
    d.find.assert_called_with(view, console.LibraryControl.NO_FLOWS)


@pytest.mark.parametrize("state", ["empty", "hidden", "unexpected", "reappeared"])
def test_empty_template_library(state: str) -> None:
    """An empty library uses a different marker from an unsuccessful search."""
    library = Mock(spec=Library)
    library.templates = True
    library.group = "mine"
    library.grid.side_effect = [None, Mock() if state == "reappeared" else None]
    d = library.desk = _desk()
    message = _visible("Loading" if state == "unexpected" else "You don't have any templates yet")
    message.CurrentIsOffscreen = state == "hidden"
    d.find.side_effect = lambda tab, key: message if key == "EmptyTemplatesListLabel" else None

    result, _ = Library._collect(library)
    assert result == View([], state == "empty")


@pytest.mark.parametrize("case", ["saved", "pending", "other", "cancel"])
def test_save_as_receipt(case: str) -> None:
    """Only a matching completed receipt may be dismissed."""
    d = _desk()
    dialog = Mock(CurrentNativeWindowHandle=5)
    d.gui.IsWindowVisible.return_value = True
    d.uia.CompareElements.return_value = case != "other"
    close = _visible("Cancel" if case == "cancel" else "Close")
    progress = _visible("Saving" if case == "pending" else "Saved")
    progress.CurrentControlType = d.lib.UIA_TextControlTypeId
    progress.CurrentProcessId = 2
    close.CurrentControlType = d.lib.UIA_ButtonControlTypeId
    close.CurrentProcessId = 2
    d.find.side_effect = [progress, close, progress, close]
    d.deadline = 0

    with patch.object(commands, "_owned", return_value=dialog):
        if case == "saved":
            commands._acknowledge_save(d, dialog, 4, 2, 5)
            d.dispatch.assert_called_once_with(close)

        else:
            with pytest.raises(Blocked, match="EFFECT_UNKNOWN"):
                commands._acknowledge_save(d, dialog, 4, 2, 5)

            d.dispatch.assert_not_called()


@pytest.mark.parametrize("case", ["confirmed", "other", "source", "multiple", "heading"])
def test_draft_rename_confirmation(case: str) -> None:
    """Refuse other prompts or another selected source after inline editing."""
    d = _desk()
    d.required.return_value = _visible("Publish" if case == "heading" else "Confirm update")
    text = "Other" if case == "other" else console.labels("draft_update")[0]
    row = _visible("Other" if case == "source" else FLOW.name)
    d.nodes.side_effect = [[_visible(text)], [row, row] if case == "multiple" else [row]]
    d.selected.return_value = True
    d.gui.IsWindowVisible.return_value = False

    with patch.object(commands, "_label") as button:
        if case == "confirmed":
            commands._confirm_rename(d, Mock(), FLOW.name)
            d.dispatch.assert_called_once_with(button.return_value, effect=True)

        else:
            with pytest.raises(Blocked, match="EFFECT_UNKNOWN"):
                commands._confirm_rename(d, Mock(), FLOW.name)

            d.dispatch.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        "saved",
        "pending",
        "wrong_button",
        "old",
        "different",
        "hidden",
        "empty",
        "stale",
        "revealed",
    ],
)
def test_template_draft_receipt(case: str) -> None:
    """A new template must have its own Designer and a fresh Save draft receipt."""
    d = _desk()
    window = _in_environment("Other" if case == "different" else "Lab")
    before = [window] if case == "old" else []
    d.required.side_effect = [
        _visible("Create a template"),
        Mock(),
        _visible("Publish" if case == "wrong_button" else "Save draft"),
    ]
    status = _visible("Saved")
    status.CurrentIsOffscreen = case == "hidden"

    if case == "empty":
        status.CurrentBoundingRectangle.right = status.CurrentBoundingRectangle.left

    initial = status if case == "stale" else None

    if case == "revealed":
        initial = _visible("Saved")
        initial.CurrentIsOffscreen = True

    d.find.side_effect = [initial, None if case == "pending" else status]
    d.deadline = 0

    with (
        patch.object(commands, "_designer_scan", side_effect=[before, [window], [window]]),
        patch.object(commands, "_new"),
        patch.object(commands, "_dialog"),
        patch.object(commands, "_submit"),
    ):
        if case in ("saved", "revealed"):
            commands._blank_template(d, FLOW.name)

        else:
            expected = {"old": "NAME_CONFLICT", "different": "BIND_FAILED"}.get(
                case, "EFFECT_UNKNOWN"
            )

            with pytest.raises(Blocked, match=expected):
                commands._blank_template(d, FLOW.name)

    assert d.dispatch.call_count == int(case in ("saved", "pending", "hidden", "empty", "revealed"))


@pytest.mark.parametrize("window", [WINDOW, _in_environment("Other")])
def test_save_as_source_environment(window: Window) -> None:
    """A same-name Designer alone cannot identify the source selected in the Console."""
    d = _desk()

    with (
        patch.object(commands, "_designer_scan", return_value=[window]),
        patch.object(commands, "_label"),
        patch.object(commands, "_dialog"),
        patch.object(commands, "_template_selected", return_value=True),
        patch.object(commands, "_submit") as submit,
        pytest.raises(Blocked, match="BIND_FAILED"),
    ):
        commands._save_template(d, window, "New")

    d.dispatch.assert_not_called()
    submit.assert_not_called()


@pytest.mark.parametrize("case", ["missing", "unknown", "duplicate", "owner", "pid", "gone"])
def test_save_as_before_and_after_dispatch(case: str) -> None:
    """Recheck the modal owner and source, and never infer success from dismissal."""
    d = _desk()
    source = _in_environment("Lab")
    candidates = {"missing": [], "unknown": [WINDOW], "duplicate": [source, WINDOW]}
    dialog = Mock(CurrentNativeWindowHandle=7, CurrentProcessId=3 if case == "pid" else 2)
    d.gui.GetWindow.return_value = 5 if case == "owner" else 4
    d.gui.IsWindowVisible.return_value = False
    d.pattern.return_value.CurrentIsReadOnly = False
    d.pattern.return_value.CurrentValue = "New"
    expected = "EFFECT_UNKNOWN" if case == "gone" else "CONTEXT_CHANGED"

    with (
        patch.object(commands, "_label"),
        patch.object(commands, "_owned", return_value=dialog),
        patch.object(commands, "_template_selected", return_value=True),
        patch.object(commands, "_designer_scan", return_value=candidates.get(case, [source])),
        pytest.raises(Blocked, match=expected),
    ):
        commands._submit(d, dialog, "New", Operation.TEMPLATE, save_as=source)

    assert d.dispatch.call_count == int(case == "gone")


def test_rename_name_limit() -> None:
    """The inline editor reports an error beyond 100 characters."""
    assert Rename(console_id="C", name="A", new_name="X" * 100).new_name == "X" * 100

    with pytest.raises(ValidationError, match="100"):
        Rename(console_id="C", name="A", new_name="X" * 101)


@pytest.mark.parametrize("changed", [False, True])
def test_unavailable_template_cleanup(changed: bool) -> None:
    """Close the owned popup and form only before the user changes them."""
    d = _desk()
    form, popup = Mock(), Mock()
    d.uia.CompareElements.side_effect = lambda a, b: a is b
    d.pattern.side_effect = [Mock(CurrentValue=""), Mock(CurrentValue="Other" if changed else "")]
    d.required.side_effect = lambda node, key: key

    with patch.object(commands, "_owned", side_effect=[popup, None, form]):
        commands._cancel_unavailable(d, form, popup, "")

    if changed:
        d.dispatch.assert_not_called()

    else:
        assert [a.args[0] for a in d.dispatch.call_args_list] == [
            commands.Control.CANCEL_PICKER,
            commands.Control.CANCEL_NEW,
        ]

    assert not d.sent


@pytest.mark.parametrize("changed", [False, True])
def test_disabled_menu_cleanup(changed: bool) -> None:
    """Use a targeted Escape only while the same popup belongs to the active Console."""
    d = _desk()
    menu = Mock()
    d.uia.CompareElements.return_value = not changed
    d.gui.GetForegroundWindow.return_value = CONTEXT.hwnd
    d.proc.GetWindowThreadProcessId.return_value = (1, CONTEXT.pid)
    d.con.KF_REPEAT, d.con.KF_UP = 1, 2

    with patch.object(commands, "_owned", return_value=menu):
        commands._dismiss_disabled_menu(d, menu)

    if changed:
        d.gui.SendMessageTimeout.assert_not_called()

    else:
        assert [a.args[:3] for a in d.gui.SendMessageTimeout.call_args_list] == [
            (CONTEXT.hwnd, d.con.WM_KEYDOWN, d.con.VK_ESCAPE),
            (CONTEXT.hwnd, d.con.WM_KEYUP, d.con.VK_ESCAPE),
        ]

    assert not d.sent


@pytest.mark.parametrize("enabled", [False, True])
def test_stop_cannot_infer_designer_execution(enabled: bool) -> None:
    """Editing alone never identifies a Console execution."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    editing = FLOW.model_copy(update={"state": "editing"})
    status = "UNKNOWN_STATE" if enabled else "COMMAND_DISABLED"

    with (
        patch.object(commands, "_command", return_value=Mock(CurrentIsEnabled=enabled)),
        pytest.raises(Blocked, match=status),
    ):
        commands._execution(lib, Job(operation=Operation.STOP), editing)

    d.dispatch.assert_not_called()


def _wire_console(job: Job, scan: Scan) -> Scan:
    """Round-trip the actual private envelopes with matching correlation fields."""
    from power_automate_mcp.automation.worker import Request, Response, frame

    request = Request(generation=3, sequence=7, command=job)
    response = Response(generation=3, sequence=7, scan=scan)
    sent = Request.model_validate_json(frame(request)[4:])
    received = Response.model_validate_json(frame(response)[4:])
    return received.checked(sent)


def _exchange_case(op: Operation) -> tuple[Job, Scan]:
    """Supply one verified native success for each public Console command."""
    from power_automate_mcp.console import EnvironmentItem

    job = Job(operation=op, context=CONTEXT)
    context = CONTEXT
    rows: list[Row] = []
    windows_seen: list[Window] = []
    destination = FLOW.model_copy(update={"name": "New"})
    template = Row(name="New", group="mine")
    target = Job(operation=op, context=CONTEXT, name=FLOW.name)

    if op == Operation.OPEN:
        job = Job(operation=op)
        result = Result(status="reused", changed=False, page="home")

    elif op == Operation.NAVIGATE:
        job = job.model_copy(update={"page": "flows"})
        result = Result(status="navigated", changed=True, page="flows")

    elif op == Operation.REFRESH:
        result = Result(status="refreshed", dispatched=True, page="templates")

    elif op == Operation.CURRENT:
        result = Result(status="current", page="flows")

    elif op == Operation.ENVIRONMENTS:
        entry = EnvironmentItem(name="Lab", enabled=True, active=True)
        result = Result(
            status="listed", page="home", complete=True, environments=[entry], restored=True
        )

    elif op == Operation.SWITCH:
        job = job.model_copy(update={"name": "Other"})
        context = CONTEXT.model_copy(update={"environment": "Other"})
        result = Result(status="selected", page="home", changed=True, dispatched=True)

    elif op in (Operation.FLOWS, Operation.TEMPLATES):
        rows = [FLOW] if op == Operation.FLOWS else [template]
        result = Result(
            status="listed", page="flows" if op == Operation.FLOWS else "templates", complete=True
        )

    elif op in (Operation.EDIT, Operation.CREATE):
        windows_seen = [WINDOW]
        job = target if op == Operation.EDIT else job.model_copy(update={"destination": FLOW.name})
        result = Result(
            status="editing" if op == Operation.EDIT else "created",
            page="flows",
            changed=True,
            dispatched=True,
        )

    elif op == Operation.TEMPLATE:
        job = job.model_copy(update={"destination": "New"})
        rows = [template]
        result = Result(
            status="template_created",
            page="templates",
            changed=True,
            dispatched=True,
            saved=True,
            listed=True,
        )

    elif op in (Operation.RENAME, Operation.COPY):
        job = target.model_copy(update={"destination": "New"})
        rows = [destination]
        result = Result(
            status="renamed" if op == Operation.RENAME else "copied",
            page="flows",
            changed=True,
            dispatched=True,
            listed=True,
            requested_name_matched=True,
        )

    else:
        assert op in (Operation.RUN, Operation.STOP)
        job = target if op == Operation.RUN else target.model_copy(update={"expected": RUNNING})
        rows = [RUNNING] if op == Operation.RUN else [FLOW]
        result = Result(
            status="started" if op == Operation.RUN else "stopped",
            page="flows",
            changed=True,
            dispatched=True,
        )

    return job, Scan(
        console=Observation(context=context, result=result, rows=rows), windows=windows_seen
    )


@pytest.mark.parametrize("op", list(Operation))
def test_console_wire(op: Operation) -> None:
    """Correct sequence, generation and route cannot authorize another operation."""
    job, scan = _exchange_case(op)
    assert _wire_console(job, scan) == scan
    blocked = Scan(console=Observation(context=job.context, result=Result(status="BLOCKED")))
    assert _wire_console(job, blocked) == blocked

    for other in Operation:
        if other != op:
            with pytest.raises(ValueError):
                _wire_console(job, _exchange_case(other)[1])


@pytest.mark.parametrize(
    "op,changes",
    [
        (Operation.RUN, {"dispatched": False}),
        (Operation.STOP, {"changed": False}),
        (Operation.RENAME, {"requested_name_matched": False}),
        (Operation.TEMPLATE, {"saved": False}),
        (Operation.CREATE, {"published": True}),
        (Operation.CURRENT, {"session_id": "foreign"}),
        (Operation.EDIT, {"console_id": "foreign"}),
        (Operation.FLOWS, {"next_cursor": "foreign"}),
        (Operation.NAVIGATE, {"page": "home"}),
        (
            Operation.ENVIRONMENTS,
            {
                "environments": [
                    {"name": "Lab", "enabled": True, "active": True, "environment_ref": "foreign"}
                ]
            },
        ),
        (Operation.TEMPLATES, {"complete": False}),
    ],
)
def test_console_unrelated_fields(op: Operation, changes: dict[str, object]) -> None:
    """Reject forged projection fields, pages and persistence evidence."""
    job, scan = _exchange_case(op)
    assert scan.console
    result = Result.model_validate({**scan.console.result.model_dump(), **changes})
    observed = scan.console.model_copy(update={"result": result})

    with pytest.raises(ValueError):
        _wire_console(job, scan.model_copy(update={"console": observed}))


@pytest.mark.parametrize(
    "op,result,row",
    [
        (Operation.RUN, Result(status="input_required", page="flows", dispatched=True), None),
        (Operation.STOP, Result(status="stop_requested", page="flows", dispatched=True), None),
        (Operation.STOP, Result(status="ended", page="flows", dispatched=True), FLOW),
        (Operation.STOP, Result(status="already_stopped", page="flows", changed=False), FLOW),
        (
            Operation.TEMPLATE,
            Result(status="EFFECT_UNKNOWN", page="templates", dispatched=True, listed=True),
            Row(name="New", group="mine"),
        ),
        (Operation.FLOWS, Result(status="partial", page="flows", complete=False), FLOW),
        (
            Operation.REFRESH,
            Result(status="REFRESH_UNCONFIRMED", page="flows", dispatched=True),
            None,
        ),
    ],
)
def test_console_uncertainty(op: Operation, result: Result, row: Row | None) -> None:
    """Preserve no-ops, partial inventories and uncertain effects."""
    job, _ = _exchange_case(op)

    if result.status == "already_stopped":
        job = job.model_copy(update={"expected": None})

    scan = Scan(console=Observation(context=CONTEXT, result=result, rows=[row] if row else []))
    assert _wire_console(job, scan) == scan


def test_invalid_console_evidence() -> None:
    """Wrong row state, target environment and missing Designer cannot authorize binding."""
    for op in (Operation.RUN, Operation.STOP, Operation.SWITCH, Operation.EDIT, Operation.CREATE):
        job, scan = _exchange_case(op)
        assert scan.console
        observation = scan.console

        if op in (Operation.RUN, Operation.STOP):
            observation = observation.model_copy(
                update={"rows": [FLOW if op == Operation.RUN else RUNNING]}
            )

        elif op == Operation.SWITCH:
            observation = observation.model_copy(update={"context": CONTEXT})

        with pytest.raises(ValueError):
            _wire_console(job, Scan(console=observation))


@pytest.mark.parametrize("wire", [True, False])
def test_console_rejection_before_projection(wire: bool) -> None:
    """Reject a foreign effect before rotating a token or issuing capabilities."""
    from power_automate_mcp.server import _success

    async def scenario() -> None:
        calls = []
        valid = _exchange_case(Operation.OPEN)[1]
        bad = _exchange_case(Operation.RUN)[1]

        async def native(job: Job) -> Scan:
            calls.append(job.operation)
            scan = valid if len(calls) == 1 else bad
            return _wire_console(job, scan) if wire else scan

        sessions = Sessions(Mock(), console_scan=native)
        original = await sessions.console(Operation.OPEN, Open())
        assert original.console_id

        for op, args in [
            (Operation.OPEN, Open()),
            (Operation.STOP, Target(console_id=original.console_id, name=FLOW.name)),
        ]:
            result = await sessions.console(op, args)
            assert result.status == "AUTOMATION_FAILED" and result.dispatched is None
            assert not result.items and not result.session_id and not result.console_id
            reply = _success(result)
            assert "started" not in str(reply.structured_content) and "started" not in str(
                reply.content
            )
            assert (
                sessions._console.token == original.console_id
                and sessions._console.context == CONTEXT
            )
            assert not sessions._console.refs and not sessions._bindings

        assert calls == [Operation.OPEN, Operation.OPEN, Operation.STOP]
        await sessions.close()

    asyncio.run(scenario())


def test_console_no_ops_and_transitions() -> None:
    """Distinguish stable no-ops and incomplete environment transitions from success."""
    job = Job(operation=Operation.RENAME, context=CONTEXT, name=FLOW.name, destination=FLOW.name)
    same = Result(status="unchanged", changed=False, page="flows")
    response = Scan(console=Observation(context=CONTEXT, result=same, rows=[FLOW]))
    assert _wire_console(job, response) == response

    switch = Job(operation=Operation.SWITCH, context=CONTEXT, name="Lab")
    active = Result(status="selected", page="home", changed=False, restored=True)
    response = Scan(console=Observation(context=CONTEXT, result=active))
    assert _wire_console(switch, response) == response

    switch, selected = _exchange_case(Operation.SWITCH)
    assert selected.console
    pending = Result(status="ENVIRONMENT_UNCONFIRMED", page="home", dispatched=True)
    response = Scan(console=Observation(context=selected.console.context, result=pending))
    assert _wire_console(switch, response) == response

    stop = Job(operation=Operation.STOP, context=CONTEXT, name=FLOW.name, expected=RUNNING)
    ended = Result(status="ended", page="flows", changed=False)
    response = Scan(console=Observation(context=CONTEXT, result=ended, rows=[FLOW]))
    assert _wire_console(stop, response) == response

    stopped = Result(status="stopped", page="flows", changed=True, dispatched=True)
    different = FLOW.model_copy(update={"run": "second"})
    with pytest.raises(ValueError):
        _wire_console(
            stop, Scan(console=Observation(context=CONTEXT, result=stopped, rows=[different]))
        )


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "wrong_user",
        "session",
        "multiple",
        "missing",
        "path",
        "access",
        "designer",
        "environment",
        "duplicate",
    ],
)
def test_console_robot_identity(case: str) -> None:
    """Require the selected flow, environment and one reachable Console child."""
    from pathlib import Path
    from uuid import uuid4

    d = _desk()
    d.session = 3
    d.ts = Mock()
    d.con.PROCESS_QUERY_INFORMATION = 1
    d.con.PROCESS_VM_READ = 2
    app = Path("Programs") / "WindowsApps" / "Microsoft.PowerAutomateDesktop_test__8wekyb3d8bbwe"
    d.api.ExpandEnvironmentStrings.return_value = "Programs"
    d.proc.GetModuleFileNameEx.return_value = str(app / "dotnet" / "PAD.Console.Host.exe")
    d.ts.WTSEnumerateProcesses.return_value = [
        (3, CONTEXT.pid, "PAD.Console.Host.exe", "owner"),
        (
            4 if case == "session" else 3,
            123,
            "PAD.RobotV2.exe",
            "other" if case == "wrong_user" else "owner",
        ),
    ]

    flow = uuid4()
    key = robot.flow_key(
        str(flow), f"ms-powerautomate:/console/flow/run?environmentid=lab&workflowid={flow}"
    )
    path = (Path("Other") if case == "path" else app) / "PAD.RobotV2.exe"
    process = Mock(ProcessId=123, ExecutablePath=str(path))
    modules = Mock()
    modules.GetTokenInformation.return_value = ("owner",)
    query = modules.GetObject.return_value.ExecQuery
    query.return_value = [process] * (2 if case == "multiple" else 1)

    if case == "access":
        query.side_effect = PermissionError

    args = [
        str(path),
        "--flowId",
        flow.hex,
        "--environmentname",
        "other" if case == "environment" else "lab",
        "--mode",
        "Run",
        "--trigger",
        "Designer" if case == "designer" else "PadConsole",
    ]

    if case != "missing":
        args.extend(["--runId", uuid4().hex])

    if case == "duplicate":
        args.extend(["--RUNID", uuid4().hex])

    d.api.CommandLineToArgv.return_value = args

    with patch.object(robot, "import_module", return_value=modules):
        result = robot.current(d, key)

    assert bool(result) == (case == "valid")


@pytest.mark.parametrize(
    ("identity", "reason"), [(None, "UNKNOWN_STATE"), ("replacement", "RUN_CHANGED")]
)
def test_stop_final_check(identity: str | None, reason: str) -> None:
    """A disappearing or replaced execution must survive the last pre-invoke check."""
    library = Mock(spec=Library)
    desk = library.desk = _desk()
    job = Job(operation=Operation.STOP, expected=RUNNING)

    with (
        patch.object(robot, "current", side_effect=[RUNNING.run, identity]),
        patch.object(commands, "_command"),
        pytest.raises(Blocked, match=reason),
    ):
        commands._execution(library, job, RUNNING)

    desk.dispatch.assert_not_called()


def test_flow_inputs() -> None:
    """Require the exact name and a materialized input field in the owned dialog."""
    d = _desk()
    name = 'Report {Q1} "draft"'
    heading = _visible(f'Flow "{name}" inputs')
    controls = {
        commands.Control.HEADING: heading,
        commands.Control.INPUTS: _visible(""),
        commands.Control.INPUT_LABEL: _visible("Title"),
        commands.Control.INPUT_VALUE: _visible("Default value"),
    }
    d.find.side_effect = lambda parent, key: controls.get(key)

    with patch.object(commands, "elements", return_value=[Mock()]):
        assert commands._inputs(d, Mock(), name)
        assert not commands._inputs(d, Mock(), "Report")
        del controls[commands.Control.INPUT_VALUE]
        assert not commands._inputs(d, Mock(), name)


def test_relative_time_does_not_invalidate_same_flow() -> None:
    """A rematerialized item still requires a new observation."""
    lib = Mock(spec=Library)
    lib.desk = _desk()
    lib.group = "mine"
    lib.templates = False
    node = Mock()
    node.GetCachedPropertyValue.return_value = [1, 2]
    label = Mock(CachedAutomationId=console.LibraryControl.NAME, CachedName="Example")
    time_label = Mock(
        CachedAutomationId="",
        CachedControlType=lib.desk.lib.UIA_TextControlTypeId,
        CachedName="1 minute ago",
    )

    with patch("power_automate_mcp.automation.library._walk", return_value=[label, time_label]):
        before = Library._row(lib, node)
        time_label.CachedName = "2 minutes ago"
        assert before and Library._row(lib, node) == before
        node.GetCachedPropertyValue.return_value = [1, 3]
        assert Library._row(lib, node) != before


@pytest.mark.parametrize(
    "control", [None, console.LibraryControl.PAUSE, console.LibraryControl.RESUME]
)
def test_refresh_disabled_requires_active_grid(control: console.LibraryControl | None) -> None:
    """Require an active row and another membership sample when Refresh is unavailable."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    d.deadline = monotonic()
    d.selected.return_value = True
    grid = _visible("Flows")
    lib.field.return_value.CurrentValue = FLOW.name

    def find(owner: object, key: str) -> Mock | None:
        if key == Shell.REFRESH:
            return Mock(CurrentIsEnabled=False)

        if key == console.LibraryControl.FLOW_GRID:
            return grid

        return _visible("Action") if key == control and owner is grid else None

    d.find.side_effect = find

    with patch("power_automate_mcp.automation.library.premium_required", return_value=False):
        if control:
            assert Library.select(lib, False, "mine", FLOW.name)

        else:
            with pytest.raises(Blocked, match="LOADING"):
                Library.select(lib, False, "mine", FLOW.name)

    lib.field.return_value.SetValue.assert_not_called()


def test_copy_receipt_without_listing() -> None:
    """A verified Saved receipt survives failure to dismiss the dialog."""
    library = Mock(spec=Library)
    desk = library.desk = _desk()
    desk.required.return_value.CurrentName = "Create a copy"
    job = Job(operation=Operation.COPY, name=FLOW.name, destination="New", context=CONTEXT)

    def save(*args: object, evidence: commands.FlowSave) -> None:
        desk.sent = True
        evidence.saved = True
        raise OSError

    with (
        patch.object(commands, "_command"),
        patch.object(commands, "_copy_dialog"),
        patch.object(commands, "_submit", side_effect=save) as submit,
    ):
        scan = commands._change(library, job, FLOW, View([FLOW], True))

    submit.assert_called_once()
    assert scan.console and scan.console.result.status == "SAVED_UNLISTED"
    assert scan.console.result.saved and scan.console.compatible(job)
    assert not scan.console.compatible(job.model_copy(update={"operation": Operation.RENAME}))


def test_stop_wire_requires_run_from_start() -> None:
    """A list result cannot mint execution authority or confirm a dispatched Stop."""
    job, scan = _exchange_case(Operation.STOP)
    assert scan.console and scan.console.compatible(job)
    assert not scan.console.compatible(job.model_copy(update={"expected": None}))
    assert not scan.console.compatible(job.model_copy(update={"expected": FLOW}))

    listing = Job(operation=Operation.FLOWS, context=CONTEXT)
    page = Result(status="listed", page="flows", complete=True, dispatched=False)
    assert not Observation(result=page, context=CONTEXT, rows=[RUNNING]).compatible(listing)


def test_selected_start_requires_exact_flow_and_single_selection() -> None:
    """Read the selected row before walking the whole grid."""
    lib = Mock(spec=Library)
    d = lib.desk = _desk()
    lib.cache = Mock()
    items = d.pattern.return_value.GetCurrentSelection.return_value
    items.Length = 1
    lib._row.return_value = RUNNING
    assert Library.started(lib, FLOW) == RUNNING

    lib._row.return_value = RUNNING.model_copy(update={"name": "Other"})
    assert Library.started(lib, FLOW) is None

    items.Length = 2
    lib._row.return_value = RUNNING
    assert Library.started(lib, FLOW) is None
