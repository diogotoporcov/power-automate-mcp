"""Verify native form bindings and keep extensions outside Classic evaluation."""

import json
import re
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
ROOT = Path(__file__).parents[2]
CASES = json.loads((ROOT / "tests/fixtures/custom_forms.json").read_bytes())
ACTION = "display.show_custom_dialog"
REFERENCE = {"var": "Customer"}


def _node(*items: dict[str, Any], **options: Any) -> dict[str, Any]:
    card = {
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": list(items),
        "actions": [{"type": "Action.Submit", "id": "Confirm", "title": "OK"}],
        **options,
    }

    return {"action": ACTION, "parameters": {"card_template_json": card}}


@pytest.mark.parametrize(("node", "expected"), CASES)
def test_form_copy(node: dict[str, Any], expected: str) -> None:
    """Match copied component order, option text and binding order."""
    request: dict[str, Any] = {
        "actions": node,
        "separator": "lf",
        "context": {"variables": ["Seed"], "complete": True},
    }
    SCHEMA.validate(request)
    result = serialize(CATALOG, request)
    assert result.robin == expected
    assert result.dependencies.used == ["Seed"]

    batch = editing.Batch(session_id="S", subflow="Main", placement="end", **request)
    assert compile_program(CATALOG, batch) == result


@pytest.mark.parametrize(
    ("kind", "options", "suffix"),
    [
        ("Input.Text", {"placeholder": REFERENCE}, "placeholder"),
        ("Input.Text", {"isMultiline": REFERENCE}, "isMultiline"),
        ("Input.Text", {"regex": {"raw": "X"}}, "regex"),
        ("Input.File", {"value": 123}, "value"),
        ("Input.File", {"isRequired": [REFERENCE]}, "isRequired"),
        ("Input.Number", {"min": True}, "min"),
        ("Input.Number", {"value": REFERENCE}, "value"),
        ("Input.ChoiceSet", {"choices": REFERENCE}, "choices"),
        ("Input.ChoiceSet", {"choices": [1]}, "choices/0"),
        ("Input.ChoiceSet", {"choices": [{"title": "A", "value": REFERENCE}]}, "choices/0/value"),
        ("Input.ChoiceSet", {"choices": [{"title": REFERENCE, "value": "a"}]}, "choices/0/title"),
    ],
)
def test_property_pointer(kind: str, options: dict[str, Any], suffix: str) -> None:
    """Report the incompatible field without disclosing its contents."""
    node = _node({"type": kind, "id": "Answer", **options})
    result = serialize(CATALOG, {"actions": [node]})
    assert result.robin is None and not result.dependencies.used
    (issue,) = result.diagnostics
    assert issue.path == "/actions/0/parameters/card_template_json/body/0/" + suffix
    assert "Customer" not in issue.message

    if suffix == "placeholder":
        assert "literal text" in issue.message and "label" in issue.message


def test_order_and_scope() -> None:
    """Read only the supported properties before assigning an optional output."""
    item = {
        "type": "Input.File",
        "id": "Client file",
        "errorMessage": ["Missing 50% ", {"expr": "global.Client.Files[0]"}],
        "value": {"expression": "Files[0]"},
        "label": REFERENCE,
        "extension": {"expr": "Ignored"},
    }
    node = _node(
        item,
        backgroundImage={"var": "Backdrop"},
        FormTitle=["Test ", {"expr": "Heading"}],
        actions=[{"type": "Action.Submit", "id": "Save", "data": {"var": "Meta", "expr": "Other"}}],
    )
    node["outputs"] = {"custom_form_data": "GLOBAL.Response"}
    result = serialize(CATALOG, {"actions": node})
    assert result.dependencies.used == ["Heading", "Backdrop", "Customer", "Files", "GLOBAL.Client"]
    assert result.dependencies.produced == ["GLOBAL.Response"]
    assert result.robin and "@AdaptiveCard_Url: Backdrop" in result.robin
    assert "@Client_file_Label: Customer @Client_file_Value: Files[0]" in result.robin
    assert "Missing 50%% %GLOBAL.Client.Files[0]%" in result.robin
    assert all(key in result.robin for key in ("Meta", "Ignored", "Other"))
    assert "ButtonPressed=>" not in result.robin

    repeated = _node(item, {"type": "TextBlock", "id": "client_file", "text": "Test"})
    invalid = serialize(CATALOG, {"actions": repeated})
    assert invalid.diagnostics[0].path.endswith("/body/1/id")


def test_discovery_and_examples() -> None:
    """Follow the advertised guide and compile each documented request."""
    for term in ("Adaptive Card", "Input.File", "Display custom form"):
        assert CATALOG.search(Search(query=term)).matches[0].id == ACTION

    detail = CATALOG.describe(Describe(action=ACTION))
    assert "1.4" in detail.parameters["card_template_json"].description
    assert "submit ID" in detail.description
    assert str(detail.references[-1].url).endswith("/docs/custom-forms.md")

    guide = (ROOT / "docs/custom-forms.md").read_text(encoding="utf-8")
    examples = re.findall(r"^```json\n(.*?)\n^```$", guide, re.M | re.S)
    assert len(examples) == 3

    for example in examples:
        request = json.loads(example)
        SCHEMA.validate(request)
        assert serialize(CATALOG, request).status == "complete"


def test_nonblank_assertion() -> None:
    """Apply the nonblank rule only to the assertion expression."""
    for value in ("   ", [" ", "  "], "\n "):
        node = {"action": "testing.assert", "parameters": {"assert_expression": value}}
        result = serialize(CATALOG, {"actions": node})
        assert result.robin is None
        assert result.diagnostics[0].path == "/actions/parameters/assert_expression"

    fields = {"assert_expression": " valid text ", "assertion_message": "  "}
    accepted = {"action": "testing.assert", "parameters": fields}
    assert serialize(CATALOG, {"actions": accepted}).status == "complete"
