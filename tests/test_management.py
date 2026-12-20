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
from power_automate_mcp.automation.panels import Refused
from power_automate_mcp.automation.trees import Trees, classify, resolve
from power_automate_mcp.automation.worker import Request, Response
from power_automate_mcp.automation.workspace import Workspace
from power_automate_mcp.designer import WORKSPACE as LABEL
from power_automate_mcp.designer import Control as C
from power_automate_mcp.server import _success
from power_automate_mcp.sessions import Identity, Navigation, Scan, Sessions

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
    surface = Mock()
    dialog = surface._owned.return_value
    message = LABEL["element_message"].format(name="OK")
    text = Mock(CurrentName=message + " Also deletes other items.")
    surface.find.return_value = [text]
    surface.by_id.return_value = [Mock(CurrentName="Delete"), Mock(CurrentName="Cancel")]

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


def test_native_category_match() -> None:
    """Preserve an unrelated disabled descendant in the native result set."""
    surface = Mock()
    disabled = ACTION.model_copy(update={"available": False})
    surface._walk.return_value = [(disabled, Mock())]
    result = Trees.browse(surface, PANEL, None)

    assert result.entries == [disabled]
    assert result.entries[0].favorite is None


def test_usage_continuation() -> None:
    """Reuse only the matching current grid and page proof."""
    surface = Mock(offset=2, hwnd=1, page="query")
    surface.uia.pages = {1: ("query", (), e.Result(status="listed"))}
    assert Trees.usage_page(surface, "Work") == surface._results.return_value
    surface._clear_results.assert_not_called()
    surface.page = "changed"

    with pytest.raises(Refused, match="STALE_CURSOR"):
        Trees.usage_page(surface, "Work")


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
    sessions._bindings["s"] = (identity, None)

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
