"""Exercise private Designer routing, evidence lifetimes and clipboard isolation."""

import asyncio
import re
from typing import Any
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from power_automate_mcp import explore as e
from power_automate_mcp.automation.clipboard import Clipboard
from power_automate_mcp.automation.panels import Panels, Refused, dispatch, inventory
from power_automate_mcp.automation.reading import Row
from power_automate_mcp.automation.selection import Selection, exact, verify_recursive
from power_automate_mcp.automation.workspace import Workspace
from power_automate_mcp.canvas import Action, Block
from power_automate_mcp.designer import Control as C


@pytest.mark.parametrize(
    ("count", "total", "case", "accepted"),
    [
        ("2", 2, "legacy", True),
        ("2 Results", 2, "legacy", False),
        ("0 Results", 0, "tab", True),
        ("1 Result", 1, "tab", True),
        ("2 Results", 2, "tab", True),
        ("2 Results", 1, "tab", False),
        ("1 Results", 1, "tab", False),
        ("2 Results", 2, "hidden", False),
        ("2 Results", 2, "duplicate", False),
        ("2 Results", 2, "foreign", False),
        ("2 Results", 2, "stale", False),
        ("2 Results", 2, "custom", False),
    ],
)
def test_result_heading(count: str, total: int, case: str, accepted: bool) -> None:
    """Require one visible results scope with a matching query and grid size."""
    ui = Mock()
    panel = Mock(CurrentAutomationId="", CurrentIsOffscreen=False)
    tab = Mock(
        CurrentClassName="Other" if case == "foreign" else "SidePanelItem",
        CurrentIsOffscreen=case == "hidden",
    )
    scope = panel if case == "legacy" else tab
    tabs = [] if case == "legacy" else [tab] * (2 if case == "duplicate" else 1)
    view, grid = Mock(), Mock(CurrentIsOffscreen=False)

    labels = {
        C.RESULTS_TITLE_TEXT_FIND_USAGE: "Find in flow",
        C.RESULTS_KEYWORD_TEXT_FIND_USAGE: "old" if case == "stale" else "needle",
        C.SIDE_PANEL_FIND_RESULTS_COUNT: count,
    }
    fields = [Mock(CurrentAutomationId=k.value, CurrentName=v) for k, v in labels.items()]
    ui._localized.side_effect = {
        "find": "Find in flow",
        "result": "Result",
        "results": "Results",
    }.__getitem__
    ui.find.side_effect = [[Mock()], [panel], tabs, fields, [view], [grid]]
    ui._pattern.return_value.CurrentRowCount = total

    ui.usage_heading = (C.FUNCTION_TITLE, C.FUNCTION_KEY, "Custom") if case == "custom" else None
    result = Panels._heading(ui, "needle", case == "custom")
    assert result == ((grid, total) if accepted else None)

    if accepted:
        assert ui.find.call_args_list[3].args[0] is scope
        assert ui.find.call_args_list[4].args[0] is scope

    if case == "custom":
        assert ui.find.call_count == 3


@pytest.mark.parametrize("usage", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "other", ["same", "legacy", "hidden", "stale", "title", "count", "unrelated"]
)
def test_result_panel_identity(usage: bool, reverse: bool, other: str) -> None:
    """Provider order cannot disambiguate independent grids for the same query."""
    ui = Mock(usage_heading=None)
    ui._localized.side_effect = {"find": "Find in flow", "results": "Results"}.__getitem__
    title = C.GLOBAL_VARIABLE_TITLE_TEXT_FIND_USAGE if usage else C.RESULTS_TITLE_TEXT_FIND_USAGE
    keyword = (
        C.GLOBAL_VARIABLE_EDITABLE_TEXT_FIND_USAGE if usage else C.RESULTS_KEYWORD_TEXT_FIND_USAGE
    )
    heading = "Find usages of variable" if usage else "Find in flow"
    panels = [Mock(CurrentAutomationId="", CurrentIsOffscreen=False) for _ in range(2)]
    panels[1].CurrentIsOffscreen = other == "hidden"
    grids = [Mock(CurrentIsOffscreen=False) for _ in panels]

    def find(parent: Mock, key: str, value: str, *, direct: bool) -> list[Mock]:
        assert direct

        if value == "JobDesignerView":
            return [ui]

        if value == "SidePanel":
            return panels[::-1] if reverse else panels

        if value == C.FIND_RESULTS_TAB:
            if parent is panels[1] and other in ("legacy", "unrelated"):
                return []

            return [Mock(CurrentClassName="SidePanelItem", CurrentIsOffscreen=False, panel=parent)]

        if value == "TextBlock":
            panel = parent if parent is panels[1] else parent.panel
            case = other if panel is panels[1] else "same"

            if case == "unrelated":
                return []

            count = "2" if case == "legacy" else "3 Results" if case == "count" else "2 Results"

            return [
                Mock(
                    CurrentAutomationId=title.value,
                    CurrentName="old" if case == "title" else heading,
                ),
                Mock(
                    CurrentAutomationId=keyword.value, CurrentName="old" if case == "stale" else "X"
                ),
                Mock(CurrentAutomationId=C.SIDE_PANEL_FIND_RESULTS_COUNT.value, CurrentName=count),
            ]

        if value == "FindResultsPanelView":
            return [parent]

        assert value == C.FIND_RESULTS_DATA_GRID
        return [grids[1] if parent is panels[1] or parent.panel is panels[1] else grids[0]]

    ui.find.side_effect = find
    ui._pattern.return_value.CurrentRowCount = 2
    result = Panels._heading(ui, "X", usage)

    if other in ("same", "legacy", "count"):
        assert result is None

    else:
        assert result == (grids[0], 2)


@pytest.mark.parametrize("replacement", ["missing", "element", "runtime"])
def test_result_grid_changes(replacement: str) -> None:
    """A second heading must confirm the same grid before any page is retained."""
    ui = Mock(hwnd=1, lookup=None, offset=0)
    ui.uia.pages = {}
    original, current = Mock(), Mock()
    original.GetRuntimeId.return_value = [1]
    current.GetRuntimeId.return_value = [2] if replacement == "runtime" else [1]
    ui.uia.CompareElements.return_value = replacement != "element"
    ui._heading.side_effect = [(original, 0), None if replacement == "missing" else (current, 0)]

    with pytest.raises(Refused, match="RESULTS_CHANGED"):
        Panels._results(ui, "X", False)

    assert not ui.uia.pages


@pytest.mark.parametrize(
    ("model", "fields"),
    [
        (e.Search, dict(query=" ")),
        (e.Search, dict(query="abc", limit=True)),
        (e.Variables, dict(scope="local")),
        (e.Variables, dict(subflow="Global")),
        (e.Goto, dict(position=0, subflow="Main")),
        (e.Goto, dict(hit_ref="h", position=1)),
        (e.Goto, dict(subflow="Local")),
        (e.Select, dict(subflow="Main", mode="positions", positions=[2, 2])),
        (e.Select, dict(subflow="Main", mode="clear", position=1)),
        (e.Select, dict(subflow="Main", mode="range", start=2, end=1)),
        (e.Select, dict(subflow="Main", mode="single", position=True)),
        (e.Robin, dict(subflow="Main", scope="all", selection_ref="x")),
        (e.Expand, dict(subflow="Main", position=1, expanded=1)),
        (e.Errors, dict(severity="Warning")),
    ],
)
def test_contract(model: type[e.Bound], fields: dict[str, Any]) -> None:
    """Reject mixed operands and coercion."""
    with pytest.raises(ValidationError):
        model.model_validate({"session_id": "s", **fields})


@pytest.mark.parametrize("request_type", list(e.TOOLS.values()))
def test_wire(request_type: type[e.Bound]) -> None:
    """No private operation can fall through to another request on decoding."""
    args: dict[type[e.Bound], dict[str, Any]] = {
        e.Search: dict(query="Wait"),
        e.Goto: dict(subflow="Main", position=1),
        e.Variables: {},
        e.Errors: {},
        e.Usages: dict(variable_ref="v"),
        e.Select: dict(subflow="Main", mode="all"),
        e.Expand: dict(subflow="Main", expanded=False, position=1),
        e.Robin: dict(subflow="Main", scope="all"),
        e.Definition: dict(subflow="Main"),
    }
    request = request_type.model_validate(dict(session_id="s", **args[request_type]))
    variable = e.Variable(name="X", scope="global", group="input", subflow=None)
    job = e.Job.model_validate(
        {"request": request, "variable": variable if isinstance(request, e.Usages) else None}
    )

    assert type(e.Job.model_validate_json(job.model_dump_json()).request) is request_type


def _hit(order: int, name: str = "Local") -> e.Hit:
    return e.Hit(order=order, source="text", subflow=name, position=5, label="Wait")


@pytest.mark.parametrize("name", ["Global", "Local", "Validação, 日本語"])
def test_replay(name: str) -> None:
    """Repeat a closed-tab hit after a different search without reusing row indexes."""
    refs = e.References()
    search = e.Search(session_id="s", query="A", limit=1)
    job = e.Job(request=search)
    observation = e.Observation(result=inventory([_hit(1, name), _hit(2, name)], True))
    page = refs.publish(job, 0, "", observation)
    row = page.items[0]
    assert isinstance(row, e.Hit) and row.hit_ref and page.next_cursor
    assert page.total == 2 and page.returned == 1 and page.complete
    other = search.model_copy(update={"query": "B"})
    refs.publish(e.Job(request=other), 0, "", observation)
    replay, _, _ = refs.resolve(e.Goto(session_id="s", hit_ref=row.hit_ref))
    assert replay.source == search and replay.hit == _hit(1, name)

    worker = Mock()
    worker._inventory.return_value = observation.result
    Workspace._execute(worker, replay)
    worker.switch.assert_called_once_with(name)
    worker.goto.assert_called_once_with(5)
    worker._inventory.return_value = inventory([], True)

    with pytest.raises(Refused, match="STALE_REFERENCE"):
        Workspace._execute(worker, replay)

    resumed = refs.resolve(search.model_copy(update={"cursor": page.next_cursor}))
    second = refs.publish(*resumed, observation)
    assert second.next_cursor is None and second.items[0] != row

    with pytest.raises(e.Stale):
        refs.publish(*resumed, e.Observation(result=inventory([], False)))

    with pytest.raises(e.Stale):
        refs.resolve(other.model_copy(update={"cursor": page.next_cursor}))

    with pytest.raises(e.Stale):
        refs.resolve(e.Goto(session_id="different", hit_ref=row.hit_ref))


def test_homonyms() -> None:
    """Keep group, subflow and native usage origin during replay."""
    refs = e.References()
    variables = [
        e.Variable(name="Cliente", scope="global", subflow=None, group="input"),
        e.Variable(name="Cliente", scope="local", subflow="Global", group="flow"),
    ]

    for v in variables:
        job = e.Job(request=e.Variables(session_id="s", scope=v.scope, subflow=v.subflow))
        page = refs.publish(job, 0, "", e.Observation(result=inventory([v], True)))
        row = page.items[0]
        assert isinstance(row, e.Variable) and row.variable_ref
        lookup = e.Usages(session_id="s", variable_ref=row.variable_ref)
        resolved = refs.resolve(lookup)
        assert resolved[0].variable == v
        hit = _hit(1).model_copy(update={"source": "usage"})
        result = refs.publish(*resolved, e.Observation(result=inventory([hit], False)))
        assert result.total is None and not result.complete
        item = result.items[0]
        assert isinstance(item, e.Hit) and item.hit_ref
        replay = refs.resolve(e.Goto(session_id="s", hit_ref=item.hit_ref))[0]
        assert replay.variable == v and replay.source == lookup


def test_selection_refs() -> None:
    """Bind evidence to one subflow and require the same selection revision."""
    refs = e.References()
    select = e.Select(session_id="s", subflow="Local", mode="single", position=1)
    observation = e.Observation(result=e.Result(status="selected", selected=[1]), revision="old")
    result = refs.publish(e.Job(request=select), 0, "", observation)
    read = e.Robin(
        session_id="s", subflow="Local", scope="selection", selection_ref=result.selection_ref
    )
    job = refs.resolve(read)[0]
    assert job.selection == [1]
    worker = Mock()
    worker.selected.return_value = [1]
    worker.fingerprint.return_value = "new"

    with (
        patch("power_automate_mcp.automation.workspace.Clipboard"),
        pytest.raises(Refused, match="STALE_REFERENCE"),
    ):
        Workspace._body(worker, read, job)

    with pytest.raises(e.Stale):
        refs.resolve(read.model_copy(update={"subflow": "Global"}))


def test_recursive() -> None:
    """Guard an isolated opening, missing counter and same-sized wrong selection."""
    block = Block(expanded=False, action_count=7, end_position=9)
    rows = {
        1: Row(Action(position=1, name="Region", block=block), 1, True),
        9: Row(Action(position=9, name="End region", block=None), 2, True),
    }
    verify_recursive([1, 9], rows)

    with pytest.raises(Refused):
        exact([1, 8], [1, 9])

    with pytest.raises(Refused):
        verify_recursive([1], rows)

    unknown = block.model_copy(update={"action_count": None, "end_position": None})
    rows[1] = Row(Action(position=1, name="Region", block=unknown), 1, True)

    with pytest.raises(Refused):
        verify_recursive([1, 9], rows)


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("range", [2, 3, 4]),
        ("positions", [2, 4]),
        ("single", [2]),
        ("clear", []),
        ("all", [1, 2, 3, 4]),
    ],
)
def test_selection(mode: str, expected: list[int]) -> None:
    """Resolve operands before dispatch and verify every selected position."""
    worker = Mock()
    worker.total.return_value = 4
    worker.selected_nodes.return_value = []
    worker._plan.return_value = expected
    worker.hints = {n: n for n in expected}
    worker.selected.return_value = expected
    worker.all_positions.return_value = expected
    args: dict[str, dict[str, Any]] = {
        "range": dict(start=2, end=4),
        "positions": dict(positions=[2, 4]),
        "single": dict(position=2),
    }
    select = e.Select.model_validate(
        dict(session_id="s", subflow="Main", mode=mode, **args.get(mode, {}))
    )

    assert Selection.choose(worker, select) == expected


def test_modifier() -> None:
    """Release an owned key after external focus change."""
    worker = Mock()
    api = Mock()
    api.GetAsyncKeyState.return_value = 0
    worker.gui.GetForegroundWindow.return_value = 42
    worker.hwnd = 9
    action = Mock()

    with (
        patch("power_automate_mcp.automation.selection.import_module", return_value=api),
        pytest.raises(Refused),
    ):
        Selection.modified(worker, 1, action)

    action.assert_not_called()
    assert api.keybd_event.call_count == 2
    assert api.keybd_event.call_args.args[2] == worker.window.con.KEYEVENTF_KEYUP


class Clip(Clipboard):
    """Provide deterministic clipboard generations without touching the desktop."""

    def __init__(self) -> None:
        """Start with an identical previous text and no Windows handles."""
        self.cb = Mock()
        self.gui = Mock()
        self.pid = 9
        self.opener = Mock(return_value=0)
        self.proc = Mock()
        self.proc.GetWindowThreadProcessId.return_value = (0, self.pid)
        self.cb.CountClipboardFormats.return_value = 0
        self.cb.EnumClipboardFormats.return_value = 0
        self.cb.GetClipboardData.return_value = "/# ação\r\n日本語 #/\r\n"
        self.mark = (1, 8)

    def _mark(self) -> tuple[int, int]:
        return self.mark

    def perform(self) -> None:
        """Represent acceptance before an exception."""
        self.mark = (self.mark[0] + 1, 9)
        raise RuntimeError


def test_clipboard() -> None:
    """Preserve multiline text and distinguish consecutive identical copies."""
    clip = Clip()

    for _ in range(2):
        result = clip.copy(lambda: clip.perform, lambda text: None)
        assert result.robin == clip.cb.GetClipboardData.return_value
        assert result.clipboard == "published"

    clip.cb.EmptyClipboard.assert_not_called()

    def interfere(text: str) -> None:
        clip.mark = (10, 11)

    result = clip.copy(lambda: clip.perform, interfere)
    assert result.robin is None and result.clipboard == "external"
    clip.cb.EmptyClipboard.assert_not_called()
    clip.proc.GetWindowThreadProcessId.return_value = (0, 11)
    assert clip.copy(lambda: clip.perform, Mock()).robin is None
    clip.cb.EmptyClipboard.assert_not_called()


def test_interrupted() -> None:
    """Timeout, preparation failure and cancellation never cause a second dispatch."""
    clip = Clip()
    action = Mock()

    with patch("power_automate_mcp.automation.clipboard._TIMEOUT_S", 0):
        assert clip.copy(lambda: action, Mock()).status == "COPY_TIMEOUT"

    action.assert_called_once()

    with pytest.raises(Refused):
        clip.copy(Mock(side_effect=Refused("FOCUS_CHANGED")), Mock())

    with pytest.raises(asyncio.CancelledError):
        clip.copy(lambda: clip.perform, Mock(side_effect=asyncio.CancelledError))

    assert clip.gui.DestroyWindow.call_count == 3
    accepted = Mock(side_effect=RuntimeError)
    dispatch(accepted)
    accepted.assert_called_once()


def test_virtual_grid() -> None:
    """Merge repeated observations by native order, preserving same-margin occurrences."""
    from power_automate_mcp.automation.panels import Panels
    from power_automate_mcp.designer import Control as C

    worker = Mock()
    grid = Mock(CurrentRowCount=3, CurrentIsOffscreen=False)
    first = [Mock(order=i) for i in (1, 2, 3)]
    offset = 0

    def cell(row: int, column: int) -> Mock:
        nonlocal offset
        assert column == 0
        offset = row

        return Mock(CurrentRow=row)

    def find(node: Mock, prop: str, value: str) -> list[Mock]:
        if value == "DataGridRow":
            return first[offset : offset + 2]

        return [
            Mock(CurrentName="Local"),
            Mock(CurrentName="Line: 12"),
            Mock(CurrentAutomationId=C.FIND_RESULTS_CONSTRUCT_TEXT_BLOCK, CurrentName="Wait"),
        ]

    worker._property.side_effect = lambda node, key: node.order
    worker._pattern.side_effect = lambda node, key: node
    worker.find.side_effect = find
    worker.lookup = None
    worker.offset = 0
    worker.limit = 25
    worker._line_pattern.return_value = re.compile(r"Line: (\d+)")
    worker._heading.return_value = grid, 3
    grid.GetRuntimeId.return_value = [1]
    worker._texts.side_effect = lambda row: [
        (x.CurrentAutomationId, x.CurrentName) for x in find(row, "ClassName", "TextBlock")
    ]
    grid.GetItem.side_effect = cell
    result = Panels._results(worker, "Wait", False)

    assert result.complete and result.total == 3
    assert [x.order for x in result.items if isinstance(x, e.Hit)] == [1, 2, 3]

    grid.GetItem.side_effect = RuntimeError
    offset = 0
    result = Panels._results(worker, "Wait", False)
    assert result.total == 3 and result.returned == 2 and not result.complete


def test_diagnostic_panel() -> None:
    """Use column labels, distinguish unavailable commands and reject incomplete lists."""
    from power_automate_mcp.automation.panels import Panels

    worker = Mock()
    panel = Mock(CurrentName="Errors list", CurrentIsOffscreen=False)
    grid = Mock(CurrentIsOffscreen=False, CurrentRowCount=1)
    worker._pattern.return_value = grid
    rows = [Mock()]
    controls = {
        "ProgressBar": [],
        "ComboBox": [],
        "CheckBox": [],
        "SidePanel": [panel],
        "DataGrid": [grid],
        "DataGridRow": rows,
        "DataGridColumnHeader": [
            Mock(CurrentName=x) for x in ("Description", "Line", "Subflow", "Type")
        ],
        "DataGridCell": [
            Mock(CurrentName=x) for x in ("Undefined variable", "10", "Global", "Warning")
        ],
        "TextBlock": [],
    }
    worker.find.side_effect = lambda parent, prop, key: controls[key]
    request = e.Errors(session_id="s", subflow="Global", severity="warning")
    result = Panels.diagnostics(worker, request)
    assert result.complete and result.total == 1
    hit = result.items[0]
    assert isinstance(hit, e.Hit) and hit.position == 10 and hit.subflow == "Global"

    panel.CurrentName = "Errors list (1)"
    grid.CurrentAutomationId = "ErrorsGrid"
    worker.by_id.return_value = [Mock(CurrentIsEnabled=False)]
    assert Panels.diagnostics(worker, request).complete
    worker.menu.assert_not_called()

    assert Panels.diagnostics(worker, request.model_copy(update={"severity": "error"})).total == 0
    rows.clear()
    assert not Panels.diagnostics(worker, request).complete
    grid.CurrentRowCount = 0
    assert Panels.diagnostics(worker, request).total == 0
    controls["CheckBox"] = [Mock(CurrentIsOffscreen=False)]
    assert not Panels.diagnostics(worker, request).complete
    controls["CheckBox"] = []
    controls["DataGridColumnHeader"] = []
    assert not Panels.diagnostics(worker, request).complete
    controls["DataGridColumnHeader"] = [Mock(CurrentName=x) for x in ("Type", "Description")]
    controls["DataGridCell"] = [Mock(CurrentName=x) for x in ("Warning", "Example")]
    rows.append(Mock())
    grid.CurrentRowCount = 1
    assert not Panels.diagnostics(worker, e.Errors(session_id="s")).complete
    controls["SidePanel"] = []
    worker.menu.side_effect = Refused("COMMAND_DISABLED")

    with pytest.raises(Refused, match="COMMAND_DISABLED"):
        Panels.diagnostics(worker, request)


def test_toggle_without_count() -> None:
    """A confirmed direct toggle is independent of counter-based inference."""
    from power_automate_mcp.designer import CanvasControl

    worker = Mock(pid=13, name="scope")
    worker.name = "Local"
    button = Mock(CurrentIsOffscreen=False, CurrentProcessId=13, CurrentIsEnabled=True)
    worker._parts.return_value = ({CanvasControl.TOGGLE: button}, None)
    worker.lib.ToggleState_On = 1
    worker.lib.ToggleState_Off = 0
    toggle = Mock(CurrentToggleState=0)
    worker._pattern.return_value = toggle

    def accepted() -> None:
        toggle.CurrentToggleState = 1
        raise RuntimeError

    toggle.Toggle.side_effect = accepted
    request = e.Expand(session_id="s", subflow="Local", position=2, expanded=True)
    assert Selection.expand(worker, request).changed
    assert Selection.expand(worker, request).changed is False
    toggle.Toggle.assert_called_once()


def test_dialog() -> None:
    """Confirm a margin separately from focus and ignore unrelated modals."""
    worker = Mock()
    worker.name = "Local"
    worker.total.return_value = 321
    worker.hwnd = 1
    worker.gui.GetForegroundWindow.return_value = 1
    worker.gui.IsWindowVisible.return_value = False
    worker._pattern.return_value.CurrentValue = "320"
    worker.selected.return_value = [320]
    worker._go_to_line.side_effect = lambda n: Selection._go_to_line(worker, n)
    worker.node.side_effect = [
        Refused("POSITION_UNAVAILABLE"),
        Mock(CurrentHasKeyboardFocus=False),
        Refused("POSITION_UNAVAILABLE"),
    ]

    result = Selection.goto(worker, 320)
    assert result.focused is False and result.selected == [320] and result.highlighted is None
    worker.selected.return_value = [319]

    with pytest.raises(Refused, match="SELECTION_UNCONFIRMED"):
        Selection.goto(worker, 320)

    worker.gui.GetForegroundWindow.return_value = 2
    worker.gui.GetWindow.return_value = 3

    with pytest.raises(Refused, match="FOCUS_CHANGED"):
        Selection._owned(worker)


def test_private_boundary() -> None:
    """Reject missing dispatch identities and code on failed observations."""
    with pytest.raises(ValidationError):
        e.Job.model_validate({"request": {"session_id": "s", "subflow": "Main"}})

    with pytest.raises(ValidationError):
        e.Observation(result=e.Result(status="COPY_TIMEOUT", robin="unrelated"))


@pytest.mark.parametrize("expiry", ["", "expand", "menu", "copy"])
def test_definition(expiry: str) -> None:
    """Dispatch only the exact subflow object and verify its original header."""
    from power_automate_mcp.designer import Control, SubflowControl

    worker = Mock()
    worker.name = "Review"
    item = Mock(CurrentIsOffscreen=False)
    worker.find.return_value = [item]
    command = Mock(CurrentName="Copy", CurrentIsEnabled=True)
    worker.by_id.side_effect = lambda key, *args: (
        [command] if key == Control.SUB_FLOW_ITEM_CONTEXT_MENU_COPY else [item]
    )
    worker.one.side_effect = lambda key, *args: (
        Mock(CurrentName="Review") if key == SubflowControl.NAME_TEXT else item
    )
    worker._pattern.return_value.CurrentExpandCollapseState = (
        worker.lib.ExpandCollapseState_Collapsed
    )
    clip = Clip()
    clip.cb.GetClipboardData.return_value = "FUNCTION Review\r\nEND FUNCTION\r\n"
    dropdown = worker._pattern.return_value
    worker._pattern.side_effect = lambda node, key: (
        Mock(Invoke=clip.perform) if node is command else dropdown
    )

    def expired() -> bool:
        if expiry == "expand":
            return True

        if expiry == "menu":
            return bool(item.SetFocus.called)

        return bool(expiry == "copy" and dropdown.Invoke.called)

    with (
        patch("power_automate_mcp.automation.workspace.Clipboard", return_value=clip),
        patch("power_automate_mcp.deadlines.expired", expired),
    ):
        r = e.Definition(session_id="s", subflow="Review")

        if expiry:
            if expiry == "copy":
                assert Workspace._definition(worker, r).status == "COPY_TIMEOUT"

            else:
                with pytest.raises(Refused, match="COPY_TIMEOUT"):
                    Workspace._definition(worker, r)

            assert (
                dropdown.Expand.call_count
                == dropdown.Collapse.call_count
                == int(expiry != "expand")
            )
            assert dropdown.Invoke.call_count == int(expiry == "copy")
            clip.cb.GetClipboardData.assert_not_called()
            return

        assert Workspace._definition(worker, r).robin == clip.cb.GetClipboardData.return_value
        clip.cb.GetClipboardData.return_value = "FUNCTION Other\r\nEND FUNCTION\r\n"
        assert Workspace._definition(worker, r).robin is None
        worker.name = "Main"
        worker.one.side_effect = lambda key, *args: (
            Mock(CurrentName="Main") if key == SubflowControl.NAME_TEXT else item
        )
        clip.cb.GetClipboardData.return_value = "\r\nFUNCTION Main_copy GLOBAL\r\nEND FUNCTION\r\n"
        assert (
            Workspace._definition(worker, e.Definition(session_id="s", subflow="Main")).robin
            == clip.cb.GetClipboardData.return_value
        )


def test_empty_variables() -> None:
    """An explicit empty state still needs an unfiltered selected tab."""
    from power_automate_mcp.automation.panels import Panels
    from power_automate_mcp.designer import Control

    worker = Mock()
    worker._variables_tab.return_value = Control.GLOBAL_TAB
    worker.by_id.side_effect = lambda key, parent: (
        [Mock(CurrentIsOffscreen=False)] if key == Control.GLOBAL_EMPTY else []
    )
    worker._unfiltered.return_value = True
    request = e.Variables(session_id="s")
    assert Panels.variables(worker, request).total == 0
    worker._unfiltered.return_value = False
    assert Panels.variables(worker, request).total is None


@pytest.mark.parametrize("case", ["reload", "empty", "partial", "changed", "filtered", "lost"])
def test_global_panel(case: str) -> None:
    """Recover only an unmaterialized selected tab, without consulting variable values."""
    from power_automate_mcp.automation.panels import Panels
    from power_automate_mcp.designer import Control

    ui = Mock()
    tab = Mock()
    owner = Mock()
    panel = Mock(CurrentExpandCollapseState=ui.lib.ExpandCollapseState_Expanded)
    selection = Mock(CurrentIsSelected=case != "lost")
    ui.one.side_effect = [owner, tab, Mock() if case == "changed" else owner]
    ui.uia.CompareElements.side_effect = lambda a, b: a is b
    ui._pattern.side_effect = lambda node, key: panel if node is owner else selection
    ui._unfiltered.return_value = case != "filtered"

    def locate(key: Control, parent: Mock) -> list[Mock]:
        if key == Control.GLOBAL_TAB:
            return [tab]

        if case == "empty" and key == Control.GLOBAL_EMPTY:
            return [Mock()]

        if key == Control.FLOW_VARIABLES_EXPANDER and (case == "partial" or panel.Expand.called):
            return [Mock()]

        return []

    def collapse() -> None:
        panel.CurrentExpandCollapseState = ui.lib.ExpandCollapseState_Collapsed

    panel.Collapse.side_effect = collapse
    ui.by_id.side_effect = locate

    if case in ("changed", "filtered", "lost"):
        with pytest.raises(Refused):
            Panels._materialize_global(ui, tab)

    else:
        Panels._materialize_global(ui, tab)

    assert panel.Collapse.call_count == int(case in ("reload", "changed", "filtered"))
    assert panel.Expand.call_count == int(case in ("reload", "filtered"))
    ui._variable_nodes.assert_not_called()


def test_cancel_worker() -> None:
    """Wait for cleanup on cooperative cancellation without publishing late data."""
    from power_automate_mcp.automation.worker import _exchange

    async def run() -> None:
        started = asyncio.Event()
        released = asyncio.Event()
        events = Mock(error=OSError)
        events.SetEvent.side_effect = lambda event: released.set()
        process = Mock(pid=15)

        async def read(size: int) -> bytes:
            started.set()
            await released.wait()

            return b"\x00\x00\x00\x04"

        async def drain() -> None:
            return None

        process.stdin.drain = drain
        process.stdout.readexactly = read

        with patch("power_automate_mcp.automation.worker.import_module", return_value=events):
            task = asyncio.create_task(_exchange(process, b"data"))
            await started.wait()
            task.cancel()

            with pytest.raises(asyncio.CancelledError):
                await task

        assert released.is_set()
        events.OpenEvent.return_value.Close.assert_called_once()

    asyncio.run(run())


def test_nested_plan() -> None:
    """Resolve both nested openings before anchoring or keep a complete recursive block."""
    worker = Mock()
    worker.total.return_value = 7

    def observe() -> Mock:
        rows = {}

        for n, end in [(1, 7), (2, 6), (3, 0), (4, 0), (5, 0), (6, 0), (7, 0)]:
            block = (
                Block(expanded=False, action_count=end - n - 1, end_position=end) if end else None
            )
            rows[n] = Row(
                Action(position=n, name="Region" if block else None, block=block), n, True
            )

        return Mock(rows=rows, size=2)

    worker.observe.side_effect = observe
    request = e.Select(session_id="s", subflow="Local", mode="range", start=1, end=7)
    wanted = list(range(1, 8))
    assert Selection._plan(worker, wanted, request, True) == [1, 7]
    worker.expand.assert_not_called()
    assert Selection._plan(worker, wanted, request, False) == wanted
    assert [call.args[0].position for call in worker.expand.call_args_list] == [1, 2]


@pytest.mark.parametrize(
    "text",
    [
        "WAIT 1\nWAIT 2",
        "some random string",
        "FUNCTION Main\nEND FUNCTION",
        "WAIT $'''unfinished",
        "@@name: 'pending'",
    ],
)
def test_unconfirmed_body(text: str) -> None:
    """Reject excess actions and malformed clipboard contents."""
    from power_automate_mcp.robin import body_matches

    assert not body_matches(text, 1)


def test_lexical_boundaries() -> None:
    """Quoted multiline operands and comments may contain apparent function markers."""
    from power_automate_mcp.robin import body_matches, definition_matches

    source = "/# café\r\nFUNCTION Demo\r\n#/\r\nUnknown.Module $'''END FUNCTION\r\n雪'''\r\n"
    assert body_matches(source, 2)
    definition = "FUNCTION Main_copy GLOBAL\r\n" + source + "END FUNCTION\r\n"
    assert definition_matches(definition, "Main")
    assert not definition_matches("WAIT 10\n" + definition, "Main")
    assert not definition_matches(definition + "WAIT 30", "Main")
    assert not definition_matches(definition * 2, "Main")
    assert not definition_matches("FUNCTION Main GLOBAL\nFUNCTION Main\nEND FUNCTION", "Main")
    assert not definition_matches("FUNCTION Main GLOBAL\nWAIT 1", "Main")


def test_incompatible_observations() -> None:
    """Check request-specific source, type, membership, scope and confirmed effects."""
    variable = e.Variable(name="a", scope="global", group="flow", subflow=None)
    text = _hit(1, "Main")

    for request, result in [
        (e.Search(session_id="s", query="a"), inventory([variable], True)),
        (e.Variables(session_id="s"), inventory([text], True)),
        (e.Errors(session_id="s"), inventory([text], True)),
        (
            e.Search(session_id="s", query="a"),
            inventory([text.model_copy(update={"source": "usage"})], True),
        ),
        (
            e.Select(session_id="s", subflow="Main", mode="positions", positions=[1, 3]),
            e.Result(status="selected", subflow="Main", selected=[1, 2]),
        ),
        (
            e.Expand(session_id="s", subflow="Main", position=2, expanded=True),
            e.Result(
                status="confirmed",
                position=2,
                subflow="Main",
                previous=False,
                expanded=True,
                changed=False,
            ),
        ),
    ]:
        assert isinstance(request, e.Bound) and isinstance(result, e.Result)
        assert not e.Observation(result=result).compatible(
            e.Job.model_validate({"request": request})
        )


def test_page_cost_and_revalidation() -> None:
    """Inspect a continuation and a hit without reading unrelated rows again."""
    from power_automate_mcp.automation.panels import Panels
    from power_automate_mcp.designer import Control

    grid = Mock(CurrentRowCount=26)
    grid.GetRuntimeId.return_value = [42]
    worker = Mock(hwnd=1, page="A", limit=25, offset=0, lookup=None)
    worker.uia.pages = {}
    worker._line_pattern.return_value = re.compile(r"Line: (\d+)")
    worker._heading.return_value = grid, 26
    worker._pattern.return_value = grid
    worker.find.return_value = [Mock(order=i) for i in range(1, 27)]
    worker._property.side_effect = lambda x, k: x.order
    labels = [("", "Main"), ("", "Line: 5"), (Control.FIND_RESULTS_CONSTRUCT_TEXT_BLOCK, "Wait")]
    worker._texts.return_value = labels
    first = Panels._results(worker, "A", False)
    assert worker._texts.call_count == 26 and first.complete
    worker.offset = 25
    assert Panels._results(worker, "A", False) == first
    assert worker._texts.call_count == 27
    worker._texts.return_value = [
        *labels[:2],
        (Control.FIND_RESULTS_CONSTRUCT_TEXT_BLOCK, "Changed"),
    ]

    with pytest.raises(Refused, match="STALE_CURSOR"):
        Panels._results(worker, "A", False)

    worker.offset = 0
    worker.lookup = first.items[0]
    hit = Panels._results(worker, "A", False)
    assert hit.items != [worker.lookup] and worker._texts.call_count == 29
    worker.offset = 25
    worker.lookup = None
    grid.GetRuntimeId.return_value = [44]

    with pytest.raises(Refused, match="STALE_CURSOR"):
        Panels._results(worker, "A", False)


def test_direct_search() -> None:
    """A presented query needs no submission and changing text needs one SetValue."""
    from power_automate_mcp.automation.panels import Panels

    worker = Mock(offset=0)
    box = worker._pattern.return_value
    box.CurrentValue = "A"
    box.SetValue.side_effect = lambda value: setattr(box, "CurrentValue", value)
    worker._results.return_value = inventory([], True)
    Panels.search(worker, e.Search(session_id="s", query="A"))
    box.SetValue.assert_not_called()
    Panels.search(worker, e.Search(session_id="s", query="B"))
    box.SetValue.assert_called_once_with("B")
    worker.key_message.assert_not_called()


def test_handler_boundaries() -> None:
    """Do not hide an extra action in a block error directive."""
    from power_automate_mcp.robin import body_matches

    head = "BLOCK Example\r\nON BLOCK ERROR\r\n"
    assert body_matches(head + "THROW\r\nEND\r\n", 1)
    assert not body_matches(head + "WAIT 1\r\nEND\r\n", 1)
    assert not body_matches(head + "THROW\r\n", 1)


def test_loading_errors() -> None:
    """A visible progress indicator prevents confirmation of an empty collection."""
    from power_automate_mcp.automation.panels import Panels

    worker = Mock()
    grid = Mock(CurrentIsOffscreen=False, CurrentRowCount=0)
    worker._pattern.return_value = grid
    controls = {
        "SidePanel": [Mock(CurrentName="Errors list", CurrentIsOffscreen=False)],
        "DataGrid": [grid],
        "ProgressBar": [Mock(CurrentIsOffscreen=False)],
        "DataGridColumnHeader": [
            Mock(CurrentName=x) for x in ("Type", "Description", "Subflow", "Line")
        ],
    }
    worker.find.side_effect = lambda p, k, value: controls.get(value, [])

    with pytest.raises(Refused, match="LOADING"):
        Panels.diagnostics(worker, e.Errors(session_id="s"))


@pytest.mark.parametrize("change", ["same", "line", "subflow", "label", "unavailable"])
@pytest.mark.parametrize("continuation", [False, True])
def test_materialization_overlap(change: str, continuation: bool) -> None:
    """Revalidate the repeated ordinal while preserving distinct same-margin hits."""
    from power_automate_mcp.automation.panels import Panels
    from power_automate_mcp.designer import Control

    offset = 3 if continuation else 0
    worker = Mock(hwnd=1, page="query", limit=3 if continuation else 2, offset=offset, lookup=None)
    grid = Mock(CurrentRowCount=offset + 3)
    grid.GetRuntimeId.return_value = [44]
    grid.GetItem.return_value = Mock(CurrentRow=offset + 2)
    worker._line_pattern.return_value = re.compile(r"Line: (\d+)")
    worker._heading.return_value = grid, offset + 3
    worker._pattern.side_effect = lambda node, key: node
    worker._property.side_effect = lambda node, key: node.order
    worker.find.side_effect = [
        [Mock(order=offset + 1, repeat=False), Mock(order=offset + 2, repeat=False)],
        [Mock(order=offset + 2, repeat=True), Mock(order=offset + 3, repeat=False)],
    ]

    def texts(row: Mock) -> list[tuple[str, str]]:
        if row.repeat and change == "unavailable":
            return []

        owner = "Other" if row.repeat and change == "subflow" else "Main"
        label = "New" if row.repeat and change == "label" else "Wait"
        line = 16 if row.repeat and change == "line" else (5, 6, 6)[row.order - offset - 1]
        return [
            ("", owner),
            ("", f"Line: {line}"),
            (Control.FIND_RESULTS_CONSTRUCT_TEXT_BLOCK, label),
        ]

    worker._texts.side_effect = texts
    pages: dict[int, object] = {}
    worker.uia.pages = pages
    if continuation:
        previous = inventory(
            [
                e.Hit(order=i, source="text", subflow="Main", position=n, label="Wait")
                for i, n in enumerate([1, 2, 3, 5, 6, 6], 1)
            ],
            True,
        )
        pages[1] = ("query", (44,), previous)

    before = pages.copy()

    if change == "same":
        result = Panels._results(worker, "query", False)
        assert result.complete and result.total == offset + 3
        assert [hit.position for hit in result.items[offset:] if isinstance(hit, e.Hit)] == [
            5,
            6,
            6,
        ]
        assert worker._texts.call_count == 4 and len(pages) == 1

    else:
        with pytest.raises(Refused, match="RESULTS_CHANGED"):
            Panels._results(worker, "query", False)

        assert pages == before
        assert worker._texts.call_count == 3

    grid.GetItem.assert_called_once_with(offset + 2, 0)
    assert worker.find.call_count == 2


@pytest.mark.parametrize("space", [" ", "  ", "\t", " \t "])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_function_markers(space: str, newline: str) -> None:
    """Use the same token boundaries in action copies and complete definitions."""
    from power_automate_mcp.robin import body_matches, definition_matches

    header = f"FUNCTION{space}Main_copy{space}GLOBAL"
    footer = f"END{space}FUNCTION"
    for marker in (header, footer, "FUNCTION", footer + " trailing"):
        assert not body_matches("  " + marker + newline, 1)
        assert not body_matches("DISABLE" + space + marker, 1)

    source = newline.join(
        [
            f"# {footer}",
            f"/# {header}",
            footer + " #/",
            f"SET X TO $'''{header}",
            footer + "'''",
            "FUNCTIONAL 1",
            "ENDPOINT 2",
        ]
    )
    assert body_matches(source, 5)
    definition = newline.join(["  " + header, "@@name: '" + footer + "'", source, footer + "  "])
    assert definition_matches(definition, "Main")
    assert not definition_matches(header + newline + definition, "Main")
    assert not definition_matches(header + newline + "END", "Main")
    assert not definition_matches(definition + newline + "WAIT 2", "Main")


@pytest.mark.parametrize(
    "scope,positions,count,units,valid",
    [
        ("all", [1, 9], 2, 2, False),
        ("all", [1, 9], 9, 2, False),
        ("all", [1, 9], 10, 10, False),
        ("all", [2, 9], 9, 9, False),
        ("all", [1, 9], 9, 9, True),
        ("selection", [5, 8, 12], 3, 3, True),
        ("range", [10, 11, 18, 19, 20], 11, 11, True),
    ],
)
def test_robin_coverage(
    scope: str, positions: list[int], count: int, units: int, valid: bool
) -> None:
    """Only full bodies must span the entire one-based logical domain."""
    bounds = {"start": 10, "end": 20} if scope == "range" else {}
    request = e.Robin.model_validate(dict(session_id="s", subflow="Main", scope=scope, **bounds))
    result = e.Result(
        status="copied",
        subflow="Main",
        selected=positions,
        robin="WAIT 1\r\n" * units,
        clipboard="published",
    )
    observation = e.Observation(result=result, logical_count=count)
    assert observation.compatible(e.Job(request=request)) is valid


def test_all_selection_evidence() -> None:
    """A collapsed projection must still account for the final margin."""
    job = e.Job(request=e.Select(session_id="s", subflow="Main", mode="all"))
    result = e.Result(status="selected", subflow="Main", selected=[1, 9])
    assert e.Observation(result=result, logical_count=9).compatible(job)
    assert not e.Observation(result=result, logical_count=2).compatible(job)
    assert not e.Observation(result=result).compatible(job)


@pytest.mark.parametrize("move", ["stable", "jump"])
def test_large_overlap(move: str) -> None:
    """Advance through a bottom-aligned viewport without permanently skipping a gap."""
    from power_automate_mcp.automation.panels import Panels
    from power_automate_mcp.designer import Control

    worker = Mock(hwnd=1, page="A", limit=25, offset=0, lookup=None)
    worker.uia.pages = {}
    grid = Mock(CurrentRowCount=100)
    grid.GetRuntimeId.return_value = [3]
    worker._line_pattern.return_value = re.compile(r"Line: (\d+)")
    worker._heading.return_value = grid, 100
    worker._pattern.side_effect = lambda node, key: node
    worker._property.side_effect = lambda node, key: node.order
    offset = 0
    requests: list[int] = []

    def materialize(index: int, column: int) -> Mock:
        nonlocal offset
        assert column == 0
        requests.append(index)
        offset = index if move == "jump" and len(requests) == 2 else max(0, index - 12)
        return Mock(CurrentRow=index)

    grid.GetItem.side_effect = materialize
    worker.find.side_effect = lambda *args: [
        Mock(order=i + 1) for i in range(offset, min(100, offset + 14))
    ]
    worker._texts.side_effect = lambda row: [
        ("", "Main"),
        ("", f"Line: {row.order}"),
        (Control.FIND_RESULTS_CONSTRUCT_TEXT_BLOCK, "Wait"),
    ]
    result = Panels._results(worker, "A", False)
    assert result.complete and result.total == 100
    assert [row.position for row in result.items if isinstance(row, e.Hit)] == list(range(1, 101))

    if move == "stable":
        assert len(requests) == 8 and worker._texts.call_count == 125

    else:
        assert requests[:3] == [14, 27, 16]
