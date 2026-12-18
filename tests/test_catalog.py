"""Check catalog integrity, localization and strict request boundaries."""

import json
from importlib.resources import files
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp import types
from pydantic import ValidationError

from power_automate_mcp.catalog import Catalog, QueryError, _load_resources, _unique, load_catalog
from power_automate_mcp.models import ActionDefinition, Describe, Labels, Search, canonical_id
from power_automate_mcp.server import DESCRIBE, SEARCH, call


def _action() -> ActionDefinition:
    path = files("power_automate_mcp").joinpath("data", "actions", "text", "replace.json")
    return ActionDefinition.model_validate_json(path.read_bytes())


def test_locale_and_ownership() -> None:
    """Add synthetic search terms without changing English descriptions or IDs."""
    action = _action()
    alias = "substituição sintética"
    english = Labels(name="Replace text")

    catalog = Catalog(
        [action], {"en-US": {action.id: english}, "pt-BR": {action.id: Labels(aliases=[alias])}}
    )

    assert load_catalog().search(Search(query=alias)).total == 0

    (match,) = catalog.search(Search(query=alias.upper())).matches
    assert match.id == action.id and match.name == english.name

    request = Describe(action=match.id)
    action.variants.clear()

    result = catalog.describe(request)
    assert result.description == load_catalog().describe(request).description

    result.variants.clear()
    assert len(catalog.describe(request).variants) == 2


def test_ranking() -> None:
    """Rank names over aliases, bound results and preserve ties by ID."""
    first = _action()
    second = first.model_copy(update={"id": "text.other", "automation_id": "Text.Other"})

    pack = {
        first.id: Labels(name="Example", keywords=["common"]),
        second.id: Labels(aliases=["example"], keywords=["common"]),
    }
    catalog = Catalog([first, second], {"en-US": pack})

    page = catalog.search(Search(query="example", limit=1))
    assert page.total == 2 and [m.id for m in page.matches] == [first.id]

    assert [m.id for m in catalog.search(Search(query="COMMON")).matches] == [second.id, first.id]
    assert catalog.search(Search(query="Text.Replace")).matches[0].id == first.id

    with pytest.raises(ValueError, match="Duplicate action"):
        Catalog([first, first], {})

    with pytest.raises(ValueError, match="ambiguous"):
        Catalog(
            [first, second],
            {"en-US": {first.id: Labels(aliases=["Example"]), second.id: pack[second.id]}},
        )


def test_conditions() -> None:
    """Keep false and empty strings explicit and reject incompatible options."""
    catalog = load_catalog()
    inputs = {"use_regex": False, "replacement": "", "comparison_type": "ordinal"}

    literal = catalog.describe(
        Describe.model_validate({"action": "text.replace", "inputs": inputs})
    )

    assert list(literal.variants) == ["literal"]
    assert literal.option_names["comparison_type"]["ordinal"].startswith("Ordinal")

    assert "default" not in literal.parameters["text"].model_fields_set
    assert literal.parameters["ignore_case"].default is False

    with pytest.raises(QueryError, match="INACTIVE_INPUT"):
        catalog.describe(
            Describe(
                action="text.replace", inputs={"use_regex": True, "comparison_type": "ordinal"}
            )
        )


def test_exclusive_fields_without_selector() -> None:
    """Explore both alternatives but reject inputs that cannot coexist."""
    record = _action().model_dump(exclude_unset=True)
    record["id"] = "example.exclusive"
    record["automation_id"] = "Example.Exclusive"
    record["parameters"]["pattern"] = {
        "kind": "text",
        "description": "Only available in pattern mode.",
        "native_name": "Pattern",
        "available_when": {"use_regex": True},
    }
    record["variants"]["regex"]["parameter_order"].append("pattern")

    action = ActionDefinition.model_validate(record)
    catalog = Catalog([action], {})
    result = catalog.describe(Describe(action=action.id))
    assert {"pattern", "comparison_type"} <= result.parameters.keys()

    with pytest.raises(QueryError, match="INACTIVE_INPUT") as failure:
        catalog.describe(
            Describe(action=action.id, inputs={"pattern": "canary", "comparison_type": "ordinal"})
        )

    assert "canary" not in str(failure.value)
    assert catalog.describe(Describe(action=action.id, inputs={"pattern": ""})).status == (
        "multiple_variants"
    )


def test_invalid_records() -> None:
    """Fail before indexing invalid references or duplicate JSON properties."""
    with pytest.raises(ValueError, match="Duplicate JSON"):
        json.loads('{"nested":{"a":0,"a":1}}', object_pairs_hook=_unique)

    for key, value in [
        ("parameter_order", ["text", "text"]),
        ("outputs", ["missing"]),
        ("when", {"use_regex": "false"}),
        ("when", {"missing": True}),
    ]:
        record = _action().model_dump(exclude_unset=True)
        record["variants"]["literal"][key] = value

        with pytest.raises(ValidationError, match=key):
            ActionDefinition.model_validate(record)

    record = _action().model_dump(exclude_unset=True)
    record["parameters"]["use_regex"]["available_when"] = {"use_regex": True}

    with pytest.raises(ValidationError, match="cycle"):
        ActionDefinition.model_validate(record)


def test_no_dispatch_on_invalid_shape() -> None:
    """Reject malformed arguments before executing a catalog operation."""
    catalog = Mock(spec=Catalog)

    cases: list[tuple[str, dict[str, object]]] = [
        (SEARCH, {"query": "x", "limit": True}),
        (SEARCH, {"query": "x", "limit": "2"}),
        (DESCRIBE, {"action": "text.replace", "inputs": '{"use_regex":true}'}),
    ]

    for name, args in cases:
        assert call(catalog, types.CallToolRequestParams(name=name, arguments=args)).is_error

    catalog.search.assert_not_called()
    catalog.describe.assert_not_called()


def test_identity() -> None:
    """Keep acronym runs and digits while rejecting unknown or unsafe shapes."""
    assert canonical_id("UIAutomation.ReadCSVFile") == "ui_automation.read_csv_file"
    assert canonical_id("AWS.StartEC2Instance") == "aws.start_ec2_instance"
    assert canonical_id("If.File.IfFile") == "if_file.if_file"
    assert canonical_id("LanguageConstructs.Loop") == "language_constructs.loop"
    assert canonical_id("Variables.CreateNewDatatable") == "variables.create_new_data_table"

    for invalid in ("Name", "Other.A.B", "A..B", "A.B/C", "CON.Test", "A.Lpt1", "A.B_"):
        with pytest.raises(ValueError):
            canonical_id(invalid)

    first = _action()
    second = first.model_copy(update={"automation_id": "TEXT.Replace"})

    assert canonical_id(second.automation_id) == first.id

    with pytest.raises(ValueError, match="Duplicate action"):
        Catalog([first, second], {})

    with pytest.raises(ValueError, match="canonical"):
        ActionDefinition.model_validate({**first.model_dump(exclude_unset=True), "id": "x.y"})


def test_nested_resources(tmp_path: Path) -> None:
    """Require exact action paths and namespace ownership in localized search."""
    actions = tmp_path / "actions" / "text"
    locale = tmp_path / "locales" / "pt-BR"
    actions.mkdir(parents=True)
    locale.mkdir(parents=True)

    record = actions / "replace.json"
    record.write_text(_action().model_dump_json(exclude_unset=True), encoding="utf-8")
    labels = locale / "text.json"
    labels.write_text('{"text.replace":{"aliases":["synthetic"]}}', encoding="utf-8")

    assert _load_resources(tmp_path).search(Search(query="synthetic")).total == 1

    labels.rename(locale / "other.json")

    with pytest.raises(ValueError, match="Locale namespace"):
        _load_resources(tmp_path)

    record.rename(actions / "other.json")

    with pytest.raises(ValueError, match="Action path"):
        _load_resources(tmp_path)


def test_parameterless_definition() -> None:
    """Require an explicit empty map and keep validating references."""
    record = _action().model_dump(exclude_unset=True)
    record.pop("parameters")
    record["variants"] = {
        "only": {"signature": "Demo", "when": {}, "parameter_order": [], "outputs": []}
    }

    with pytest.raises(ValidationError, match="parameters"):
        ActionDefinition.model_validate(record)

    record["parameters"] = {}
    action = ActionDefinition.model_validate(record)

    assert Catalog([action], {}).describe(Describe(action=action.id)).parameters == {}

    record["variants"]["only"]["parameter_order"] = ["missing"]

    with pytest.raises(ValidationError, match="parameter_order"):
        ActionDefinition.model_validate(record)
