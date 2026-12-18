"""Normalize evidence, compute candidate relationships and measure coverage."""

import hashlib
import json
from collections import Counter, defaultdict
from typing import Any

from power_automate_mcp.catalog import Catalog
from power_automate_mcp.models import Labels

from . import EvidenceError
from .models import Candidate, Dataset, Node, Observation

ARTIFACT_SCHEMA = 2

# Dynamic dictionaries are confined to the JSON artifact and comparison boundary.
type Record = dict[str, Any]


def encode(value: object) -> bytes:
    """Return canonical UTF-8 JSON, preserving array order."""
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(value: object) -> str:
    """Identify canonical content without using native strings as file names."""
    return hashlib.sha256(encode(value)).hexdigest()


def identity(node: Node, kind: str = "action") -> str:
    """Distinguish a group and a leaf even when both share a native ID."""
    return digest([kind, *node.path, node.id])


def _family(identifier: str) -> tuple[str, str]:
    prefix, dot, rest = identifier.partition(".")
    kinds = {"If": "Condition", "Wait": "Wait", "While": "While"}

    if dot and prefix in kinds:
        return kinds[prefix], rest.casefold()

    return "Action", identifier.casefold()


def _index(candidates: list[Candidate]) -> dict[tuple[str, str], list[str]]:
    index: dict[tuple[str, str], list[str]] = defaultdict(list)
    seen: set[str] = set()

    for candidate in candidates:
        if candidate.id in seen:
            raise EvidenceError("Duplicate external ID")

        seen.add(candidate.id)
        family = candidate.id

        if candidate.selector:
            family = family.removesuffix("." + candidate.selector)

        index[candidate.kind, family.casefold()].append(candidate.id)

    return index


def _normalize(node: Node) -> Record:
    data = node.model_dump(mode="json", exclude_unset=True)
    data["sources"] = sorted(node.sources)

    if isinstance(node, Observation):
        data["aliases"] = sorted(node.aliases)
        data["variants"] = {v.signature: v.model_dump() for v in node.variants}

        if node.form:
            form = data["form"]
            form["fields"].sort(key=encode)
            form["patterns"] = sorted(node.form.patterns)
            transitions = form.setdefault("dependencies", [])

            for change in transitions:
                change["added"].sort()
                change["removed"].sort()

            transitions.sort(key=encode)

        if node.review:
            for labels in data["review"]["locales"].values():
                for key in ("aliases", "keywords"):
                    if key in labels:
                        labels[key].sort()

    return data


def _validate(dataset: Dataset) -> None:
    if dataset.candidates and not (dataset.reference and dataset.reference.attribution):
        raise EvidenceError("Missing external attribution")

    groups = {(*g.path, g.id) for g in dataset.categories}

    if len(groups) != len(dataset.categories):
        raise EvidenceError("Duplicate category identity")

    if dataset.anchors.keys() - {g.id for g in dataset.categories}:
        raise EvidenceError("Unknown category anchor")

    if groups:
        for node in [*dataset.categories, *dataset.actions]:
            if node.path and tuple(node.path) not in groups:
                raise EvidenceError("Missing parent category")

    definitions = []
    locales: dict[str, dict[str, Labels]] = {}
    aliases: dict[str, str] = {}
    canonical: set[str] = set()

    for action in dataset.actions:
        key = identity(action)

        for alias in action.aliases:
            if aliases.setdefault(alias.casefold(), key) != key:
                raise EvidenceError("Ambiguous alias")

        if not action.review:
            continue

        definition = action.review.definition

        if definition.id in canonical:
            raise EvidenceError("Duplicate canonical ID")

        canonical.add(definition.id)
        definitions.append(definition)

        for locale, labels in action.review.locales.items():
            locales.setdefault(locale, {})[definition.id] = labels

            for alias in labels.aliases:
                if aliases.setdefault(alias.casefold(), key) != key:
                    raise EvidenceError("Ambiguous alias")

    Catalog(definitions, locales)


def _conflicts(action: Observation, matches: list[Candidate]) -> list[str]:
    problems: set[str] = set()
    observed = {v.signature: v for v in action.variants}

    for candidate in matches:
        native = observed.get(candidate.id)

        if native:
            for fields, names in (
                (candidate.inputs, native.arguments),
                (candidate.outputs, native.outputs),
            ):
                if fields is not None and not set(names) <= {f.native_name for f in fields}:
                    problems.add("EXTERNAL_BINDING_CONFLICT")

    if action.review:
        definition = action.review.definition
        reviewed = {v.signature: v for v in definition.variants.values()}

        for signature, native in observed.items():
            variant = reviewed.get(signature)

            if variant is None:
                problems.add("UNREVIEWED_SIGNATURE")
                continue

            arguments = [definition.parameters[k].native_name for k in variant.parameter_order]
            outputs = [definition.outputs[k].native_name for k in variant.outputs]

            if native.arguments != arguments or native.outputs != outputs:
                problems.add("REVIEW_BINDING_CONFLICT")

    return sorted(problems)


def _metrics(action: Observation, row: Record) -> set[str]:
    flags = {"inventory", row["match"]}
    flags.add({True: "enabled", False: "disabled", None: "unknown"}[action.enabled])
    params = action.parameters
    review = action.review

    if action.form and action.form.status == "observed":
        flags.add("inspected")

        if action.form.dependencies:
            flags.add("transitions")

        if any(f.options is not None for f in action.form.fields):
            flags.add("options")

    if action.help or (action.form and action.form.help) or review:
        flags.add("description")

    if params is not None or review:
        flags.add("parameters")

    if action.outputs is not None or review:
        flags.add("outputs")

    if params is not None:
        if any(p.options is not None for p in params.values()):
            flags.add("options")

        if any(p.minimum is not None or p.maximum is not None for p in params.values()):
            flags.add("numeric_limits")

        if any(p.available_when or p.visible_when for p in params.values()):
            flags.add("conditions")

    if review:
        flags.add("reviewed")

        if any(p.options for p in review.definition.parameters.values()):
            flags.add("options")

        if review.redistribution == "approved":
            flags.add("review_approved")

        if any(p.available_when for p in review.definition.parameters.values()):
            flags.add("conditions")

    if action.variants:
        flags.add("native")

    if len(row["edges"]) > 1:
        flags.add("one_to_many")

    if row["edges"]:
        flags.add("matched")

    if row["diagnostics"]:
        flags.add("conflicts")

    for proof in action.verification.values():
        flags.update(proof)

    return flags


def _lookup(actions: dict[str, Observation]) -> Record:
    """Index observed identities and declared labels separately from external edges."""
    technical: dict[str, set[str]] = defaultdict(set)
    terms: dict[str, set[str]] = defaultdict(set)

    for key, action in actions.items():
        technical[action.id].add(key)

        for native in action.variants:
            technical[native.signature].add(key)

        labels = [action.label, *action.aliases]

        if action.review:
            definition = action.review.definition
            technical[definition.id].add(key)

            for variant in definition.variants.values():
                technical[variant.signature].add(key)

            for pack in action.review.locales.values():
                labels.extend([pack.name, *pack.aliases, *pack.keywords])

        for label in labels:
            if label:
                terms[label.casefold()].add(key)

    return {
        "technical": {name: sorted(keys) for name, keys in technical.items()},
        "terms": {term: sorted(keys) for term, keys in terms.items()},
    }


def compile_catalog(dataset: Dataset) -> Record:
    """Build an immutable-by-convention JSON snapshot without promoting evidence."""
    _validate(dataset)
    index = _index(dataset.candidates)
    external = {item.id: item for item in dataset.candidates}
    owners: Counter[str] = Counter()
    actions: dict[str, Observation] = {}

    for action in dataset.actions:
        key = identity(action)

        if key in actions:
            raise EvidenceError("Duplicate or conflicting action identity")

        actions[key] = action
        owners.update(index.get(_family(action.id), []))

    rows: dict[str, Record] = {}
    totals: Counter[str] = Counter(
        dict.fromkeys(
            (
                "inventory",
                "enabled",
                "disabled",
                "unknown",
                "options",
                "transitions",
                "inspected",
                "description",
                "parameters",
                "outputs",
                "conditions",
                "numeric_limits",
                "native",
                "rendering",
                "insertion",
                "readback",
                "execution",
                "reviewed",
                "review_approved",
                "exact",
                "normalized",
                "ambiguous",
                "unmatched",
                "not_compared",
                "one_to_many",
                "matched",
                "conflicts",
            ),
            0,
        )
    )
    categories: dict[str, Counter[str]] = defaultdict(Counter)
    priorities: dict[str, Counter[str]] = defaultdict(Counter)

    for key, action in sorted(actions.items()):
        ids = sorted(index.get(_family(action.id), []))
        edges = {i: "exact" if i == action.id else "normalized" for i in ids}
        diagnostics = _conflicts(action, [external[i] for i in ids])

        if not dataset.reference:
            match = "not_compared"

        elif any(owners[i] > 1 for i in ids):
            match = "ambiguous"
            diagnostics.append("SHARED_CANDIDATE")

        elif action.id in edges:
            match = "exact"

        else:
            match = "normalized" if edges else "unmatched"

        row = _normalize(action)
        row.update(edges=edges, match=match, diagnostics=diagnostics)
        rows[key] = row

        flags = _metrics(action, row)
        totals.update(flags)
        categories[action.path[0] if action.path else "uncategorized"].update(flags)
        priorities[action.priority or "unclassified"].update(flags)

    source = dataset.source.model_dump()
    source["references"].sort(key=encode)
    source["limitations"].sort()
    reference = dataset.reference.model_dump() if dataset.reference else None

    if reference:
        reference["references"].sort(key=encode)
        reference["limitations"].sort()

    content = {
        "schema": ARTIFACT_SCHEMA,
        "source": source,
        "reference": reference,
        "complete": dataset.complete,
        "categories": {identity(g, "category"): _normalize(g) for g in dataset.categories},
        "anchors": dataset.anchors,
        "actions": rows,
        "lookup": _lookup(actions),
        "priority_sha256": digest({k: a.priority for k, a in actions.items() if a.priority}),
        "candidates": {k: v.model_dump(exclude_unset=True) for k, v in external.items()},
        "external_only": sorted(external.keys() - owners.keys()),
        "coverage": {
            "all": totals,
            "by_category": categories,
            "by_priority": priorities,
            "roots": sum(not g.path for g in dataset.categories),
            "subcategories": sum(bool(g.path) for g in dataset.categories),
            "observed_signatures": sum(len(a.variants) for a in dataset.actions),
            "external_records": len(external),
        },
    }

    return {"sha256": digest(content), "content": content}
