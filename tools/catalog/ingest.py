"""Read local inventories and pinned classic reference data without running source code."""

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from power_automate_mcp.resources import unique_keys

from . import EvidenceError
from .compiler import Record, identity
from .models import (
    Candidate,
    Dataset,
    Digest,
    Form,
    Native,
    Node,
    Observation,
    Parameter,
    Source,
    Transition,
)


def _reject_constant(_: str) -> None:
    raise EvidenceError("Nonfinite JSON constant")


def read_json(path: Path, expected: str | None = None) -> Any:
    """Decode an untrusted JSON boundary, checking bytes before parsing when pinned."""
    raw = path.read_bytes()

    if expected is not None and hashlib.sha256(raw).hexdigest() != expected:
        raise EvidenceError("Input digest mismatch")

    return json.loads(
        raw.decode("utf-8-sig"), object_pairs_hook=unique_keys, parse_constant=_reject_constant
    )


def _files(root: Path, manifest: Record) -> Record:
    documents = {}
    hashes = TypeAdapter(dict[str, Digest]).validate_python(manifest["files"], strict=True)

    for name, checksum in hashes.items():
        if not re.fullmatch(
            r"(?:(?:forms|locales)/)?[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.json", name
        ):
            raise EvidenceError("Unsafe manifest path")

        path = root / name

        if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", path.name.split(".")[0], re.I):
            raise EvidenceError("Reserved manifest target")

        if not path.resolve().is_relative_to(root.resolve()):
            raise EvidenceError("Unsafe manifest target")

        documents[name] = read_json(path, checksum)

    return documents


def inventory(root: Path, expected: str | None = None) -> Dataset:
    """Validate a version-one manifest, then join forms, native evidence and labels."""
    manifest = read_json(root / "manifest.json", expected)

    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise EvidenceError("Unsupported inventory schema")

    if manifest["locale"]["conflict"] is not False:
        raise EvidenceError("Unsupported inventory schema or locale conflict")

    files = _files(root, manifest)
    language = manifest["locale"]["language"]
    locale = files[f"locales/{language}.json"]
    labels = files[f"locales/{language}.labels.json"]
    actions: list[Observation] = []
    groups: list[Node] = []
    keys = set()

    for item in files["inventory.json"]:
        kind = item["kind"]
        key = json.dumps(
            [kind, *item["path"], item["id"]], separators=(",", ":"), ensure_ascii=False
        )

        if key in keys or item["level"] != len(item["path"]):
            raise EvidenceError("Duplicate or inconsistent inventory entry")

        keys.add(key)
        node = Node(
            id=item["id"],
            path=item["path"],
            enabled=item["enabled"],
            sources=item["sources"],
            label=labels[key]["label"],
            help=labels[key]["help"],
        )

        if kind == "category":
            groups.append(node)

        elif kind == "action":
            actions.append(Observation(**node.model_dump(), aliases=[], variants=[]))

        else:
            raise EvidenceError("Unknown inventory node kind")

    if keys != labels.keys():
        raise EvidenceError("Unbound labels")

    by_id: dict[str, list[Observation]] = defaultdict(list)

    for action in actions:
        by_id[action.id].append(action)

    for alias, identifier in locale["aliases"].items():
        (owner,) = by_id[identifier]
        owner.aliases.append(alias)

    forms: dict[str, Form] = {}

    for name, record in files.items():
        if not name.startswith("forms/"):
            continue

        (owner,) = [a for a in by_id[record["id"]] if a.path == record["path"]]

        if identity(owner) in forms or owner.label != record["label"]:
            raise EvidenceError("Conflicting form evidence")

        details = {k: v for k, v in record.items() if k not in {"id", "label", "path"}}
        details.setdefault("dependencies", [])
        forms[identity(owner)] = Form.model_validate(details)

    for event in files["combo_transitions.json"]:
        (owner,) = [a for a in actions if a.label == event["query"]]
        form = forms[identity(owner)]
        form.dependencies.append(
            Transition(
                trigger=event["query"],
                previous=event["initial"],
                selected=event["selected"],
                added=event["added"],
                removed=event["removed"],
                changed=event["changed"],
            )
        )

    for variant in files["variants.json"]:
        (owner,) = by_id[variant["id"]]
        native = Native.model_validate({k: variant[k] for k in Native.model_fields})

        if any(v.signature == native.signature for v in owner.variants):
            raise EvidenceError("Duplicate signature")

        owner.variants.append(native)

    actions = [
        a.model_copy(update={"form": forms[identity(a)]}) if identity(a) in forms else a
        for a in actions
    ]
    counts = manifest["coverage"]
    measured = {
        "actions": len(actions),
        "disabled": sum(a.enabled is False for a in actions),
        "roots": sum(not g.path for g in groups),
        "subcategories": sum(bool(g.path) for g in groups),
        "forms": sum(a.form is not None for a in actions),
        "variants": sum(len(a.variants) for a in actions),
    }

    if any(type(counts[k]) is not int or counts[k] != v for k, v in measured.items()):
        raise EvidenceError("Manifest count mismatch")

    source = Source(
        name=manifest["evidence"],
        revision=manifest["catalog_version"],
        method="inventory",
        scope=manifest.get("scope"),
        execution_mode=manifest.get("execution_mode"),
        limitations=manifest.get("limitations", []),
        locale=language,
        build=manifest["pad_version"],
        redistribution="private",
        references=files["sources.json"]["references"],
    )

    return Dataset(
        source=source,
        complete=counts["inventory"] == "COMPLETE_FOR_OBSERVED_INSTALLATION",
        actions=actions,
        categories=groups,
        anchors=locale["anchors"],
    )


def _parameter(item: Record) -> Parameter:
    # Templates, examples, expressions and validation code are outside this projection.
    return Parameter(
        native_name=item["name"],
        data_type=item["type"],
        required=item.get("required"),
        options=item.get("enumValues"),
        **({"default": item["default"]} if "default" in item else {}),
        default_variable=item.get("defaultVariable"),
    )


def attach_reference(dataset: Dataset, path: Path, metadata: Path, attribution: str) -> Dataset:
    """Project technical candidate facts from a pinned knowledge base."""
    pin = read_json(metadata)
    entry = pin["files"][path.name]
    checksum = TypeAdapter(Digest).validate_python(entry["sha256"], strict=True)
    data = read_json(path, checksum)

    if path.stat().st_size != entry["bytes"] or dataset.reference or dataset.candidates:
        raise EvidenceError("Invalid reference size or duplicate source")

    source = Source(
        name=pin["repository"],
        revision=pin["commit"],
        version=data.get("version"),
        method="classic_reference",
        build=data["pad_build"],
        license=data["license"],
        attribution=attribution,
        redistribution="private",
    )
    candidates = [
        Candidate(
            id=item["actionId"],
            selector=item["selector"],
            kind=item["kind"],
            inputs=[_parameter(p) for p in item["input_params"]],
            outputs=[_parameter(p) for p in item["output_params"]],
        )
        for item in data["actions"]
    ]

    return dataset.model_copy(update={"reference": source, "candidates": candidates})


def apply_priorities(dataset: Dataset, crosswalk: Record) -> Dataset:
    """Join historical priorities only by complete native identity and source revision."""
    if not dataset.reference or dataset.reference.revision != crosswalk["source"]:
        raise EvidenceError("Reference revision mismatch")

    priorities = {(tuple(x["path"]), x["id"]): x["priority"] for x in crosswalk["local"]}

    if len(priorities) != len(crosswalk["local"]) or len(priorities) != len(dataset.actions):
        raise EvidenceError("Incomplete or duplicate crosswalk")

    actions = []

    for action in dataset.actions:
        priority = priorities[tuple(action.path), action.id]

        if action.priority is not None and action.priority != priority:
            raise EvidenceError("Conflicting priority assignments")

        actions.append(
            Observation.model_validate(
                {**action.model_dump(exclude_unset=True), "priority": priority}
            )
        )

    return dataset.model_copy(update={"actions": actions})
