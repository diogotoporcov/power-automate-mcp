"""Compare Classic Designer copies and enforce instance and secret boundaries."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.models import Describe, Search
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("family", ["excel", "word", "ftp"])
def test_variant_coverage(family: str) -> None:
    """Resolve every captured signature exactly once."""
    cases = json.loads((FIXTURES / f"{family}.json").read_bytes())
    expected = {
        variant.signature
        for action in CATALOG.native_identities().values()
        if action.startswith(family + ".")
        for variant in CATALOG.describe(Describe(action=action)).variants.values()
    }

    for case in cases:
        result = serialize(CATALOG, case["request"])
        assert result.robin == case["robin"]
        signature = case["robin"].split()[0]
        expected.remove(signature)

        match = CATALOG.search(Search(query=signature)).matches[0]
        assert match.id == case["request"]["actions"]["action"]

    assert not expected


@pytest.mark.parametrize(
    ("action", "parameters"),
    [
        ("excel.write_to_excel", {"instance": {"var": "Book"}, "value": 1}),
        ("excel.write_to_excel", {"instance": {"var": "Book"}, "value": 1, "column": 0, "row": 1}),
        (
            "ftp.open_secure_connection",
            {
                "host": "example.com",
                "username": "User",
                "secure_ftp_protocol": "ftps_implicit",
                "accept_untrusted_certificates": True,
            },
        ),
        (
            "excel.set_color",
            {
                "instance": {"var": "Book"},
                "start_column": "A",
                "start_row": 1,
                "color_mode": "hex_value",
                "color_hex_value": "#00FF00",
            },
        ),
        ("word.close_word", {"instance": "Document"}),
        ("word.read_from_word", {"instance": {"var": "Doc"}, "pages": "1"}),
        (
            "ftp.open_secure_connection",
            {"host": "example.com", "username": "User", "active_mode": False},
        ),
        (
            "ftp.open_secure_connection",
            {
                "host": "example.com",
                "username": "User",
                "secure_ftp_protocol": "ftps_explicit",
                "authentication_method": "private_key",
            },
        ),
    ],
)
def test_reject_unavailable_inputs(action: str, parameters: dict[str, Any]) -> None:
    """Reject invalid coordinates, inactive fields and literal handles."""
    result = serialize(CATALOG, {"actions": {"action": action, "parameters": parameters}})

    assert result.status == "invalid"
    assert result.robin is None


@pytest.mark.parametrize("family", ["excel", "word", "ftp", "email"])
def test_secret_references(family: str) -> None:
    """Keep password and passphrase values out of diagnostics."""
    cases = json.loads((FIXTURES / f"{family}.json").read_bytes())

    for case in cases:
        request = case["request"]
        params = request["actions"]["parameters"]

        for key in params:
            if "password" not in key and "pass_phrase" not in key:
                continue

            original = params[key]
            params[key] = "SyntheticSecret"
            result = serialize(CATALOG, request)

            assert result.status == "invalid"
            assert "SyntheticSecret" not in result.model_dump_json()
            params[key] = original


def test_excel_dependencies_and_composition() -> None:
    """Track the handle separately from expressions embedded in cell text."""
    actions = [
        {"action": "excel.launch_excel", "outputs": {"instance": "Book"}},
        {
            "action": "excel.write_to_excel",
            "parameters": {
                "instance": {"var": "Book"},
                "column": "AA",
                "row": 1,
                "value": ["Preço 10% ", {"expr": "Amount"}],
            },
        },
        {"action": "excel.close_excel", "parameters": {"instance": {"var": "Book"}}},
    ]
    result = serialize(CATALOG, {"actions": actions})

    assert result.robin is not None
    assert "Preço 10%% %Amount%" in result.robin
    assert result.dependencies.produced == ["Book"]
    assert result.dependencies.unresolved_variables == ["Amount"]


@pytest.mark.parametrize(
    "family", ["excel", "word", "ftp", "cmd", "email", "ocr", "workstation", "terminal-emulation"]
)
def test_guide_examples(family: str) -> None:
    """Match marked serialization requests and Robin examples by ID."""
    guide = (FIXTURES.parents[1] / "docs" / f"{family}.md").read_text(encoding="utf-8")
    blocks: dict[str, dict[str, str]] = {"json": {}, "text": {}}
    pattern = r"<!-- serialize:([\w-]+) -->\s*```(json|text)\n(.*?)\n```"

    for name, language, body in re.findall(pattern, guide, re.DOTALL):
        assert name not in blocks[language]
        blocks[language][name] = body

    assert blocks["json"] and blocks["json"].keys() == blocks["text"].keys()

    for name, request in blocks["json"].items():
        assert serialize(CATALOG, json.loads(request)).robin == blocks["text"][name]


@pytest.mark.parametrize("column", ["A", "z", "aa", "AZ", "BA", " XFD ", "$A", "001", "+2", 16384])
def test_excel_column(column: str | int) -> None:
    """Validate a single column separately from the row."""
    params = {"instance": {"var": "Book"}, "column": column, "row": 1048576, "value": 1}
    action = {"action": "excel.write_to_excel", "parameters": params}

    assert serialize(CATALOG, {"actions": action}).robin


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("column", bad)
        for bad in (" ", "0", "A1", "$A$1", "A:B", "Products", "XFE", 16385, -1, 1.5, "9" * 5000)
    ]
    + [("row", bad) for bad in (0, "0", -1, 1.5, " 1 ", 1048577)],
)
def test_invalid_coordinates(key: str, value: object) -> None:
    """Prevent accidental whole-row writes and shifted cell addresses."""
    params = {"instance": {"var": "Book"}, "column": "A", "row": 1, "value": 1, key: value}
    action = {"action": "excel.write_to_excel", "parameters": params}

    assert serialize(CATALOG, {"actions": action}).status == "invalid"


def test_dynamic_coordinates() -> None:
    """Keep runtime selectors as dependencies."""
    params = {
        "instance": {"var": "Book"},
        "column": {"expr": "Position.Column"},
        "row": {"var": "Row"},
        "value": 1,
    }
    result = serialize(
        CATALOG, {"actions": {"action": "excel.write_to_excel", "parameters": params}}
    )

    assert result.robin and "Column: Position.Column Row: Row" in result.robin
    assert set(result.dependencies.unresolved_variables) == {"Book", "Position", "Row"}


def test_remove_word_match() -> None:
    """Preserve an explicit empty replacement in the native argument list."""
    params = {"instance": {"var": "Doc"}, "text_to_find": "Remove", "text_to_replace_with": ""}
    action = {"action": "word.find_and_replace_word", "parameters": params}

    assert serialize(CATALOG, {"actions": action}).robin == (
        "Word.FindAndReplaceWord.FindAndReplaceSingle Instance: Doc TextToFind: $'''Remove''' "
        "TextToReplaceWith: $'''''' MatchCase: False MatchEntireWord: False"
    )


def test_append_first_column() -> None:
    """Leave an unspecified destination column out of the native argument list."""
    action = {"action": "excel.append_cells", "parameters": {"instance": {"var": "Book"}}}
    result = serialize(CATALOG, {"actions": action})

    assert result.robin == "Excel.AppendCells.AppendCellsActiveSheetColumn Instance: Book"
