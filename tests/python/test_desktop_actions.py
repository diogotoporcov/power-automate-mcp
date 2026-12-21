"""Compare the expanded catalog with synthetic cases in captured argument order."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp import authoring, robin
from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.models import Describe
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
SCHEMA = Draft202012Validator(authoring.Request.model_json_schema())
FIXTURES = Path(__file__).parents[1] / "fixtures" / "desktop_actions.json"
CASES: list[tuple[dict[str, Any], str]] = json.loads(FIXTURES.read_bytes())
SET = {"action": "set", "variable": "X", "value": 1}
READ = {"action": "set", "variable": "Y", "value": {"var": "X"}}
JUMP = {"action": "go_to", "label": "Continue"}
LABEL = {"action": "label", "name": "Continue"}
STOP = {"action": "stop_flow"}
BLOCK = {"action": "block", "name": "Guard", "body": [SET], "handler": {"go_to": "Continue"}}
CLOSED = {"complete": True}


def _example(action: str, variant: str = "default") -> dict[str, Any]:
    return next(
        node
        for node, _ in CASES
        if node["action"] == action and node["parameters"].get("variant", "default") == variant
    )


@pytest.mark.parametrize(("node", "native"), CASES)
def test_native_order(node: dict[str, Any], native: str) -> None:
    """Exercise each new signature and verify active fields, bindings and failure atomicity."""
    request = {"actions": node, "separator": "lf"}
    SCHEMA.validate(request)
    result = serialize(CATALOG, request)
    assert result.status == "complete" and result.robin == native
    assert result.logical_count == robin.balanced(robin.actions(native))

    args = node["parameters"]
    selectors = {"variant": args["variant"]} if "variant" in args else {}
    description = CATALOG.describe(Describe(action=node["action"], inputs=selectors))
    assert description.status == "resolved"
    assert set(args) <= description.parameters.keys()
    assert set(node.get("outputs", {})) == description.outputs.keys()

    bad = node | {"parameters": args | {"undeclared": "extra"}}
    failed = serialize(CATALOG, {"actions": [SET, bad]})
    assert failed.status == "invalid" and failed.robin is None
    assert not failed.dependencies.used and not failed.dependencies.produced


@pytest.mark.parametrize("end", [STOP, {"action": "exit_subflow"}])
def test_transfers(end: dict[str, Any]) -> None:
    """Keep checking syntax after termination without reporting dead reads."""
    branch = {
        "action": "if",
        "condition": {"left": 1, "operator": "=", "right": 1},
        "then": [end],
        "else": [SET],
    }
    result = serialize(CATALOG, {"actions": [branch, READ], "context": CLOSED})
    assert result.status == "complete" and not result.dependencies.unresolved_variables
    assert serialize(CATALOG, {"actions": [end, READ], "context": CLOSED}).dependencies.used == []
    assert serialize(CATALOG, {"actions": [end, {"action": "next_loop"}]}).status == "invalid"


def test_label_join() -> None:
    """A bypassed assignment cannot satisfy a read after the target."""
    for program in [[JUMP, SET, LABEL, READ], [BLOCK, LABEL, READ]]:
        result = serialize(CATALOG, {"actions": program, "context": CLOSED})
        assert result.diagnostics[0].code == "UNRESOLVED_REFERENCE"

    forward = [SET, JUMP, STOP, LABEL, READ]
    assert serialize(CATALOG, {"actions": forward, "context": CLOSED}).status == "complete"

    backward = [
        {"action": "go_to", "label": "Start"},
        LABEL,
        READ,
        STOP,
        {"action": "label", "name": "Start"},
        JUMP,
    ]
    assert (
        serialize(CATALOG, {"actions": backward, "context": CLOSED}).diagnostics[0].code
        == "UNRESOLVED_REFERENCE"
    )


@pytest.mark.parametrize(
    ("nodes", "code"),
    [
        ([JUMP], "UNKNOWN_LABEL"),
        ([LABEL, LABEL], "DUPLICATE_LABEL"),
        ([JUMP, {"action": "region", "name": "Nested", "body": [LABEL]}], "INVALID_JUMP"),
        ([BLOCK], "UNKNOWN_LABEL"),
    ],
)
def test_invalid_jump(nodes: list[dict[str, Any]], code: str) -> None:
    """Resolve all local jumps even in open variable contexts."""
    result = serialize(CATALOG, {"actions": nodes})
    assert result.robin is None and result.diagnostics[0].code == code


@pytest.mark.parametrize(
    "mode", ["end_block", "next_action", "repeat_block", "repeat_action", "throw_error"]
)
def test_retry(mode: str) -> None:
    """Preserve one logical block header across retry and recovery directives."""
    retry = {"count": 1, "wait": 2, "exponential": True, "minimum": 2, "maximum": 360}
    guard = BLOCK | {"handler": mode, "retry": retry}
    result = serialize(CATALOG, {"actions": guard})
    assert result.logical_count == 3 and result.robin
    assert (
        "ON BLOCK ERROR REPEAT 1 TIMES WAIT 2 "
        "RetryType: RetryType.Exponential MinInterval: 2 MaxInterval: 360" in result.robin
    )

    invalid = guard | {"retry": retry | {"minimum": 361}}
    assert serialize(CATALOG, {"actions": invalid}).status == "invalid"


def test_event_timeout() -> None:
    """Keep the wait modifier outside the native argument list."""
    node = _example("wait_file.wait_for_file", "created")
    dynamic = node | {"timeout_seconds": {"var": "Seconds"}}
    result = serialize(CATALOG, {"actions": dynamic})
    assert result.robin and result.robin.endswith(") FOR Seconds")
    assert "Seconds" in result.dependencies.used

    for value in [0, -1, True, 1.5, "5"]:
        bad = {"actions": node | {"timeout_seconds": value}}
        assert not SCHEMA.is_valid(bad)
        assert serialize(CATALOG, bad).status == "invalid"


def _region(*nodes: dict[str, Any]) -> dict[str, Any]:
    return {"action": "region", "name": "Group", "body": list(nodes)}


def _guard(*nodes: dict[str, Any], handler: str = "next_action") -> dict[str, Any]:
    return BLOCK | {"handler": handler, "body": list(nodes)}


@pytest.mark.parametrize("complete", [True, False])
@pytest.mark.parametrize(
    "move",
    [JUMP, STOP, {"action": "exit_subflow"}, {"action": "exit_loop"}, {"action": "next_loop"}],
)
def test_region_transfers(move: dict[str, Any], complete: bool) -> None:
    """Visual grouping cannot restore fallthrough after an unconditional transfer."""
    direct = None
    for transfer in (move, _region(move), _region(_region(move))):
        program = _guard(transfer, READ, LABEL)

        if move["action"] in ("exit_loop", "next_loop"):
            program = {
                "action": "loop",
                "index": "I",
                "from": 1,
                "to": 2,
                "step": 1,
                "body": [program],
            }

        request = {"actions": [program], "context": {"complete": complete}}
        result = serialize(CATALOG, request)
        assert result.status == "complete" and result.robin and "SET Y TO X" in result.robin
        assert not result.dependencies.used and "Y" not in result.dependencies.produced
        assert serialize(CATALOG, request) == result

        if direct is None:
            direct = result.dependencies

        else:
            assert result.dependencies == direct


def test_region_recovery_paths() -> None:
    """Recover failed child actions and keep reachable labels and branch fallthrough."""
    conditional = {
        "action": "if",
        "condition": {"left": 1, "operator": "=", "right": 1},
        "then": [STOP],
    }
    reverse = {
        "action": "text.reverse",
        "parameters": {"text": "hello"},
        "outputs": {"result": "X"},
    }

    for nodes in [
        [_region(SET), READ],
        [_region(reverse), READ],
        [_region(conditional), READ],
        [_region(JUMP), LABEL, READ],
        [_region(JUMP, LABEL, READ)],
        [_guard(_region(STOP), handler="end_block"), READ],
        [_guard(_region(SET), handler="throw_error"), READ],
    ]:
        program = _guard(*nodes)
        partial = serialize(CATALOG, {"actions": program})
        assert partial.dependencies.unresolved_variables == ["X"]
        assert "Y" in partial.dependencies.produced

        closed = serialize(CATALOG, {"actions": program, "context": CLOSED})
        assert closed.diagnostics[0].code == "UNRESOLVED_REFERENCE"

    normal = serialize(CATALOG, {"actions": _region(SET, READ), "context": CLOSED})
    assert normal.status == "complete" and normal.dependencies.used == ["X"]


@pytest.mark.parametrize("handler", ["throw_error", "end_block", "next_action"])
def test_nested_region_recovery(handler: str) -> None:
    """Inner handlers own the protected body and outer recovery resumes after it."""
    inner = _guard(_region(STOP), READ, handler=handler)
    result = serialize(CATALOG, {"actions": _guard(inner, SET), "context": CLOSED})
    assert result.status == "complete" and result.dependencies.produced == ["X"]

    dead = _guard(_region(STOP), {"action": "next_loop"}, handler=handler)
    invalid = serialize(CATALOG, {"actions": dead})
    assert invalid.robin is None and invalid.diagnostics[0].code == "INVALID_STRUCTURE"


def test_recovery_scope() -> None:
    """A failed assignment cannot satisfy a later read under next-action recovery."""
    block = BLOCK | {"body": [SET, READ], "handler": "next_action"}
    result = serialize(CATALOG, {"actions": block, "context": CLOSED})
    assert result.diagnostics[0].code == "UNRESOLVED_REFERENCE"

    jump = {"action": "region", "name": "Nested", "body": [SET, JUMP]}
    resolved = serialize(CATALOG, {"actions": [jump, LABEL, READ], "context": CLOSED})
    assert resolved.status == "complete"
