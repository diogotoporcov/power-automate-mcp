"""Exercise private Designer routing, evidence lifetimes and clipboard isolation."""

import asyncio
from typing import Any
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from power_automate_mcp import explore as e
from power_automate_mcp.automation.panels import Refused, inventory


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


def test_private_boundary() -> None:
    """Reject missing dispatch identities and code on failed observations."""
    with pytest.raises(ValidationError):
        e.Job.model_validate({"request": {"session_id": "s", "subflow": "Main"}})

    with pytest.raises(ValidationError):
        e.Observation(result=e.Result(status="COPY_TIMEOUT", robin="unrelated"))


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


def test_page_cost_and_revalidation() -> None:
    """Inspect a continuation and a hit without reading unrelated rows again."""
    from power_automate_mcp.automation.panels import Panels
    from power_automate_mcp.designer import Control

    grid = Mock(CurrentRowCount=26)
    grid.GetRuntimeId.return_value = [42]
    worker = Mock(hwnd=1, page="A", limit=25, offset=0, lookup=None)
    worker.uia.pages = {}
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


@pytest.mark.parametrize("move", ["stable", "jump"])
def test_large_overlap(move: str) -> None:
    """Advance through a bottom-aligned viewport without permanently skipping a gap."""
    from power_automate_mcp.automation.panels import Panels
    from power_automate_mcp.designer import Control

    worker = Mock(hwnd=1, page="A", limit=25, offset=0, lookup=None)
    worker.uia.pages = {}
    grid = Mock(CurrentRowCount=100)
    grid.GetRuntimeId.return_value = [3]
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
