"""Exercise catalog variants, loop ownership and branch scope."""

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
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CASES = json.loads((FIXTURES / "authoring.json").read_bytes())
SET = {"action": "set", "variable": "X", "value": -1.5}
READ = SET | {"value": {"var": "X"}}
EXIT = {"action": "exit_loop"}
NEXT = {"action": "next_loop"}
CASE = {"operator": "=", "value": 1, "body": [SET]}
SWITCH = {"action": "switch", "value": 1, "cases": [CASE]}
LOOP = {"action": "loop", "index": "I", "from": 3, "to": 1, "step": -1, "body": [NEXT]}


@pytest.mark.parametrize(("node", "expected"), CASES)
def test_variant(node: dict[str, Any], expected: str) -> None:
    """Check native argument and binding order independently of schema validation."""
    raw = {"actions": node, "separator": "lf"}
    SCHEMA.validate(raw)
    result = serialize(CATALOG, raw)
    assert result.robin == expected
    assert result.logical_count == len(robin.actions(expected))

    selectors = (
        {"variant": node["parameters"]["variant"]} if "variant" in node["parameters"] else {}
    )
    description = CATALOG.describe(Describe(action=node["action"], inputs=selectors))
    assert description.status == "resolved"
    assert set(description.outputs) == set(node.get("outputs", {}))

    bad = node | {"outputs": {"unknown": "Y"}}
    failed = serialize(CATALOG, {"actions": [SET, bad]})
    assert failed.status == "invalid" and failed.robin is None
    assert not failed.dependencies.produced and not failed.warnings


def test_scope() -> None:
    """Only export names available along all possible branches."""
    raw = {"actions": [SWITCH, READ], "context": {"complete": True}}
    assert serialize(CATALOG, raw).diagnostics[0].path == "/actions/1/value/var"

    request = raw | {"actions": [SWITCH | {"default": [SET]}, READ]}
    assert serialize(CATALOG, request).dependencies.produced == ["X"]


def test_mutation() -> None:
    """Read a target before marking it as written."""
    node = {
        "action": "variables.increase_variable",
        "parameters": {"value": {"var": "N"}, "increment_value": 0.5},
    }
    result = serialize(CATALOG, {"actions": node})
    assert result.robin == "Variables.IncreaseVariable Value: N IncrementValue: 0.5"
    deps = result.dependencies
    assert deps.used == deps.produced == deps.unresolved_variables == ["N"]

    closed = serialize(CATALOG, {"actions": node, "context": {"complete": True}})
    assert closed.diagnostics[0].path == "/actions/parameters/value/var"


def test_nested() -> None:
    """Track the nearest loop across switch and region margins."""
    branch = SWITCH | {"cases": [CASE | {"body": [EXIT]}], "default": [NEXT]}
    region = {"action": "region", "name": "Check", "body": [branch]}
    outer = LOOP | {"body": [LOOP | {"body": [region]}, NEXT]}
    SCHEMA.validate({"actions": outer})
    result = serialize(CATALOG, {"actions": outer})
    assert result.robin and result.robin.count("NEXT LOOP") == 2
    assert result.action_count == 7 and result.logical_count == 13


@pytest.mark.parametrize(
    "node",
    [
        EXIT,
        NEXT,
        SWITCH | {"cases": []},
        LOOP | {"step": 0},
        LOOP | {"step": True},
        {"action": "case"},
        {"action": "default"},
        {
            "action": "if",
            "condition": {"left": "x", "operator": "is_empty", "right": ""},
            "then": [SET],
        },
        {"action": "loop_condition", "condition": {"left": 1, "operator": "="}, "body": [EXIT]},
        {"action": "variables.clear_list", "parameters": {"list": "L"}},
        {
            "action": "text.get_subtext",
            "parameters": {"variant": "whole", "text": "X", "character_position": 0},
        },
        {
            "action": "text.from_number",
            "parameters": {"number": True, "decimal_places": 1, "use_thousands_separator": False},
        },
        {
            "action": "text.parse_text",
            "parameters": {"variant": "literal_all", "text": "x", "text_to_find": "x"},
            "outputs": {"matches": "L"},
        },
        {"action": "system.ping", "parameters": {"host_name": "localhost", "timeout": -1}},
    ],
)
def test_invalid(node: dict[str, Any]) -> None:
    """Reject incompatible fields, targets and control transfers atomically."""
    result = serialize(CATALOG, {"actions": [LOOP, node]})
    assert result.status == "invalid" and result.robin is None
    assert result.diagnostics[0].path.startswith("/actions/1")
    assert result.action_count == 0


@pytest.mark.parametrize(
    "text",
    [
        "CASE = 1",
        "DEFAULT",
        "SWITCH X\nEND",
        "SWITCH X\nDEFAULT\nEND",
        "SWITCH X\nCASE = 1\nDEFAULT\nCASE = 2\nEND",
    ],
)
def test_margins(text: str) -> None:
    """Require ordered switch margins in the editing reader."""
    with pytest.raises(ValueError):
        robin.balanced(robin.actions(text))


def test_byte_boundary() -> None:
    """Accept the exact byte budget including separators."""
    node = {"action": "comment", "text": "x" * 32765}
    final = node | {"text": "x" * 32766}
    raw = {"separator": "lf", "actions": [node] * 15 + [final]}
    source = serialize(CATALOG, raw).robin
    assert source and len(source.encode()) == authoring.MAX_BYTES

    final["text"] += "x"
    assert serialize(CATALOG, raw).diagnostics[0].code == "LIMIT_EXCEEDED"


@pytest.mark.parametrize(
    ("operator", "expected"),
    [
        ("is_empty", "IsEmpty(X)"),
        ("is_not_empty", "IsNotEmpty(X)"),
        ("is_blank", "IsBlank(X)"),
        ("is_not_blank", "IsNotBlank(X)"),
        ("contains", "Contains(X, $'''a''', True)"),
        ("not_contains", "NotContains(X, $'''a''', True)"),
        ("starts_with", "StartsWith(X, $'''a''', True)"),
        ("not_starts_with", "NotStartsWith(X, $'''a''', True)"),
        ("ends_with", "EndsWith(X, $'''a''', True)"),
        ("not_ends_with", "NotEndsWith(X, $'''a''', True)"),
    ],
)
def test_predicate(operator: str, expected: str) -> None:
    """Use the same arity and encoding in branches and pre-test loops."""
    condition: dict[str, Any] = {"left": {"var": "X"}, "operator": operator}

    if not operator.startswith("is_"):
        condition.update(right="a", ignore_case=True)

    branch = {"action": "if", "condition": condition, "then": [EXIT]}
    loop = {"action": "loop_condition", "condition": condition, "body": [branch]}
    result = serialize(CATALOG, {"actions": loop, "separator": "lf"})
    assert result.robin == (
        f"LOOP WHILE {expected}\n    IF {expected} THEN\n        EXIT LOOP\n    END\nEND"
    )

    case: dict[str, Any] = {"operator": operator, "body": [SET]}

    if "right" in condition:
        case.update(value="a", ignore_case=True)

    request = {"actions": SWITCH | {"cases": [case]}}
    SCHEMA.validate(request)
    source = serialize(CATALOG, request).robin
    case_token = expected.replace("X, ", "").replace("(X)", "()")
    assert source and f"CASE {case_token}\r\n" in source


def test_case_operands() -> None:
    """Check unary and text case arity and dependency discovery."""
    unary = {"operator": "is_blank", "body": [SET]}
    text = {"operator": "contains", "value": {"var": "Needle"}, "ignore_case": True, "body": [SET]}
    node = SWITCH | {"cases": [unary, text]}
    result = serialize(CATALOG, {"actions": node})
    assert result.robin and "CASE IsBlank()" in result.robin
    assert "CASE Contains(Needle, True)" in result.robin
    assert result.dependencies.variables == ["Needle"]

    for bad in (unary | {"value": 1}, unary | {"ignore_case": False}, text | {"value": None}):
        failure = serialize(CATALOG, {"actions": SWITCH | {"cases": [bad]}})
        assert failure.robin is None
        assert failure.diagnostics[0].path.startswith("/actions/cases/0/")


def test_policy_consistency() -> None:
    """An in-place operation needs a mandatory reference to its target."""
    pair = CATALOG.authoring("variables.clear_list")
    assert pair
    definition, policies = pair
    policy = policies["default"]

    changes: list[dict[str, object]] = [
        {"references": []},
        {"optional": ["list"]},
        {"minimum": {"list": 0}},
    ]

    for change in changes:
        with pytest.raises(ValueError):
            policy.model_copy(update=change).checked(definition, "default")


def test_dynamic_range() -> None:
    """Resolve bounds before introducing the local loop counter."""
    loop = LOOP | {"from": {"var": "I"}, "to": -2, "step": {"var": "Delta"}}
    result = serialize(CATALOG, {"actions": loop})
    assert result.robin == "LOOP I FROM I TO -2 STEP Delta\r\n    NEXT LOOP\r\nEND"
    assert result.dependencies.unresolved_variables == ["I", "Delta"]


def test_json_round_trip() -> None:
    """Preserve JSON as escaped text and bind the intermediate object by name."""
    payload = '{"id":"007","value":[true,null,{"x":"%N%"}]}'
    parse = {
        "action": "variables.convert_json_to_custom_object",
        "parameters": {"json": payload},
        "outputs": {"custom_object": "Data"},
    }
    encode = {
        "action": "variables.convert_custom_object_to_json",
        "parameters": {"custom_object": {"var": "Data"}},
        "outputs": {"json": "Encoded"},
    }
    request = {"actions": [parse, encode], "context": {"complete": True}}
    result = serialize(CATALOG, request)
    assert result.robin and "%%N%%" in result.robin and r"\"007\"" in result.robin
    assert result.dependencies.used == ["Data"]
    assert result.dependencies.produced == ["Data", "Encoded"]


@pytest.mark.parametrize("transfer", [NEXT, EXIT])
@pytest.mark.parametrize("kind", ["if", "switch", "if_system.if_process"])
@pytest.mark.parametrize("closed", [True, False])
def test_transfer_join(transfer: dict[str, str], kind: str, closed: bool) -> None:
    """Only paths reaching the read must define X."""
    branch: dict[str, Any] = {"action": kind, "then": [transfer], "else": [SET]}

    if kind == "switch":
        branch = SWITCH | {"cases": [CASE | {"body": [transfer]}], "default": [SET]}

    elif kind == "if":
        branch["condition"] = {"left": {"var": "I"}, "operator": "=", "right": 1}

    else:
        branch["parameters"] = {"variant": "running", "process_name": "Example"}

    loop = LOOP | {"body": [branch, READ | {"variable": "Y"}]}
    result = serialize(CATALOG, {"actions": loop, "context": {"complete": closed}})
    assert result.status == "complete"
    assert result.dependencies.variables == result.dependencies.unresolved_variables == []


def test_nested_transfer_paths() -> None:
    """Propagate transfers across regions but consume them at inner loop boundaries."""
    condition = {"left": {"var": "I"}, "operator": "=", "right": 1}
    region = {"action": "region", "name": "Skip", "body": [NEXT]}
    branch = {"action": "if", "condition": condition, "then": [region]}
    decision = branch | {"else_if": [{"condition": condition, "then": [EXIT]}], "else": [SET]}

    def check(node: object) -> authoring.Result:
        loop = LOOP | {"body": [node, READ]}

        return serialize(CATALOG, {"actions": loop, "context": {"complete": True}})

    assert check(decision).status == "complete"
    assert check(branch | {"else": [EXIT]}).status == "complete"
    assert check(LOOP).status == "invalid"
    assert check(branch).status == "invalid"
    assert check(branch | {"then": [branch], "else": [SET]}).status == "invalid"
    assert check(SWITCH).status == "invalid"
    assert check(branch | {"then": [LOOP], "else": [SET]}).status == "invalid"

    unreachable = LOOP | {"body": [NEXT, {"action": "comment", "text": ""}]}
    assert serialize(CATALOG, {"actions": unreachable}).diagnostics[0].code == "INVALID_COMMENT"


@pytest.mark.parametrize(
    "value",
    [
        -2147483649,
        -2147483649.0,
        -2147483648,
        -2147483648.0,
        2147483647,
        2147483647.0,
        2147483648,
        2147483648.0,
        1,
        1.0,
        -1.0,
        0.0,
        -0.0,
        0.5,
        -0.25,
        1e2,
        True,
        "007",
    ],
)
def test_numeric_schema(value: object) -> None:
    """A mathematically integral JSON number must respect the signed integer bounds."""
    raw = {"actions": SET | {"value": value}}
    accepted = SCHEMA.is_valid(raw)
    result = serialize(CATALOG, raw)
    assert (result.status == "complete") == accepted

    if not accepted:
        with pytest.raises(ValueError):
            authoring.Request.model_validate(raw)


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan"), 1e-7])
def test_non_fixed_number(value: float) -> None:
    """Reject nonfinite and exponential Robin literals."""
    assert serialize(CATALOG, {"actions": SET | {"value": value}}).status == "invalid"


def test_random_ranges() -> None:
    """Reject impossible literal combinations without guessing variable values."""
    numbers: dict[str, object] = {
        "variant": "multiple",
        "minimum_value": 1,
        "maximum_value": 2,
        "numbers_count": 4,
        "allow_duplicates": False,
    }
    text: dict[str, object] = {
        "minimum_length": 8,
        "maximum_length": 2,
        "use_upper_case_letters": True,
        "use_lower_case_letters": False,
        "use_digits": False,
        "use_symbols": False,
    }

    def check(action: str, params: dict[str, object]) -> authoring.Result:
        return serialize(CATALOG, {"actions": {"action": action, "parameters": params}})

    action = "variables.generate_random_number"
    assert check(action, numbers).status == "invalid"
    assert check(action, numbers | {"numbers_count": 2}).status == "complete"
    assert check(action, numbers | {"numbers_count": 1, "minimum_value": 2}).status == "complete"
    assert check(action, numbers | {"maximum_value": 0}).status == "invalid"
    assert check(action, numbers | {"numbers_count": 0}).status == "invalid"
    assert check(action, numbers | {"allow_duplicates": True}).status == "complete"
    assert check(action, numbers | {"minimum_value": {"var": "Low"}}).status == "complete"
    assert check("text.random", text).status == "invalid"
    assert check("text.random", text | {"minimum_length": 2}).status == "complete"
    assert check("text.random", text | {"minimum_length": {"var": "N"}}).status == "complete"
