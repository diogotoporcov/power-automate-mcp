"""Compare Classic authoring and insertion with sanitized Designer copies."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp import authoring, editing
from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.models import Describe, Search
from power_automate_mcp.serialization import compile_program, serialize

CATALOG = load_catalog()
SCHEMA = Draft202012Validator(authoring.Request.model_json_schema())
CASES: list[tuple[dict[str, Any], str]] = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "classic_calls.json").read_bytes()
)
RUN, ASYNC, TEST, ASSERT, FX = [case[0] for case in CASES]


@pytest.mark.parametrize(("node", "expected"), CASES)
def test_designer_copy(node: dict[str, Any], expected: str) -> None:
    """Discover each action and compile it through both entry points."""
    description = CATALOG.describe(Describe(action=node["action"]))
    assert CATALOG.search(Search(query=description.name)).matches[0].id == node["action"]
    assert description.variants["default"].signature in expected

    request: dict[str, Any] = {"actions": node, "separator": "lf"}
    SCHEMA.validate(request)
    result = serialize(CATALOG, request)
    assert result.robin == expected and result.logical_count == 1

    batch = editing.Batch(session_id="S", subflow="Main", placement="end", **request)
    assert compile_program(CATALOG, batch) == result


def test_dynamic_arguments() -> None:
    """Keep flow identities and argument labels out of the caller's scope."""
    result = serialize(CATALOG, {"actions": RUN})
    assert result.dependencies.used == ["CurrentCustomer", "Customer"]
    assert result.dependencies.produced == ["CalculatedTotal"]
    assert not result.dependencies.subflows

    fields = TEST["parameters"] | {"inputs": {"Items": {"var": "global.Rows"}}}
    node = TEST | {"parameters": fields, "outputs": {"Amount": "global.Total"}}
    context = {"complete": True, "variables": ["GLOBAL.Rows"]}
    result = serialize(CATALOG, {"actions": node, "context": context})
    assert result.robin and "@Items: GLOBAL.Rows @Amount=> GLOBAL.Total" in result.robin
    assert result.dependencies.produced == ["GLOBAL.Total"]

    disabled: list[dict[str, Any]] = [ASYNC, TEST | {"outputs": {}}, RUN | {"outputs": {}}]

    for action in disabled:
        result = serialize(CATALOG, {"actions": action})
        assert result.robin and "=>" not in result.robin and not result.dependencies.produced


@pytest.mark.parametrize(
    "node",
    [
        ASYNC | {"outputs": {"Total": "Value"}},
        TEST | {"parameters": ASYNC["parameters"]},
        RUN | {"parameters": {"desktop_flow": {"id": "fake", "name": "Example"}}},
        RUN | {"parameters": {"desktop_flow": {"name": "Example"}}},
        RUN | {"outputs": {"quantity": "Other"}},
        RUN | {"parameters": RUN["parameters"] | {"inputs": {"Bad name": 1}}},
        ASSERT | {"parameters": {}},
        FX | {"parameters": {"expression": {"expr": "Total"}}},
        FX | {"parameters": {"expression": ["Sum(1,2)"]}},
        FX | {"parameters": {"expression": " "}},
    ],
)
def test_atomic_failure(node: dict[str, Any]) -> None:
    """Reject incompatible variants and malformed operands."""
    result = serialize(CATALOG, {"actions": [TEST, node]})
    assert result.status == "invalid" and result.diagnostics and result.robin is None
    assert not result.dependencies.used and not result.dependencies.produced


def test_language_boundary() -> None:
    """Keep Power Fx opaque while checking Classic references."""
    assert CATALOG.search(Search(query="Run Power Fx expression")).matches[0].id == FX["action"]

    expression = "Sum(Amount,\n10)"
    node = FX | {"parameters": {"expression": expression}, "outputs": {}}
    closed = {"complete": True}
    result = serialize(CATALOG, {"actions": node, "context": closed})
    assert result.robin == f"External.EvaluatePowerFxExpression Expression: $fx'{expression}'"
    assert not result.dependencies.used and not result.dependencies.produced

    assert serialize(CATALOG, {"actions": ASSERT, "context": closed}).status == "invalid"
    short = ASSERT | {"parameters": {"assert_expression": {"var": "Passed"}}}
    assert serialize(CATALOG, {"actions": short}).robin == "Testing.Assert ValueToAssert: Passed"
