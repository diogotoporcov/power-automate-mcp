"""Exercise scoped variable management and Classic calls without a Designer."""

from typing import Any
from unittest.mock import Mock, patch

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from power_automate_mcp import authoring, debugging, explore
from power_automate_mcp import management as m
from power_automate_mcp.automation.panels import Refused
from power_automate_mcp.automation.variables import (
    Merge,
    Panel,
    _merge_button,
    change,
    same_default,
    same_json,
    same_text,
)
from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.policy import EFFECTS, Effect, categories
from power_automate_mcp.serialization import serialize

GLOBAL = {"session_id": "S", "scope": "global", "group": "input", "name": "Count"}
LOCAL = GLOBAL | {"scope": "local", "subflow": "Compute"}
REF = {"session_id": "S", "variable_ref": "V"}
CATALOG = load_catalog()


@pytest.mark.parametrize(
    ("model", "args", "valid"),
    [
        (m.CreateVariable, GLOBAL, True),
        (m.CreateVariable, LOCAL, True),
        (m.CreateVariable, LOCAL | {"description": ""}, False),
        (m.CreateVariable, LOCAL | {"group": "output", "default_value": 0}, False),
        (m.CreateVariable, GLOBAL | {"scope": "local"}, False),
        (m.CreateVariable, GLOBAL | {"subflow": "Main"}, False),
        (m.CreateVariable, GLOBAL | {"group": "flow"}, False),
        (m.CreateVariable, GLOBAL | {"group": "output", "optional": False}, False),
        (m.CreateVariable, GLOBAL | {"default_value": ""}, True),
        (m.CreateVariable, GLOBAL | {"data_type": "number", "default_value": 0}, True),
        (m.CreateVariable, GLOBAL | {"data_type": "number", "default_value": False}, False),
        (m.CreateVariable, GLOBAL | {"data_type": "boolean", "default_value": False}, True),
        (m.CreateVariable, GLOBAL | {"data_type": "list", "default_value": []}, True),
        (m.CreateVariable, GLOBAL | {"data_type": "custom_object", "default_value": {}}, True),
        (
            m.CreateVariable,
            GLOBAL | {"data_type": "datatable", "default_value": [{"A": "0"}]},
            True,
        ),
        (m.CreateVariable, GLOBAL | {"data_type": "datatable", "default_value": [{"A": 0}]}, False),
        (m.CreateVariable, GLOBAL | {"data_type": "excel", "default_value": "unavailable"}, False),
        (m.CreateVariable, GLOBAL | {"default_value": {"expr": "Bad"}}, False),
        (m.EditVariable, REF, False),
        (
            m.EditVariable,
            {
                "session_id": "S",
                "scope": "global",
                "group": "input",
                "target_name": "Count",
                "data_type": "number",
                "clear_default": True,
            },
            False,
        ),
        (m.CreateVariable, GLOBAL | {"clear_default": True}, False),
        (m.EditVariable, REF | {"clear_default": True}, True),
        (m.EditVariable, REF | {"clear_default": False}, False),
        (m.EditVariable, REF | {"clear_default": None}, False),
        (m.EditVariable, REF | {"default_value": None}, False),
        (m.EditVariable, REF | {"default_value": None, "clear_default": True}, True),
        (m.EditVariable, REF | {"data_type": "list", "clear_default": True}, False),
        (m.EditVariable, REF | {"clear_default": False, "sensitive": False}, True),
        (m.EditVariable, REF | {"description": ""}, True),
        (m.EditVariable, REF | {"name": "New", "scope": "global"}, False),
        (m.EditVariable, REF | {"allow_merge": True}, False),
        (m.EditVariable, REF | {"merge_if_exists": True}, False),
        (m.EditVariable, REF | {"merge_if_exists": False}, False),
        (m.EditVariable, REF | {"merge_if_exists": True, "description": "test"}, False),
        (m.EditVariable, REF | {"merge_if_exists": True, "name": "Total"}, True),
        (m.EditVariable, REF | {"merge_if_exists": 1, "name": "Total"}, False),
        (m.EditVariable, REF | {"merge_if_exists": "true", "name": "Total"}, False),
        (m.EditVariable, REF | {"merge_if_exists": None, "name": "Total"}, False),
        (m.CreateVariable, GLOBAL | {"merge_if_exists": True}, False),
        (m.DeleteVariable, REF | {"merge_if_exists": False}, False),
        (m.PinVariable, REF | {"pinned": 1}, False),
        (m.DeleteVariable, REF, True),
        (
            m.DeleteVariable,
            {"session_id": "S", "scope": "global", "group": "flow", "target_name": "A"},
            False,
        ),
        (debugging.Inspect, REF | {"operation": "properties", "path": ["x"]}, False),
    ],
)
def test_contract(
    model: type[m.Bound] | type[debugging.Inspect], args: dict[str, Any], valid: bool
) -> None:
    """Require schema and model agreement on conditional fields."""
    schema = model.model_json_schema()
    assert Draft202012Validator(schema).is_valid(args) is valid

    if valid:
        model.model_validate(args)

    else:
        with pytest.raises(ValidationError):
            model.model_validate(args)


def test_management_wire() -> None:
    """Protect mutations, partial edits and retained observation identities."""
    refs = explore.References()
    listing = explore.Variables(session_id="S")
    row = explore.Variable(scope="global", group="input", name="Count", subflow=None)
    result = explore.Result(status="listed", items=[row], returned=1, total=1, complete=True)
    observation = explore.Observation(result=result, peers=[[42]])
    job, offset, digest = refs.resolve(listing)
    assert observation.compatible(job)
    item = refs.publish(job, offset, digest, observation).items[0]
    assert isinstance(item, explore.Variable) and item.variable_ref

    edit = m.EditVariable(session_id="S", variable_ref=item.variable_ref, description="private")
    assert edit.optional is None and edit.sensitive is None and "private" not in repr(edit)
    command, offset, digest = refs.resolve(edit)
    assert command.variable == row and command.peer == [42]
    assert explore.Job.model_validate_json(command.model_dump_json()) == command
    receipt = explore.Managed(status="EFFECT_UNKNOWN", dispatched=True)
    reply = explore.Observation(result=receipt, command_digest=command.digest())
    assert reply.compatible(command)
    refs.publish(command, offset, digest, reply)

    with pytest.raises(explore.Stale):
        refs.resolve(edit)

    for name in m.TOOLS:
        if name.startswith("desktop_variable_"):
            assert EFFECTS[name] == Effect.CHANGE
            assert categories(name) == ("variable_values",)


def test_dispatched_error() -> None:
    """Never repeat an uncertain effect."""
    ui = Mock(sent=False)
    request = m.DeleteVariable.model_validate(REF)
    row = explore.Variable(scope="global", group="input", name="Count", subflow=None)

    def fail(*args: Any) -> None:
        ui.sent = True
        raise Refused("VIEW_CHANGED")

    with patch("power_automate_mcp.automation.variables.Panel") as panel:
        panel.return_value.remove.side_effect = fail
        result = change(ui, request, row, [5])
        assert result.status == "EFFECT_UNKNOWN" and result.changed is None
        panel.return_value.remove.assert_called_once()


def test_wrong_confirmation() -> None:
    """Reject another argument even if the prompt offers Delete."""
    panel = object.__new__(Panel)
    ui = Mock()
    panel.ui = ui
    ui.by_id.return_value = [Mock(CurrentName="Cancel"), Mock(CurrentName="Delete")]
    ui.find.return_value = [Mock(CurrentName="Delete another variable?")]

    with patch.object(Panel, "menu"), patch.object(Panel, "dialog"), patch.object(Panel, "check"):
        with pytest.raises(Refused, match="DECISION_REQUIRED"):
            panel.remove(Mock(), "input", "Count")

    ui.send.assert_not_called()


def test_structured_defaults() -> None:
    """Allow numeric normalization only inside equivalent JSON values."""
    assert same_json([1, {"A": False}], [1.0, {"A": False}])
    assert not same_json([False], [0])
    assert not same_json({"x": 1}, {"x": "1"})
    assert not same_json([], {})


def test_call() -> None:
    """Track named bindings in native order and preserve distinct scope identities."""
    call = {
        "action": "run_subflow",
        "subflow": "Compute",
        "inputs": {"Price": {"var": "Cost"}, "Qty": 3},
        "outputs": {"Total": "Result", "Extra": "Other"},
    }
    Draft202012Validator(authoring.Call.model_json_schema()).validate(call)
    result = serialize(CATALOG, {"actions": call})
    assert result.robin == "CALL Compute Price: Cost Qty: 3 Total=> Result Extra=> Other"
    assert result.dependencies.used == ["Cost"]
    assert result.dependencies.produced == ["Result", "Other"]

    expression = {"action": "set", "variable": "Cost", "value": {"expr": "global.Cost + Cost"}}
    result = serialize(
        CATALOG,
        {
            "actions": [expression, call],
            "context": {
                "complete": True,
                "variables": ["global.Cost", "Cost"],
                "subflows": ["Compute"],
            },
        },
    )
    assert result.dependencies.variables == ["GLOBAL.Cost", "Cost"]
    assert result.robin and result.robin.startswith("SET Cost TO GLOBAL.Cost + Cost")

    for bad in ({"Qty": 1, "qty": 2}, {"Invalid:": 1}, {"Bad": {"expr": "X%"}}):
        invalid = serialize(CATALOG, {"actions": call | {"inputs": bad}})
        assert invalid.status == "invalid" and invalid.robin is None


@pytest.mark.parametrize("state", ["paused", "running", "runtime_error"])
def test_idle_guard(state: str) -> None:
    """Prevent a modal from carrying authority across an execution transition."""
    panel = object.__new__(Panel)
    ui = Mock(pid=1)
    panel.ui = ui
    ui.modal_document.return_value.CurrentProcessId = 1
    ui.idle.return_value = state

    with pytest.raises(Refused, match="NOT_READY"):
        panel.check(modal=True)

    ui.send.assert_not_called()


@pytest.mark.parametrize("replaced", [True, False])
def test_virtual_row(replaced: bool) -> None:
    """Scroll a realized row only after checking the saved native identity."""
    panel = object.__new__(Panel)
    ui = Mock()
    panel.ui = ui
    panel.query = explore.Variables(session_id="S")
    panel.peer = [2]
    panel.tab = Mock()
    row = Mock(CurrentIsOffscreen=True, CurrentHasKeyboardFocus=True)
    row.GetRuntimeId.return_value = [3] if replaced else [2]
    provider = Mock()
    provider.FindItemByProperty.side_effect = [row, None, row]
    scroll = Mock()
    scroll.ScrollIntoView.side_effect = lambda: setattr(row, "CurrentIsOffscreen", False)
    ui.find.return_value = [Mock()]
    ui._pattern.side_effect = [Mock(), provider, scroll]
    ui._variable_name.return_value = "Count"

    with patch.object(Panel, "check"):
        if replaced:
            with pytest.raises(Refused, match="STALE_REFERENCE"):
                panel.row("Count", "flow")

            row.SetFocus.assert_not_called()

        else:
            assert panel.row("Count", "flow") is row
            scroll.ScrollIntoView.assert_called_once()


def test_configuration_privacy() -> None:
    """Reject free-form data on a sensitive properties response."""
    with pytest.raises(ValidationError) as error:
        debugging.Configuration(sensitive=True, description="private-marker")

    assert "private-marker" not in str(error.value)


def test_first_argument() -> None:
    """Recognize the local empty marker only under a confirmed owner."""
    from power_automate_mcp.automation.panels import Panels
    from power_automate_mcp.designer import Control

    ui = Mock()
    ui._variables_tab.return_value = Control.LOCAL_TAB
    ui.by_id.side_effect = lambda key, parent: (
        [Mock(CurrentIsOffscreen=False)] if key == Control.LOCAL_EMPTY else []
    )
    ui._unfiltered.return_value = True
    query = explore.Variables(session_id="S", scope="local", subflow="Compute")
    assert Panels.variables(ui, query).total == 0
    ui._locate.assert_called_once()

    ui._unfiltered.return_value = False
    assert Panels.variables(ui, query).total is None


@pytest.mark.parametrize("value", [0, False, "", [], {}, [{"A": ""}]])
def test_removal_conflict(value: object) -> None:
    """Keep supplied empty values distinct from default removal."""
    test_contract(m.EditVariable, REF | {"clear_default": True, "default_value": value}, False)
    test_contract(m.EditVariable, REF | {"clear_default": False, "default_value": value}, True)


@pytest.mark.parametrize("scope", ["global", "local"])
@pytest.mark.parametrize("group", ["flow", "input", "output"])
def test_removal_scope(scope: m.Scope, group: m.Group) -> None:
    """Apply the same capability rule after resolving an opaque reference."""
    expected = group == "flow" or (scope == "global" and group == "input")
    args = dict(session_id="S", scope=scope, group=group, target_name="Count", clear_default=True)

    if scope == "local":
        args["subflow"] = "Compute"

    test_contract(m.EditVariable, args, expected)
    patch_request = m.EditVariable.model_validate(REF | {"clear_default": True})
    assert patch_request.compatible_fields(scope, group) is expected


def test_text_confirmation() -> None:
    """Preserve significant whitespace and isolated carriage returns."""
    value = " \t%Price%\n\n'\u00e9\U0001f600'\n "
    assert same_text(value, value.replace("\n", "\r\n"))

    for other in (value.strip(), value.replace("\n", "\r"), value + "\n", value[1:]):
        assert not same_text(value, other)


def test_table_confirmation() -> None:
    """Keep column identity distinct from the order of object properties."""
    row = {"1": "a", "Name \u00e9": "b"}
    reverse = dict(reversed(list(row.items())))
    assert same_default("custom_object", row, reverse)
    assert not same_default("datatable", [row], [reverse])
    assert same_default("datatable", [row, row], [row, reverse])
    assert same_default("datatable", [], [])
    assert not same_default("datatable", [row, {}], [{}, row])
    assert not same_default("datatable", [row], [row | {"B": ""}])
    assert not same_default("list", [False], [0])


def test_disabled_reset() -> None:
    """Dismiss a disabled native reset without dispatch."""
    ui = Mock(sent=False)
    request = m.ResetVariable.model_validate(REF)
    row = explore.Variable(scope="global", group="flow", name="Count", subflow=None)

    with patch("power_automate_mcp.automation.variables.Panel") as panel:
        panel.return_value.menu.return_value.CurrentIsEnabled = False

        with pytest.raises(Refused, match="COMMAND_DISABLED"):
            change(ui, request, row, [1])

    ui.send.assert_not_called()
    ui.dismiss.assert_called_once()


def test_forwarded_arguments() -> None:
    """Only read caller values and write mapped destinations."""
    call = {"action": "run_subflow", "subflow": "Forward"}
    first = call | {"inputs": {"Payload": {"expr": "GLOBAL.X + X"}}, "outputs": {"Answer": "Y"}}
    second = call | {"inputs": {"Payload": {"var": "Y"}}}
    context = {"complete": True, "variables": ["GLOBAL.X", "X"], "subflows": ["Forward"]}
    result = serialize(CATALOG, {"actions": [first, second], "context": context})
    assert result.status == "complete"
    assert result.dependencies.produced == ["Y"]
    assert result.dependencies.used == ["GLOBAL.X", "X", "Y"]

    for field in ("inputs", "outputs"):
        result = serialize(CATALOG, {"actions": call | {field: {"Payload": None}}})
        assert result.diagnostics[0].path == f"/actions/{field}/Payload"


def test_private_settings() -> None:
    """Keep supplied configuration contents out of request representations."""
    request = m.EditVariable.model_validate(
        REF
        | dict(
            description="private-marker",
            external_name="private-marker",
            default_value=["private-marker"],
        )
    )
    assert "private-marker" not in repr(request)


def _row(name: str, group: m.Group = "flow") -> explore.Variable:
    return explore.Variable(name=name, group=group, scope="global", subflow=None)


def test_merge_consent() -> None:
    """Only edit exposes explicit consent and a free name remains an ordinary rename."""
    for model in m.TOOLS.values():
        assert ("merge_if_exists" in model.model_fields) == (model is m.EditVariable)

    args = dict(session_id="S", target_name="Client", group="flow", scope="global", name="Customer")
    test_contract(m.EditVariable, args | {"merge_if_exists": True}, True)
    rename = m.EditVariable.model_validate(args)
    assert rename.merge_if_exists is False
    assert m.EditVariable.model_json_schema()["properties"]["merge_if_exists"]["default"] is False
    consent = rename.model_copy(update={"merge_if_exists": True})
    panel = object.__new__(Panel)
    panel.ui = Mock(variable_peers=[[1], [2]])
    panel.peer = [1]
    source, target = _row("Client"), _row("Customer")

    with patch.object(Panel, "inventory", return_value=[source]):
        assert panel.collision(consent, "Client", "flow") is None

    with patch.object(Panel, "inventory", return_value=[source, target]):
        conflict = panel.collision(rename, "Client", "flow")
        assert isinstance(conflict, explore.VariableEditResult)
        assert conflict.status == "NAME_CONFLICT" and conflict.message == explore.MERGE_HINT
        assert not conflict.warnings and not conflict.dispatched
        assert panel.collision(consent, "Client", "flow") == Merge(source, target, (1,), (2,))
        panel.peer = [9]

        with pytest.raises(Refused, match="STALE_REFERENCE"):
            panel.collision(consent, "Client", "flow")

    with patch.object(
        Panel, "inventory", return_value=[_row("Client", "input"), _row("Customer", "output")]
    ):
        with pytest.raises(Refused, match="NAME_CONFLICT"):
            panel.collision(consent, "Client", "input")


@pytest.mark.parametrize(
    ("source", "target", "expected"),
    [
        ("flow", "flow", "flow"),
        ("flow", "input", "input"),
        ("flow", "output", "output"),
        ("input", "flow", "input"),
        ("output", "flow", "output"),
    ],
)
def test_merge_result(source: m.Group, target: m.Group, expected: m.Group) -> None:
    """Require the surviving group, exact name and absence of the source."""
    merge = Merge(_row("Client", source), _row("Customer", target), (1,), (2,))
    survivor = _row("Customer", expected)
    assert merge.resulting_group([survivor], "Customer") == expected

    for rows in ([], [merge.source, survivor], [survivor, survivor]):
        with pytest.raises(Refused):
            merge.resulting_group(rows, "Customer")


def test_merge_confirmation() -> None:
    """Reject changed peers, unrelated messages, ambiguous buttons and cancellation."""
    from power_automate_mcp.designer import Control as C

    ui = Mock(pid=42)
    form = Mock(
        CurrentName="Variable name is already in use.",
        CurrentAutomationId=C.DIALOG_WINDOW,
        CurrentProcessId=42,
    )
    message = Mock(
        CurrentName=(
            "Another variable with the same name already exists. "
            "Continuing will merge the two variables."
        )
    )
    buttons = [
        Mock(
            CurrentName=n,
            CurrentAutomationId=C.BUTTON,
            CurrentIsEnabled=True,
            CurrentIsOffscreen=False,
        )
        for n in ("Continue", "Cancel")
    ]
    controls = buttons + [Mock(CurrentName="Close window", CurrentAutomationId=C.CLOSE_TAB)]
    ui.find.side_effect = lambda parent, field, kind: [message] if kind == "TextBox" else controls
    assert _merge_button(ui, form) is buttons[0]

    with patch.object(message, "CurrentName", "private-marker"):
        with pytest.raises(Refused, match="UNEXPECTED_DIALOG") as error:
            _merge_button(ui, form)

        assert "private-marker" not in str(error.value)

    with patch.object(form, "CurrentProcessId", 29), pytest.raises(Refused):
        _merge_button(ui, form)

    controls.append(buttons[0])
    with pytest.raises(Refused):
        _merge_button(ui, form)

    controls.pop()
    panel = Mock(ui=ui)
    panel.dialog.return_value = form
    merge = Merge(_row("Client"), _row("Customer"), (1,), (2,))

    with patch.object(Merge, "verify", side_effect=Refused("STALE_REFERENCE")):
        with pytest.raises(Refused, match="STALE_REFERENCE"):
            merge.confirm(panel, 12)

    ui.send.assert_not_called()
    with patch.object(Merge, "verify"):
        ui.uia.CompareElements.return_value = False
        with pytest.raises(Refused):
            merge.confirm(panel, 12)

        ui.send.assert_not_called()
        ui.uia.CompareElements.return_value = True
        merge.confirm(panel, 12)
        ui.send.assert_called_once()


def test_merge_warning_wire() -> None:
    """Warning evidence cannot be reused for another operation or an uncertain result."""
    request = m.EditVariable.model_validate(REF | {"name": "Customer", "merge_if_exists": True})
    job = explore.Job(request=request, variable=_row("Client"), peer=[1])
    result = explore.VariableEditResult(
        status="confirmed", dispatched=True, changed=True, warnings=[explore.MergeWarning()]
    )
    evidence = explore.Observation(result=result, command_digest=job.digest())
    assert explore.Observation.model_validate_json(evidence.model_dump_json()).compatible(job)
    assert result.warnings[0].code == "VARIABLES_MERGED"
    other = job.model_copy(
        update={"request": request.model_copy(update={"merge_if_exists": False})}
    )
    assert not evidence.model_copy(update={"command_digest": other.digest()}).compatible(other)
    uncertain = result.model_copy(update={"status": "EFFECT_UNKNOWN", "changed": None})
    assert not evidence.model_copy(update={"result": uncertain}).compatible(job)
    ui = Mock(sent=True)

    with patch("power_automate_mcp.automation.variables.Panel") as panel:
        panel.return_value.configure.side_effect = Refused("STALE_REFERENCE")
        outcome = change(ui, request, job.variable, job.peer)

    assert outcome.status == "EFFECT_UNKNOWN" and outcome.dispatched
    assert "warnings" not in outcome.model_dump()
    panel.return_value.configure.assert_called_once()
