"""Report semantic drift without writing to either snapshot."""

from collections import defaultdict

from . import EvidenceError
from .compiler import ARTIFACT_SCHEMA, Record, compile_catalog, digest, encode
from .models import Dataset


def _check(snapshot: Record) -> Record:
    data: Record = snapshot["content"]

    if (
        type(data["schema"]) is not int
        or data["schema"] != ARTIFACT_SCHEMA
        or snapshot["sha256"] != digest(data)
    ):
        raise EvidenceError("Invalid artifact schema or checksum")

    # Rebuild derived indexes and counts rather than trusting a self-reported digest.
    actions = []

    for row in data["actions"].values():
        item = {k: v for k, v in row.items() if k not in {"edges", "match", "diagnostics"}}
        item["variants"] = list(row["variants"].values())
        actions.append(item)

    dataset = Dataset.model_validate(
        {
            "source": data["source"],
            "reference": data["reference"],
            "complete": data["complete"],
            "actions": actions,
            "categories": list(data["categories"].values()),
            "anchors": data["anchors"],
            "candidates": list(data["candidates"].values()),
        }
    )

    if compile_catalog(dataset)["sha256"] != snapshot["sha256"]:
        raise EvidenceError("Inconsistent stored identities or derived facts")

    return data


def _changes(before: object, after: object, path: str = "") -> list[str]:
    if isinstance(before, dict) and isinstance(after, dict):
        result = []

        for key in sorted(before.keys() | after.keys()):
            token = key.replace("~", "~0").replace("/", "~1")
            field = f"{path}/{token}"

            if key not in before:
                result.append(f"+{field}")

            elif key not in after:
                result.append(f"-{field}")

            else:
                result.extend(_changes(before[key], after[key], field))

        return result

    # JSON distinguishes false from zero. Native argument sequences remain ordered.
    return [] if encode(before) == encode(after) else [f"~{path}"]


def _blockers(old: Record, new: Record) -> list[str]:
    """Require comparable capture contexts, allowing known builds to differ."""
    reasons = []

    if not old["complete"] or not new["complete"]:
        reasons.append("incomplete")

    for field in ("name", "method", "scope", "execution_mode", "locale", "build", "limitations"):
        left, right = old["source"][field], new["source"][field]

        if field != "limitations" and any(
            not value or value.strip().casefold() in {"", "unknown", "unspecified", "n/a"}
            for value in (left, right)
        ):
            reasons.append(field)

        elif field != "build" and left != right:
            reasons.append(field)

    return reasons


def _owners(rows: Record) -> dict[str, list[str]]:
    index: dict[str, list[str]] = defaultdict(list)

    for key, row in rows.items():
        index[row["id"].casefold()].append(key)

    return index


def compare(baseline: Record, candidate: Record) -> Record:
    """Return a review plan. Missing records in partial scans remain unconfirmed."""
    old = _check(baseline)
    new = _check(candidate)
    previous, current = old["actions"], new["actions"]
    blockers = _blockers(old, new)
    left, right = _owners(previous), _owners(current)
    pairs = {key: key for key in previous.keys() & current.keys()}
    relocated = {}
    removed = []
    unconfirmed = []

    for key in sorted(previous.keys() - current.keys()):
        before = previous[key]
        native = before["id"].casefold()
        targets = right.get(native, [])

        if blockers or len(left[native]) != 1 or before["diagnostics"]:
            unconfirmed.append(key)
            continue

        if not targets:
            removed.append(key)
            continue

        if len(targets) != 1:
            unconfirmed.append(key)
            continue

        (target,) = targets
        after = current[target]

        if after["id"] != before["id"] or after["diagnostics"]:
            unconfirmed.append(key)
            continue

        pairs[key] = target
        relocated[key] = {
            "current": target,
            "previous_path": before["path"],
            "current_path": after["path"],
        }

    added = []
    unresolved = []

    for key in sorted(current.keys() - set(pairs.values())):
        row = current[key]
        native = row["id"].casefold()

        if blockers or native in left or len(right[native]) != 1 or row["diagnostics"]:
            unresolved.append(key)
        else:
            added.append(key)

    changed = {}
    stale = set(unconfirmed)
    context_changed = bool(blockers) or old["source"]["build"] != new["source"]["build"]

    for key, target in sorted(pairs.items()):
        before, after = previous[key], current[target]
        paths = _changes(before, after)

        if paths:
            changed[key] = paths

        if (
            context_changed
            or any(
                before.get(field) is not None and after.get(field) is None
                for field in ("review", "form", "verification", "parameters", "outputs")
            )
            or before["variants"].keys() - after["variants"].keys()
            or any(
                proof.keys() - after.get("verification", {}).get(signature, {}).keys()
                for signature, proof in before.get("verification", {}).items()
            )
        ):
            stale.add(key)

    return {
        "baseline": baseline["sha256"],
        "candidate": candidate["sha256"],
        "complete": new["complete"],
        "comparison_blockers": blockers,
        "relocated": relocated,
        "added": added,
        "unresolved": unresolved,
        "removed": removed,
        "unconfirmed": unconfirmed,
        "changed": changed,
        "stale": sorted(stale),
        "conflicts": {key: r["diagnostics"] for key, r in current.items() if r["diagnostics"]},
        "metadata": {
            k: _changes(old[k], new[k])
            for k in ("source", "reference", "categories", "anchors", "candidates", "external_only")
            if encode(old[k]) != encode(new[k])
        },
        "preserved": {
            k: digest(v)
            for k, v in previous.items()
            if (v.get("review") or v.get("verification") or v["variants"])
            and (k in changed or k in stale or k not in current)
        },
    }
