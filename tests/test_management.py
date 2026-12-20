"""Exercise the Designer management wire and adapters without a desktop."""

from hashlib import sha256
from typing import Any
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from power_automate_mcp import explore as e
from power_automate_mcp import management as m
from power_automate_mcp.automation.trees import Trees
from power_automate_mcp.automation.worker import Request, Response
from power_automate_mcp.automation.workspace import Workspace
from power_automate_mcp.sessions import Identity, Navigation, Scan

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
