"""Exercise classic Text actions against synthetic Designer readbacks."""

import json
from pathlib import Path
from typing import Any

import pytest

from power_automate_mcp.catalog import Catalog, QueryError, load_catalog
from power_automate_mcp.emission import Emission, WarningPolicy
from power_automate_mcp.models import ActionDefinition, Describe, Search
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
RESULT = {"result": "Value"}
REVERSE = {"action": "text.reverse", "parameters": {"text": "abc"}, "outputs": RESULT}
CROP = {
    "action": "text.crop_text",
    "parameters": {"text": "ABC[123]XYZ", "mode": "between", "start_flag": "[", "end_flag": "]"},
    "outputs": {"result": "Content", "found": "Found"},
}


@pytest.mark.parametrize(
    ("key", "label", "term"),
    [
        ("append_line", "Append line to text", "line"),
        ("trim", "Trim text", "trim"),
        ("reverse", "Reverse text", "reverse"),
        ("change_case", "Change text case", "case"),
        ("crop_text", "Crop text", "crop"),
    ],
)
def test_lookup(key: str, label: str, term: str) -> None:
    """Match complete terms and installed names independently of case."""
    action = "text." + key
    description = CATALOG.describe(Describe(action=action))
    assert description.name == label

    for query in (action, label.upper(), term, description.automation_id, "Text"):
        assert action in {m.id for m in CATALOG.search(Search(query=query)).matches}

    for variant, record in description.variants.items():
        assert CATALOG.search(Search(query=record.signature)).matches[0].variant == variant


@pytest.mark.parametrize(
    ("mode", "suffix", "flags", "bindings"),
    [
        ("before", "BeforeFlag", {"end_flag": "["}, "ToFlag: $'''['''"),
        ("after", "AfterFlag", {"start_flag": "]"}, "FromFlag: $''']'''"),
        (
            "between",
            "BetweenFlags",
            {"start_flag": "[", "end_flag": "]"},
            "FromFlag: $'''[''' ToFlag: $''']'''",
        ),
    ],
)
@pytest.mark.parametrize("result", [False, True])
@pytest.mark.parametrize("found", [False, True])
def test_crop(
    mode: str, suffix: str, flags: dict[str, str], bindings: str, result: bool, found: bool
) -> None:
    """Filter fields and bind each produced variable independently."""
    description = CATALOG.describe(Describe(action="text.crop_text", inputs={"mode": mode}))
    assert set(description.parameters) == {"mode", "text", "ignore_case", *flags}
    assert description.outputs["found"].data_type == "boolean"

    outputs = {}
    expected = (
        f"Text.CropText.CropText{suffix} Text: $'''ABC[123]XYZ''' {bindings} IgnoreCase: False"
    )

    if result:
        outputs["result"] = "Content"
        expected += " CroppedText=> Content"

    if found:
        outputs["found"] = "Found"
        expected += " IsFlagFound=> Found"

    params = {"text": "ABC[123]XYZ", **flags}

    if mode != "before":
        params["mode"] = mode

    response = serialize(CATALOG, {"actions": CROP | {"parameters": params, "outputs": outputs}})
    assert response.robin == expected
    assert response.dependencies.produced == list(outputs.values())


def test_conditions() -> None:
    """Preserve exploratory descriptions and validate emission policy links."""
    desc = CATALOG.describe(Describe(action="text.crop_text"))
    assert desc.status == "multiple_variants" and len(desc.variants) == 3

    with pytest.raises(QueryError, match="INACTIVE_INPUT"):
        CATALOG.describe(Describe(action=desc.id, inputs={"mode": "after", "end_flag": "]"}))

    pair = CATALOG.authoring(desc.id)
    assert pair
    notice = WarningPolicy(code="TEST", message="Compatibility test")

    for policy in (
        Emission(optional_outputs=["missing"]),
        Emission(supplementary_unicode={"ignore_case": notice}),
        Emission(supplementary_unicode={"start_flag": notice}),
    ):
        with pytest.raises(ValueError):
            policy.checked(pair[0], "before")


@pytest.mark.parametrize(
    ("action", "params", "expected"),
    [
        ("append_line", {"text": "ABC"}, "AppendLine Text: $'''ABC''' Result=> Value"),
        (
            "append_line",
            {"text": "ABC", "line": ""},
            "AppendLine Text: $'''ABC''' LineToAppend: $'''''' Result=> Value",
        ),
        (
            "append_line",
            {"text": {"var": "X"}, "line": {"var": "Y"}},
            "AppendLine Text: X LineToAppend: Y Result=> Value",
        ),
        ("trim", {}, "Trim TrimOption: Text.TrimOption.Both TrimmedText=> Value"),
        (
            "trim",
            {"text": "  ABC  ", "mode": "start"},
            "Trim Text: $'''  ABC  ''' TrimOption: Text.TrimOption.FromStart TrimmedText=> Value",
        ),
        (
            "trim",
            {"text": "", "mode": "end"},
            "Trim Text: $'''''' TrimOption: Text.TrimOption.ToEnd TrimmedText=> Value",
        ),
        ("reverse", {"text": "é%\n'"}, "Reverse Text: $'''é%%\n\\'''' ReversedText=> Value"),
        ("change_case", {}, "ChangeCase NewCase: Text.CaseOption.UpperCase Result=> Value"),
        (
            "change_case",
            {"text": "", "mode": "lower"},
            "ChangeCase Text: $'''''' NewCase: Text.CaseOption.LowerCase Result=> Value",
        ),
        (
            "change_case",
            {"text": {"var": "X"}, "mode": "title"},
            "ChangeCase Text: X NewCase: Text.CaseOption.TitleCase Result=> Value",
        ),
        (
            "change_case",
            {"text": "a", "mode": "sentence"},
            "ChangeCase Text: $'''a''' NewCase: Text.CaseOption.SentenceCase Result=> Value",
        ),
    ],
)
def test_native_order(action: str, params: dict[str, object], expected: str) -> None:
    """Distinguish omitted arguments from explicit empty strings."""
    node = {"action": "text." + action, "parameters": params, "outputs": RESULT}
    assert serialize(CATALOG, {"actions": node}).robin == "Text." + expected


@pytest.mark.parametrize(
    ("change", "code", "path"),
    [
        ({"action": "text.unknown"}, "UNKNOWN_ACTION", "action"),
        ({"variant": "after"}, "UNKNOWN_FIELD", ""),
        ({"parameters": {"mode": "other"}}, "INVALID_ENUM", "parameters/mode"),
        ({"parameters": {"ignore_case": 1}}, "INVALID_TYPE", "parameters/ignore_case"),
        ({"parameters": {"text": "x"}}, "MISSING_PARAMETER", "parameters/end_flag"),
        ({"parameters": {"extra": "x"}}, "UNKNOWN_PARAMETER", "parameters"),
        (
            {"parameters": {"text": "x", "mode": "before", "start_flag": "x"}},
            "INACTIVE_PARAMETER",
            "parameters/start_flag",
        ),
        ({"parameters": {"text": "x", "end_flag": ""}}, "UNSUPPORTED_VALUE", "parameters/end_flag"),
        ({"outputs": {"result": "1bad"}}, "INVALID_IDENTIFIER", "outputs/result"),
        ({"outputs": {"other": "x"}}, "UNKNOWN_OUTPUT", "outputs"),
        ({"parameters": []}, "INVALID_VALUE", "parameters"),
        (REVERSE | {"outputs": {}}, "MISSING_OUTPUT", "outputs/result"),
        (REVERSE | {"parameters": {"text": ""}}, "UNSUPPORTED_VALUE", "parameters/text"),
        (
            REVERSE | {"parameters": {"text": {"var": "Missing"}}},
            "UNRESOLVED_REFERENCE",
            "parameters/text/var",
        ),
    ],
)
def test_atomic(change: dict[str, Any], code: str, path: str) -> None:
    """Report the failed batch member without leaking unknown keys or partial code."""
    request = {"actions": [REVERSE, CROP | change, REVERSE], "context": {"complete": True}}
    response = serialize(CATALOG, request)
    assert response.robin is None and response.logical_count == 0
    assert not response.dependencies.produced

    (issue,) = response.diagnostics
    assert issue.code == code
    assert issue.path == ("/actions/1/" + path).rstrip("/")


def test_references() -> None:
    """Separate declared, unresolved and locally bound names."""
    params = {
        "text": {"var": "SourceText"},
        "mode": "between",
        "start_flag": {"var": "Opening"},
        "end_flag": {"var": "Closing"},
        "ignore_case": True,
    }
    read = REVERSE | {"parameters": {"text": {"var": "Content"}}}
    actions = [CROP | {"parameters": params}, read]
    response = serialize(CATALOG, {"actions": actions, "context": {"variables": ["Opening"]}})
    assert response.dependencies.variables == ["SourceText", "Opening", "Closing"]
    assert response.dependencies.unresolved_variables == ["SourceText", "Closing"]
    assert response.dependencies.used == ["SourceText", "Opening", "Closing", "Content"]
    assert (
        response.robin
        and "Text: SourceText FromFlag: Opening ToFlag: Closing IgnoreCase: True" in response.robin
    )


def test_programs() -> None:
    """Check the four native integration programs in independent closed contexts."""
    fixture = Path(__file__).parents[1] / "fixtures" / "text_programs.json"
    programs = json.loads(fixture.read_bytes())

    for program, output in zip(programs, ["Back", "Joined", "AllFive", "Nested"], strict=True):
        response = serialize(CATALOG, {"actions": program, "context": {"complete": True}})
        assert response.status == "complete" and not response.dependencies.variables
        assert response.dependencies.produced[-1] == output


@pytest.mark.parametrize(
    ("mode", "field"),
    [
        ("before", "ignore_case"),
        ("before", "start_flag"),
        ("after", "end_flag"),
        ("after", "start_flag"),
        ("between", "start_flag"),
        ("between", "end_flag"),
    ],
)
def test_crop_membership(mode: str, field: str) -> None:
    """Reject a missing active argument or an extra inactive one at load time."""
    pair = CATALOG.authoring("text.crop_text")
    assert pair
    record = pair[0].model_dump(exclude_unset=True)
    order = record["variants"][mode]["parameter_order"]

    if field in order:
        order.remove(field)

    else:
        order.append(field)

    with pytest.raises(ValueError, match=rf"variants\.{mode}\.parameter_order"):
        ActionDefinition.model_validate(record)


@pytest.mark.parametrize(
    "mapping",
    [
        {"missing": ["before"]},
        {"mode": ["before"]},
        {"start_flag": []},
        {"start_flag": ["unknown"]},
        {"end_flag": ["before", "before"]},
    ],
)
def test_invalid_membership(mapping: dict[str, list[str]]) -> None:
    """Validate variant lists independently of the native argument order."""
    pair = CATALOG.authoring("text.crop_text")
    assert pair
    record = pair[0].model_dump(exclude_unset=True)
    record["available_in"] = mapping

    with pytest.raises(ValueError, match="available_in"):
        ActionDefinition.model_validate(record)


@pytest.mark.parametrize(
    ("text", "warn"),
    [
        ("ASCII", False),
        ("ação", False),
        ("雪\uffff", False),
        ("e\u0301", False),
        ("A🙂B", True),
        ("🙂🙂🚀", True),
        ("\U00010000", True),
        ("𝄞", True),
    ],
)
def test_reverse_literal(text: str, warn: bool) -> None:
    """Warn once per affected literal while retaining every original character."""
    action = REVERSE | {"parameters": {"text": text}}
    result = serialize(CATALOG, {"actions": action})
    assert result.status == "complete" and not result.diagnostics
    assert result.robin == f"Text.Reverse Text: $'''{text}''' ReversedText=> Value"
    assert result.action_count == result.logical_count == result.line_count == 1
    assert result.dependencies.produced == ["Value"] and not result.dependencies.used

    if warn:
        (warning,) = result.warnings
        assert warning.code == "REVERSE_SUPPLEMENTARY_UNICODE"
        assert warning.path == "/actions/parameters/text"
        assert warning.message == (
            "The Reverse text action may hang during execution when processing certain "
            "Unicode characters. This behavior was observed in Power Automate Desktop "
            "2.74.215.26322 and may vary across versions and environments."
        )

    else:
        assert not result.warnings


def test_warning_scope() -> None:
    """Avoid guessing variable values or warning on other text actions."""
    literal = "🙂"
    actions = [
        {"action": "set", "variable": "SourceText", "value": literal},
        REVERSE | {"parameters": {"text": {"var": "SourceText"}}},
        REVERSE | {"parameters": {"text": {"var": "External"}}},
    ]

    for action, extra in (
        ("trim", {}),
        ("append_line", {"line": literal}),
        ("change_case", {}),
        ("crop_text", {"end_flag": literal}),
        ("replace", {"find": literal, "replacement": literal}),
    ):
        actions.append(
            REVERSE | {"action": "text." + action, "parameters": {"text": literal, **extra}}
        )

    result = serialize(CATALOG, {"actions": actions})
    assert result.status == "complete" and not result.warnings
    assert result.dependencies.used == ["SourceText", "External"]
    assert result.dependencies.unresolved_variables == ["External"]


def test_warning_order() -> None:
    """Keep JSON Pointer paths in traversal order across nested blocks."""
    node = REVERSE | {"parameters": {"text": "𝄞🙂"}}
    condition = {"left": {"var": "Enabled"}, "operator": "=", "right": True}
    actions = [
        REVERSE,
        {"action": "region", "name": "Sample", "body": [node]},
        node,
        {"action": "if", "condition": condition, "then": [node], "else": [node]},
        {"action": "loop", "index": "Index", "from": 1, "to": 1, "step": 1, "body": [node]},
    ]
    result = serialize(CATALOG, {"actions": actions})
    assert result == serialize(CATALOG, {"actions": actions})
    assert [w.path for w in result.warnings] == [
        f"/actions/{path}/parameters/text"
        for path in ("1/body/0", "2", "3/then/0", "3/else/0", "4/body/0")
    ]

    pair = CATALOG.authoring("text.reverse")
    assert pair
    definition, policies = pair
    policies["default"].supplementary_unicode.clear()
    baseline = serialize(Catalog([definition], {}, {definition.id: policies}), {"actions": actions})
    assert not baseline.warnings
    assert result.model_copy(update={"warnings": []}) == baseline


@pytest.mark.parametrize("invalid_first", [False, True])
def test_discard_warnings(invalid_first: bool) -> None:
    """Return only the blocking error in either order."""
    invalid: dict[str, object] = REVERSE | {"outputs": {}}
    warned = REVERSE | {"parameters": {"text": "🙂"}}
    actions = [invalid, warned] if invalid_first else [warned, invalid]
    result = serialize(CATALOG, {"actions": actions})

    assert result.status == "invalid" and result.robin is None
    assert result.action_count == result.logical_count == result.line_count == 0
    assert not result.warnings and not result.dependencies.produced
    (issue,) = result.diagnostics
    assert issue.code == "MISSING_OUTPUT"
    assert issue.path == f"/actions/{0 if invalid_first else 1}/outputs/result"
