"""Report semantic drift without writing to either snapshot."""

from . import EvidenceError
from .compiler import Record, compile_catalog, digest, encode
from .models import Dataset


def _check(snapshot: Record) -> Record:
    data: Record = snapshot["content"]

    if data["schema"] != 1 or snapshot["sha256"] != digest(data):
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


def compare(baseline: Record, candidate: Record) -> Record:
    """Return a review plan. Missing records in partial scans remain unconfirmed."""
    old = _check(baseline)
    new = _check(candidate)
    previous, current = old["actions"], new["actions"]
    missing = sorted(previous.keys() - current.keys())
    changed = {}
    stale = set(missing if not new["complete"] else [])
    context_changed = any(old["source"][k] != new["source"][k] for k in ("build", "locale"))

    for key in previous.keys() & current.keys():
        before, after = previous[key], current[key]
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
        "added": sorted(current.keys() - previous.keys()),
        "removed": missing if new["complete"] else [],
        "unconfirmed": [] if new["complete"] else missing,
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
