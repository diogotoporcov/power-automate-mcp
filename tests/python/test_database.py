"""Check Database authoring against sanitized Designer copies without a provider."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp.authoring import Request
from power_automate_mcp.catalog import QueryError, load_catalog
from power_automate_mcp.models import Describe, Search, Values
from power_automate_mcp.serialization import serialize

ROOT = Path(__file__).parents[2]
CASES = json.loads((ROOT / "tests/fixtures/database.json").read_bytes())
CATALOG = load_catalog()
SCHEMA = Draft202012Validator(Request.model_json_schema())
EXECUTE = "database.execute_sql_statement"


@pytest.mark.parametrize("case", CASES)
def test_native_copy(case: dict[str, Any]) -> None:
    """Compare each signature with a native copy and resolve it through search."""
    request = case["request"]
    SCHEMA.validate(request)
    result = serialize(CATALOG, request)

    assert result.robin == case["robin"]
    assert result.logical_count == 1

    signature = case["robin"].split()[0]
    match = CATALOG.search(Search(query=signature)).matches[0]
    assert match.id == request["actions"]["action"]


def test_connection_lifetime() -> None:
    """Track the handle across the complete action sequence."""
    actions = [CASES[i]["request"]["actions"] for i in (0, 6, 7)]
    result = serialize(CATALOG, {"actions": actions})

    assert result.dependencies.produced == ["SQLConnection", "QueryResult"]
    assert result.dependencies.used == ["SQLConnection"]
    assert not result.dependencies.unresolved_variables


@pytest.mark.parametrize("timeout", [0, 2**31 - 1])
def test_batch_without_output(timeout: int) -> None:
    """Keep client-specific syntax intact and count a batch as one action."""
    sql = "SELECT 1;\r\nGO\r\nDELIMITER //\nBEGIN\n\tSELECT 2;\nEND;\n/"
    params = {"connection": {"var": "Db"}, "statement": sql, "timeout": timeout}
    result = serialize(CATALOG, {"actions": {"action": EXECUTE, "parameters": params}})

    assert result.robin == (
        f"Database.ExecuteSqlStatement.Execute Connection: Db Statement: $'''{sql}'''"
        f" Timeout: {timeout}"
    )
    assert result.action_count == result.logical_count == 1
    assert result.line_count == sql.count("\n") + 1
    assert result.dependencies.used == ["Db"]
    assert not result.dependencies.produced


def test_sql_names_are_local_to_the_statement() -> None:
    """Track flow references independently of SQL variables and literal percent signs."""
    statement = {
        "kind": "interpolated",
        "parts": [
            "DECLARE @n int = ",
            {"var": "Amount"},
            "; SELECT @n % 4 AS n WHERE 'abc' LIKE '%b%';",
        ],
    }
    parameters = {"connection": {"var": "Db"}, "statement": statement}
    action = {"action": EXECUTE, "parameters": parameters, "outputs": {"result": "Rows"}}
    context = {"complete": True, "variables": ["Db", "Amount"]}
    result = serialize(CATALOG, {"actions": action, "context": context})

    assert result.dependencies.used == ["Db", "Amount"]
    assert result.dependencies.produced == ["Rows"]
    assert result.robin and "@n int = %Amount%; SELECT @n %% 4" in result.robin
    assert "%%b%%" in result.robin

    missing = serialize(CATALOG, {"actions": action, "context": context | {"variables": ["Db"]}})
    assert missing.robin is None
    assert missing.diagnostics[0].code == "UNRESOLVED_REFERENCE"


def test_statement_reference() -> None:
    """Pass an entire command by reference without embedding a literal."""
    params = {"connection": {"var": "Db"}, "statement": {"var": "Batch"}}
    result = serialize(CATALOG, {"actions": {"action": EXECUTE, "parameters": params}})

    assert result.robin == (
        "Database.ExecuteSqlStatement.Execute Connection: Db Statement: Batch Timeout: 30"
    )
    assert result.dependencies.used == ["Db", "Batch"]


def test_provider_selection() -> None:
    """Limit the active fields to the selected provider."""
    choices: Values = {"get_connection_by": "connection_string", "connection_type": "oracle"}
    detail = CATALOG.describe(Describe(action=EXECUTE, inputs=choices))

    assert list(detail.variants) == ["oracle"]
    assert "provider_library_path" in detail.parameters
    assert "connection" not in detail.parameters
    assert detail.outputs["result"].data_type == "data_table"
    assert str(detail.references[0].url).endswith("#executesqlstatement")

    with pytest.raises(QueryError, match="INACTIVE_INPUT"):
        CATALOG.describe(
            Describe(action=EXECUTE, inputs=choices | {"get_connection_by": "connection"})
        )


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_interpolation(newline: str) -> None:
    """Escape literal SQL independently of explicit variable segments."""
    parameters = {
        "get_connection_by": "connection_string",
        "connection_type": "oracle",
        "provider_library_path": {"var": "Library"},
        "connection_string": {"kind": "interpolated", "parts": ["Data Source=", {"var": "Host"}]},
        "statement": {
            "kind": "interpolated",
            "parts": [
                "-- 50%" + newline + "\tSELECT ",
                {"var": "Column"},
                " FROM t WHERE x LIKE '%a%'",
            ],
        },
        "timeout": {"var": "Seconds"},
    }
    result = serialize(CATALOG, {"actions": {"action": EXECUTE, "parameters": parameters}})

    assert result.robin == (
        "Database.ExecuteSqlStatement.ConnectAndExecuteOracle "
        "ConnectionString: $'''Data Source=%Host%''' ProviderLibraryPath: Library "
        f"Statement: $'''-- 50%%{newline}\tSELECT %Column% FROM t WHERE x LIKE "
        "\\'%%a%%\\'''' Timeout: Seconds"
    )
    assert result.dependencies.unresolved_variables == ["Host", "Library", "Column", "Seconds"]


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"connection": "Db"}, "INVALID_TYPE"),
        ({"timeout": -1}, "INVALID_RANGE"),
        ({"timeout": True}, "INVALID_TYPE"),
        ({"statement": ""}, "UNSUPPORTED_VALUE"),
        ({"statement": {"kind": "interpolated", "parts": [""]}}, "UNSUPPORTED_VALUE"),
        ({"statement": "a\rb"}, "INVALID_CHARACTER"),
        ({"connection_string": "private"}, "INACTIVE_PARAMETER"),
        ({"provider_library_path": "private"}, "INACTIVE_PARAMETER"),
        ({"connection_type": "oracle"}, "INACTIVE_PARAMETER"),
    ],
)
def test_invalid_statement(fields: dict[str, object], code: str) -> None:
    """Reject incompatible fields without reflecting connection details."""
    parameters = {"connection": {"var": "Db"}, "statement": "SELECT 1", **fields}
    result = serialize(CATALOG, {"actions": {"action": EXECUTE, "parameters": parameters}})

    assert result.robin is None
    assert result.diagnostics[0].code == code
    assert "private" not in result.model_dump_json()


def test_missing_library() -> None:
    """Require a provider file for Oracle."""
    params = {"connection_type": "oracle", "connection_string": {"var": "Settings"}}
    result = serialize(CATALOG, {"actions": {"action": "database.connect", "parameters": params}})

    assert result.diagnostics[0].code == "MISSING_PARAMETER"
    assert result.diagnostics[0].path.endswith("/provider_library_path")


def test_database_examples() -> None:
    """Validate the guide against the public schema and the offline serializer."""
    guide = (ROOT / "docs/database.md").read_text(encoding="utf-8")
    examples = re.findall(r"^```json\n(.*?)\n```", guide, re.M | re.S)
    assert examples

    for example in examples:
        request = json.loads(example)
        SCHEMA.validate(request)
        assert serialize(CATALOG, request).status == "complete"
