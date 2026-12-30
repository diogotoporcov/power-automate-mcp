"""Check output bindings in variant order with synthetic structured requests."""

import json
from collections.abc import Iterator
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest

from power_automate_mcp.authoring import CompatibilityWarning
from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
FIXTURES = Path(__file__).parents[1] / "fixtures"
FILE = {"action": "file.get_path_part", "parameters": {"file": r"C:\Temp\relatorio.csv"}}
NAMES = ["root_path", "directory", "file_name", "file_name_without_extension", "extension"]
MESSAGE = (
    "Multiple outputs of the same action are assigned to the same variable. "
    "This may result in inconsistent behavior."
)


def _warning(path: str) -> CompatibilityWarning:
    return CompatibilityWarning(code="DUPLICATE_OUTPUT_VARIABLE", path=path, message=MESSAGE)


def _variants() -> Iterator[tuple[str, dict[str, Any], list[str]]]:
    fixtures = [
        node
        for source in ("desktop_actions.json", "native_actions.json", "authoring.json")
        for node, _ in json.loads((FIXTURES / source).read_bytes())
    ]

    fixtures.extend(
        case["request"]["actions"]
        for source in (
            "excel.json",
            "ftp.json",
            "word.json",
            "cmd_session.json",
            "ocr.json",
            "workstation.json",
            "ui_automation.json",
            "browser_automation.json",
        )
        for case in json.loads((FIXTURES / source).read_bytes())
    )

    for mode in ("before", "after", "between"):
        args = {"mode": mode, "text": "[sample]"}

        if mode != "before":
            args["start_flag"] = "["

        if mode != "after":
            args["end_flag"] = "]"

        fixtures.append({"action": "text.crop_text", "parameters": args})

    for action in CATALOG.native_identities().values():
        pair = CATALOG.authoring(action)
        assert pair is not None
        definition, policies = pair

        for key, variant in definition.variants.items():
            if len(variant.outputs) < 2 or key not in policies:
                continue

            node = next(
                item
                for item in fixtures
                if item["action"] == action and variant.when.items() <= item["parameters"].items()
            )
            yield variant.signature, node, variant.outputs


@pytest.mark.parametrize(("signature", "node", "keys"), list(_variants()))
def test_output_pairs(signature: str, node: dict[str, Any], keys: list[str]) -> None:
    """Cover each pair, case differences and the entire binding group."""
    distinct = {key: f"Output{i}Value" for i, key in enumerate(keys)}
    reference = serialize(CATALOG, {"actions": [node | {"outputs": distinct}]})
    assert reference.robin and signature in reference.robin
    assert all(w.code != "DUPLICATE_OUTPUT_VARIABLE" for w in reference.warnings)

    cases = [
        (distinct | {first: "Resultado", second: spelling}, second)
        for first, second in combinations(keys, 2)
        for spelling in ("Resultado", "resultado")
    ]
    cases.append((dict.fromkeys(keys, "Resultado"), keys[1]))

    for outputs, duplicate in cases:
        reversed_outputs = dict(reversed(outputs.items()))
        result = serialize(CATALOG, {"actions": [node | {"outputs": reversed_outputs}]})
        expected = reference.robin

        for key, original in distinct.items():
            expected = expected.replace(original, outputs[key])

        assert result.robin == expected
        assert result.warnings == [*reference.warnings, _warning(f"/actions/0/outputs/{duplicate}")]
        assert result.dependencies.produced == list(dict.fromkeys(outputs.values()))
        assert result.model_dump(
            exclude={"robin", "warnings", "dependencies"}
        ) == reference.model_dump(exclude={"robin", "warnings", "dependencies"})


@pytest.mark.parametrize("keys", [[], ["file_name"], ["file_name", "extension"], NAMES])
def test_optional_outputs(keys: list[str]) -> None:
    """Omitted file outputs contribute neither a name nor a warning."""
    outputs = {key: f"Value{i}" for i, key in enumerate(keys)}
    result = serialize(CATALOG, {"actions": FILE | {"outputs": outputs}})
    assert result.status == "complete" and not result.warnings
    assert result.dependencies.produced == list(outputs.values())


@pytest.mark.parametrize("count", [2, 3])
def test_optional_collision(count: int) -> None:
    """Locate the second active output even when earlier optional fields are absent."""
    outputs = dict.fromkeys(NAMES[2 : 2 + count], "Resultado")
    result = serialize(CATALOG, {"actions": FILE | {"outputs": outputs}})

    assert result.status == "complete" and result.robin
    assert result.robin.count("=> Resultado") == count
    assert result.warnings == [_warning("/actions/outputs/file_name_without_extension")]


def test_nested_collisions() -> None:
    """Each occurrence owns its groups even across branches and error handling."""
    outputs = dict(zip(NAMES, ["Path", "Path", "Name", "NAME", "name"], strict=True))
    node = FILE | {"outputs": outputs}
    condition = {"left": 1, "operator": "=", "right": 1}
    branch = {"action": "if", "condition": condition, "then": [node], "else": [node]}
    loop = {"action": "loop", "index": "I", "from": 1, "to": 2, "step": 1, "body": [branch]}
    block = {"action": "block", "name": "Guard", "handler": "next_action", "body": [loop]}
    region = {"action": "region", "name": "Group", "body": [block]}
    result = serialize(CATALOG, {"actions": [region]})

    assert result.status == "complete" and not result.diagnostics
    assert result.warnings == [
        _warning(f"/actions/0/body/0/body/0/body/0/{arm}/0/outputs/{key}")
        for arm in ("then", "else")
        for key in ("directory", "file_name_without_extension")
    ]


def test_reassignment() -> None:
    """Disabled SET metadata and external reads do not participate in output groups."""
    assignment = {
        "action": "set",
        "variable": "Value",
        "value": "sample",
        "metadata": {"enabled": False},
    }
    trim = {
        "action": "text.trim",
        "parameters": {"text": {"var": "Value"}},
        "outputs": {"result": "Value"},
    }
    file = FILE | {"outputs": {"file_name": "Value"}}
    context = {"variables": ["Value"], "complete": True}
    noted = assignment | {"metadata": {"note": "Example"}}
    result = serialize(
        CATALOG, {"actions": [assignment, trim, file, file, noted], "context": context}
    )

    assert result.status == "complete" and not result.warnings
    assert result.dependencies.used == result.dependencies.produced == ["Value"]


def test_invalid_after_duplicate() -> None:
    """Discard pending warnings and keep the original private diagnostic."""
    duplicate = FILE | {"outputs": dict.fromkeys(NAMES, "PrivateName")}
    invalid = FILE | {"outputs": {"private_key": "PrivateName"}}
    result = serialize(CATALOG, {"actions": [duplicate, invalid]})
    baseline = serialize(CATALOG, {"actions": [FILE, invalid]})

    assert result == baseline and result.status == "invalid"
    assert result.diagnostics[0].code == "UNKNOWN_OUTPUT"
    assert "private" not in result.model_dump_json().lower()
