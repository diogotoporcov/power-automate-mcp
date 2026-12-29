"""Exercise Classic selectors, structured OCR and session boundaries."""

import json
from pathlib import Path
from typing import Any

import pytest

from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.models import Describe, Search
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize(
    "family",
    [
        "cmd_session",
        "email",
        "ocr",
        "terminal_emulation",
        "workstation",
        "ui_automation",
        "browser_automation",
    ],
)
def test_captured_variants(family: str) -> None:
    """Resolve and emit all captured variants, including block and wait headers."""
    cases = json.loads((FIXTURES / f"{family}.json").read_bytes())
    # Locale packs group visual families even when native IDs use different namespaces.
    packs = FIXTURES.parents[1] / "src/power_automate_mcp/data/locales/en-US/actions"
    actions = json.loads((packs / f"{family}.json").read_bytes())
    assert actions
    remaining = {
        variant.signature: action
        for action in actions
        for variant in CATALOG.describe(Describe(action=action)).variants.values()
    }

    for case in cases:
        request = case["request"]
        source = case["robin"]
        signature = source.removeprefix("IF (").removeprefix("WAIT (").split()[0]
        assert remaining.pop(signature) == request["actions"]["action"]

        assert serialize(CATALOG, request).robin == source
        matches = CATALOG.search(Search(query=signature)).matches
        action = request["actions"]["action"]
        assert matches[0].id == action

        variants = CATALOG.describe(Describe(action=action)).variants
        active = next(v for v in variants.values() if v.signature == signature)
        selected = CATALOG.describe(Describe(action=action, inputs=active.when))
        assert [v.signature for v in selected.variants.values()] == [signature]

    assert not remaining


def test_indexed_message() -> None:
    """Process a retrieved item without converting it to text."""
    request = json.loads((FIXTURES / "email.json").read_bytes())[0]["request"]
    request["actions"]["parameters"]["emails_to_process"] = {"expr": "Messages[0]"}
    result = serialize(CATALOG, request)

    assert result.robin and "EmailsToProcess: Messages[0]" in result.robin
    assert "Messages" in result.dependencies.unresolved_variables


def test_guarded_coordinates() -> None:
    """Coordinates in a nested condition stay local to the successful branch."""
    use = {
        "action": "workstation.get_screen_resolution",
        "parameters": {"monitor_number": {"var": "Position"}},
    }
    predicate = {
        "action": "if_ocr.if_text_on_screen",
        "parameters": {"text_to_find": "Report"},
        "outputs": {"text_location_x": "Position"},
        "then": [use],
        "else": [{"action": "wait", "seconds": 1}],
    }
    scoped = serialize(CATALOG, {"actions": predicate})
    assert scoped.robin and "ELSE" in scoped.robin
    assert not scoped.dependencies.unresolved_variables

    outside = serialize(CATALOG, {"actions": [predicate, use]})
    assert outside.dependencies.unresolved_variables == ["Position"]


@pytest.mark.parametrize(
    ("action", "parameters"),
    [
        ("cmd.close", {"session": "Shell"}),
        ("cmd.open", {"encoding": "utf_8"}),
        ("terminal_emulation.close_session", {"session": "Session"}),
        ("ocr.extract_text_with_ocr", {"ocr_source": "file"}),
        ("ocr.extract_text_with_ocr", {"ocr_engine_type": "predefined", "ocr_engine": "Engine"}),
        ("if_ocr.if_text_on_screen", {"text_to_find": "Report"}),
        (
            "email.send_email",
            {
                "smtp_server": "example.com",
                "send_from": "a@example.com",
                "send_to": "b@example.com",
                "body": "Report",
                "accept_untrusted_certificates": True,
            },
        ),
    ],
)
def test_incomplete_or_incompatible(action: str, parameters: dict[str, Any]) -> None:
    """Reject inactive selectors, missing bodies and literal handles."""
    request = {"actions": {"action": action, "parameters": parameters}}
    assert serialize(CATALOG, request).status == "invalid"


def test_cmd_composition() -> None:
    """Escape the CMD expansion separately from a Classic variable."""
    args = {"session": {"var": "Session"}, "command": ["echo %INPUT% ", {"expr": "Amount"}]}
    request = {"actions": {"action": "cmd.write", "parameters": args}}
    result = serialize(CATALOG, request)

    assert result.robin and "echo %%INPUT%% %Amount%" in result.robin
    assert set(result.dependencies.unresolved_variables) == {"Session", "Amount"}


def test_ocr_wait_inside_condition() -> None:
    """Keep the wait timeout and the two closing delimiters at their own nesting levels."""
    args = {"text_to_find": "Report"}
    wait = {"action": "wait_ocr.wait_for_text_on_screen", "parameters": args, "timeout_seconds": 5}
    inner = {"action": "if_ocr.if_text_on_screen", "parameters": args, "then": [wait]}
    outer = {**inner, "then": [inner]}
    result = serialize(CATALOG, {"actions": outer, "separator": "lf"})

    assert result.robin and result.robin.endswith(") FOR 5\n    END\nEND")


def _wait(timeout: object, **outputs: str) -> dict[str, Any]:
    return {
        "action": "wait_ocr.wait_for_text_on_screen",
        "parameters": {"text_to_find": "Report"},
        "outputs": outputs,
        "timeout_seconds": timeout,
    }


@pytest.mark.parametrize("coordinate", ["text_location_x", "text_location_y"])
def test_wait_reads_timeout_before_binding_coordinates(coordinate: str) -> None:
    """A coordinate cannot initialize its own timeout."""
    node = _wait({"var": "Position"}, **{coordinate: "Position"})
    result = serialize(CATALOG, {"actions": node})

    assert result.robin and result.robin.endswith("=> Position) FOR Position")
    assert result.dependencies.used == ["Position"]
    assert result.dependencies.produced == ["Position"]
    assert result.dependencies.variables == ["Position"]
    assert result.dependencies.unresolved_variables == ["Position"]

    strict = serialize(CATALOG, {"actions": node, "context": {"complete": True}})
    assert strict.diagnostics[0].code == "UNRESOLVED_REFERENCE"
    assert strict.diagnostics[0].path == "/actions/timeout_seconds/var"


def test_wait_input_order() -> None:
    """Read text dependencies first and record repeated references only once."""
    node = _wait({"var": "Limit"}, text_location_x="Limit", text_location_y="Height")
    node["parameters"]["text_to_find"] = ["Report ", {"expr": "Row.Name"}]
    result = serialize(CATALOG, {"actions": node})

    assert result.dependencies.used == ["Row", "Limit"]
    assert result.dependencies.unresolved_variables == ["Row", "Limit"]
    assert result.dependencies.produced == ["Limit", "Height"]

    node["parameters"]["text_to_find"].append({"expr": "Limit"})
    repeated = serialize(CATALOG, {"actions": node})
    assert repeated.dependencies == result.dependencies


def test_wait_without_coordinates() -> None:
    """Accept literals and declared external variables without producing outputs."""
    literal = serialize(CATALOG, {"actions": _wait(3)})
    assert literal.robin and literal.robin.endswith(") FOR 3")
    assert not literal.dependencies.used
    assert not literal.dependencies.produced

    context = {"variables": ["Limit"], "complete": True}
    request = {"actions": _wait({"var": "Limit"}), "context": context}
    external = serialize(CATALOG, request)
    assert external.dependencies.variables == ["Limit"]
    assert not external.dependencies.unresolved_variables
    assert not external.dependencies.produced

    invalid = serialize(CATALOG, {"actions": _wait(0)})
    assert invalid.diagnostics[0].path == "/actions/timeout_seconds"


def test_wait_timeout_scope() -> None:
    """Only assignments on every reaching path satisfy the timeout."""
    initialize = {"action": "set", "variable": "Position", "value": 5}
    wait = _wait({"var": "Position"}, text_location_x="Position")
    condition = {"left": 1, "operator": "=", "right": 1}
    branch = {"action": "if", "condition": condition, "then": [initialize]}
    loop = {"action": "loop", "index": "Index", "from": 1, "to": 2, "step": 1, "body": [wait]}

    for actions in (
        [initialize, wait],
        [initialize, loop],
        [branch | {"else": [initialize]}, wait],
    ):
        local = serialize(CATALOG, {"actions": actions})
        assert local.robin and not local.dependencies.variables

    for actions in ([branch, wait], [branch | {"then": [wait]}], [loop]):
        partial = serialize(CATALOG, {"actions": actions})
        assert partial.dependencies.unresolved_variables == ["Position"]


@pytest.mark.parametrize("name", ["Input", "Output", "CommandOutput", "Output1", "MyOutput"])
def test_cmd_output_name(name: str) -> None:
    """Apply identifier rules to whole names without reserving substrings."""
    node = {
        "action": "cmd.read_from_cmd_session",
        "parameters": {"session": {"var": "Shell"}},
        "outputs": {"cmd_output": name},
    }
    result = serialize(CATALOG, {"actions": node})

    if name in {"Input", "Output"}:
        assert result.diagnostics[0].code == "INVALID_IDENTIFIER"
        assert result.diagnostics[0].path == "/actions/outputs/cmd_output"

    else:
        assert result.robin and result.robin.endswith("CmdOutput=> " + name)


def test_terminal_text_requires_direct_binding() -> None:
    """Keep protected terminal content out of source and diagnostics."""
    params: dict[str, Any] = {
        "session": {"var": "Session"},
        "field_label": "Amount",
        "text": {"var": "Amount"},
    }
    node = {"action": "terminal_emulation.set_text_on_terminal_session", "parameters": params}
    assert serialize(CATALOG, {"actions": node}).robin

    for value in (
        "SyntheticSecret",
        {"expr": "SyntheticSecret"},
        ["SyntheticSecret", {"expr": "X"}],
    ):
        params["text"] = value
        result = serialize(CATALOG, {"actions": node})

        assert result.status == "invalid"
        assert "SyntheticSecret" not in result.model_dump_json()
        assert "SyntheticSecret" not in repr(result)
