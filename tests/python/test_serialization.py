"""Exercise standalone classic Robin authoring with synthetic, redistributable examples."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import TypeAdapter

from power_automate_mcp import authoring as a
from power_automate_mcp import editing, robin
from power_automate_mcp.catalog import Catalog, load_catalog
from power_automate_mcp.emission import Emission
from power_automate_mcp.models import ActionDefinition
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
WAIT = {"action": "wait", "seconds": 1}
SET = {"action": "set", "variable": "Total", "value": 0}
REPLACE: dict[str, Any] = {
    "action": "text.replace",
    "parameters": {"text": "Ab", "find": "b", "replacement": "c"},
    "outputs": {"result": "NewText"},
}


def _ok(actions: object, **options: object) -> a.Result:
    raw = {"actions": actions, **options}
    result = serialize(CATALOG, raw)
    assert result.status == "complete" and not result.diagnostics
    assert result == serialize(CATALOG, raw)
    assert (
        result.robin and TypeAdapter(editing.Source).validate_python(result.robin) == result.robin
    )
    assert robin.balanced(robin.actions(result.robin)) == result.logical_count

    return result


@pytest.mark.parametrize(
    ("value", "token"),
    [
        ("0012", "$'''0012'''"),
        (12, "12"),
        (-3, "-3"),
        (0, "0"),
        ("", "$''''''"),
        (True, "True"),
        (False, "False"),
        ("False", "$'''False'''"),
        ("Cliente", "$'''Cliente'''"),
        ({"var": "Cliente"}, "Cliente"),
        ("João 雪 🙂  ", "$'''João 雪 🙂  '''"),
        ("a'b\"c\\d%", "$'''a\\'b\\\"c\\\\d%%'''"),
        ("%A%\\n", "$'''%%A%%\\\\n'''"),
        ("'''\nEND\r\nWAIT 1", "$'''\\'\\'\\'\nEND\r\nWAIT 1'''"),
        ({"expr": "Price* Units +2 / Count-1"}, "Price * Units + 2 / Count - 1"),
    ],
)
def test_set(value: object, token: str) -> None:
    """Preserve JSON types and significant content inside one lexical unit."""
    result = _ok(SET | {"value": value})
    assert result.robin == "SET Total TO " + token
    assert result.action_count == result.logical_count == 1


def test_batch() -> None:
    """Track reads and writes in order, including self references."""
    batch = [
        SET | {"variable": "Price", "value": 100},
        SET | {"variable": "Units", "value": 3},
        SET | {"value": {"expr": "Price * Units"}},
        WAIT,
    ]
    result = _ok(batch)
    assert (
        result.robin == "SET Price TO 100\r\nSET Units TO 3\r\nSET Total TO Price * Units\r\nWAIT 1"
    )
    assert result.dependencies.used == ["Price", "Units"]
    assert result.dependencies.produced == ["Price", "Units", "Total"]
    assert not result.dependencies.variables

    external = _ok(
        [
            SET | {"value": {"expr": "Total + Other"}},
            {"action": "run_subflow", "subflow": "RunTask"},
        ],
        context={"variables": ["Total"]},
    )
    assert external.dependencies.variables == ["Total", "Other"]
    assert external.dependencies.unresolved_variables == ["Other"]
    assert (
        external.dependencies.subflows == external.dependencies.unresolved_subflows == ["RunTask"]
    )
    assert external.robin == "SET Total TO Total + Other\r\nCALL RunTask"


def test_nested() -> None:
    """Check nested regions, branches, scopes and the two kinds of loop."""
    condition = {"left": {"var": "Age"}, "operator": ">=", "right": 18}
    branch = {"condition": condition, "then": [SET]}
    decision = {"action": "if", **branch, "else_if": [branch, branch], "else": [SET]}
    loop = {"action": "loop", "index": "Index", "from": 1, "to": 2, "step": 1, "body": [decision]}
    each = {"action": "for_each", "item": "Item", "values": [1, 2], "body": [loop]}
    region = {"action": "region", "name": "Etapa", "body": [each]}
    raw = {"actions": {"action": "region", "name": "Início", "body": [region]}, "separator": "lf"}
    Draft202012Validator(a.Request.model_json_schema()).validate(raw)
    result = _ok(**raw)
    assert result.robin == (
        "**REGION Início\n**REGION Etapa\nLOOP FOREACH Item IN [1, 2]\n"
        "    LOOP Index FROM 1 TO 2 STEP 1\n"
        "        IF Age >= 18 THEN\n            SET Total TO 0\n"
        "        ELSE IF Age >= 18 THEN\n            SET Total TO 0\n"
        "        ELSE IF Age >= 18 THEN\n            SET Total TO 0\n"
        "        ELSE\n            SET Total TO 0\n        END\n"
        "    END\nEND\n**ENDREGION\n**ENDREGION"
    )
    assert (result.action_count, result.logical_count, result.line_count) == (9, 17, 17)
    assert result.dependencies.variables == ["Age"]

    use = SET | {"value": {"var": "Total"}}
    assert _ok([decision, use]).dependencies.variables == ["Age"]
    assert _ok([loop, use]).dependencies.variables == ["Age", "Total"]
    assert _ok([{"action": "if", **branch}, use]).dependencies.variables == ["Age", "Total"]
    assert _ok(each | {"values": {"var": "Rows"}}).dependencies.variables == ["Rows", "Age"]


def test_directives() -> None:
    """Keep handlers and occurrence properties attached to one margin each."""
    node = SET | {"metadata": {"logging": False, "name": "O'Neil", "note": "a\r\nb"}}
    result = _ok(
        [
            node,
            SET | {"metadata": {"enabled": False}},
            {"action": "block", "name": "Handle", "handler": "throw_error", "body": [WAIT]},
        ]
    )
    assert result.robin == (
        "@@EnableLogging: 'False'\r\n@@CustomName: 'O\\'Neil'\r\n@@CustomNote: 'a\\\\r\\\\nb'\r\n"
        "SET Total TO 0\r\nDISABLE SET Total TO 0\r\nBLOCK Handle\r\nON BLOCK ERROR\r\n"
        "    THROW ERROR\r\nEND\r\n    WAIT 1\r\nEND"
    )
    assert (result.action_count, result.logical_count, result.line_count) == (4, 5, 11)
    meta, body = robin.metadata(robin.actions(result.robin)[0])
    assert meta == {"@@EnableLogging": "False", "@@CustomName": "O'Neil", "@@CustomNote": "a\nb"}
    assert body == "SET Total TO 0"

    disabled = _ok(SET | {"metadata": {"enabled": False}})
    assert not disabled.dependencies.produced


@pytest.mark.parametrize("separator", ["lf", "crlf"])
def test_multiline_note_matches_designer_copy(separator: str) -> None:
    """Paste confirmation compares the directive with the Designer's escaped copy."""
    node = SET | {"metadata": {"note": "One\nTwo\r\nThree"}}
    result = _ok(node, separator=separator)

    expected = r"@@CustomNote: 'One\\r\\nTwo\\r\\nThree'"
    newline = "\n" if separator == "lf" else "\r\n"
    assert result.robin == expected + newline + "SET Total TO 0"
    assert (result.logical_count, result.line_count) == (1, 2)

    attrs, _ = robin.metadata(robin.actions(result.robin)[0])
    assert attrs["@@CustomNote"] == "One\nTwo\nThree"


def test_comments_and_wait() -> None:
    """Preserve internal line endings, spaces and decimal waits."""
    result = _ok(
        [
            {"action": "comment", "text": " hello  "},
            {"action": "comment", "text": "one\n two\r\nthree"},
            WAIT | {"seconds": 0.3},
        ]
    )
    assert result.robin == "#  hello  \r\n/# one\n two\r\nthree#/\r\nWAIT 0.3"
    assert (result.action_count, result.logical_count, result.line_count) == (3, 3, 5)


@pytest.mark.parametrize("text", ["Alpha\nBeta", "Alpha\r\nBeta", " Alpha\nBeta  "])
def test_multiline_comment_preserves_form_text(text: str) -> None:
    """The Designer includes every space before the closing delimiter in the field."""
    result = _ok({"action": "comment", "text": text})

    assert result.robin == f"/# {text}#/"


def test_replace() -> None:
    """Exercise both orders with original synthetic text and named output."""
    literal = _ok(REPLACE)
    assert literal.robin == (
        "Text.Replace.ReplaceText Text: $'''Ab''' TextToFind: $'''b''' IgnoreCase: False "
        "ReplaceWith: $'''c''' ActivateEscapeSequences: False "
        "ComparisonType: Text.TextComparisonType.CultureSensitive Result=> NewText"
    )
    params = {**REPLACE["parameters"], "use_regex": False, "comparison_type": "culture_sensitive"}
    assert _ok(REPLACE | {"parameters": params}) == literal

    params = {
        "text": {"var": "SourceText"},
        "find": r"\d+",
        "replacement": r"$1\n",
        "use_regex": True,
        "ignore_case": True,
        "escape_sequences": True,
    }
    result = _ok(REPLACE | {"parameters": params})
    assert result.robin == (
        "Text.Replace.ReplaceTextWithRegex Text: SourceText TextToFind: $'''\\\\d+''' "
        "ReplaceWith: $'''$1\\\\n''' IgnoreCase: True ActivateEscapeSequences: True "
        "Result=> NewText"
    )
    assert result.dependencies.variables == ["SourceText"]
    assert result.dependencies.produced == ["NewText"]
    assert _ok(REPLACE | {"parameters": dict(reversed(list(params.items())))}) == result

    alternate = (
        "Text.Replace.ReplaceTextWithRegex Text: SourceText TextToFind: $'''\\\\d+''' "
        "IgnoreCase: True ReplaceWith: $'''$1\\\\n''' ActivateEscapeSequences: True "
        "Result=> NewText"
    )
    assert robin.actions(alternate) == [alternate]
    assert robin.signature(alternate) == robin.signature(result.robin)


@pytest.mark.parametrize("ignore", [True, False])
@pytest.mark.parametrize("escapes", [True, False])
@pytest.mark.parametrize("comparison", ["ordinal", "culture_sensitive"])
def test_literal_replace_switches(ignore: bool, escapes: bool, comparison: str) -> None:
    """Keep comparison and escape processing independent of case folding."""
    params = {
        "text": "Aa.a",
        "find": "a",
        "replacement": r"\n\t",
        "ignore_case": ignore,
        "escape_sequences": escapes,
        "comparison_type": comparison,
    }
    token = "Ordinal" if comparison == "ordinal" else "CultureSensitive"
    result = _ok(REPLACE | {"parameters": params})

    assert result.robin == (
        "Text.Replace.ReplaceText Text: $'''Aa.a''' TextToFind: $'''a''' "
        f"IgnoreCase: {ignore} ReplaceWith: $'''\\\\n\\\\t''' ActivateEscapeSequences: {escapes} "
        f"ComparisonType: Text.TextComparisonType.{token} Result=> NewText"
    )


@pytest.mark.parametrize("regex", [False, True])
def test_replace_variable_dependencies(regex: bool) -> None:
    """Resolve all text arguments without assuming the contents of a variable."""
    params = {
        "text": {"var": "SourceText"},
        "find": {"var": "Needle"},
        "replacement": {"var": "Substitute"},
        "use_regex": regex,
    }
    node = REPLACE | {"parameters": params}
    names = ["SourceText", "Needle", "Substitute"]
    partial = _ok(node, context={"variables": names[:1]})

    assert partial.dependencies.variables == names
    assert partial.dependencies.unresolved_variables == names[1:]
    assert partial.robin and "Text: SourceText TextToFind: Needle " in partial.robin
    assert "ReplaceWith: Substitute " in partial.robin

    for i in range(len(names)):
        context = {"variables": names[:i], "complete": True}
        invalid = serialize(CATALOG, {"actions": node, "context": context})
        assert invalid.robin is None
        assert invalid.diagnostics[0].code == "UNRESOLVED_REFERENCE"

    declared = _ok(node, context={"variables": names, "complete": True})
    assert not declared.dependencies.unresolved_variables

    empty = {"action": "set", "variable": "Substitute", "value": ""}
    local = _ok([empty, node], context={"variables": names[:2], "complete": True})
    assert local.dependencies.variables == names[:2]


def _demo() -> ActionDefinition:
    return ActionDefinition.model_validate(
        {
            "id": "demo.convert",
            "automation_id": "Demo.Convert",
            "description": "Synthetic.",
            "references": [
                {
                    "title": "Demo — Conversion",
                    "description": "Reference for the synthetic Convert action.",
                    "url": "https://example.org/convert",
                }
            ],
            "parameters": {
                "mode": {"kind": "boolean", "description": "Select."},
                "input": {"kind": "text", "native_name": "Input", "description": "Source."},
                "trim": {"kind": "boolean", "native_name": "Trim", "description": "Trim."},
            },
            "outputs": {},
            "variants": {
                "first": {
                    "signature": "Demo.Convert.Basic",
                    "when": {"mode": False},
                    "parameter_order": ["trim", "input"],
                    "outputs": [],
                },
                "second": {
                    "signature": "Demo.Convert.Other",
                    "when": {"mode": True},
                    "parameter_order": ["input", "trim"],
                    "outputs": [],
                },
            },
        }
    )


def test_extension() -> None:
    """Add a conventional action through data alone, leaving one variant query-only."""
    definition = _demo()
    policy = Emission(optional=["trim"])
    catalog = Catalog([definition], {}, {"demo.convert": {"first": policy}})

    def run(target: Catalog, **params: object) -> a.Result:
        return serialize(target, {"actions": {"action": "demo.convert", "parameters": params}})

    assert run(catalog, mode=False, input="ok").robin == "Demo.Convert.Basic Input: $'''ok'''"
    assert run(catalog, mode=False, input="").diagnostics[0].code == "UNSUPPORTED_VALUE"
    assert run(catalog, mode=False, input={"var": "X"}).diagnostics[0].code == "INVALID_REFERENCE"
    assert (
        run(catalog, mode=False, input="ok", trim=False).robin
        == "Demo.Convert.Basic Trim: False Input: $'''ok'''"
    )
    assert run(catalog, input="ok").diagnostics[0].code == "AMBIGUOUS_VARIANT"
    assert run(catalog, input="ok", mode=True).diagnostics[0].code == "UNSUPPORTED_VARIANT"
    assert run(Catalog([definition], {})).diagnostics[0].code == "UNSUPPORTED_ACTION"

    for bad in (
        Emission(order=["input"]),
        Emission(references=["trim"]),
        Emission(optional=["missing"]),
        Emission(fixed={"trim": "yes"}),
    ):
        with pytest.raises(ValueError):
            Catalog([definition], {}, {"demo.convert": {"first": bad}})


@pytest.mark.parametrize(
    ("changes", "code", "field"),
    [
        (
            {"use_regex": True, "comparison_type": "ordinal"},
            "INACTIVE_PARAMETER",
            "comparison_type",
        ),
        ({"comparison_type": "other"}, "INVALID_ENUM", "comparison_type"),
        ({"ignore_case": "False"}, "INVALID_TYPE", "ignore_case"),
        ({"text": ""}, "UNSUPPORTED_VALUE", "text"),
        ({"find": ""}, "UNSUPPORTED_VALUE", "find"),
        ({"use_regex": True, "replacement": ""}, "UNSUPPORTED_VALUE", "replacement"),
        ({"replacement": ""}, "UNSUPPORTED_VALUE", "replacement"),
        ({"text": None}, "INVALID_VALUE", "text"),
    ],
)
def test_parameters(changes: dict[str, object], code: str, field: str) -> None:
    """Localize field failures without silently dropping incompatible options."""
    node = REPLACE | {"parameters": {**REPLACE["parameters"], **changes}}
    result = serialize(CATALOG, {"actions": [WAIT, node]})
    assert result.robin is None
    assert result.diagnostics[0].path == "/actions/1/parameters/" + field
    assert result.diagnostics[0].code == code


@pytest.mark.parametrize(
    "node",
    [
        {},
        {"action": "unknown"},
        {"action": "end"},
        WAIT | {"seconds": True},
        WAIT | {"seconds": 0},
        WAIT | {"seconds": "5"},
        WAIT | {"seconds": 1e-7},
        WAIT | {"metadata": {"enabled": False}},
        SET | {"value": None},
        SET | {"value": []},
        SET | {"value": {}},
        SET | {"value": 1e-50},
        SET | {"value": {"var": "X", "expr": "1"}},
        SET | {"variable": "X\nEND"},
        SET | {"value": {"var": "true"}},
        SET | {"value": {"expr": "A + 1\nWAIT 1"}},
        SET | {"value": {"expr": "A # comment"}},
        SET | {"value": {"expr": "A @@CustomName"}},
        SET | {"value": {"expr": "A +"}},
        SET | {"value": {"expr": "A + END WAIT 1"}},
        SET | {"value": {"expr": "A ** B"}},
        SET | {"value": {"expr": "(A + B"}},
        SET | {"value": {"expr": "A /# B #/"}},
        SET | {"value": {"expr": "1" * 100}},
        SET | {"value": "a\x00"},
        SET | {"value": "a\rb"},
        SET | {"value": "a\u2028END"},
        SET | {"metadata": {"logging": True}},
        SET | {"metadata": {"note": None}},
        SET | {"metadata": {"enabled": False, "logging": False}},
        SET | {"metadata": {"name": "A\nEND"}},
        SET | {"metadata": {"note": "A\\B"}},
        {"action": "comment", "text": "#/ WAIT 5"},
        {"action": "comment", "text": "[ControlRepository][PowerAutomateDesktop]"},
        SET | {"metadata": {"note": "don't"}},
        {"action": "comment", "text": "a\n/# a"},
        {"action": "region", "name": "A\nEND", "body": [WAIT]},
        {"action": "region", "name": "Empty", "body": []},
        {"action": "if", "condition": {"left": 1, "operator": "==", "right": 1}, "then": [WAIT]},
        {"action": "loop", "index": "I", "from": 2, "to": 1, "step": 1, "body": [WAIT]},
        {"action": "for_each", "item": "I", "values": [True], "body": [WAIT]},
        {"action": "block", "handler": "throw", "name": "A", "body": [WAIT]},
        {"action": "run_subflow", "subflow": "Missing"},
        SET | {"value": {"var": "Missing"}},
        REPLACE | {"outputs": {}},
        REPLACE | {"outputs": {"secret_marker": "Name"}},
        REPLACE | {"parameters": {"secret_marker": "X"}},
        REPLACE | {"parameters": {}},
        SET | {"secret_marker": "secret_marker"},
    ],
)
def test_atomic_failure(node: dict[str, object]) -> None:
    """Do not disclose source, unknown keys or partial bindings on failure."""
    secret = SET | {"value": "secret_marker"}
    result = serialize(CATALOG, {"actions": [secret, node], "context": {"complete": True}})
    assert result.status == "invalid" and result.robin is None
    assert len(result.diagnostics) == 1 and result.diagnostics[0].path.startswith("/actions/1")
    assert "secret_marker" not in result.model_dump_json()
    assert result.action_count == 0 and not result.dependencies.produced


def test_limits() -> None:
    """Bound aggregate size, counts, nesting, expressions and strings."""
    assert _ok([WAIT] * 100).logical_count == 100
    node: dict[str, Any] = WAIT.copy()

    for _ in range(a.MAX_DEPTH - 1):
        node = {"action": "region", "name": "R", "body": [node]}

    assert _ok(node).action_count == a.MAX_DEPTH

    for invalid in (
        [WAIT] * 501,
        {"action": "region", "name": "R", "body": [node]},
        SET | {"value": "a" * 32769},
        SET | {"value": {"expr": "1+" * 32 + "1"}},
        [SET | {"value": "🙂" * 32768}] * 5,
    ):
        result = serialize(CATALOG, {"actions": invalid})
        assert result.robin is None and result.diagnostics[0].code == "LIMIT_EXCEEDED"


def test_guide() -> None:
    """Validate every documented request and its adjacent output example."""
    guide = Path(__file__).resolve().parents[2] / "docs/serialization.md"
    examples = re.findall(
        r"^```(json|text)\n(.*?)\n```", guide.read_text(encoding="utf8"), re.M | re.S
    )
    schema = Draft202012Validator(a.Request.model_json_schema())
    count = 0

    for index, (language, example) in enumerate(examples):
        if language != "json":
            continue

        raw = json.loads(example)

        if "actions" not in raw:
            continue

        count += 1
        schema.validate(raw)
        result = _ok(**raw)
        kind, expected = examples[index + 1]

        if kind == "text":
            assert result.robin and result.robin.replace("\r\n", "\n") == expected

        elif "status" in json.loads(expected):
            assert result.model_dump() == json.loads(expected)

    assert count, "No documented serialization requests were checked"


def test_closed_context() -> None:
    """Resolve existing names without silently promoting conditional assignments."""
    call = {"action": "run_subflow", "subflow": "Compute"}
    node = SET | {"value": {"expr": "Existing * 10"}}
    context = {"variables": ["Existing"], "subflows": ["Compute"], "complete": True}
    result = _ok([node, call], context=context)
    assert result.dependencies.variables == ["Existing"]
    assert result.dependencies.subflows == ["Compute"]
    assert not result.dependencies.unresolved_variables
    assert not result.dependencies.unresolved_subflows

    bad = {
        "actions": [WAIT, {"action": "region", "name": "R", "body": [node]}],
        "context": {"complete": True},
    }
    issue = serialize(CATALOG, bad).diagnostics[0]
    assert issue.code == "UNRESOLVED_REFERENCE"
    assert issue.path == "/actions/1/body/0/value/expr"


def test_policy_integrity() -> None:
    """Reject bad opt-ins and native tokens before exposing a catalog."""
    pair = CATALOG.authoring("text.replace")
    assert pair
    definition, policies = pair

    for policy in (
        Emission(),
        Emission(order=["text"]),
        Emission(enums={"comparison_type": {"invalid": "Demo.Invalid"}}),
        Emission(enums={"comparison_type": {"ordinal": "Demo.Bad\nEND"}}),
    ):
        with pytest.raises(ValueError):
            Catalog([definition], {}, {"text.replace": {"literal": policy}})

    with pytest.raises(ValueError):
        Catalog([], {}, {"text.replace": policies})

    policies.clear()
    definition.parameters.clear()
    assert _ok(REPLACE).dependencies.produced == ["NewText"]


def test_partial_catalog() -> None:
    """Refuse missing selectors and unsupported configurations in a partial namespace."""
    action = _demo()
    del action.variants["second"]
    catalog = Catalog([action], {}, {action.id: {"first": Emission()}})
    node = {"action": action.id}
    missing = serialize(catalog, {"actions": node})
    assert missing.diagnostics[0].path == "/actions/parameters/mode"
    assert missing.diagnostics[0].code == "MISSING_PARAMETER"

    unavailable = serialize(catalog, {"actions": node | {"parameters": {"mode": True}}})
    assert unavailable.diagnostics[0].code == "NO_VARIANT"


def test_boundary_disagreement(monkeypatch: pytest.MonkeyPatch) -> None:
    """Discard a complete batch if the independent reader sees another position."""
    monkeypatch.setattr(robin, "actions", lambda _: ["WAIT 1", "WAIT 2"])
    result = serialize(CATALOG, {"actions": WAIT})
    assert result.robin is None
    assert result.diagnostics[0].code == "INVALID_STRUCTURE"


def test_budget_guards() -> None:
    """Bound wide structures, total text and independent names before response growth."""
    reads = [SET | {"value": {"expr": f"Left{i} + Right{i}"}} for i in range(251)]

    for raw in (
        {"actions": reads},
        {"actions": [{str(i): i for i in range(65)}]},
        {"actions": ["a" * 32768] * 33},
        {"actions": [[0] * 500] * 41},
    ):
        result = serialize(CATALOG, raw)
        assert result.robin is None and result.diagnostics[0].code == "LIMIT_EXCEEDED"
