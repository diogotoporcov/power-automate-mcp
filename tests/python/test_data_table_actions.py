"""Compare data-table authoring with independent Designer copies."""

import json
from pathlib import Path
from typing import TypedDict

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp import authoring, robin
from power_automate_mcp.catalog import QueryError, load_catalog
from power_automate_mcp.models import Describe, Search
from power_automate_mcp.serialization import serialize


class Case(TypedDict):
    """Associate a public request with its independent Robin copy."""

    name: str
    request: dict[str, object]
    robin: str


CATALOG = load_catalog()
SCHEMA = Draft202012Validator(authoring.Request.model_json_schema())
CASES: list[Case] = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "data_table_actions.json").read_bytes()
)


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_native_table_action(case: Case) -> None:
    """Check the advertised shape, exact text and logical action count."""
    SCHEMA.validate(case["request"])
    result = serialize(CATALOG, case["request"])

    assert result.diagnostics == []
    assert result.robin == case["robin"]
    assert result.logical_count == robin.balanced(robin.actions(case["robin"])) == 1


@pytest.mark.parametrize(
    ("query", "action"),
    [
        ("create table", "create_new_data_table"),
        ("add row", "add_row_to_data_table"),
        ("remove row", "delete_row_from_data_table"),
        ("update cell", "modify_data_table_item"),
        ("get column", "retrieve_data_table_column_into_list"),
        ("filter table", "filter_data_table"),
        ("sort table", "sort_data_table"),
        ("merge tables", "merge_data_tables"),
        ("join tables", "join_data_table"),
        ("replace in table", "find_or_replace_in_data_table"),
        ("clear table", "clear_data_table"),
    ],
)
def test_table_search(query: str, action: str) -> None:
    """Rank common table operations above incidental matches."""
    match = CATALOG.search(Search(query=query)).matches[0]

    assert match.id == f"variables.{action}"


def test_table_search_variant() -> None:
    """Expose only parameters active in the selected search variant."""
    action = "variables.find_or_replace_in_data_table"
    description = CATALOG.describe(
        Describe(action=action, inputs={"mode": "replace", "scope": "column", "use_regex": True})
    )

    assert list(description.variants) == ["replace_column_regex"]
    assert {"column", "replacement"} <= description.parameters.keys()
    assert "match_case" not in description.parameters


def test_read_quoted_headers_by_key() -> None:
    """Read special column names without treating percent signs as interpolation."""
    headers = ["O'Brien", 'Customer "Name"', "50%", "%Customer%"]
    request = {
        "actions": [
            {
                "action": "set",
                "variable": f"Cell{i}",
                "value": {"root": "Sample", "path": [0, header]},
            }
            for i, header in enumerate(headers)
        ],
        "separator": "lf",
    }
    SCHEMA.validate(request)
    result = serialize(CATALOG, request)
    expected = "\n".join(
        (
            "SET Cell0 TO Sample[0]['O\\'Brien']",
            "SET Cell1 TO Sample[0]['Customer \\\"Name\\\"']",
            "SET Cell2 TO Sample[0]['50%']",
            "SET Cell3 TO Sample[0]['%Customer%']",
        )
    )

    assert result.diagnostics == []
    assert result.robin == expected
    assert result.logical_count == robin.balanced(robin.actions(expected)) == 4
    assert result.dependencies.used == ["Sample"]


@pytest.mark.parametrize(
    "table",
    [
        {"kind": "table", "columns": [], "rows": [[1]]},
        {"kind": "table", "columns": ["A", "A"], "rows": [[1, 2]]},
        {"kind": "table", "columns": [""], "rows": []},
        {"kind": "table", "columns": ["A", "B"], "rows": [[1]]},
        {"kind": "table", "columns": ["A"], "rows": [[{"var": "N", "expr": "1"}]]},
        {"kind": "table", "columns": ["A"], "rows": [[1]], "extra": 0},
        {"kind": "table_join", "rules": []},
    ],
)
def test_invalid_table_is_atomic(table: dict[str, object]) -> None:
    """Reject a malformed table without emitting the preceding assignment."""
    result = serialize(
        CATALOG,
        {
            "actions": [
                {"action": "set", "variable": "N", "value": 1},
                {
                    "action": "variables.create_new_data_table",
                    "parameters": {"input_table": table},
                    "outputs": {"data_table": "Result"},
                },
            ]
        },
    )

    assert result.status == "invalid"
    assert result.robin is None
    assert result.dependencies.produced == []


@pytest.mark.parametrize("index", [-1, 0.5, True])
def test_invalid_table_index(index: object) -> None:
    """Reject negative, fractional and Boolean indexes."""
    result = serialize(
        CATALOG,
        {
            "actions": {
                "action": "variables.delete_row_from_data_table",
                "parameters": {"row_index": index, "data_table": {"var": "T"}},
            }
        },
    )

    assert result.status == "invalid"
    assert result.robin is None


def test_table_larger_than_action_limit() -> None:
    """Count table rows separately from the number of actions."""
    result = serialize(
        CATALOG,
        {
            "actions": {
                "action": "variables.create_new_data_table",
                "parameters": {
                    "input_table": {
                        "kind": "table",
                        "columns": ["Id"],
                        "rows": [[value] for value in range(1000)],
                    }
                },
                "outputs": {"data_table": "T"},
            }
        },
    )

    assert result.robin is not None
    assert "[500]" in result.robin
    assert result.robin.endswith("[999] } DataTable=> T")
    assert result.logical_count == 1


@pytest.mark.parametrize(
    ("rules", "diagnostic"),
    [
        ([{"column": "Id", "operator": "="}], "MISSING_FIELD"),
        ([{"column": "Id", "operator": "is_blank", "value": 0}], "INACTIVE_PARAMETER"),
        ([{"column": "Id", "operator": "is_empty", "join": "or"}], "INVALID_STRUCTURE"),
        (
            [
                {"column": "Id", "operator": "is_empty"},
                {"column": "Name", "operator": "is_not_empty"},
            ],
            "INVALID_STRUCTURE",
        ),
    ],
)
def test_invalid_filter_rules(rules: list[dict[str, object]], diagnostic: str) -> None:
    """Enforce connector placement and operator arity."""
    result = serialize(
        CATALOG,
        {
            "actions": {
                "action": "variables.filter_data_table",
                "parameters": {
                    "data_table": {"var": "Source"},
                    "filters": {"kind": "table_filters", "rules": rules},
                },
                "outputs": {"filtered_data_table": "Result"},
            }
        },
    )

    assert result.robin is None
    assert result.diagnostics[0].code == diagnostic


def test_data_table_reference_dependencies() -> None:
    """Track data dependencies inside literal cells and structured reads."""
    result = serialize(
        CATALOG,
        {
            "separator": "lf",
            "actions": [
                {
                    "action": "variables.create_new_data_table",
                    "parameters": {
                        "input_table": {
                            "kind": "table",
                            "columns": ["Amount"],
                            "rows": [[{"var": "OriginalAmount"}]],
                        }
                    },
                    "outputs": {"data_table": "Orders"},
                },
                {
                    "action": "set",
                    "variable": "Amount",
                    "value": {"root": "Orders", "path": [{"var": "RowIndex"}, "Amount"]},
                },
            ],
        },
    )

    assert result.robin == (
        "Variables.CreateNewDatatable InputTable: { ^['Amount'], [OriginalAmount] }"
        " DataTable=> Orders\nSET Amount TO Orders[RowIndex]['Amount']"
    )
    assert result.dependencies.used == ["OriginalAmount", "Orders", "RowIndex"]
    assert result.dependencies.produced == ["Orders", "Amount"]


@pytest.mark.parametrize("control", ["\t", "\r", "\x00"])
def test_row_controls_retain_atomic_diagnostics(control: str) -> None:
    """Reject unsupported controls at the cell rather than at a text key."""
    actions = [
        {"action": "set", "variable": "Before", "value": 1},
        {
            "action": "variables.add_row_to_data_table",
            "parameters": {
                "data_table": {"var": "Customers"},
                "row": {"kind": "row", "cells": [f"a{control}b"]},
            },
        },
    ]
    result = serialize(CATALOG, {"actions": actions})

    assert result.robin is None
    assert result.dependencies.produced == []
    assert result.diagnostics[0].code == "INVALID_CHARACTER"
    assert result.diagnostics[0].path == "/actions/1/parameters/row/cells/0"


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_row_text_cannot_change_action_boundaries(newline: str) -> None:
    """Keep multiline content within a single row literal."""
    value = f"O'Brien 50%{newline}SET Sample TO 1"
    args = {
        "data_table": {"var": "Customers"},
        "row": {"kind": "row", "cells": [value]},
    }
    request = {
        "separator": "lf",
        "actions": [
            {"action": "variables.add_row_to_data_table", "parameters": args},
            {"action": "set", "variable": "After", "value": 2},
        ],
    }

    SCHEMA.validate(request)
    result = serialize(CATALOG, request)

    assert result.robin is not None
    assert result.logical_count == robin.balanced(robin.actions(result.robin)) == 2
    assert result.dependencies.used == ["Customers"]
    assert result.dependencies.produced == ["Customers", "After"]


@pytest.mark.parametrize(
    ("action", "parameters", "output", "missing"),
    [
        ("modify_data_table_item", {"row_index": 0, "column": 0}, {}, "value"),
        (
            "find_or_replace_in_data_table",
            {"mode": "replace", "text_to_find": "x"},
            {"matches": "Matches"},
            "replacement",
        ),
    ],
)
def test_empty_text_fields_remain_required(
    action: str, parameters: dict[str, object], output: dict[str, str], missing: str
) -> None:
    """Keep omission distinct from explicitly allowed empty literals."""
    result = serialize(
        CATALOG,
        {
            "actions": {
                "action": f"variables.{action}",
                "parameters": {"data_table": {"var": "T"}, **parameters},
                "outputs": output,
            }
        },
    )

    assert result.robin is None
    assert result.diagnostics[0].code == "MISSING_PARAMETER"
    assert result.diagnostics[0].path.endswith("/" + missing)


@pytest.mark.parametrize(
    ("operator", "token", "unary"),
    [
        ("=", "Equal", False),
        ("<>", "NotEqual", False),
        (">", "GreaterThan", False),
        (">=", "GreaterThanOrEqual", False),
        ("<", "LessThan", False),
        ("<=", "LessThanOrEqual", False),
        ("contains", "Contains", False),
        ("not_contains", "NotContains", False),
        ("starts_with", "StartsWith", False),
        ("not_starts_with", "NotStartsWith", False),
        ("ends_with", "EndsWith", False),
        ("not_ends_with", "NotEndsWith", False),
        ("is_empty", "IsEmpty", True),
        ("is_not_empty", "IsNotEmpty", True),
        ("is_blank", "IsBlank", True),
        ("is_not_blank", "IsNotBlank", True),
    ],
)
def test_filter_operator_tokens(operator: str, token: str, unary: bool) -> None:
    """Check the native token and operand slot for each supported operator."""
    rule: dict[str, object] = {"column": "Name", "operator": operator}
    operand = "$''''''"

    if not unary:
        rule["value"] = "sample"
        operand = "$'''sample'''"

    result = serialize(
        CATALOG,
        {
            "actions": {
                "action": "variables.filter_data_table",
                "parameters": {
                    "data_table": {"var": "T"},
                    "filters": {"kind": "table_filters", "rules": [rule]},
                },
                "outputs": {"filtered_data_table": "Matches"},
            }
        },
    )

    assert result.robin == (
        "Variables.FilterDataTable DataTable: T FilterParameters: "
        "{ ^['RULE', 'COLUMN', 'OPERATOR', 'VALUE'], "
        f"[$'''''', $'''Name''', $'''{token}''', {operand}] }}"
        " MatchCase: True FilteredDataTable=> Matches"
    )


@pytest.mark.parametrize("column", [-1, "", 0.5, True])
def test_invalid_column_selector_description(column: int | str | float | bool) -> None:
    """Reject invalid literal selectors consistently in Describe and Serialize."""
    with pytest.raises(QueryError, match="INVALID_INPUT"):
        CATALOG.describe(
            Describe(action="variables.modify_data_table_item", inputs={"column": column})
        )

    result = serialize(
        CATALOG,
        {
            "actions": {
                "action": "variables.modify_data_table_item",
                "parameters": {
                    "data_table": {"var": "T"},
                    "column": column,
                    "row_index": 0,
                    "value": "New",
                },
            }
        },
    )

    assert result.robin is None
    assert result.diagnostics[0].path == "/actions/parameters/column"


def test_action_limit_does_not_apply_to_large_tables() -> None:
    """Reject oversized action lists independently of the row exception."""
    node = {"action": "set", "variable": "N", "value": 1}
    allowed = serialize(CATALOG, {"actions": [node] * authoring.MAX_ACTIONS})
    rejected = serialize(CATALOG, {"actions": [node] * (authoring.MAX_ACTIONS + 1)})

    assert allowed.logical_count == authoring.MAX_ACTIONS
    assert rejected.robin is None
    assert rejected.diagnostics[0].code == "LIMIT_EXCEEDED"


def test_table_structure_is_bounded_before_model_validation() -> None:
    """Reject excessive nested row lists before Pydantic expands shape errors."""
    request = {
        "actions": {
            "action": "variables.create_new_data_table",
            "parameters": {
                "input_table": {
                    "kind": "table",
                    "columns": ["Name"],
                    "rows": [[0]] * 10000,
                },
            },
            "outputs": {"data_table": "T"},
        },
    }

    rejected = serialize(CATALOG, request)

    assert rejected.robin is None
    assert rejected.diagnostics[0].code == "LIMIT_EXCEEDED"


def test_access_preserves_conventional_action_references() -> None:
    """Read a structured value through a preexisting action in closed context."""
    result = serialize(
        CATALOG,
        {
            "actions": {
                "action": "text.trim",
                "parameters": {"text": {"root": "T", "path": [{"var": "I"}, "Amount"]}},
                "outputs": {"result": "Trimmed"},
            },
            "context": {"complete": True, "variables": ["T", "I"]},
        },
    )

    assert result.robin is not None
    assert "T[I]['Amount']" in result.robin
    assert result.dependencies.used == ["T", "I"]


def test_access_cannot_target_a_mutation() -> None:
    """Require a direct variable for a destination reference."""
    result = serialize(
        CATALOG,
        {
            "actions": [
                {"action": "set", "variable": "Index", "value": 1},
                {
                    "action": "variables.clear_data_table",
                    "parameters": {"data_table": {"root": "T", "path": [0]}},
                },
            ]
        },
    )

    assert result.robin is None
    assert result.dependencies.produced == []
    assert result.diagnostics[0].path == "/actions/1/parameters/data_table"


def test_table_output_limit_counts_utf8_bytes() -> None:
    """Apply the existing output budget to supplementary Unicode cells."""
    cell = "😀" * 32768
    node = {
        "action": "variables.create_new_data_table",
        "parameters": {"input_table": {"kind": "table", "columns": ["Text"], "rows": [[cell]] * 4}},
        "outputs": {"data_table": "T"},
    }
    result = serialize(CATALOG, {"actions": node})

    assert result.robin is None
    assert result.diagnostics[0].code == "LIMIT_EXCEEDED"


@pytest.mark.parametrize(
    ("operator", "token"),
    [
        ("=", "Equal"),
        ("<>", "NotEqual"),
        (">", "GreaterThan"),
        (">=", "GreaterThanOrEqual"),
        ("<", "LessThan"),
        ("<=", "LessThanOrEqual"),
    ],
)
def test_join_encodes_both_column_comparisons(operator: str, token: str) -> None:
    """Check ordered rules with literal and dynamic column selectors."""
    request = {
        "actions": {
            "action": "variables.join_data_table",
            "parameters": {
                "first_data_table": {"var": "Customers"},
                "second_data_table": {"var": "Orders"},
                "rules": {
                    "kind": "table_join",
                    "rules": [
                        {"left": 0, "operator": operator, "right": {"var": "OrderKey"}},
                        {"left": "Region", "operator": "=", "right": "Market"},
                    ],
                },
            },
            "outputs": {"joined_data_table": "Joined"},
        }
    }
    SCHEMA.validate(request)
    result = serialize(CATALOG, request)

    assert result.robin == (
        "Variables.JoinDataTable FirstDataTable: Customers SecondDataTable: Orders "
        "JoinOperation: Variables.JoinOperationType.Inner "
        "JoinParameters: { ^['COLUMN 1', 'OPERATOR', 'COLUMN 2'], "
        f"[0, $'''{token}''', OrderKey], [$'''Region''', $'''Equal''', $'''Market'''] }} "
        "JoinedDataTable=> Joined"
    )
    assert result.dependencies.used == ["Customers", "Orders", "OrderKey"]


def test_empty_replacement_does_not_expand_other_variants() -> None:
    """Apply empty replacement support only to the validated signature."""
    result = serialize(
        CATALOG,
        {
            "actions": {
                "action": "variables.find_or_replace_in_data_table",
                "parameters": {
                    "data_table": {"var": "T"},
                    "mode": "replace",
                    "text_to_find": "x",
                    "use_regex": True,
                    "replacement": "",
                },
                "outputs": {"matches": "Matches"},
            }
        },
    )

    assert result.robin is None
    assert result.diagnostics[0].code == "UNSUPPORTED_VALUE"
    assert result.diagnostics[0].path == "/actions/parameters/replacement"
