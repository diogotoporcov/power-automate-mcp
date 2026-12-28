"""Exercise the Designer management wire and adapters without a desktop."""

import asyncio
import json
from hashlib import sha256
from typing import Any
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

import pytest
from pydantic import ValidationError

from power_automate_mcp import explore as e
from power_automate_mcp import management as m
from power_automate_mcp.automation.functions import Functions, moved
from power_automate_mcp.automation.panels import Refused
from power_automate_mcp.automation.trees import Trees, classify, resolve
from power_automate_mcp.automation.worker import Request, Response
from power_automate_mcp.automation.workspace import Workspace
from power_automate_mcp.designer import WORKSPACE as LABEL
from power_automate_mcp.designer import Control as C
from power_automate_mcp.environment import Language
from power_automate_mcp.server import _success
from power_automate_mcp.sessions import Identity, Navigation, Scan, Session, Sessions

ACTION = m.Entry(kind="action", name="Append", automation_id="Variables.Append", path=["Variables"])
ELEMENT = m.Entry(kind="element", name="OK", path=["Local computer", "Window 'Test'"])
PANEL = m.Panel(session_id="s", query="variable")
RECEIPT = m.Receipt(name="Work", generation=1, owner=2)


def _observation(job: e.Job, result: e.Result) -> e.Observation:
    return e.Observation(
        result=result, command_digest=sha256(job.model_dump_json().encode()).hexdigest()
    )


@pytest.mark.parametrize(
    "job",
    [
        e.Job(request=PANEL),
        e.Job(
            request=m.Favorite(session_id="s", action_ref="a", favorite=True),
            panel=PANEL,
            entry=ACTION,
        ),
        e.Job(request=m.Elements(session_id="s")),
        e.Job(request=m.ElementUsages(session_id="s", element_ref="a"), entry=ELEMENT),
        e.Job(
            request=m.RenameElement(session_id="s", element_ref="a", new_name="New"), entry=ELEMENT
        ),
        e.Job(request=m.DeleteElement(session_id="s", element_ref="a"), entry=ELEMENT),
        e.Job(request=m.Create(session_id="s", name="Work", scope="local")),
        e.Job(request=m.Edit(session_id="s", subflow="Work", new_name="New")),
        e.Job(request=m.SubflowUsages(session_id="s", subflow="Work")),
        e.Job(request=m.Copy(session_id="s", subflow="Work")),
        e.Job(request=m.Paste(session_id="s", copy_ref="a"), receipt=RECEIPT),
        e.Job(request=m.Move(session_id="s", subflow="Work", direction="bottom")),
        e.Job(request=m.Sort(session_id="s", sort_order="ascending")),
        e.Job(request=m.Delete(session_id="s", subflow="Work")),
        e.Job(request=m.Close(session_id="s", subflow="Work")),
    ],
)
def test_wire(job: e.Job) -> None:
    """Overlapping request shapes round trip and reject mismatched replies."""
    restored = e.Job.model_validate_json(job.model_dump_json())
    assert job == restored and type(restored.request) is type(job.request)
    result = (
        e.Result(status="COMMAND_DISABLED")
        if isinstance(job.request, m.Usage)
        else e.Managed(status="COMMAND_DISABLED")
    )
    reply = _observation(job, result)
    decoded = e.Observation.model_validate_json(reply.model_dump_json())

    assert decoded.compatible(job)
    assert not decoded.compatible(e.Job(request=m.Sort(session_id="different")))


@pytest.mark.parametrize(
    ("model", "args"),
    [
        (m.Favorite, {"action_ref": "a", "favorite": 1}),
        (m.Edit, {"subflow": "Work", "new_name": "New", "scope": "global"}),
        (m.Sort, {"sort_by": "name_ascending"}),
        (m.Sort, {"sort_order": "name"}),
        (m.Close, {"subflow": "Work", "scope": "bottom"}),
        (m.Create, {"name": " "}),
        (m.DeleteElement, {"name": "OK"}),
        (m.Paste, {"robin": "private"}),
    ],
)
def test_invalid(model: type[m.Bound], args: dict[str, Any]) -> None:
    """Reject unsupported combinations before accessing a worker."""
    with pytest.raises(ValidationError):
        model.model_validate({"session_id": "s", **args})


def test_contextual_references() -> None:
    """Category results survive paging even when a descendant lacks the term."""
    category = m.Entry(name="Variables", kind="category", path=[])
    page = m.Panel(session_id="s", query="variable", limit=1)
    refs = e.References()
    job, offset, digest = refs.resolve(page)
    result = e.Managed(
        status="listed", complete=True, returned=2, total=2, entries=[category, ACTION]
    )
    obs = _observation(job, result)
    assert obs.compatible(job)
    first = refs.publish(job, offset, digest, obs)
    assert isinstance(first, e.Managed) and first.next_cursor
    ref = first.entries[0].category_ref
    assert ref and not first.entries[0].action_ref

    with pytest.raises(e.Stale):
        refs.resolve(m.Panel(session_id="s", category_ref=ref, view="favorites"))

    request = page.model_copy(update={"cursor": first.next_cursor})
    second = refs.publish(*refs.resolve(request), obs)
    assert isinstance(second, e.Managed)
    token = second.entries[0].action_ref
    assert token and not second.next_cursor
    favorite = m.Favorite(session_id="s", action_ref=token, favorite=False)
    assert refs.resolve(favorite)[0].entry == ACTION

    with pytest.raises(e.Stale):
        refs.resolve(favorite.model_copy(update={"session_id": "other"}))

    with pytest.raises(e.Stale):
        refs.publish(*refs.resolve(request), _observation(job, e.Managed(status="partial")))


@pytest.mark.parametrize(
    "source",
    [
        m.ElementUsages(session_id="s", element_ref="e"),
        m.SubflowUsages(session_id="s", subflow="Work"),
    ],
)
def test_usage_replay(source: m.Usage) -> None:
    """Route native usage hits through the original operation and scoped identity."""
    refs = e.References()
    entry = ELEMENT if isinstance(source, m.ElementUsages) else None
    job = e.Job(request=source, entry=entry)
    hit = e.Hit(order=1, source="usage", position=7, subflow="Main")
    result = e.Result(status="listed", items=[hit], returned=1, complete=True, total=1)
    obs = _observation(job, result)
    assert obs.compatible(job)
    public = refs.publish(job, 0, "", obs)
    row = public.items[0]
    assert isinstance(row, e.Hit) and row.hit_ref
    replay = refs.resolve(e.Goto(session_id="s", hit_ref=row.hit_ref))[0]
    decoded = e.Job.model_validate_json(replay.model_dump_json())

    assert decoded.source == source and decoded.entry == entry and decoded.hit == hit


def test_repository_context() -> None:
    """Never resolve by leaf name alone."""
    web = ELEMENT.model_copy(update={"path": ["Web Page 'Example'"]})
    rows = [(ELEMENT, 1), (web, 2)]
    assert classify(ELEMENT.path) == "desktop" and classify(web.path) == "web"
    assert classify(["Unknown"]) is None
    assert resolve(rows, web) == 2

    with pytest.raises(Refused, match="AMBIGUOUS_TARGET"):
        resolve(rows + [(web, 3)], web)

    with pytest.raises(Refused, match="STALE_REFERENCE"):
        resolve(rows[:1], web)


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        ("current", ["Z", "A"]),
        ("others", ["Main"]),
        ("all", []),
        ("left", ["Main", "A"]),
        ("right", ["Z", "Main"]),
    ],
)
def test_visual_tabs(scope: m.CloseScope, expected: list[str]) -> None:
    """The tab order can place Main between other tabs."""
    assert m.remaining(["Z", "Main", "A"], "Main", scope) == expected


@pytest.mark.parametrize(
    ("direction", "expected"),
    [
        ("up", ["Main", "B", "A", "C"]),
        ("down", ["Main", "A", "C", "B"]),
        ("top", ["Main", "B", "A", "C"]),
        ("bottom", ["Main", "A", "C", "B"]),
    ],
)
def test_manual(direction: m.Direction, expected: list[str]) -> None:
    """Manual permutations preserve the fixed Main boundary."""
    names = ["Main", "A", "B", "C"]
    assert moved(names, "B", direction) == expected
    assert moved(names, "A", "up") == names and moved(names, "C", "down") == names

    with pytest.raises(Refused, match="MAIN_PROTECTED"):
        moved(names, "Main", direction)


@pytest.mark.parametrize(
    ("request_data", "diagnostic"),
    [
        (m.Delete(session_id="s", subflow="Main"), "MAIN_PROTECTED"),
        (m.Create(session_id="s", name="work"), "NAME_CONFLICT"),
        (m.Edit(session_id="s", subflow="Missing", new_name="Name"), "TARGET_NOT_FOUND"),
        (m.Delete(session_id="s", subflow="Work"), "DECISION_REQUIRED"),
    ],
)
def test_author_guard(request_data: m.Create | m.Edit | m.Delete, diagnostic: str) -> None:
    """Reject collisions, dependent usages and protected targets before the form."""
    surface = Mock()
    surface._list.return_value = (["Main", "Work"], None)
    surface.function_usages.return_value = e.Result(status="partial")

    with pytest.raises(Refused, match=diagnostic):
        Functions._author(surface, request_data)

    surface._form.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        "empty",
        "delayed",
        "foreign",
        "duplicate",
        "hidden",
        "stale",
        "count",
        "missing",
        "drift",
        "marker_hidden",
        "markers",
        "row",
        "rows",
        "late_row",
        "recycled",
        "incomplete",
        "grid",
        "dropdown",
        "inventory",
        "selection",
        "menu",
        "resolve",
        "invoke",
        "boundary",
        "rename",
        "owner",
        "panel",
        "focus",
        "dialog",
        "deadline",
        "cancel",
        "target",
        "replacement",
        "after_first",
        "after_second",
        "prepared",
        "transient",
    ],
)
def test_subflow_usage_tab_before_delete(case: str) -> None:
    """Require a stable empty grid for this subflow before opening Delete."""
    surface = _native_workspace()
    surface.view = Mock()
    surface.results = Mock()
    names = ["Main", "Work"]
    surface._verified = Mock(return_value=["Main"])
    surface._strip = Mock(return_value=(["Main"], [], "Main"))
    surface.dismiss = Mock()
    surface.usage_page = Mock(return_value=None)
    surface._observe_language = Mock()
    surface._localized = Mock(return_value="Results")
    surface.search_root = Mock()
    surface.uia = Mock(pages={})
    surface.uia.CompareElements.side_effect = lambda left, right: left is right
    surface.uia.ElementFromHandle.return_value.CurrentProcessId = surface.pid
    surface.idle = Mock()
    surface.gui.GetForegroundWindow.return_value = surface.hwnd
    surface.gui.IsWindowVisible.return_value = False
    dialog = Mock(CurrentNativeWindowHandle=11)
    surface._owned = Mock(return_value=dialog)
    message = LABEL["delete_message"].format(name="Work")
    cancel = Mock(CurrentName=LABEL["cancel"], CurrentProcessId=8, CurrentIsEnabled=True)
    confirm = Mock(CurrentName=LABEL["delete"], CurrentProcessId=8, CurrentIsEnabled=True)
    item = Mock(CurrentProcessId=8, CurrentIsEnabled=True)
    button = Mock(CurrentProcessId=8, CurrentIsEnabled=True)
    node = Mock(CurrentHasKeyboardFocus=True)
    node.SelectionItemPattern.CurrentIsSelected = True
    label = Mock(CurrentName="Work")
    find_command = Mock(CurrentProcessId=8, CurrentIsEnabled=True)
    delete = item.InvokePattern.Invoke
    submit = confirm.InvokePattern.Invoke

    panel = Mock(CurrentAutomationId="", CurrentIsOffscreen=False)
    tab = Mock(CurrentClassName="SidePanelItem", CurrentIsOffscreen=case == "hidden")
    grid = Mock(CurrentIsOffscreen=False)
    grid.GridPattern.CurrentRowCount = 0
    grid.GetRuntimeId.return_value = [8, 1]
    empty = Mock(CurrentIsOffscreen=case == "marker_hidden", CurrentClassName="TextBlock")
    row = Mock(CurrentIsOffscreen=case == "recycled")
    reads = 0
    preparing = False
    changed = False

    def interfere(stage: str) -> None:
        nonlocal changed

        if case == stage:
            changed = True
            grid.GridPattern.CurrentRowCount = 1

    def inventory(name: str | None = None) -> tuple[list[str], Any]:
        nonlocal preparing
        preparing = reads > 0

        if preparing:
            interfere("dropdown")
            interfere("inventory")
            node.SelectionItemPattern.CurrentIsSelected = False

        return names, node

    def select() -> None:
        interfere("selection")
        node.SelectionItemPattern.CurrentIsSelected = True

    def by_id(key: C, parent: Any) -> list[Any]:
        if key == C.BUTTON:
            return [confirm, cancel]

        if key == C.SUB_FLOW_ITEM_CONTEXT_BUTTON_MORE_ACTIONS:
            return [button]

        if key == C.FIND:
            return [find_command]

        assert key == C.DELETE
        interfere("resolve")
        return [item]

    def pattern(control: Any, kind: str) -> Any:
        if control is item:
            interfere("invoke")

            if case == "rename":
                label.CurrentName = "Other"

            elif case == "owner":
                item.CurrentProcessId = 9

        return getattr(control, kind + "Pattern")

    def front() -> Any:
        if preparing and surface.context_popup.call_count == 2:
            if case == "focus":
                raise Refused("FOCUS_CHANGED")

            if surface.one.call_count >= 6:
                interfere("boundary")

        return surface.view

    prepare = surface._command

    def command(*args: Any) -> Any:
        action = prepare(*args)

        if preparing:
            interfere("prepared")

        return action

    surface._command = command
    surface.front = front
    surface._pattern = pattern
    surface._list = inventory
    surface.one = Mock(
        side_effect=lambda key, parent: (
            button if key == C.SUB_FLOW_ITEM_CONTEXT_BUTTON_MORE_ACTIONS else label
        )
    )
    surface.by_id = by_id
    node.SelectionItemPattern.Select.side_effect = select
    button.InvokePattern.Invoke.side_effect = lambda: interfere("menu") if preparing else None
    delete.side_effect = lambda: interfere("dialog")

    def find(root: Any, key: str, value: str, *, direct: bool = False) -> list[Any]:
        nonlocal reads

        if value == "TextBox":
            return [Mock(CurrentName=message)]

        if value == "DataGridRow":
            if (
                changed
                or case in ("row", "recycled")
                or (case == "late_row" and reads > 1)
                or (case == "transient" and reads == 1)
            ):
                return [row]

            return [row, row] if case == "rows" else []

        assert direct

        if value == "JobDesignerView":
            reads += 1

            if reads == 2:
                interfere("after_first")

            elif reads == 3:
                interfere("after_second")

            return [surface.view]

        if value == "SidePanel":
            if preparing and case == "panel":
                return []

            return [panel, panel] if case == "duplicate" else [panel]

        if value == C.FIND_RESULTS_TAB:
            return [tab]

        if value == "TextBlock":
            target = (
                "Old"
                if case == "stale"
                or (case == "drift" and reads > 1)
                or (case == "target" and preparing)
                else "Work"
            )
            count = "1 Result" if changed else "2 Results" if case == "count" else "0 Results"
            fields = [
                ("", "Find results"),
                (C.FUNCTION_TITLE, "Other" if case == "foreign" else LABEL["function_usage"]),
                (C.FUNCTION_KEY, target),
                (C.SIDE_PANEL_FIND_RESULTS_COUNT, count),
            ]

            return [Mock(CurrentAutomationId=k, CurrentName=v) for k, v in fields]

        if value == "FindResultsPanelView":
            return [surface.results]

        if value == C.FIND_RESULTS_DATA_GRID:
            if (case == "grid" and reads > 1) or (case == "replacement" and preparing):
                return [
                    Mock(
                        CurrentIsOffscreen=False,
                        GridPattern=grid.GridPattern,
                        GetRuntimeId=grid.GetRuntimeId,
                    )
                ]

            if case == "incomplete":
                grid.GridPattern = None

            return [grid]

        assert value == "FindResultsNoSearchResultsText"

        if changed or case == "missing" or (case == "delayed" and reads == 1):
            return []

        return [empty, empty] if case == "markers" else [empty]

    surface.find = find
    request = m.Delete(session_id="s", subflow="Work")

    # Drive the real polling loop through delayed evidence and the full timeout.
    elapsed = 0.0

    def advance(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds

    with (
        patch("power_automate_mcp.automation.panels.monotonic", lambda: elapsed),
        patch("power_automate_mcp.automation.panels.sleep", advance),
        patch(
            "power_automate_mcp.deadlines.expired",
            side_effect=lambda: preparing and case in ("cancel", "deadline"),
        ),
    ):
        try:
            result = surface._author(request)

        except Refused:
            result = None

    find_command.InvokePattern.Invoke.assert_called_once_with()
    expected = case in ("empty", "delayed", "recycled", "transient")
    assert (delete.call_count, submit.call_count) == (
        int(expected or case == "dialog"),
        int(expected),
    )
    assert surface.sent == (expected or case == "dialog")
    assert (result is not None and result.status == "confirmed") == expected


@pytest.mark.parametrize("case", ["tab", "foreign", "duplicate", "other", "replaced"])
def test_clear_prior_subflow_results(case: str) -> None:
    """Dismiss only the verified results tab before repeating the same query."""
    surface = _native_workspace()
    panel = Mock(CurrentClassName="SidePanel", CurrentProcessId=8)
    tab = Mock(
        CurrentAutomationId="Other" if case == "other" else C.FIND_RESULTS_TAB,
        CurrentClassName="SidePanelItem",
        CurrentProcessId=9 if case == "foreign" else 8,
        CurrentIsOffscreen=False,
    )
    view = Mock(CurrentClassName="FindResultsPanelView")
    surface.uia = Mock()
    surface.uia.RawViewWalker.GetParentElement.side_effect = [view, tab, panel]
    surface.uia.CompareElements.return_value = case != "replaced"
    grid = Mock()
    surface._heading = Mock(side_effect=[(grid, 0), None])
    button = Mock(CurrentIsEnabled=True, CurrentIsOffscreen=False, CurrentProcessId=8)

    def find(root: Any, key: str, value: str, *, direct: bool) -> list[Any]:
        if root is tab and value == "BottomPanelCloseButton" and direct:
            return [button] * (2 if case == "duplicate" else 1)

        return []

    surface.find = find

    if case == "tab":
        surface._clear_results(grid, "Work")
        button.InvokePattern.Invoke.assert_called_once()

    else:
        with pytest.raises(Refused):
            surface._clear_results(grid, "Work")

        button.InvokePattern.Invoke.assert_not_called()


def test_clipboard_generation() -> None:
    """A new clipboard owner invalidates Paste before the menu command."""
    surface = Mock()

    with patch("power_automate_mcp.automation.functions.Clipboard") as clipboard:
        clipboard.return_value.generation.return_value = (1, 9)

        with pytest.raises(Refused, match="CLIPBOARD_CHANGED"):
            Functions._transfer(surface, m.Paste(session_id="s", copy_ref="x"), RECEIPT)

    surface.send.assert_not_called()


@pytest.mark.parametrize("already", [True, False])
def test_star(already: bool) -> None:
    """Confirm a provider's delayed effect without replaying a failed toggle."""
    surface = Mock(sent=False)
    surface.lib.ToggleState_On = 1
    surface.lib.ToggleState_Off = 0
    node = Mock(CurrentName=ACTION.name, CurrentAutomationId=ACTION.automation_id)
    surface._level.return_value = [(ACTION, node)]
    star = surface._star.return_value
    star.CurrentToggleState = int(already)

    def toggle() -> None:
        star.CurrentToggleState = 1
        raise RuntimeError

    star.Toggle.side_effect = toggle
    surface.send.side_effect = lambda action: Trees.send(surface, action)
    r = m.Favorite(session_id="s", action_ref="a", favorite=True)
    result = Trees.favorite(surface, r, e.Job(request=r, panel=PANEL, entry=ACTION))

    assert result.changed is not already and result.favorite
    assert star.Toggle.call_count == int(not already)


def test_delete_prompt() -> None:
    """Additional consequences never match the authorized single-leaf message."""
    surface = Mock(pid=8)
    dialog = surface._owned.return_value
    message = LABEL["element_message"].format(name="OK")
    text = Mock(CurrentName=message + " Also deletes other items.")
    surface.find.return_value = [text]
    surface.by_id.return_value = [
        Mock(CurrentName="Delete", CurrentProcessId=8),
        Mock(CurrentName="Cancel"),
    ]

    with pytest.raises(Refused, match="DECISION_REQUIRED"):
        Trees.confirm_delete(surface, dialog, "element_delete", message)

    surface.send.assert_not_called()
    text.CurrentName = message
    Trees.confirm_delete(surface, dialog, "element_delete", message)
    surface.send.assert_called_once()


@pytest.mark.parametrize("deleting", [True, False])
def test_element_write(deleting: bool) -> None:
    """Verify final sibling membership after deletion or an inline rename."""
    surface = Mock(sent=True)
    node = Mock(CurrentName=ELEMENT.name)
    new = ELEMENT.model_copy(update={"name": "New"})
    surface._element_rows.side_effect = [[(ELEMENT, node)], [] if deleting else [(new, node)]]
    surface.element_usages.return_value = e.Result(status="listed", complete=True, total=0)
    surface.find.return_value = [Mock(CurrentHasKeyboardFocus=True)]
    value = surface._pattern.return_value
    value.CurrentValue = ELEMENT.name
    value.SetValue.side_effect = lambda name: setattr(value, "CurrentValue", name)
    surface.send.side_effect = lambda action: action()
    change = (
        m.DeleteElement(session_id="s", element_ref="a")
        if deleting
        else m.RenameElement(session_id="s", element_ref="a", new_name="New")
    )
    result = Trees.change_element(surface, change, ELEMENT)

    assert result.changed and result.name == (None if deleting else "New")


@pytest.mark.parametrize("sent", [True, False])
def test_interruption(sent: bool) -> None:
    """A lost readback after dispatch leaves changed unknown."""
    surface = Mock(sent=sent)
    surface._execute.side_effect = RuntimeError
    job = e.Job(request=m.Create(session_id="s", name="Sample"))
    answer = Workspace.run_job(surface, job)

    assert answer.compatible(job) and isinstance(answer.result, e.Managed)
    assert answer.result.changed is (None if sent else False)
    surface._execute.assert_called_once()


@pytest.mark.parametrize("gap", [True, False])
def test_virtualization(gap: bool) -> None:
    """Join overlapping ordinals or flag a missing page."""
    surface = Mock(complete=True)
    surface.lib.UIA_SizeOfSetPropertyId = "size"
    surface.lib.UIA_PositionInSetPropertyId = "index"

    def item(index: int) -> Mock:
        node = Mock(CachedName=str(index), CachedAutomationId=str(index))
        node.GetCachedPropertyValue.side_effect = {"size": 3, "index": index}.__getitem__

        return node

    a, b, c = item(1), item(2), item(3)
    surface._children.side_effect = [[a, b], [a, b] if gap else [b, c]]

    with patch("power_automate_mcp.automation.trees.import_module"):
        nodes = Trees._materialized(surface, Mock())

    assert nodes == ([a, b] if gap else [a, b, c])
    assert surface.complete is not gap


def test_closed_panel() -> None:
    """Observe delayed expansion even when the provider reported an error."""
    from power_automate_mcp.designer import Control

    surface = Mock()
    surface.lib.ExpandCollapseState_Collapsed = 0
    surface.lib.ExpandCollapseState_Expanded = 1
    pattern = surface._pattern.return_value
    pattern.CurrentExpandCollapseState = 0

    def expand() -> None:
        pattern.CurrentExpandCollapseState = 1
        raise RuntimeError

    pattern.Expand.side_effect = expand
    Trees._open_panel(surface, Control.ACTION_PANEL)
    pattern.Expand.assert_called_once()


def test_favorites_disappearing_row() -> None:
    """A removed star may vanish before the direct read, requiring complete siblings."""
    from unittest.mock import PropertyMock

    surface = Mock(sent=True, complete=True)
    surface.lib.ToggleState_On = 1
    surface.lib.ToggleState_Off = 0
    node = Mock(CurrentName=ACTION.name, CurrentAutomationId=ACTION.automation_id)
    surface._level.side_effect = [
        [(ACTION, node)],
        [(ACTION.model_copy(update={"automation_id": "Other"}), Mock())],
    ]
    star = surface._star.return_value
    type(star).CurrentToggleState = PropertyMock(side_effect=[1, 1, RuntimeError])
    surface.send.side_effect = lambda action: action()
    r = m.Favorite(session_id="s", action_ref="a", favorite=False)
    panel = m.Panel(session_id="s", view="favorites")
    result = Trees.favorite(surface, r, e.Job(request=r, panel=panel, entry=ACTION))

    assert result.changed and result.favorite is False
    star.Toggle.assert_called_once()


def test_copy_receipt() -> None:
    """The client receives an opaque receipt, never source or an owner handle."""
    refs = e.References()
    job = e.Job(request=m.Copy(session_id="s", subflow="Work"))
    result = e.Managed(status="confirmed", changed=True, dispatched=True)
    obs = _observation(job, result).model_copy(update={"receipt": RECEIPT})
    assert obs.compatible(job)
    out = refs.publish(job, 0, "", obs)
    assert isinstance(out, e.Managed) and out.copy_ref and not out.robin
    assert refs.resolve(m.Paste(session_id="s", copy_ref=out.copy_ref))[0].receipt == RECEIPT

    with pytest.raises(e.Stale):
        refs.resolve(m.Paste(session_id="other", copy_ref=out.copy_ref))


def test_sort_dimensions() -> None:
    """A partial sort request never dispatches the omitted dimension."""
    from power_automate_mcp.designer import Control as C

    surface = Mock()
    states = {C.ORIGINAL: 1, C.NAME: 0, C.ASC: 1, C.DESC: 0}
    surface.one.side_effect = lambda key: key
    surface.lib.ToggleState_On = 1
    surface.lib.ToggleState_Off = 0
    surface._pattern.side_effect = lambda node, key: Mock(CurrentToggleState=states.get(node))
    surface.invoke.side_effect = lambda node: node

    def choose(node: C) -> None:
        assert node == C.DESC
        states.update({C.ASC: 0, C.DESC: 1})

    surface.send.side_effect = choose
    result = Functions._settings(surface, m.Sort(session_id="s", sort_order="descending"))

    assert result == ("original_order", "descending", True)
    surface.send.assert_called_once_with(C.DESC)


def test_native_category_match() -> None:
    """Preserve an unrelated disabled descendant in the native result set."""
    surface = Mock()
    disabled = ACTION.model_copy(update={"available": False})
    surface._walk.return_value = [(disabled, Mock())]
    result = Trees.browse(surface, PANEL, None)

    assert result.entries == [disabled]
    assert result.entries[0].favorite is None


@pytest.mark.parametrize("kind", ["create", "edit", "delete"])
def test_verified_inventory(kind: str) -> None:
    """An authoring result must match the full independent inventory."""
    surface = Mock()
    surface._list.return_value = (["Main", "Work"], None)
    surface.function_usages.return_value = e.Result(status="listed", complete=True, total=0)
    request: m.Create | m.Edit | m.Delete

    if kind == "create":
        request = m.Create(session_id="s", name="Review")
        expected = ["Main", "Work", "Review"]

    elif kind == "edit":
        request = m.Edit(session_id="s", subflow="Work", new_name="Review")
        expected = ["Main", "Review"]

    else:
        request = m.Delete(session_id="s", subflow="Work")
        expected = ["Main"]

    surface._verified.return_value = expected
    surface._strip.return_value = (expected, [], expected[-1])
    result = Functions._author(surface, request)
    job = e.Job(request=request)
    assert _observation(job, result).compatible(job)
    assert not _observation(
        job, result.model_copy(update={"inventory": ["Main", "Work"]})
    ).compatible(job)
    surface._verified.assert_called_once_with(expected)
    surface._form.assert_called_once()


def test_disabled_scope_and_edit() -> None:
    """A disabled creation option blocks Save. Editing only reads fixed scope."""
    from power_automate_mcp.designer import Control as C

    surface = Mock()
    dialog = surface._owned.return_value
    surface.find.return_value = [Mock(CurrentName="Local", CurrentIsEnabled=False)]
    create = m.Create(session_id="s", name="Review", scope="local")

    with pytest.raises(Refused, match="SCOPE_UNAVAILABLE"):
        Functions._save(surface, create, dialog, "Review")

    surface.send.assert_not_called()
    field = Mock(CurrentValue="Work")
    field.SetValue.side_effect = lambda name: setattr(field, "CurrentValue", name)
    surface._pattern.return_value = field
    surface.one.return_value = Mock(CurrentName="Local")
    surface.one.reset_mock()
    edit = m.Edit(session_id="s", subflow="Work", new_name="Review")
    Functions._save(surface, edit, dialog, "Review")

    assert C.SCOPE not in [call.args[0] for call in surface.one.call_args_list]
    surface.send.assert_called_once()


@pytest.mark.parametrize("external", [False, True])
def test_paste_readback(external: bool) -> None:
    """Refuse to attribute another new name to an unverified paste."""
    surface = Mock()
    names = ["Main", "Work"]
    after = [*names, "Other" if external else "Work_copy"]
    surface._list.side_effect = [(names, None), (after, None)]
    request = m.Paste(session_id="s", copy_ref="token")

    with patch("power_automate_mcp.automation.functions.Clipboard") as clipboard:
        clipboard.return_value.generation.return_value = (1, 2)

        if external:
            with pytest.raises(Refused, match="EFFECT_UNKNOWN"):
                Functions._transfer(surface, request, RECEIPT)

        else:
            result = Functions._transfer(surface, request, RECEIPT)
            assert result.name == "Work_copy" and result.inventory == after

    surface.send.assert_called_once()


@pytest.mark.parametrize("scope", ["current", "all", "others", "right", "left"])
def test_verified_close(scope: m.CloseScope) -> None:
    """Check actual survivors for each visual operation, independently of dropdown order."""
    surface = Mock()
    surface._localized.side_effect = LABEL.__getitem__
    names = ["Work", "Main", "Review"]
    nodes = [Mock() for _ in names]
    expected = m.remaining(names, "Main", scope)
    before = (names, nodes, "Main")
    after: tuple[list[str], list[Mock], str | None] = (
        expected,
        [],
        expected[0] if expected else None,
    )
    surface._strip.side_effect = (
        [before, before, after] if scope == "left" else [before, before, after, after]
    )
    surface.find.return_value = [
        Mock(CurrentClassName="Button", CurrentName=LABEL.get(scope, "Close"))
    ]
    request = m.Close(session_id="s", subflow="Main", scope=scope)
    result = Functions._close_tabs(surface, request)
    job = e.Job(request=request)

    assert _observation(job, result).compatible(job)
    assert not _observation(job, result.model_copy(update={"tabs": names})).compatible(job)
    surface._list.assert_not_called()


def test_manual_dispatch() -> None:
    """Do not reset a name sort or fall back to a second movement."""
    surface = Mock(sent=True)
    request = m.Move(session_id="s", subflow="Review", direction="up")
    surface._settings.return_value = ("name", "ascending", True)

    with pytest.raises(Refused, match="MANUAL_ORDER_REQUIRED"):
        Functions._move(surface, request)

    surface.send.assert_not_called()
    surface._settings.return_value = ("original_order", "ascending", True)
    surface._list.side_effect = [
        (["Main", "Work", "Review"], None),
        (["Main", "Review", "Work"], None),
    ]
    result = Functions._move(surface, request)

    assert result.inventory == ["Main", "Review", "Work"]
    surface.send.assert_called_once()


def test_usage_continuation() -> None:
    """Reuse only the matching current grid and page proof."""
    surface = Mock(offset=2, hwnd=1, page="query")
    surface.uia.pages = {1: ("query", (), e.Result(status="listed"))}
    assert Trees.usage_page(surface, "Work") == surface._results.return_value
    surface._clear_results.assert_not_called()
    surface.page = "changed"

    with pytest.raises(Refused, match="STALE_CURSOR"):
        Trees.usage_page(surface, "Work")


def test_subflow_refusal_after_drift() -> None:
    """A new inventory invalidates a pending dropdown operation before selection."""
    from power_automate_mcp.designer import Control as C

    surface = Mock()
    surface._list.return_value = (["Main", "Other", "Work"], Mock())

    with pytest.raises(Refused, match="VIEW_CHANGED"):
        Functions._command(surface, "Work", C.DELETE, ["Main", "Work"])

    surface.invoke.assert_not_called()


def _native_workspace() -> Any:
    """Keep production dispatch, command preparation and readback on a simulated desktop."""
    surface: Any = object.__new__(Workspace)
    surface.pid = 8
    surface.hwnd = 10
    surface.gui = Mock()
    surface.window = Mock()
    surface.activate = Mock()
    surface._root = Mock()
    surface.front = Mock()
    surface.context_popup = Mock()
    surface._pattern = lambda node, key: getattr(node, key + "Pattern")

    return surface


def _identity() -> Identity:
    return Identity(
        pid=8,
        hwnd=10,
        desktop_session=2,
        created="start",
        executable="fixture",
        flow="Test",
        runtime_id=[1],
    )


def _exchange(surface: Workspace, request: m.Mutation) -> e.Managed:
    """Carry real observations through session resolution, worker checks and MCP projection."""
    identity = _identity()
    scanner = Mock()
    sessions = Sessions(scanner)
    sessions._bindings["s"] = Session(identity, None)

    if isinstance(request, m.Paste):
        copy = e.Job(request=m.Copy(session_id="s", subflow="Work"))
        copied = e.Managed(status="confirmed", changed=True, dispatched=True)
        receipt = _observation(copy, copied).model_copy(update={"receipt": RECEIPT})
        result = sessions._explore.publish(copy, 0, "", receipt)
        assert isinstance(result, e.Managed) and result.copy_ref
        request = request.model_copy(update={"copy_ref": result.copy_ref})

    elif isinstance(request, m.DeleteElement | m.RenameElement):
        listing = e.Job(request=m.Elements(session_id="s"))
        listed = e.Managed(status="listed", entries=[ELEMENT], returned=1, total=1, complete=True)
        page = sessions._explore.publish(listing, 0, "", _observation(listing, listed))
        assert isinstance(page, e.Managed) and page.entries[0].element_ref
        request = request.model_copy(update={"element_ref": page.entries[0].element_ref})

    def scan(command: Navigation) -> Scan:
        outbound = Request(generation=1, sequence=1, command=command)
        inbound = Request.model_validate_json(outbound.model_dump_json())
        assert isinstance(inbound.command, Navigation) and inbound.command.exploration
        job = inbound.command.exploration
        observed = surface.run_job(job)
        assert observed.compatible(job)
        reply = Response(generation=1, sequence=1, scan=Scan(exploration=observed))

        return Response.model_validate_json(reply.model_dump_json()).checked(outbound)

    scanner.scan = AsyncMock(side_effect=scan)
    public = asyncio.run(sessions.explore(request))
    scanner.scan.assert_awaited_once()
    assert isinstance(public, e.Managed)
    payload = _success(public, include_nulls=True).model_dump(mode="json")
    assert json.loads(payload["content"][0]["text"]) == payload["structured_content"]
    assert payload["structured_content"] == public.model_dump(mode="json")

    return public


def _dropdown(surface: Any, name: str, before: list[str], after: list[str]) -> Mock:
    row = Mock(CurrentHasKeyboardFocus=True)
    row.SelectionItemPattern.CurrentIsSelected = True
    button = Mock(CurrentProcessId=8, CurrentIsEnabled=True)
    item = Mock(CurrentProcessId=8, CurrentIsEnabled=True)
    surface._list = Mock(side_effect=[(before, row), (before, row), (after, None)])
    surface.one = Mock(
        side_effect=lambda key, parent: (
            button if key == C.SUB_FLOW_ITEM_CONTEXT_BUTTON_MORE_ACTIONS else Mock(CurrentName=name)
        )
    )
    surface.by_id = Mock(
        side_effect=lambda key, parent: (
            [button] if key == C.SUB_FLOW_ITEM_CONTEXT_BUTTON_MORE_ACTIONS else [item]
        )
    )

    return item


@pytest.mark.parametrize(
    ("last", "addition", "failure", "status", "calls"),
    [
        ((2, 2), "Work_copy", False, "CLIPBOARD_CHANGED", 0),
        ((2, 2), "Work_copy_external", False, "CLIPBOARD_CHANGED", 0),
        ((2, 2), "Other", False, "CLIPBOARD_CHANGED", 0),
        ((1, 3), "Work_copy", False, "CLIPBOARD_CHANGED", 0),
        ((1, 2), "Work_copy_external", False, "EFFECT_UNKNOWN", 1),
        ((1, 2), "Work_copy", False, "confirmed", 1),
        ((1, 2), "Work_copy", True, "confirmed", 1),
    ],
)
def test_dispatch_paste(
    last: tuple[int, int], addition: str, failure: bool, status: str, calls: int
) -> None:
    """The last generation check must precede the only native Paste call."""
    surface = _native_workspace()
    names = ["Main", "Work"]
    item = _dropdown(surface, "Work", names, [*names, addition])
    native = item.InvokePattern.Invoke

    if failure:
        native.side_effect = RuntimeError

    with patch("power_automate_mcp.automation.functions.Clipboard") as clipboard:
        generation = clipboard.return_value.generation
        generation.side_effect = [(1, 2), (1, 2), last]
        result = _exchange(surface, m.Paste(session_id="s", copy_ref="token"))

    assert generation.call_count == 3
    assert native.call_count == calls
    assert (result.status, result.dispatched, result.changed, result.name) == (
        status,
        bool(calls),
        status == "confirmed" if status != "EFFECT_UNKNOWN" else None,
        "Work_copy" if status == "confirmed" else None,
    )
    assert surface._list.call_count == 2 + calls


@pytest.mark.parametrize(
    ("last", "failure", "status", "calls"),
    [
        (False, False, "COMMAND_DISABLED", 0),
        (RuntimeError(), False, "AUTOMATION_FAILED", 0),
        (True, False, "confirmed", 1),
        (True, True, "confirmed", 1),
    ],
)
def test_dispatch_move(last: bool | Exception, failure: bool, status: str, calls: int) -> None:
    """An external permutation cannot confirm a command blocked during preparation."""
    surface = _native_workspace()
    surface._settings = Mock(return_value=("original_order", "ascending", True))
    names = ["Main", "Work", "Review"]
    after = ["Main", "Review", "Work"]
    item = _dropdown(surface, "Review", names, after)
    type(item).CurrentIsEnabled = PropertyMock(side_effect=[True, last])
    native = item.InvokePattern.Invoke

    if failure:
        native.side_effect = RuntimeError

    result = _exchange(surface, m.Move(session_id="s", subflow="Review", direction="up"))

    assert native.call_count == calls
    assert (result.status, result.dispatched, result.changed, result.inventory) == (
        status,
        bool(calls),
        bool(calls),
        after if calls else None,
    )
    assert surface._list.call_count == 2 + calls


def _usage_delete(field: str, reverse: bool, stage: str) -> tuple[e.Managed, int, int]:
    """Expose the legacy grid only after Find usages and leave Delete without a dialog."""
    surface = _native_workspace()
    surface._element_rows = Mock(return_value=[(ELEMENT, Mock(CurrentName="OK"))])
    usages, delete = Mock(), Mock()
    commands = {"usages": usages, "delete": delete}
    surface._element_command = lambda node, operation: commands[operation]
    surface.confirm_delete = Mock(wraps=surface.confirm_delete)
    surface.gui.GetForegroundWindow.return_value = surface.hwnd
    surface._observe_language = Mock()
    surface.search_root = Mock()
    surface.uia = Mock(pages={})
    surface.uia.CompareElements.side_effect = lambda left, right: left is right

    panel = Mock(CurrentAutomationId="", CurrentIsOffscreen=False)
    other = Mock(CurrentAutomationId="", CurrentIsOffscreen=False)

    for index, item in enumerate((panel, other)):
        item.view.grid = item.grid
        item.grid.CurrentIsOffscreen = False
        item.grid.GridPattern.CurrentRowCount = 0
        item.grid.GetRuntimeId.return_value = [8, index]

    count = C.SIDE_PANEL_FIND_RESULTS_COUNT
    heading = LABEL["element_usage"]
    coherent = [("Title", heading), ("Target", "OK"), (count, "0")]
    reads = 0

    def find(root: Any, key: str, value: str, *, direct: bool = False) -> list[Any]:
        nonlocal reads

        if value == "DataGridRow":
            if stage == "row" or (stage == "late" and reads >= 3):
                return [Mock(CurrentIsOffscreen=False)]

            return []

        assert direct

        if value == "JobDesignerView":
            return [surface.view]

        if value == "SidePanel":
            if not usages.called:
                return []

            reads += 1

            if stage == "first_panel":
                return [panel, other]

            if stage == "last_panel":
                return [other, panel]

            return [panel]

        if value == C.FIND_RESULTS_TAB:
            return []

        if value == "FindResultsPanelView":
            return [root.view]

        if value == C.FIND_RESULTS_DATA_GRID:
            return [root.grid]

        assert value == "TextBlock"
        texts = coherent.copy()

        if root is panel and (stage != "second_read" or reads == 2):
            if field == "anonymous":
                texts.extend([("", "One"), ("", "Two")])

            elif field == "anonymous_target":
                texts[1] = ("", "OK")

            elif field == "anonymous_conflict":
                texts[1:2] = [("", "Other"), ("", "OK")]

            elif field == "decorative":
                texts.extend([("Icon", "One"), ("Icon", "Two")])

            elif field:
                texts.insert(0, (field, "1" if field == count else "Other"))

        if reverse:
            texts.reverse()

        return [Mock(CurrentAutomationId=k, CurrentName=v) for k, v in texts]

    surface.view = Mock()
    surface.find = find

    with (
        patch("power_automate_mcp.automation.panels.monotonic", side_effect=range(30)),
        patch("power_automate_mcp.automation.panels.sleep"),
    ):
        result = _exchange(surface, m.DeleteElement(session_id="s", element_ref="e"))

    usages.assert_called_once_with()
    if stage == "second_read":
        assert reads == 2

    elif stage not in ("row", "late"):
        assert reads == (3 if delete.called else 1)

    return result, delete.call_count, surface.confirm_delete.call_count


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "field", ["Title", "Target", C.SIDE_PANEL_FIND_RESULTS_COUNT, "anonymous_conflict"]
)
@pytest.mark.parametrize("stage", ["initial", "second_read", "first_panel", "last_panel"])
def test_contradictory_element_usages(field: str, reverse: bool, stage: str) -> None:
    """Reject a conflicting observation even alongside another eligible grid."""
    result, deletes, confirmations = _usage_delete(field, reverse, stage)

    assert (deletes, confirmations) == (0, 0)
    assert result.status == ("RESULTS_CHANGED" if stage == "second_read" else "RESULTS_UNCONFIRMED")
    assert (result.dispatched, result.changed) == (False, False)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("field", ["", "anonymous", "anonymous_target", "decorative"])
def test_coherent_element_usages(field: str, reverse: bool) -> None:
    """Allow a single zero-usage grid without assuming that Delete was confirmed."""
    result, deletes, confirmations = _usage_delete(field, reverse, "initial")

    assert (deletes, confirmations) == (1, 0)
    assert (result.status, result.dispatched, result.changed) == ("EFFECT_UNKNOWN", True, None)


@pytest.mark.parametrize(
    ("case", "status", "confirmations"),
    [
        ("missing", "EFFECT_UNKNOWN", 0),
        ("missing_error", "EFFECT_UNKNOWN", 0),
        ("disabled", "COMMAND_DISABLED", 0),
        ("unexpected", "UNEXPECTED_DIALOG", 0),
        ("extra", "DECISION_REQUIRED", 0),
        ("confirmed", "confirmed", 1),
        ("accepted_error", "confirmed", 1),
    ],
)
def test_dispatch_element_delete(case: str, status: str, confirmations: int) -> None:
    """Count the initial command and the distinct confirmation even on provider failure."""
    surface = _native_workspace()
    node = Mock(CurrentName="OK")
    surface._element_rows = Mock(side_effect=[[(ELEMENT, node)], []])
    surface.element_usages = Mock(return_value=e.Result(status="listed", complete=True, total=0))
    surface.context = Mock()
    surface.recheck_usage = Mock()
    command = Mock(
        CurrentName=LABEL["delete"],
        CurrentAutomationId=C.DELETE_ELEMENT,
        CurrentProcessId=8,
        CurrentIsEnabled=True,
    )
    confirm = Mock(CurrentName=LABEL["delete"], CurrentProcessId=8, CurrentIsEnabled=True)
    cancel = Mock(CurrentName=LABEL["cancel"], CurrentProcessId=8, CurrentIsEnabled=True)
    message = LABEL["element_message"].format(name="OK")

    if case == "extra":
        message += " Additional consequences."

    surface.find = Mock(side_effect=[[command], [Mock(CurrentName=message)]])
    surface.by_id = Mock(return_value=[confirm, cancel])
    surface.gui.GetForegroundWindow.return_value = (
        10 if case in ("missing", "missing_error") else 11
    )
    surface.gui.GetWindow.return_value = 10
    surface.uia = Mock()
    surface.uia.ElementFromHandle.return_value.CurrentName = (
        "Other" if case == "unexpected" else LABEL["element_delete"]
    )
    surface._owned = Mock(return_value=Mock(CurrentNativeWindowHandle=11))
    surface.gui.IsWindowVisible.return_value = False

    if case in ("disabled", "extra"):
        confirm.CurrentIsEnabled = case != "disabled"
        surface.gui.IsWindowVisible.side_effect = [True, False]

    elif case == "missing_error":
        command.InvokePattern.Invoke.side_effect = RuntimeError

    elif case == "accepted_error":
        confirm.InvokePattern.Invoke.side_effect = RuntimeError

    with (
        patch("power_automate_mcp.automation.panels.monotonic", side_effect=range(30)),
        patch("power_automate_mcp.automation.panels.sleep"),
    ):
        result = _exchange(surface, m.DeleteElement(session_id="s", element_ref="e"))

    assert command.InvokePattern.Invoke.call_count == 1
    assert confirm.InvokePattern.Invoke.call_count == confirmations
    assert cancel.InvokePattern.Invoke.call_count == int(case in ("disabled", "extra"))
    assert (result.status, result.dispatched, result.changed) == (
        status,
        True,
        True if confirmations else None,
    )


def test_dispatch_copy_disabled() -> None:
    """A matching clipboard update cannot substitute for a disabled Copy."""
    surface = _native_workspace()
    item = _dropdown(surface, "Work", ["Main", "Work"], [])
    type(item).CurrentIsEnabled = PropertyMock(side_effect=[True, False])

    with patch("power_automate_mcp.automation.functions.Clipboard") as clipboard:
        clipboard.return_value.copied.return_value = (2, 2)
        result = _exchange(surface, m.Copy(session_id="s", subflow="Work"))

    item.InvokePattern.Invoke.assert_not_called()
    assert (result.status, result.dispatched, result.changed) == ("COMMAND_DISABLED", False, False)
    clipboard.return_value.copied.assert_not_called()


def test_dispatch_rename_method_unavailable() -> None:
    """Resolving the editor setter is preparation even after opening the editor."""
    surface = _native_workspace()
    node = Mock(CurrentName="OK")
    surface._element_rows = Mock(return_value=[(ELEMENT, node)])
    surface.context = Mock()
    command = Mock(CurrentName=LABEL["rename"], CurrentProcessId=8, CurrentIsEnabled=True)
    editor = Mock(CurrentHasKeyboardFocus=True)
    editor.ValuePattern.CurrentValue = "OK"
    setter = Mock()
    type(editor.ValuePattern).SetValue = PropertyMock(side_effect=[RuntimeError(), setter])
    surface.find = Mock(side_effect=[[command], [editor]])

    result = _exchange(surface, m.RenameElement(session_id="s", element_ref="e", new_name="Submit"))

    command.InvokePattern.Invoke.assert_called_once()
    setter.assert_not_called()
    assert (result.status, result.dispatched, result.changed) == ("AUTOMATION_FAILED", False, False)


@pytest.mark.parametrize(
    ("job", "result"),
    [
        (
            e.Job(request=m.Paste(session_id="s", copy_ref="c"), receipt=RECEIPT),
            e.Managed(
                status="confirmed",
                dispatched=True,
                changed=True,
                name="Work_copy_external",
                inventory=["Main", "Work", "Work_copy_external"],
            ),
        ),
        (
            e.Job(request=m.DeleteElement(session_id="s", element_ref="e"), entry=ELEMENT),
            e.Managed(status="EFFECT_UNKNOWN", dispatched=False, changed=False),
        ),
        (
            e.Job(request=m.Move(session_id="s", subflow="Review", direction="up")),
            e.Managed(
                status="confirmed",
                dispatched=False,
                changed=True,
                inventory=["Main", "Review", "Work"],
            ),
        ),
    ],
)
def test_dispatch_reject_contradiction(job: e.Job, result: e.Managed) -> None:
    """Even a correlated reply must not publish a contradictory effect."""
    command = Navigation(target=_identity(), name=None, exploration=job)
    outbound = Request(generation=1, sequence=1, command=command)
    obs = _observation(job, result)
    reply = Response(generation=1, sequence=1, scan=Scan(exploration=obs))

    assert not obs.compatible(job)

    with pytest.raises(ValueError, match="Unexpected exploration response"):
        Response.model_validate_json(reply.model_dump_json()).checked(outbound)


def test_dispatch_rename_focus_drift() -> None:
    """Focus loss before Enter must not turn an unrelated sibling change into success."""
    surface = _native_workspace()
    node = Mock(CurrentName="OK")
    changed = ELEMENT.model_copy(update={"name": "Submit"})
    surface._element_rows = Mock(side_effect=[[(ELEMENT, node)], [(changed, node)]])
    surface.context = Mock()
    command = Mock(CurrentName=LABEL["rename"], CurrentProcessId=8, CurrentIsEnabled=True)
    editor = Mock(CurrentHasKeyboardFocus=True)
    value = editor.ValuePattern
    value.CurrentValue = "OK"
    value.SetValue.side_effect = lambda name: setattr(value, "CurrentValue", name)
    surface.find = Mock(side_effect=[[command], [editor]])
    surface.gui.GetForegroundWindow.return_value = 11

    result = _exchange(surface, m.RenameElement(session_id="s", element_ref="e", new_name="Submit"))

    command.InvokePattern.Invoke.assert_called_once()
    value.SetValue.assert_called_once_with("Submit")
    surface.gui.SendMessageTimeout.assert_not_called()
    assert (result.status, result.dispatched, result.changed) == ("FOCUS_CHANGED", True, None)


def test_dispatch_referenced_leaf() -> None:
    """The first destructive command is never prepared for a referenced element."""
    surface = _native_workspace()
    surface.context = Mock()
    surface.element_usages = Mock(return_value=e.Result(status="listed", complete=True, total=1))

    result = _exchange(surface, m.DeleteElement(session_id="s", element_ref="e"))

    surface.element_usages.assert_called_once_with(ELEMENT)
    surface.context.assert_not_called()
    assert (result.status, result.dispatched, result.changed) == ("DECISION_REQUIRED", False, False)


def test_native_category_identity() -> None:
    """A scoped ID can distinguish homonyms but cannot excuse stale display evidence."""
    desk = Mock()
    category = m.Entry(kind="category", name="X", automation_id="Text", path=[])
    other = category.model_copy(update={"automation_id": "System"})
    node = Mock()
    desk._level.return_value = [(other, Mock()), (category, node)]
    desk._pattern.return_value = None

    assert Trees._branch(desk, Mock(), PANEL, ["X"], category_id="Text") is node
    desk._expand_tree.assert_called_once_with(node)

    with pytest.raises(Refused, match="STALE_REFERENCE"):
        Trees._branch(desk, Mock(), PANEL, ["Y"], category_id="Text")

    desk._level.return_value = [(category, node), (category, Mock())]

    with pytest.raises(Refused, match="AMBIGUOUS_TARGET"):
        Trees._branch(desk, Mock(), PANEL, ["X"], category_id="Text")


def test_line_dialog_preference() -> None:
    """A preference alone cannot authorize a localized navigation command."""
    desk = object.__new__(Workspace)
    desk.preference = "pt-BR"
    desk.root = Mock()

    with pytest.raises(Refused, match="POSITION_UNAVAILABLE"):
        desk._localized("edit")

    desk.language = Language(observed="pt-BR")
    for _ in range(4):
        desk._observe_language()
        assert desk._localized("goto") == "Ir para linha"

    with pytest.raises(Refused, match="CONTROL_UNAVAILABLE"):
        desk._localized("delete_subflow")

    desk.root.assert_not_called()

    desk.preference = "en-US"

    with pytest.raises(Refused, match="POSITION_UNAVAILABLE"):
        desk._localized("goto")


def test_search_reacquires_rebuilt_tree() -> None:
    """Read the replacement tree and reject a later external query without replay."""
    desk = Mock()
    edit = Mock(CurrentValue="previous")
    selected = Mock(CurrentIsSelected=True)
    desk._pattern.side_effect = lambda node, key: edit if key == "Value" else selected
    old, current = Mock(), Mock()
    desk.by_id.side_effect = [[old], [current], [current], [current]]
    desk._children.return_value = [Mock(CachedAutomationId="Text", CachedName="Synthetic")]
    desk.uia.CompareElements.side_effect = lambda left, right: left is right

    def accept(query: str) -> None:
        edit.CurrentValue = query
        raise RuntimeError

    edit.SetValue.side_effect = accept

    with patch("power_automate_mcp.automation.trees._SEARCH_SETTLE_S", 0):
        assert Trees._actions(desk, PANEL) is current

    edit.CurrentValue = "external"

    with pytest.raises(Refused, match="STALE_REFERENCE"):
        Trees._actions(desk, PANEL, replay=True)

    edit.SetValue.assert_called_once_with(PANEL.query)


@pytest.mark.parametrize("stage", ["row", "late"])
def test_element_delete_visible_result(stage: str) -> None:
    """Reject contradictory rows before opening the element prompt."""
    result, deletes, confirmations = _usage_delete("", False, stage)
    assert (deletes, confirmations) == (0, 0)
    assert not result.dispatched
