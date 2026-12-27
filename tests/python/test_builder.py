"""Offline compilation tests using only synthetic, locally owned evidence."""

import hashlib
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from tools.catalog.compare import compare
from tools.catalog.compiler import Record, compile_catalog, digest, encode, identity
from tools.catalog.ingest import apply_priorities, attach_reference, inventory, read_json
from tools.catalog.models import Dataset, Observation

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "catalog"


def _example(name: str = "baseline") -> Record:
    result: Record = read_json(FIXTURES / f"{name}.json")

    return result


def _compile(data: Record) -> Record:
    return compile_catalog(Dataset.model_validate(data))


def test_determinism_and_coverage() -> None:
    """Count each action once and keep candidate matches distinct from observations."""
    data = _example()
    first = _compile(data)
    data["actions"].reverse()
    data["candidates"].reverse()
    second = _compile(data)

    assert encode(first) == encode(second)
    assert compare(first, second)["changed"] == {}

    content = first["content"]
    counts = content["coverage"]["all"]
    assert counts["inventory"] == 2
    assert counts["matched"] == counts["one_to_many"] == counts["normalized"] == 1
    assert counts["reviewed"] == counts["readback"] == counts["native"] == 1
    assert counts["rendering"] == counts["insertion"] == counts["execution"] == 0
    assert content["coverage"]["by_category"]["Demo"]["inventory"] == 2
    assert content["coverage"]["by_priority"]["P1"]["matched"] == 1

    scan = next(a for a in content["actions"].values() if a["id"] == "Demo.Scan")
    assert "parameters" not in scan and "review" not in scan
    assert not scan["variants"] and len(scan["edges"]) == 2
    assert "Demo.Scan.Fast" not in content["lookup"]["technical"]
    assert content["lookup"]["technical"]["demo.check"] == content["lookup"]["terms"]["check"]


def test_reviewed_documentation() -> None:
    """Keep documentation order independent of the dataset attribution."""
    data = _example()
    links = data["actions"][1]["review"]["definition"]["references"]
    links.append(links[0] | {"url": "https://example.org/demo#details"})

    content = _compile(data)["content"]
    check = next(action for action in content["actions"].values() if "review" in action)

    assert check["review"]["definition"]["references"] == links
    assert content["reference"]["revision"] == data["reference"]["revision"]


def test_review_separation() -> None:
    """Approval, technical checks and native evidence are independent."""
    data = _example()
    data.pop("reference")
    data.pop("candidates")
    action = data["actions"][1]
    action["review"]["redistribution"] = "private"
    counts = _compile(data)["content"]["coverage"]["all"]

    assert counts["reviewed"] == 1 and counts["review_approved"] == 0
    assert counts["not_compared"] == 2 and counts["unmatched"] == 0

    action["review"]["definition"]["variants"]["basic"]["outputs"] = ["missing"]

    with pytest.raises(ValueError, match="outputs"):
        _compile(data)


def test_semantic_order_and_cycles() -> None:
    """Preserve argument order, reject cycles and keep output references scoped."""
    data = _example()
    leaf = data["actions"][1]
    variant = leaf["variants"][0]
    variant["arguments"].append("More")
    old = _compile(data)

    variant["arguments"].reverse()
    assert compare(old, _compile(data))["changed"]

    leaf["parameters"] = {
        "one": {"available_when": {"two": False}},
        "two": {"visible_when": {"one": True}},
    }

    with pytest.raises(ValueError, match="cycle"):
        _compile(data)

    del leaf["parameters"]
    leaf["verification"]["missing"] = {"execution": "synthetic"}

    with pytest.raises(ValueError, match="Unbound"):
        _compile(data)


def test_identities_and_kinds() -> None:
    """Preserve provider paths, kind boundaries, ambiguity and selector families."""
    data = _example()
    unsafe = "../CON:folder/leaf"
    data["actions"] = [
        {"id": unsafe, "path": ["Demo"]},
        {"id": "If.Demo.File", "path": ["Demo"]},
        {"id": "Demo.Scan", "path": ["one"]},
        {"id": "Demo.Scan", "path": ["two"]},
    ]
    data["candidates"].extend(
        [
            {"id": "Demo.File", "kind": "Action"},
            {"id": "demo.file.Yes", "kind": "Condition", "selector": "Yes"},
            {"id": unsafe, "kind": "Action"},
        ]
    )

    content = _compile(data)["content"]
    assert content["external_only"] == ["Demo.File"]
    assert content["coverage"]["all"]["ambiguous"] == 2
    assert content["coverage"]["all"]["normalized"] == 1

    node = Observation(id=unsafe, path=["Demo"])
    key = identity(node)
    assert len(key) == 64 and key.isalnum()
    assert key != identity(node, "category")
    assert content["actions"][key]["id"] == unsafe
    assert content["actions"][key]["match"] == "exact"


def test_zero_and_incomplete_fields() -> None:
    """Preserve unknown versus an explicitly observed empty parameter map."""
    data = _example()
    leaf = data["actions"][0]
    leaf.update(parameters={}, outputs={}, requires_connection=False, requires_license=None)
    content = _compile(data)["content"]
    assert content["coverage"]["all"]["parameters"] == 2

    row = next(a for a in content["actions"].values() if a["id"] == leaf["id"])
    assert row["parameters"] == row["outputs"] == {}
    assert row["requires_connection"] is False and row["requires_license"] is None

    leaf["parameters"] = {
        "mode": {"data_type": "boolean", "default": False},
        "size": {"minimum": 0, "unit": "bytes", "visible_when": {"mode": False}},
        "text": {"default": "", "state": "disabled"},
    }
    baseline = _compile(data)
    counts = baseline["content"]["coverage"]["all"]
    assert counts["numeric_limits"] == counts["conditions"] == 1

    leaf["parameters"]["size"]["visible_when"]["mode"] = "false"

    with pytest.raises(ValueError, match="conditional"):
        _compile(data)

    leaf["parameters"]["size"]["visible_when"] = {"missing": False}

    with pytest.raises(ValueError, match="conditional"):
        _compile(data)


def test_collisions_and_integrity() -> None:
    """Reject duplicate identities, ambiguous aliases and tampered artifacts."""
    data = _example()
    scan, reviewed = data["actions"]
    scan["aliases"] = ["term"]
    reviewed["aliases"] = ["TERM"]

    with pytest.raises(ValueError, match="Ambiguous alias"):
        _compile(data)

    reviewed["aliases"] = []
    data["actions"].append(deepcopy(scan))

    with pytest.raises(ValueError, match="identity"):
        _compile(data)

    data["actions"][-1] = {**reviewed, "path": ["Other"]}

    with pytest.raises(ValueError, match="canonical"):
        _compile(data)

    data = _example()
    data["candidates"].append(data["candidates"][0])

    with pytest.raises(ValueError, match="Duplicate external"):
        _compile(data)

    original = _compile(_example())
    bad = deepcopy(original)
    bad["content"]["coverage"]["all"]["inventory"] = 999

    with pytest.raises(ValueError, match="checksum"):
        compare(original, bad)

    bad["sha256"] = digest(bad["content"])

    with pytest.raises(ValueError, match="Inconsistent"):
        compare(original, bad)


def test_preservation() -> None:
    """Partial scans cannot replace a verified baseline or assert removals."""
    original = _compile(_example())
    immutable = encode(original)
    partial = _example("partial")
    plan = compare(original, _compile(partial))

    assert not plan["removed"]
    assert list(plan["changed"].values()) == [["~/enabled"]]
    (key,) = plan["unconfirmed"]
    assert key in plan["stale"]
    assert plan["preserved"][key] == digest(original["content"]["actions"][key])
    assert original["content"]["actions"][key]["verification"]

    partial["complete"] = True
    partial["actions"].append({"id": "Demo.New", "path": ["Demo"]})
    plan = compare(original, _compile(partial))
    assert plan["removed"] == [key] and len(plan["added"]) == 1
    assert encode(original) == immutable


def test_semantic_changes() -> None:
    """Report field drift and conflicting observations without disclosing payloads."""
    data = _example()
    action = data["actions"][1]
    action["parameters"] = {"mode": {"default": False, "data_type": "boolean"}, "old": {}}
    old = _compile(data)

    action["parameters"] = {
        "mode": {"default": 0, "data_type": "number", "options": ["one"]},
        "new": {},
    }
    action["outputs"] = {"result": {"available_when": {"mode": "one"}}}
    action["variants"][0]["arguments"].append("Unexpected")
    action["verification"] = {}
    updated = _compile(data)
    plan = compare(old, updated)

    (paths,) = plan["changed"].values()
    assert {
        "+/parameters/new",
        "-/parameters/old",
        "~/parameters/mode/default",
        "~/parameters/mode/data_type",
        "+/parameters/mode/options",
        "+/outputs",
        "~/variants/Demo.Check.Basic/arguments",
    } <= set(paths)
    assert plan["stale"] and plan["conflicts"]
    assert b"Unexpected" not in encode(plan)


def _write(path: Path, value: object) -> str:
    payload = encode(value)
    path.write_bytes(payload)

    return hashlib.sha256(payload).hexdigest()


def test_snapshot(tmp_path: Path) -> None:
    """Join a hashed inventory with a form, transitions, a variant and an external source."""
    (tmp_path / "locales").mkdir()
    (tmp_path / "forms").mkdir()
    node = {
        "id": "Demo.Check",
        "path": [],
        "kind": "action",
        "level": 0,
        "enabled": True,
        "sources": [],
    }
    inputs = {
        "inventory.json": [node],
        "locales/en-US.json": {"aliases": {"test": "Demo.Check"}, "anchors": {}},
        "locales/en-US.labels.json": {'["action","Demo.Check"]': {"label": "Check", "help": ""}},
        "forms/check.json": {
            "id": "Demo.Check",
            "path": [],
            "label": "Check",
            "fields": [],
            "status": "observed",
            "dependency_state": "bounded",
        },
        "combo_transitions.json": [
            {
                "query": "Check",
                "initial": "a",
                "selected": "b",
                "added": ["field"],
                "removed": [],
                "changed": {},
            }
        ],
        "variants.json": [{"id": "Demo.Check", **_example()["actions"][1]["variants"][0]}],
        "sources.json": {"references": []},
    }
    manifest: Record = {
        "schema_version": 1,
        "catalog_version": "1",
        "pad_version": "example",
        "evidence": "synthetic",
        "locale": {"language": "en-US", "conflict": False},
        "coverage": {
            "inventory": "partial",
            "actions": 1,
            "forms": 1,
            "variants": 1,
            "disabled": 0,
            "roots": 0,
            "subcategories": 0,
        },
        "files": {k: _write(tmp_path / k, v) for k, v in inputs.items()},
    }
    pin = _write(tmp_path / "manifest.json", manifest)
    data = inventory(tmp_path, pin)
    assert not data.complete and data.actions[0].aliases == ["test"]

    reference = tmp_path / "reference.json"
    sha = _write(
        reference,
        {
            "pad_build": "example",
            "license": "synthetic",
            "actions": [
                {
                    "actionId": "Demo.Check.Basic",
                    "selector": "Basic",
                    "kind": "Action",
                    "input_params": [
                        {"name": "Unknown", "type": "text"},
                        {"name": "Known", "type": "text", "default": None},
                    ],
                    "output_params": [],
                    "template": "do-not-copy",
                }
            ],
        },
    )
    metadata = tmp_path / "metadata.json"
    _write(
        metadata,
        {
            "repository": "example",
            "commit": "1",
            "files": {reference.name: {"sha256": sha, "bytes": reference.stat().st_size}},
        },
    )
    linked = attach_reference(data, reference, metadata, "example")
    enriched = apply_priorities(linked, {"source": "1", "local": [{**node, "priority": "P0"}]})
    built = compile_catalog(enriched)
    counts = built["content"]["coverage"]["all"]
    assert counts["transitions"] == counts["native"] == counts["conflicts"] == 1
    assert b"do-not-copy" not in encode(built)

    inputs = built["content"]["candidates"]["Demo.Check.Basic"]["inputs"]
    assert "default" not in inputs[0] and inputs[1]["default"] is None

    changed = enriched.model_dump(exclude_unset=True)
    changed["candidates"][0]["inputs"][0]["default"] = None
    updated = _compile(changed)

    assert "candidates" in compare(built, updated)["metadata"]

    reference.write_bytes(b"{}")

    with pytest.raises(ValueError, match="digest"):
        attach_reference(data, reference, metadata, "example")

    (tmp_path / "inventory.json").write_bytes(b"[]")

    with pytest.raises(ValueError, match="digest"):
        inventory(tmp_path)

    manifest["files"] = {"../escape.json": "0" * 64}
    _write(tmp_path / "manifest.json", manifest)

    with pytest.raises(ValueError, match="Unsafe"):
        inventory(tmp_path)


def test_command(tmp_path: Path) -> None:
    """Exercise both commands, exclusive creation and safe input rejection."""

    def run(*args: str | Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "tools.catalog", *args],
            capture_output=True,
            text=True,
            timeout=20,
        )

    old, new = tmp_path / "old.json", tmp_path / "new.json"
    report = tmp_path / "report.json"

    for name, out in (("baseline", old), ("partial", new)):
        assert run("build", "--input", FIXTURES / f"{name}.json", "--out", out).returncode == 0

    before = old.read_bytes()
    assert run("diff", old, new, "--out", report).returncode == 0
    assert read_json(report)["preserved"]
    assert run("build", "--input", FIXTURES / "partial.json", "--out", old).returncode != 0
    assert old.read_bytes() == before

    invalid = tmp_path / "bad.json"
    invalid.write_text('{"canary":"canary","canary":1}', encoding="utf-8")
    result = run("build", "--input", invalid, "--out", tmp_path / "bad-output.json")
    assert result.returncode != 0
    assert "canary" not in result.stdout + result.stderr
    assert not (tmp_path / "bad-output.json").exists()


def test_relocation() -> None:
    """Retain both identities and field changes across compatible builds."""
    data = _example()
    original = _compile(data)
    action = data["actions"][1]
    old_key = identity(Observation.model_validate(action))

    data["source"]["build"] = "2.0"
    action.update(path=["Moved"], enabled=False)
    new_key = identity(Observation.model_validate(action))
    current = _compile(data)
    plan = compare(original, current)

    assert plan["relocated"] == {
        old_key: {"current": new_key, "previous_path": ["Demo"], "current_path": ["Moved"]}
    }
    assert plan["changed"][old_key] == ["~/enabled", "~/path"]
    assert old_key in plan["stale"] and old_key in plan["preserved"]
    assert not plan["removed"] and not plan["added"]

    data["actions"].reverse()
    assert encode(compare(original, _compile(data))) == encode(plan)

    action["variants"][0]["arguments"] = []
    conflict = compare(original, _compile(data))

    assert not conflict["relocated"] and not conflict["removed"]
    assert old_key in conflict["unconfirmed"] and new_key in conflict["unresolved"]


def test_ambiguous_move() -> None:
    """Even one unmatched pair can share an ID with a stationary observation."""
    data = _example()
    data.pop("reference")
    data.pop("candidates")
    data["actions"].append({"id": "Demo.Scan", "path": ["Other"]})
    old = _compile(data)
    data["actions"][0]["path"] = ["Moved"]
    plan = compare(old, _compile(data))

    assert not plan["relocated"] and not plan["removed"] and not plan["added"]
    assert len(plan["unconfirmed"]) == len(plan["unresolved"]) == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("scope", None),
        ("scope", "filtered"),
        ("locale", "fr-FR"),
        ("method", "different"),
        ("execution_mode", "other"),
        ("name", "different"),
        ("build", "unknown"),
        ("limitations", ["restricted"]),
    ],
)
def test_incompatible_inventory(field: str, value: object) -> None:
    """Completeness alone does not establish membership changes."""
    data = _example()
    old = _compile(data)
    data["source"][field] = value
    data["actions"].pop()
    plan = compare(old, _compile(data))

    assert field in plan["comparison_blockers"]
    assert not plan["removed"]
    assert plan["unconfirmed"] == list(plan["preserved"])


def test_default_presence() -> None:
    """Preserve omitted, null and falsy defaults through rebuilding and comparison."""
    data = _example()
    data["actions"][0]["parameters"] = {"value": {}}
    baseline = _compile(data)
    hashes = {baseline["sha256"]}

    for value in (None, False, 0, ""):
        data["actions"][0]["parameters"]["value"]["default"] = value
        current = _compile(data)
        hashes.add(current["sha256"])

        assert list(compare(baseline, current)["changed"].values()) == [
            ["+/parameters/value/default"]
        ]
        assert not compare(current, current)["changed"]

    assert len(hashes) == 5

    baseline["content"]["schema"] = 1
    baseline["sha256"] = digest(baseline["content"])

    with pytest.raises(ValueError, match="schema"):
        compare(baseline, baseline)


def test_evidence_cannot_enable_emission() -> None:
    """A reviewed external record still carries only descriptive fields."""
    data = _example()
    data["actions"][1]["review"]["definition"]["variants"]["basic"]["emission"] = {}

    with pytest.raises(ValueError, match="emission"):
        _compile(data)
