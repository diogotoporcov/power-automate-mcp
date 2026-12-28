"""Exercise the Classic expression boundary through the public authoring contract."""

import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from power_automate_mcp import authoring as a
from power_automate_mcp.catalog import Catalog, load_catalog
from power_automate_mcp.emission import Emission
from power_automate_mcp.models import Describe
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
SCHEMA = Draft202012Validator(a.Request.model_json_schema())


def _request(value: object) -> dict[str, object]:
    return {"actions": {"action": "set", "variable": "Result", "value": value}}


@pytest.mark.parametrize(
    ("body", "native", "names"),
    [
        ("Price", "Price", ["Price"]),
        (
            "(Price*Quantity)*(1-Discount/100)",
            "(Price * Quantity) * (1 - Discount / 100)",
            ["Price", "Quantity", "Discount"],
        ),
        (
            "Products[Orders[CurrentIndex]['ProductId']]['Price']*Quantity",
            "Products[Orders[CurrentIndex]['ProductId']]['Price'] * Quantity",
            ["Products", "Orders", "CurrentIndex", "Quantity"],
        ),
        (
            "Products[Index][ColumnName]",
            "Products[Index][ColumnName]",
            ["Products", "Index", "ColumnName"],
        ),
        ("Data['A\u00a0B']['👨‍💻']", "Data['A\u00a0B']['👨‍💻']", ["Data"]),
        ("Data['0']['a.b']['[x]']", "Data['0']['a.b']['[x]']", ["Data"]),
        ("Customer.Address.City", "Customer.Address.City", ["Customer"]),
        ("Products[Index+1].Name", "Products[Index + 1].Name", ["Products", "Index"]),
        ("Items[1:2]", "Items[1:2]", ["Items"]),
        ("-Price MOD 3 + .5*1e2", "-Price mod 3 + 0.5 * 100", ["Price"]),
        ("Price>100 and Active=True", "Price > 100 AND Active = True", ["Price", "Active"]),
        ("NOT(Active) or Price!=0", "NOT (Active) OR Price <> 0", ["Active", "Price"]),
        (
            "Contains(Data['Discount%'], 'Name', True)",
            "Contains(Data['Discount%'], 'Name', True)",
            ["Data"],
        ),
        ('"O\'Brien"', r"'O\'Brien'", []),
        (r"Data['O\'Brien']", r"Data['O\'Brien']", ["Data"]),
        ("'10%%' + '%Name%'", "'10%%' + '%Name%'", []),
        ("''", "''", []),
        (r"'C:\\Temp\\'", r"'C:\\Temp\\'", []),
        ("10-3-2", "10 - 3 - 2", []),
        ("IsEmpty(X) OR IsNotEmpty(X)", "IsEmpty(X) OR IsNotEmpty(X)", ["X"]),
    ],
)
def test_expression_forms(body: str, native: str, names: list[str]) -> None:
    """Check both schema branches, native spelling and ordered root reads."""
    for key in ("expr", "expression"):
        for value, expected in (({key: body}, native), ([{key: body}], "$'''%" + native + "%'''")):
            request = _request(value)
            SCHEMA.validate(request)
            result = serialize(CATALOG, request)
            assert result.robin == "SET Result TO " + expected
            assert result.dependencies.used == result.dependencies.variables == names
            assert result.dependencies.unresolved_variables == names
            assert result.dependencies.produced == ["Result"]


@pytest.mark.parametrize(
    "value",
    [
        [],
        [[]],
        [1],
        [True],
        [None],
        {"expr": "A", "expression": "B"},
        {"expression": "A", "other": 1},
        {"expr": "A", "var": "B"},
        {"var": "A", "extra": True},
        {"expr": ["A"]},
        [{}],
        [{"expression": None}],
        [{"expr": ""}],
        [""] * 501,
    ],
)
def test_strict_shape(value: object) -> None:
    """Reject ambiguous objects and bad segments in both public validators."""
    request = _request(value)
    assert not SCHEMA.is_valid(request)

    with pytest.raises(ValidationError):
        a.Request.model_validate(request)

    assert serialize(CATALOG, request).robin is None


@pytest.mark.parametrize(
    "bad",
    [
        "A + * B",
        "A +",
        "A[",
        "A[]",
        "A[B",
        "A..Name",
        "[0]",
        "A(B)",
        "%Price%",
        "A\nWAIT 1",
        "A @@CustomName",
        "'a''b'",
        "'abc\\'",
        "'abc",
        "A # X",
        "1,5",
        "2^3",
        "A == B",
        "A > B > C",
        "1e999999999999999999999",
        "2e-29",
        "2147483648",
        "(" * 17 + "A" + ")" * 17,
        "A+" * 32 + "A",
        "Contains(A,True)",
        "IsEmpty(A,B)",
        "Obj.Null",
        "Null",
        "Unknown(Secret)",
        "Data['a\u2028b']",
        "Data['a\x00b']",
        "A\tB",
        "A + 'B\nEND'",
        "A[1:Secret]",
        "A[0] END",
        "A: Secret",
    ],
)
def test_reject_expression(bad: str) -> None:
    """Keep unsupported syntax atomic and avoid echoing the original operand."""
    result = serialize(CATALOG, _request(["secret", {"expr": bad}]))
    assert result.robin is None
    assert result.dependencies == a.Dependencies()
    assert result.diagnostics[0].path == "/actions/value/1/expr"
    assert "secret" not in result.model_dump_json().lower()


def test_boundaries() -> None:
    """Keep percent runs local to their syntax layer and never split the output action."""
    result = serialize(
        CATALOG,
        _request(
            [
                "%Name%",
                {"expr": "A"},
                {"expr": "B"},
                "%",
                {"expr": r"Name + 'O\'Brien — 10%'"},
                "😀",
            ]
        ),
    )
    assert result.robin == r"SET Result TO $'''%%Name%%%A%%B%%%%Name + 'O\'Brien — 10%'%😀'''"
    assert result.dependencies.used == ["A", "B", "Name"]
    assert result.logical_count == 1

    for width in range(7):
        text = "\\" * width + "'" * width + "\r\nWAIT 2\n" + "%" * width
        left = serialize(CATALOG, _request(text))
        right = serialize(CATALOG, _request([text[:width], text[width:]]))
        assert left == right and left.logical_count == 1


def test_profiles() -> None:
    """Apply import normalization and source restrictions after joining literal runs."""

    def script(**params: object) -> a.Result:
        return serialize(
            CATALOG, {"actions": {"action": "scripting.run_dot_net_script", "parameters": params}}
        )

    a1 = script(imports=["A\r", "\nB\nC"], script=["\t// ", {"expr": "N"}])
    a2 = script(imports="A\nB\nC", script=["\t// ", {"expr": "N"}])
    assert a1 == a2 and a1.robin and "A\r\nB\r\nC" in a1.robin
    assert script(script=[" ", "\t"]).robin is None
    assert script(script="X", description=["Y"]).robin is None
    assert script(script=["a"] * 501).robin is None

    for key in ("expr", "expression"):
        oversized = [{key: " " * 511 + "A"}] * 65
        assert serialize(CATALOG, _request(oversized)).robin is None

    for value in (["a" * 32768, "b"], ["a" * 32768, {"expr": "B"}], ["a\r", {"expr": "B"}], ["\t"]):
        assert serialize(CATALOG, _request(value)).robin is None


def test_context_and_reachability() -> None:
    """Read nested indices before writing the target, including in a closed context."""
    body = "Products[Orders[Result]['ProductId']]['Price'] * Quantity"
    request = _request([{"expression": body}])
    context = {"variables": ["Products", "Quantity"]}
    result = serialize(CATALOG, request | {"context": context})
    assert result.dependencies.used == ["Products", "Orders", "Result", "Quantity"]
    assert result.dependencies.unresolved_variables == ["Orders", "Result"]

    closed = serialize(CATALOG, request | {"context": context | {"complete": True}})
    assert closed.diagnostics[0].code == "UNRESOLVED_REFERENCE"
    assert closed.diagnostics[0].path == "/actions/value/0/expression"

    stop = {
        "action": "flow_control.throw_custom_error",
        "parameters": {"custom_error_code": "X", "custom_error_message": "Y"},
    }
    skipped = serialize(CATALOG, {"actions": [stop, request["actions"]]})
    assert skipped.status == "complete" and not skipped.dependencies.used


def test_profile_lookup() -> None:
    """Allow new catalog IDs to reuse a profile without enabling unrelated fields."""
    pair = CATALOG.authoring("clipboard.set_text")
    assert pair
    definition, _ = pair
    definition = definition.model_copy(update={"id": "wait_demo.compose"})
    policy = Emission(editors={"text": "text"})
    catalog = Catalog([definition], {}, {definition.id: {"default": policy}})
    detail = catalog.describe(Describe(action=definition.id))
    assert detail.authoring["default"].compositions == ["text"]
    assert not detail.authoring["default"].references

    def emit(value: object) -> a.Result:
        return serialize(
            catalog, {"actions": {"action": definition.id, "parameters": {"text": value}}}
        )

    assert emit(["A", {"expr": "B"}]).robin == "Clipboard.SetText Text: $'''A%B%'''"
    assert emit({"var": "B"}).robin is None
    assert emit([""]).robin is None

    for bad in (
        Emission(editors={"other": "text"}),
        Emission(editors={"text": "text"}, fixed={"text": "X"}),
    ):
        with pytest.raises(ValueError):
            bad.checked(definition, "default")


def test_identity_and_selection() -> None:
    """Keep identifiers and selectors distinct from text editors."""
    for value in (["X"], {"expr": "X"}):
        for action, params in [
            ("variables.increase_variable", {"value": value, "increment_value": 1}),
            ("database.execute_sql_statement", {"connection": value, "statement": "SELECT 1"}),
            ("text.replace", {"use_regex": value}),
        ]:
            result = serialize(CATALOG, {"actions": {"action": action, "parameters": params}})
            assert result.robin is None


@pytest.mark.parametrize(
    "name",
    [
        "Label",
        "mod",
        "Mod",
        "Null",
        "Input",
        "input",
        "INPUT",
        "From",
        "To",
        "Output",
        "output",
        "OUTPUT",
    ],
)
def test_reserved_names(name: str) -> None:
    """Reject bare reserved names consistently while allowing quoted keys."""
    for value in (
        {"var": name},
        {"expr": name + " + 1"},
        {"expr": "Obj." + name},
    ):
        assert serialize(CATALOG, _request(value)).robin is None

    assert serialize(CATALOG, _request({"expr": f"Obj['{name}']"})).dependencies.used == ["Obj"]
    assert (
        serialize(CATALOG, {"actions": {"action": "set", "variable": name, "value": 1}}).robin
        is None
    )


def test_grouping_and_locations() -> None:
    """Bind predicate operands before combining them with the outer comparison."""
    condition = {"left": {"expr": "A OR B"}, "operator": "=", "right": {"expression": "C > D"}}
    branch = {"action": "if", "condition": condition, "then": [_request("x")["actions"]]}
    result = serialize(CATALOG, {"actions": branch})
    assert result.robin and result.robin.startswith("IF (A OR B) = (C > D) THEN")

    bad = serialize(CATALOG, _request(["a", "", "\tbad"]))
    assert bad.diagnostics[0].path == "/actions/value/2"


def test_reverse_expression_notice() -> None:
    """Warn for supplementary characters in quoted operands as well as literal text."""
    for key in ("expr", "expression"):
        for value in ({key: "'😀'"}, [{key: "'😀'"}]):
            node = {
                "action": "text.reverse",
                "parameters": {"text": value},
                "outputs": {"result": "Result"},
            }
            result = serialize(CATALOG, {"actions": node})
            assert result.warnings[0].code == "REVERSE_SUPPLEMENTARY_UNICODE"


def test_catalog_input_shapes() -> None:
    """Validate compact editor inputs at both the schema and serialization boundaries."""
    for bad in (
        {"expr": "A", "extra": True},
        ["A", ["B"]],
        ["A", {"expression": 1}],
        [{"expr": "A", "expression": "A"}],
    ):
        node = {"action": "clipboard.set_text", "parameters": {"text": bad}}
        request = {"actions": node}
        assert not SCHEMA.is_valid(request)
        assert serialize(CATALOG, request).robin is None

        with pytest.raises(ValidationError):
            a.Request.model_validate(request)


@pytest.mark.parametrize("choice", [{"var": "X"}, {"expr": "X"}, [{"expr": "X"}]])
def test_selector_diagnostic(choice: object) -> None:
    """Identify a nonliteral selector before matching variants."""
    node = {"action": "text.convert_date_time_to_text", "parameters": {"variant": choice}}
    result = serialize(CATALOG, {"actions": node})
    assert result.diagnostics[0].code == "INVALID_TYPE"
    assert result.diagnostics[0].path == "/actions/parameters/variant"


def test_read_only_parameter() -> None:
    """Keep dynamic integer reads distinct from editor and identity arguments."""
    action = "database.execute_sql_statement"
    detail = CATALOG.describe(Describe(action=action))
    inputs = detail.authoring["connection"]
    assert "timeout" in inputs.access_only
    assert "timeout" not in inputs.compositions
    assert "connection" not in inputs.access_only

    def query(timeout: object) -> a.Result:
        params = {"connection": {"var": "Db"}, "statement": "SELECT 1", "timeout": timeout}
        return serialize(CATALOG, {"actions": {"action": action, "parameters": params}})

    for key in ("expr", "expression"):
        result = query({key: "Options[Indexes[I]]['Seconds']"})
        assert result.robin and "Timeout: Options[Indexes[I]]['Seconds']" in result.robin
        assert result.dependencies.used == ["Db", "Options", "Indexes", "I"]
        assert query({key: "(Config.Timeout)"}).dependencies.used == ["Db", "Config"]

    for bad in ({"expr": "Timeout"}, {"expr": "Config.Timeout + 1"}, [{"expr": "Config.Timeout"}]):
        assert query(bad).robin is None


def test_guide() -> None:
    """Validate the guide's input and output pairs through the same schema and emitter."""
    text = Path("docs/expressions.md").read_text(encoding="utf8")

    for raw, expected in re.findall(r"```json\n(.*?)\n```\s+```text\n(.*?)\n```", text, re.S):
        request = json.loads(raw)
        SCHEMA.validate(request)
        robin = serialize(CATALOG, request).robin
        assert robin and robin.replace("\r\n", "\n") == expected
