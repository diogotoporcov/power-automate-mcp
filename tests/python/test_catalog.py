"""Check catalog integrity, localization and strict request boundaries."""

import json
import zipfile
from collections.abc import Iterator
from importlib.resources import files
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp import types
from pydantic import ValidationError

from power_automate_mcp import resources
from power_automate_mcp.catalog import (
    Catalog,
    QueryError,
    _load_resources,
    _read_action,
    load_catalog,
)
from power_automate_mcp.models import ActionDefinition, Describe, Labels, Search, canonical_id
from power_automate_mcp.resources import unique_keys
from power_automate_mcp.serialization import serialize
from power_automate_mcp.server import DESCRIBE, SEARCH, call


def _action() -> ActionDefinition:
    path = files("power_automate_mcp").joinpath("data", "actions", "text", "replace_text.json")
    definition, _ = _read_action(path)

    return definition


def test_documentation_contract() -> None:
    """Require unique, nonblank links on reviewed records."""
    data = _action().model_dump(mode="json")
    links = data.pop("references")
    first = links[0]

    invalid_records: list[dict[str, object]] = [{}, {"reference": first["url"]}, {"references": []}]

    for invalid in invalid_records:
        with pytest.raises(ValidationError):
            ActionDefinition.model_validate(data | invalid)

    for field in first:
        missing = first.copy()
        del missing[field]

        for item in (missing, first | {field: " \t"}):
            with pytest.raises(ValidationError):
                ActionDefinition.model_validate(data | {"references": [item]})

    link = first | {"url": "https://example.org"}
    duplicate = first | {"url": "https://EXAMPLE.org:443/", "title": "Another label"}

    with pytest.raises(ValidationError, match="Duplicate documentation URL"):
        ActionDefinition.model_validate(data | {"references": [link, duplicate]})


@pytest.mark.parametrize(
    "url",
    ["local", "https:///path", "ftp://example.org", "http://example.org", "https://user@host"],
)
def test_invalid_documentation_url(url: str) -> None:
    """Validate link syntax without contacting any host."""
    data = _action().model_dump(mode="json")
    data["references"][0]["url"] = url

    with pytest.raises(ValidationError):
        ActionDefinition.model_validate(data)


def test_packaged_documentation() -> None:
    """Check official sources and local guide targets without a network dependency."""
    catalog = load_catalog()
    docs = Path(__file__).parents[2] / "docs"
    guides = {path.relative_to(docs).as_posix() for path in docs.rglob("*.md")}

    for action in catalog.native_identities().values():
        detail = catalog.describe(Describe(action=action))
        first, *others = detail.references
        assert first.url.host == "learn.microsoft.com"

        for link in others:
            if link.url.host == "raw.githubusercontent.com":
                assert link.url.path and link.url.path.partition("/docs/")[2] in guides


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
    result.references.clear()

    fresh = catalog.describe(request)
    assert len(fresh.variants) == 2
    assert fresh.references == action.references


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
        json.loads('{"nested":{"a":0,"a":1}}', object_pairs_hook=unique_keys)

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
    """Require English filenames and category ownership in localized search."""
    actions = tmp_path / "actions" / "text"
    locale = tmp_path / "locales" / "pt-BR" / "actions"
    actions.mkdir(parents=True)
    locale.mkdir(parents=True)

    record = actions / "replace_text.json"
    record.write_text(_action().model_dump_json(exclude_unset=True), encoding="utf-8")
    english = locale.parents[1] / "en-US" / "actions"
    english.mkdir(parents=True)
    (english / "text.json").write_text('{"text.replace":{"name":"Replace text"}}', encoding="utf-8")
    labels = locale / "text.json"
    labels.write_text('{"text.replace":{"aliases":["synthetic"]}}', encoding="utf-8")

    catalog = _load_resources(tmp_path)
    result = catalog.search(Search(query="synthetic"))
    assert result.total == 1 and result.matches[0].name == "Replace text"

    misplaced = english.parent / "text.json"
    misplaced.write_bytes(labels.read_bytes())

    with pytest.raises(ValueError, match="Unexpected locale"):
        _load_resources(tmp_path)

    misplaced.unlink()
    labels.write_text('{"text.unknown": {"name": "Missing"}}', encoding="utf-8")

    with pytest.raises(ValueError, match="Locale category"):
        _load_resources(tmp_path)

    labels.write_text('{"text.replace":{"aliases":["synthetic"]}}', encoding="utf-8")

    labels.rename(locale / "other.json")

    with pytest.raises(ValueError, match="Locale category"):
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


def test_category_hierarchy(tmp_path: Path) -> None:
    """Mix a direct definition and arbitrary subtrees without deriving public IDs."""
    root = tmp_path / "actions" / "variables"
    tables = root / "data_table"
    nested = tables / "examples"
    nested.mkdir(parents=True)
    locale = tmp_path / "locales" / "en-US" / "actions"
    locale.mkdir(parents=True)
    labels = {}

    for directory, native, name, stem in [
        (root, "Variables.Example", "Example", "example"),
        (tables, "Variables.CreateNewDatatable", "Create new data table", "create_new_data_table"),
        (nested, "If.Variables.Copy", "Copy file(s)", "copy_files"),
    ]:
        key = canonical_id(native)
        record = _action().model_copy(update={"id": key, "automation_id": native})
        path = directory / (stem + ".json")
        path.write_text(record.model_dump_json(exclude_unset=True), encoding="utf-8")
        labels[key] = {"name": name}

    (locale / "variables.json").write_text(json.dumps(labels), encoding="utf-8")
    catalog = _load_resources(tmp_path)
    assert (
        catalog.native_identities()["Variables.CreateNewDatatable"]
        == "variables.create_new_data_table"
    )
    assert catalog.search(Search(query="Copy file(s)")).matches[0].id == "if_variables.copy"

    (root / "duplicate.json").write_bytes(path.read_bytes())

    with pytest.raises(ValueError, match="Duplicate action"):
        _load_resources(tmp_path)


@pytest.mark.parametrize("name", ["bad-name", "UpperCase", "aux", "com2", "a__b", "x" * 251])
def test_portable_names(name: str) -> None:
    """Refuse nonportable and noncanonical names independent of the host filesystem."""
    from power_automate_mcp.catalog import _component

    with pytest.raises(ValueError, match="Unsafe"):
        _component(name)


def test_resource_case_collision() -> None:
    """Case-only aliases collide even on a case-sensitive backend."""
    from power_automate_mcp.catalog import _entries

    directory = Mock()
    directory.iterdir.return_value = [Path("file.json"), Path("File.json")]

    with pytest.raises(ValueError, match="Ambiguous"):
        _entries(directory)


@pytest.fixture
def isolated_packs() -> Iterator[None]:
    """Do not retain a closed ZIP or replace live package evidence."""
    from power_automate_mcp import designer
    from power_automate_mcp.automation import console

    def clear() -> None:
        resources.native_files.cache_clear()
        designer.designer_labels.cache_clear()
        designer.designers.cache_clear()
        designer.anchor_ids.cache_clear()
        console.console_packs.cache_clear()
        console.state_index.cache_clear()
        console.state_languages.cache_clear()
        console.labels.cache_clear()

    clear()

    try:
        yield

    finally:
        clear()


@pytest.mark.usefixtures("isolated_packs")
def test_zipped_resources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read English anchors, counters and action labels from the same installed ZIP."""
    from power_automate_mcp import designer
    from power_automate_mcp.automation import console, windows
    from power_automate_mcp.automation.panels import Panels, Refused
    from power_automate_mcp.environment import Evidence, Language, identify

    package = tmp_path / "resources.zip"
    root = Path(__file__).parents[2] / "src" / "power_automate_mcp"

    with zipfile.ZipFile(package, "w") as archive:
        synthetic = {
            "anchors": {"Variables": "ZZ_ROOT", "LanguageConstructs.Loops": "Loops"},
            "workspace": {"goto": "ZZ_JUMP", "line": "ZZ_ROW ([0-9]+)"},
            "counts": {"actions": ["ZZ_ONE", "ZZ_MANY"]},
        }
        archive.writestr("data/locales/zz-ZZ/designer.json", json.dumps(synthetic))
        archive.writestr(
            "data/locales/zz-ZZ/console.json",
            json.dumps(
                {"stopped": ["ZZ_IDLE", "Stopped"], "running": ["Editing"], "edit": ["ZZ_EDIT"]}
            ),
        )

        for source in (root / "data").rglob("*.json"):
            archive.write(source, source.relative_to(root).as_posix())

    with zipfile.ZipFile(package) as archive:
        zipped = zipfile.Path(archive)
        monkeypatch.setattr(resources, "files", lambda _: zipped)
        catalog = _load_resources(zipped / "data")

        assert catalog.native_identities() == load_catalog().native_identities()
        assert catalog.search(Search(query="Replace text")).matches[0].id == "text.replace"

        assert "Stopped" in console.labels("stopped", "en-US")
        assert console.state_index()["ZZ_IDLE"] == console.state_index()["Stopped"] == "stopped"
        assert console.state_index()["Editing"] == "unknown"
        assert console.state_languages()["ZZ_IDLE"] == "zz-ZZ"
        assert "Stopped" not in console.state_languages()
        assert "Editing" not in console.state_languages()
        desk = Mock(language="zz-ZZ", language_conflict=False)
        assert console.command_labels(desk, "edit") == ("ZZ_EDIT",)
        desk.language_conflict = True
        assert not console.command_labels(desk, "edit")
        assert not console.labels("edit")
        assert console.labels("edit", "zz-ZZ") == ("ZZ_EDIT",)
        assert not console.labels("edit", "pt-BR")
        assert console.console_packs.cache_info().misses == 1
        packs = designer.designers()
        english = packs["en-US"]
        assert english.anchors[designer.DesignerControl.LOOPS] == "Loops"
        assert english.dropdown and english.dropdown.fullmatch("Subflows (2)")
        assert english.block_count and english.block_count.groups == 2
        assert packs["pt-BR"].anchors["Variables"] == "Variáveis"
        assert designer.subflow_count("Subfluxos (2)")
        assert designer.subflow_count("Unknown (2)") is None
        assert windows._read_counts(["1 ZZ_ONE"])[1].observed == "zz-ZZ"
        assert windows._read_counts(["2 ZZ_MANY"])[0][1] == 2
        assert windows._read_counts(["2 ZZ_ONE"])[0][1] is None
        anchors = {"LanguageConstructs.Loops": "Loops"}
        assert identify(Evidence(anchors=anchors), None, None).locale is None
        anchors["Variables"] = "ZZ_ROOT"
        evidence = Evidence(anchors=anchors)
        assert identify(evidence, None, None).locale == "zz-ZZ"
        changed = Evidence(anchors={"Variables": "Variables"})
        conflict = Language().reconcile(changed, Language(), evidence)
        assert conflict == Language(conflict=True)
        assert conflict.reconcile(evidence, Language()).observed == "zz-ZZ"
        first, second = object.__new__(Panels), object.__new__(Panels)
        first.language = Language(observed="zz-ZZ")
        second.language = Language(observed="pt-BR")
        assert first._localized("goto") == "ZZ_JUMP"
        assert second._localized("goto") == "Ir para linha"
        assert first._line_pattern().fullmatch("ZZ_ROW 42")
        assert first._line_pattern() is packs["zz-ZZ"].line

        with pytest.raises(Refused, match="CONTROL_UNAVAILABLE"):
            first._localized("ok")

        assert designer.designer_labels("zz-ZZ").line is packs["zz-ZZ"].line
        assert designer.designer_labels.cache_info().misses == 3
        assert resources.native_files.cache_info().misses == 1


@pytest.mark.usefixtures("isolated_packs")
def test_native_pack_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not read other surfaces or infer native evidence from another locale."""
    from power_automate_mcp import designer
    from power_automate_mcp.automation import console

    monkeypatch.setattr(resources, "files", lambda _: tmp_path)
    locale = tmp_path / "data" / "locales" / "en-US"
    locale.mkdir(parents=True)
    other = locale.parent / "pt-BR"
    other.mkdir()
    path = other / "designer.json"
    path.write_text("{}", encoding="utf-8")
    (locale / "console.json").write_text('{"a":{"b":1,"b":2}}', encoding="utf-8")

    with pytest.raises(KeyError):
        designer.designer_labels("en-US")

    with pytest.raises(ValueError, match="Duplicate JSON"):
        console.console_packs()

    (locale / "console.json").write_text('{"edit":["Test","Test"]}', encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid Console"):
        console.console_packs()

    for invalid in (
        {},
        {"workspace": {"edit": " "}},
        {"counts": {"actions": ["A", "B"], "subflows": ["A", "C"]}},
        {"workspace": {"line": "("}},
        {"counts": {"actions": ["x"]}},
        {"subflow_count": "no capture"},
    ):
        path.write_text(json.dumps(invalid), encoding="utf-8")

        with pytest.raises(ValueError):
            designer.designer_labels("pt-BR")


def _stored_replace(root: Path) -> Path:
    records = root / "actions" / "text"
    labels = root / "locales" / "en-US" / "actions"
    records.mkdir(parents=True)
    labels.mkdir(parents=True)

    (labels / "text.json").write_text('{"text.replace":{"name":"Replace text"}}', encoding="utf-8")
    path = records / "replace_text.json"
    path.write_text(_action().model_dump_json(exclude_unset=True), encoding="utf-8")

    return path


def test_descriptive_variants(tmp_path: Path) -> None:
    """Keep description independent of permission to emit a variant."""
    path = _stored_replace(tmp_path)
    catalog = _load_resources(tmp_path)
    assert catalog.inventory() == (1, 2, 0)

    node = {
        "action": "text.replace",
        "parameters": {"use_regex": True, "text": "Hello", "find": "H", "replacement": "Y"},
        "outputs": {"result": "Result"},
    }

    request = Describe(action="text.replace")
    description = catalog.describe(request)
    assert catalog.search(Search(query="Text.Replace.ReplaceTextWithRegex")).total == 1
    assert serialize(catalog, {"actions": node}).diagnostics[0].code == "UNSUPPORTED_ACTION"

    record = json.loads(path.read_bytes())
    record["variants"]["regex"]["emission"] = {}
    path.write_text(json.dumps(record), encoding="utf-8")
    catalog = _load_resources(tmp_path)

    assert catalog.inventory() == (1, 2, 1)
    updated = catalog.describe(request)
    assert updated.authoring.keys() == {"regex"}
    assert updated.model_copy(update={"authoring": {}}) == description
    assert serialize(catalog, {"actions": node}).status == "complete"
    node["parameters"] = {"use_regex": False}
    assert serialize(catalog, {"actions": node}).diagnostics[0].code == "UNSUPPORTED_VARIANT"

    with pytest.raises(ValidationError, match="emission"):
        ActionDefinition.model_validate(record)


@pytest.mark.parametrize(
    "policy",
    [
        None,
        [],
        {"unknown": True},
        {"references": ["missing"]},
        {"optional": ["comparison_type"]},
        {"optional_outputs": ["missing"]},
        {"modifies": ["text"], "references": ["text"]},
        {"order": ["text"]},
        {"enums": {"comparison_type": {"ordinal": "Text.TextComparisonType.Ordinal"}}},
        {"minimum": {"text": 0}},
        {"fixed": {"ignore_case": "false"}},
        {"defaults": {"replacement": 42}},
    ],
)
def test_invalid_stored_policy(tmp_path: Path, policy: object) -> None:
    """Check policy shapes and references against their specific owning variant."""
    path = _stored_replace(tmp_path)
    record = json.loads(path.read_bytes())
    record["variants"]["regex"]["emission"] = policy
    path.write_text(json.dumps(record), encoding="utf-8")

    with pytest.raises(ValueError):
        _load_resources(tmp_path)


def test_duplicate_policy(tmp_path: Path) -> None:
    """Reject competing emission declarations before projection."""
    path = _stored_replace(tmp_path)
    source = path.read_text(encoding="utf-8")
    duplicate = source.replace('"regex":{', '"regex":{"emission":{},"emission":{},')
    path.write_text(duplicate, encoding="utf-8")

    with pytest.raises(ValueError, match="Duplicate JSON key"):
        _load_resources(tmp_path)


def test_single_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read each action once and leave native resources to their own adapters."""
    from power_automate_mcp import catalog

    reader = Mock(wraps=resources.read_resource)
    monkeypatch.setattr(catalog, "read_resource", reader)
    loaded = catalog.load_catalog()
    paths = [entry.args[0] for entry in reader.call_args_list]

    assert len(paths) == len(set(paths))
    assert len(paths) == len(loaded.native_identities()) + 26
    assert not {"console.json", "designer.json"}.intersection(path.name for path in paths)


def test_selector_membership_matches_variant_conditions() -> None:
    """A conditional selector must be present in exactly the variants that constrain it."""
    definition = load_catalog().authoring("ocr.extract_text_with_ocr")
    assert definition is not None
    action, _ = definition
    record = action.model_dump(exclude_unset=True)
    choices = record["available_in"]["wait_for_image"]
    inactive = next(key for key in action.variants if key not in choices)

    for invalid in (choices[1:], [*choices, inactive], [*choices, choices[0]]):
        record["available_in"]["wait_for_image"] = invalid

        with pytest.raises(ValidationError, match="available_in.wait_for_image"):
            ActionDefinition.model_validate(record)
