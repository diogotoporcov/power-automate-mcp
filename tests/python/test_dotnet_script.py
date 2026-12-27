"""Compare classic .NET script authoring with independent Designer copies."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp import authoring, robin
from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.models import Describe, Search
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
ACTION = "scripting.run_dot_net_script"
CASES = json.loads((Path(__file__).parents[1] / "fixtures" / "dotnet_script.json").read_bytes())


def test_documented_requests() -> None:
    """Validate the guide's complete JSON requests against the authoring contract."""
    docs = Path(__file__).parents[2] / "docs"
    guides = [docs / "dotnet-script.md", *(docs / "dotnet").glob("*.md")]
    validator = Draft202012Validator(authoring.Request.model_json_schema())
    requests = [
        json.loads(body)
        for guide in guides
        for body in re.findall(
            r"^```json\n(.*?)^```", guide.read_text(encoding="utf-8"), re.M | re.S
        )
    ]

    assert requests

    for request in requests:
        validator.validate(request)
        result = serialize(CATALOG, request)

        assert result.status == "complete"
        assert result.robin and "Scripting.RunDotNetScript " in result.robin


def script(*items: dict[str, object], **fields: object) -> dict[str, object]:
    """Construct a conventional action with ordered parameters."""
    parameters = {
        "script": "// example",
        "script_parameters": {"kind": "dotnet_parameters", "items": list(items)},
        **fields,
    }

    return {"action": ACTION, "parameters": parameters}


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_copies(case: dict[str, Any]) -> None:
    """Compare syntax, including a copy with imports that VB rejects at runtime."""
    Draft202012Validator(authoring.Request.model_json_schema()).validate(case["request"])
    result = serialize(CATALOG, case["request"])

    assert result.robin == case["robin"]
    assert result.robin and len(robin.actions(result.robin)) == result.logical_count == 1


@pytest.mark.parametrize("query", ["C#", "VB.NET", "Run .NET script", "Scripting.RunDotNetScript"])
def test_lookup(query: str) -> None:
    """Expose one signature for both compilers."""
    assert CATALOG.search(Search(query=query)).matches[0].id == ACTION

    for language in ("csharp", "vb_net"):
        detail = CATALOG.describe(Describe(action=ACTION, inputs={"language": language}))
        assert str(detail.references[0].url).endswith("/scripting#rundotnetscript")
        assert detail.variants["default"].signature == "Scripting.RunDotNetScript"
        assert detail.parameters["script_parameters"].kind == "dotnet_parameters"


def test_scope() -> None:
    """Keep all inputs external until the final output bindings."""
    target: dict[str, object] = {
        "name": "target",
        "type": "dynamic",
        "direction": "out",
        "output": "Photo",
    }
    source: dict[str, object] = {
        "name": "source",
        "type": "dynamic",
        "direction": "in",
        "input": {"var": "Photo"},
    }
    node = script(target, source, script="target = source;")
    result = serialize(CATALOG, {"actions": node})

    assert result.dependencies.variables == result.dependencies.produced == ["Photo"]
    assert result.robin and result.robin.endswith(
        "@'name:source': Photo @'type:source': $'''Dynamic''' "
        "@'direction:source': $'''In''' @target=> Photo"
    )

    failed = serialize(CATALOG, {"actions": node, "context": {"complete": True}})
    assert failed.robin is None and failed.diagnostics[0].code == "UNRESOLVED_REFERENCE"


def test_composed_text() -> None:
    """Only explicit variable segments expand in paths and code."""
    folder = {"kind": "interpolated", "parts": [{"var": "Base"}, "\\DLL folder"]}
    code = {"kind": "interpolated", "parts": ["// 50% ", {"var": "Text"}, "\nint x = 5 % 2;"]}
    result = serialize(CATALOG, {"actions": script(reference_root_path=folder, script=code)})

    assert result.dependencies.used == ["Base", "Text"]
    assert result.robin and result.robin.endswith(
        "ReferenceRootPath: $'''%Base%\\\\DLL folder''' "
        "Script: $'''// 50%% %Text%\nint x = 5 %% 2;'''"
    )


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_source(newline: str) -> None:
    """Preserve code lines while normalizing the compiler's namespace separator."""
    code = newline.join(['// λ "quoted" %Name%', "", r"""    var s = @"\d+";""", "// '''"])
    node = script(script=code, imports="System" + newline + "System.IO")
    result = serialize(CATALOG, {"actions": node})

    assert result.robin and "System\r\nSystem.IO" in result.robin
    assert result.robin.endswith(
        newline.join(
            [r"""// λ \"quoted\" %%Name%%""", "", r"""    var s = @\"\\d+\";""", r"// \'\'\''''"]
        )
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"language": "vb"},
        {"script": ""},
        {"script": {"kind": "interpolated", "parts": ["  "]}},
        {"description": {"var": "Summary"}},
        {"script_parameters": []},
        {"script_parameters": {"kind": "table", "columns": [], "rows": []}},
        {"imports": {"kind": "interpolated", "parts": []}},
    ],
)
def test_invalid_fields(fields: dict[str, Any]) -> None:
    """Reject unsupported shapes atomically."""
    assert serialize(CATALOG, {"actions": script(**fields)}).robin is None


@pytest.mark.parametrize(
    "change",
    [
        {"name": "1bad"},
        {"name": "bad'"},
        {"name": "FIRST"},
        {"direction": "out"},
        {"direction": "in_out"},
        {"input": None},
        {"output": "X"},
        {"type": "int"},
    ],
)
def test_invalid_row(change: dict[str, Any]) -> None:
    """Reject duplicate identifiers and inconsistent bindings."""
    first = {"name": "first", "direction": "in", "type": "integer", "input": 0}
    second = {**first, "name": "second", **change}
    result = serialize(CATALOG, {"actions": [script(), script(first, second)]})

    assert result.robin is None and not result.dependencies.produced


def test_direct_and_interpolated_source() -> None:
    """A variable operand and a single substitution have different Robin spellings."""
    code = {"var": "Code"}
    parts = {"kind": "interpolated", "parts": [code]}
    nodes = [script(script=value) for value in (code, parts, "%Code%")]
    result = serialize(CATALOG, {"actions": nodes})

    assert result.dependencies.used == ["Code"]
    assert result.robin and result.logical_count == 3
    assert [row.split(" Script: ")[1] for row in result.robin.splitlines()] == [
        "Code",
        "$'''%Code%'''",
        "$'''%%Code%%'''",
    ]


def test_direct_dependencies() -> None:
    """Read all parameter sources before assigning the same PAD output twice."""
    first: dict[str, object] = {
        "name": "answer",
        "direction": "out",
        "type": "integer",
        "output": "Code",
    }
    second: dict[str, object] = {
        "name": "other",
        "direction": "in_out",
        "type": "integer",
        "input": {"var": "Code"},
        "output": "Code",
    }
    node = script(
        first,
        second,
        imports={"var": "Namespaces"},
        reference_root_path={"var": "Folder"},
        script={"var": "Code"},
        description="%Label%",
    )
    result = serialize(CATALOG, {"actions": node})

    assert result.dependencies.variables == ["Namespaces", "Folder", "Code"]
    assert result.dependencies.produced == ["Code"]
    assert [warning.code for warning in result.warnings] == ["DUPLICATE_OUTPUT_VARIABLE"]

    for key, names in [
        ("imports", []),
        ("reference_root_path", ["Namespaces"]),
        ("script", ["Namespaces", "Folder"]),
    ]:
        failed = serialize(
            CATALOG, {"actions": node, "context": {"complete": True, "variables": names}}
        )
        assert failed.diagnostics[0].path == f"/actions/parameters/{key}/var"
        assert failed.robin is None and not failed.dependencies.used


def test_note_boundaries() -> None:
    """Keep physical source lines and both directives attached to one occurrence."""
    note = "O'Brien \"λ\" 50% C:\\work\\a\r\n@@CustomNote: 'text'"
    node = script(description=note, script="// x\n\tint i = 0;") | {"metadata": {"note": note}}
    result = serialize(CATALOG, {"actions": [node, script()], "separator": "lf"})

    assert result.robin and result.logical_count == 2
    first, second = robin.actions(result.robin)
    attrs, body = robin.metadata(first)
    assert list(attrs) == ["@@CustomSummary", "@@CustomNote"]
    assert attrs["@@CustomNote"] == note.replace("\r\n", "\n")
    assert body.endswith("\n\tint i = 0;'''")
    assert not robin.metadata(second)[0]


@pytest.mark.parametrize("note", [None, {"var": "Private"}, 1, "\x00", "\r", "x" * 1025])
def test_bad_notes(note: object) -> None:
    """Reject unsupported occurrence values without returning source text."""
    node = script(script="Private") | {"metadata": {"note": note}}
    result = serialize(CATALOG, {"actions": [script(), node]})

    assert result.robin is None and "Private" not in result.model_dump_json()
    assert result.diagnostics[0].path == "/actions/1/metadata/note"


@pytest.mark.parametrize("key", ["logging", "name", "enabled"])
def test_script_metadata_is_scoped(key: str) -> None:
    """Only the script note extends conventional occurrences."""
    node = script() | {"metadata": {key: False}}
    other = {"action": "scripting.run_python_script", "metadata": {"note": "text"}}

    for invalid in [node, other]:
        request = {"actions": invalid}
        assert not Draft202012Validator(authoring.Request.model_json_schema()).is_valid(request)
        assert serialize(CATALOG, request).diagnostics[0].code == "UNSUPPORTED_METADATA"


@pytest.mark.parametrize("language", ["csharp", "vb_net"])
def test_source_limit(language: str) -> None:
    """Permit tabs inside source without relaxing ordinary string validation."""
    source = "\t" + "x" * 32767
    accepted = serialize(CATALOG, {"actions": script(script=source, language=language)})
    assert accepted.robin and source in accepted.robin

    for field in ["imports", "reference_root_path", "description"]:
        assert serialize(CATALOG, {"actions": script(**{field: source})}).robin is None

    failed = serialize(CATALOG, {"actions": script(script=source + "x")})
    assert failed.diagnostics[0].code == "LIMIT_EXCEEDED"


def test_interpolated_diagnostic() -> None:
    """Point at the offending segment and keep the batch atomic."""
    parts = {"kind": "interpolated", "parts": ["Private", {"var": "1bad"}]}
    result = serialize(CATALOG, {"actions": [script(), script(script=parts)]})

    assert result.diagnostics[0].path == "/actions/1/parameters/script/parts/1/var"
    assert result.robin is None and "Private" not in result.model_dump_json()
