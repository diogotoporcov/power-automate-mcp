"""Verify immutable access rules at discovery, reference and effect boundaries."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from power_automate_mcp import editing, server
from power_automate_mcp.access import InvalidPolicy, Policy, Privacy, Refusal, load_policy
from power_automate_mcp.automation.environments import entries as entries_for_environment
from power_automate_mcp.console import (
    Blocked,
    Context,
    Copy,
    EnvironmentListing,
    Job,
    Listing,
    Observation,
    Operation,
    References,
    Rename,
    Result,
    Row,
    Target,
)
from power_automate_mcp.execution import Run
from power_automate_mcp.lifecycle import SaveAs
from power_automate_mcp.policy import EFFECTS, Effect, categories
from power_automate_mcp.sessions import Identity, Session, Sessions
from power_automate_mcp.view import DesignerStatusRequest

_CONTEXT = Context(hwnd=1, pid=2, created="start", runtime=[3], environment="Lab", account="user")
_PRIVATE = "Synthetic729Reserved"


@pytest.mark.parametrize(
    "body",
    [
        "bad",
        "unknown = true",
        "[privacy]\nclipboard = 1",
        "[privacy]\nclipboard = 'false'",
        "[flows]\nallow = 'Lab'",
        "[flows]\ndeny = ['  ']",
        "[flows]\nallow = [{name='Test'}]",
        "[environments]\ndeny = [false]",
        "[flows]\nallow=[]\nallow=['A']",
    ],
)
def test_invalid_policy(tmp_path: Path, body: str) -> None:
    """Never publish TOML fragments or file names on startup failures."""
    path = tmp_path / _PRIVATE
    path.write_text(body, encoding="utf-8")

    for value in (str(path), path.name, str(tmp_path), str(tmp_path / "missing"), ""):
        with pytest.raises(InvalidPolicy) as caught:
            load_policy(value)

        assert _PRIVATE not in str(caught.value) and not caught.value.__context__


def test_rules(tmp_path: Path) -> None:
    """Match exact Unicode labels and combine scoped grants with global vetoes."""
    path = tmp_path / "rules.toml"
    path.write_text(
        "[environments]\nallow=['Lab','Other','Denied']\ndeny=['Denied']\n"
        "[flows]\nallow=['All','No',{name='Å',environment='Lab'}]\n"
        "deny=['No',{name='All',environment='Other'}]",
        encoding="utf-8",
    )
    policy = load_policy(str(path))
    path.write_text("", encoding="utf-8")

    assert policy.visible("Lab", "Å")
    assert policy.visible("Lab", "All")

    for environment, name in (
        ("Lab", "A\u030a"),
        ("Lab", "å"),
        ("Lab", "No"),
        ("Other", "Å"),
        ("Other", "All"),
        ("Denied", "All"),
        (None, "All"),
        ("", "All"),
        ("Lab", ""),
        ("lab", "All"),
    ):
        assert not policy.visible(environment, name)

    assert load_policy(str(path)) == load_policy(None)
    assert Policy().visible(None, "Flow")
    assert not Policy.model_validate({"flows": {"allow": []}}).visible("Lab", "Any")
    assert not Policy.model_validate({"flows": {"deny": ["No"]}}).visible(None, "Any")


def test_page() -> None:
    """Issue references and compare fresh snapshots only for permitted rows."""
    policy = Policy.model_validate({"flows": {"deny": [_PRIVATE]}})
    refs = References()
    refs.context = _CONTEXT
    refs.token = "console"
    args = Listing(console_id="console", limit=1)
    job = refs.prepare(Operation.FLOWS, args)
    rows = [Row(name=n, group="mine") for n in (_PRIVATE, "A", _PRIVATE, "B")]
    view = Observation(result=Result(status="listed", complete=True), context=_CONTEXT, rows=rows)
    first = refs.project(job, args, view, policy)
    assert first.next_cursor and first.items[0].name == "A"

    second = refs.project(
        job,
        args.model_copy(update={"cursor": first.next_cursor}),
        view.model_copy(update={"rows": rows[1:]}),
        policy,
    )
    assert second.items[0].name == "B" and second.next_cursor is None
    assert all(row.name != _PRIVATE for _, row in refs.refs.values())

    copy = Copy(console_id="console", flow_ref=first.items[0].flow_ref)

    with pytest.raises(Refusal):
        refs.prepare(Operation.COPY, copy, policy)

    target = Target(console_id="console", flow_ref=first.items[0].flow_ref)
    resolved = refs.prepare(Operation.RUN, target)

    with pytest.raises(Refusal):
        resolved.authorize(Policy.model_validate({"flows": {"deny": ["A"]}}))

    refs.invalidate()

    with pytest.raises(Blocked):
        refs.prepare(Operation.RUN, target)


@pytest.mark.parametrize(
    "op", [Operation.CREATE, Operation.COPY, Operation.RENAME, Operation.TEMPLATE]
)
def test_destination(op: Operation) -> None:
    """Deny either endpoint and refuse an unprovable generated name."""
    policy = Policy.model_validate({"flows": {"allow": ["A"]}})
    job = Job(operation=op, context=_CONTEXT, name="A", destination="A")

    for field in ("name", "destination"):
        with pytest.raises(Refusal, match="RESOURCE_DENIED"):
            job.model_copy(update={field: _PRIVATE}).authorize(policy)

    if op == Operation.COPY:
        with pytest.raises(Refusal, match="IDENTITY_INSUFFICIENT"):
            job.authorize(policy)

    else:
        job.authorize(policy)


def test_no_dispatch() -> None:
    """A denied direct selector cannot probe existence through a worker."""

    async def check() -> None:
        scanner = AsyncMock()
        policy = Policy.model_validate({"flows": {"allow": []}})
        sessions = Sessions(scanner, policy=policy, console_scan=scanner.scan)
        sessions._console.context = _CONTEXT
        sessions._console.token = "console"

        for op in (Operation.RUN, Operation.STOP, Operation.EDIT):
            with pytest.raises(Refusal) as denied:
                await sessions.console(op, Target(console_id="console", name=_PRIVATE))

            assert denied.value.dispatched is False

        scanner.scan.assert_not_awaited()
        await sessions.close()

    asyncio.run(check())


def test_data_routes() -> None:
    """Include source verification inside edits without restricting local serialization."""
    for name, effect in EFFECTS.items():
        if effect == Effect.LOCAL:
            assert not categories(name)

    assert "diagnostics" in categories("desktop_action_insert")
    assert "diagnostics" not in categories("desktop_action_properties")
    assert not categories("desktop_action_read")

    for suffix in ("action_delete", "action_read_robin", "action_properties", "subflow_copy"):
        assert {"action_source", "clipboard", "ui_elements"} <= set(categories("desktop_" + suffix))


@pytest.mark.parametrize("environment", [None, "Other", "Lab"])
def test_bound_document(environment: str | None) -> None:
    """Recheck the Designer independently of the active Console, even for old bindings."""

    async def check() -> None:
        scanner = AsyncMock()
        policy = Policy.model_validate({"flows": {"allow": [{"name": "A", "environment": "Lab"}]}})
        sessions = Sessions(scanner, policy=policy)
        sessions._console.context = _CONTEXT
        target = Identity(
            pid=1,
            created="now",
            executable="pad",
            desktop_session=2,
            hwnd=3,
            flow="A",
            runtime_id=[1],
            environment_name=environment,
        )
        sessions._bindings["s"] = Session(target, None)

        with pytest.raises(Refusal):
            await sessions.lifecycle_request("save_as", SaveAs(session_id="s", name="Other"))

        if environment != "Lab":
            with pytest.raises(Refusal):
                await sessions.execution_request("run", Run(session_id="s"))

            with pytest.raises(Refusal):
                await sessions.lifecycle_request("publish", DesignerStatusRequest(session_id="s"))

            scanner.scan.assert_not_awaited()

        else:
            scanner.scan.side_effect = RuntimeError(_PRIVATE)
            receipt = await sessions.lifecycle_request(
                "publish", DesignerStatusRequest(session_id="s")
            )
            assert receipt.status == "EFFECT_UNKNOWN" and receipt.dispatched is None
            assert _PRIVATE not in receipt.model_dump_json()
            scanner.scan.assert_awaited_once()

        await sessions.close()

    asyncio.run(check())


def test_switch_and_template() -> None:
    """Check the current environment, selected destination and source template separately."""
    policy = Policy.model_validate(
        {"environments": {"allow": ["Lab"]}, "flows": {"deny": [_PRIVATE]}}
    )
    switch = Job(operation=Operation.SWITCH, context=_CONTEXT, name="Other")
    template = Job(
        operation=Operation.CREATE,
        context=_CONTEXT,
        destination="A",
        template=Row(group="mine", name=_PRIVATE),
    )

    for job in (switch, template):
        with pytest.raises(Refusal):
            job.authorize(policy)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("empty", ["", "# São Paulo", None])
def test_policy_encoding(tmp_path: Path, encoding: str, newline: str, empty: str | None) -> None:
    """Consume only the encoding signature, preserving Unicode inside labels."""
    path = tmp_path / "política local.toml"
    name = " Ação\ufeff\u00a0A  B "
    text = newline.join(["[environments]", "allow=['São Paulo']", "[flows]", f"allow=['{name}']"])
    path.write_bytes((text if empty is None else empty).encode(encoding))
    policy = load_policy(str(path))

    if empty is not None:
        assert policy == Policy()
        return

    assert policy.visible("São Paulo", name)

    for other in (name.strip(), name.upper(), name.replace("\ufeff", ""), name.replace("  ", " ")):
        assert not policy.visible("São Paulo", other)


@pytest.mark.parametrize(
    "payload",
    [
        b"\xef\xbb\xbf" * 2,
        b" \xef\xbb\xbf[privacy]",
        b"[flows]\n\xef\xbb\xbfdeny=[]",
        b"\xff\xfe",
        b"# \xc3",
        b"# \x80",
        "[flows]".encode("utf-16"),
        "[flows]".encode("utf-16-be"),
    ],
)
def test_invalid_encoding(tmp_path: Path, payload: bytes) -> None:
    """Reject invalid byte sequences and invalid signature positions."""
    path = tmp_path / _PRIVATE
    path.write_bytes(payload)

    with pytest.raises(InvalidPolicy, match="INVALID_POLICY") as error:
        load_policy(str(path))

    assert _PRIVATE not in str(error.value) and error.value.__context__ is None


def test_diagnostics(tmp_path: Path) -> None:
    """Give distinct safe remedies even for a failing filesystem provider."""
    path = tmp_path / _PRIVATE
    messages = set()

    def check() -> None:
        with pytest.raises(InvalidPolicy) as error:
            load_policy(str(path))

        message = str(error.value)
        assert _PRIVATE not in message and str(tmp_path) not in message
        assert error.value.__context__ is None and message not in messages
        messages.add(message)

    check()

    for body in (b"\xff", b"[", b"unknown=1", b"privacy.clipboard=1", b"flows.allow=[{}]"):
        path.write_bytes(body)
        check()

    with patch.object(Path, "read_bytes", side_effect=PermissionError(_PRIVATE)):
        check()


@pytest.mark.parametrize("destination", [None, "B"])
@pytest.mark.parametrize(
    ("rules", "reason"),
    [
        ({}, None),
        ({"deny": []}, None),
        ({"deny": [{"environment": "Other", "name": "B"}]}, None),
        ({"deny": ["C"]}, "IDENTITY_INSUFFICIENT"),
        ({"deny": [{"environment": "Lab", "name": "C"}]}, "IDENTITY_INSUFFICIENT"),
        ({"allow": ["A", "B"]}, "IDENTITY_INSUFFICIENT"),
        ({"allow": [{"environment": "Other", "name": "A"}]}, "RESOURCE_DENIED"),
        ({"allow": []}, "RESOURCE_DENIED"),
        ({"deny": ["A"]}, "RESOURCE_DENIED"),
    ],
)
def test_automatic_copy(
    destination: str | None, rules: dict[str, object], reason: str | None
) -> None:
    """A requested name cannot establish the first persistent identity."""
    policy = Policy.model_validate({"environments": {"allow": ["Lab"]}, "flows": rules})
    job = Job(operation=Operation.COPY, context=_CONTEXT, name="A", destination=destination)

    if reason:
        with pytest.raises(Refusal, match=reason):
            job.authorize(policy)

    else:
        job.authorize(policy)

    with pytest.raises(Refusal, match="IDENTITY_INSUFFICIENT"):
        job.model_copy(update={"context": None}).authorize(policy)


@pytest.mark.parametrize(
    "operation", [Operation.FLOWS, Operation.TEMPLATES, Operation.ENVIRONMENTS]
)
@pytest.mark.parametrize("complete", [True, False])
@pytest.mark.parametrize("pattern", ["xABxxCDEx", "xxA", "xxx", "ABCDE", "xAx", "AAxB", "xAxxBxxC"])
def test_filtered_pages(operation: Operation, complete: bool, pattern: str) -> None:
    """Preserve native ordering, duplicates and coverage through every visible page."""
    hidden = "Q" + _PRIVATE
    names = [hidden if key == "x" else "Q" + key for key in pattern]
    expected = [name for name in names if name != hidden]
    rules = {"deny": [hidden]}
    policy = Policy.model_validate({"environments": rules, "flows": rules})
    refs = References()
    refs.context = _CONTEXT
    refs.token = "console"
    environments = operation == Operation.ENVIRONMENTS
    templates = operation == Operation.TEMPLATES
    model = EnvironmentListing if environments else Listing
    entries = (
        entries_for_environment([(n, True) for n in names], "Lab", complete) if environments else []
    )
    rows = [] if environments else [Row(name=n, group="mine") for n in names]
    view = Observation(
        result=Result(
            status="listed" if complete else "partial",
            complete=complete,
            page="templates" if templates else "flows",
            environments=entries,
        ),
        context=_CONTEXT,
        rows=rows,
    )
    cursor = None
    received: list[str] = []

    for _ in range(len(names) + 1):
        args = model(console_id="console", query="q", limit=2, cursor=cursor)
        job = refs.prepare(operation, args, policy)
        assert view.compatible(job)
        page = refs.project(job, args, view, policy)
        assert page.complete is complete and _PRIVATE not in page.model_dump_json()
        current = [entry.name for entry in page.environments] + [row.name for row in page.items]
        assert current == expected[len(received) : len(received) + 2]
        received.extend(current)
        assert bool(page.next_cursor) == (len(received) < len(expected))

        if not page.next_cursor:
            break

        cursor = page.next_cursor

    assert received == expected
    assert hidden not in refs.environments.values()
    assert all(row.name != hidden and kind == templates for kind, row in refs.refs.values())

    if environments:
        assert len(refs.environments) == sum(complete and expected.count(n) == 1 for n in expected)


def test_cursor_integrity() -> None:
    """Reject visible drift, cross-connection use and lost coverage on continuation."""
    refs = References()
    refs.context = _CONTEXT
    refs.token = "c"
    args = Listing(console_id="c", limit=1)
    job = refs.prepare(Operation.FLOWS, args)
    view = Observation(
        context=_CONTEXT,
        result=Result(status="listed", complete=True),
        rows=[Row(name=k, group="mine") for k in ("A", "B")],
    )
    page = refs.project(job, args, view)
    assert page.next_cursor
    more = args.model_copy(update={"cursor": page.next_cursor})

    for _ in range(2):
        assert refs.project(job, more, view).items[0].name == "B"

    partial = Result(status="partial", complete=False)

    for changed in (
        view.model_copy(update={"rows": view.rows[::-1]}),
        view.model_copy(update={"result": partial}),
    ):
        with pytest.raises(Blocked) as error:
            refs.project(job, more, changed)

        assert error.value.status == "STALE_CURSOR"

    other = References()
    other.context = _CONTEXT
    other.token = "c"

    for connection, request in (
        (other, more),
        (refs, more.model_copy(update={"cursor": "invalid"})),
    ):
        with pytest.raises(Blocked) as error:
            connection.prepare(Operation.FLOWS, request)

        assert error.value.status == "STALE_CURSOR"


@pytest.mark.parametrize("name", sorted(EFFECTS))
def test_each_category(name: str) -> None:
    """Exercise each veto separately, including diagnostics read by edit confirmation."""
    required = categories(name)
    Policy().require_data(required)

    if name in editing.TOOLS:
        model = editing.TOOLS[name]
        compares_errors = not issubclass(
            model, editing.Copy | editing.Inspection | editing.History | editing.Relocate
        )
        assert ("diagnostics" in required) == compares_errors
        assert {"action_source", "clipboard", "ui_elements"} <= set(required)

    for key in Privacy.model_fields:
        policy = Policy.model_validate({"privacy": {key: False}})

        if key in required:
            with pytest.raises(Refusal, match="DATA_RESTRICTED"):
                policy.require_data(required)

        else:
            policy.require_data(required)


@pytest.mark.parametrize("dispatched", [True, None])
def test_uncertain_effect(dispatched: bool | None) -> None:
    """Preserve the effect receipt across both projections even after context loss."""
    policy = Policy.model_validate({"environments": {"allow": ["Lab"]}})
    refs = References()
    refs.context = _CONTEXT
    refs.token = "c"
    args = Target(console_id="c", name="A")
    job = refs.prepare(Operation.RUN, args, policy)
    result = Result(status="EFFECT_UNKNOWN", dispatched=dispatched)
    reply = server._success(result, include_nulls=True)
    assert reply.is_error
    assert json.loads(reply.content[0].model_dump()["text"]) == reply.structured_content

    hidden = _CONTEXT.model_copy(update={"environment": _PRIVATE})
    view = Observation(context=hidden, result=result)

    with pytest.raises(Refusal, match="EFFECT_UNKNOWN") as error:
        refs.project(job, args, view, policy)

    assert error.value.dispatched is dispatched


def test_conflict_projection() -> None:
    """A native collision must not reveal a hidden case variant."""
    policy = Policy.model_validate({"flows": {"deny": [_PRIVATE]}})
    refs = References()
    refs.context = _CONTEXT
    refs.token = "c"
    args = Rename(console_id="c", name="A", new_name=_PRIVATE.upper())
    job = refs.prepare(Operation.RENAME, args, policy)
    view = Observation(context=_CONTEXT, result=Result(status="NAME_CONFLICT"))

    with pytest.raises(Refusal, match="DESTINATION_UNAVAILABLE") as error:
        refs.project(job, args, view, policy)

    assert error.value.dispatched is False and _PRIVATE not in str(error.value)
