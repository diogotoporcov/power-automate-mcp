"""Compile explicit local inputs or compare two snapshots from a checkout."""

import argparse
import sys
from pathlib import Path

from . import EvidenceError
from .compare import compare
from .compiler import Record, compile_catalog, encode, identity
from .ingest import apply_priorities, attach_reference, inventory, read_json
from .models import Dataset


def _build(args: argparse.Namespace) -> Record:
    if args.snapshot:
        data = inventory(args.snapshot, args.sha256)

    else:
        data = Dataset.model_validate(read_json(args.input, args.sha256))

    if args.reference or args.metadata or args.attribution:
        if not (args.reference and args.metadata and args.attribution):
            raise EvidenceError("Incomplete reference specification")

        data = attach_reference(data, args.reference, args.metadata, args.attribution)

    if args.crosswalk:
        crosswalk = read_json(args.crosswalk)
        data = apply_priorities(data, crosswalk)

    result = compile_catalog(data)

    if args.crosswalk:
        content = result["content"]
        recorded = {(tuple(x["path"]), x["id"]): x for x in crosswalk["local"]}

        for action in data.actions:
            row = content["actions"][identity(action)]
            original = recorded[tuple(action.path), action.id]

            if (
                row["match"].upper() != original["classification"]
                or sorted(row["edges"]) != sorted(original["ids"])
                or row["enabled"] is not original["enabled"]
            ):
                raise EvidenceError("Reference crosswalk disagrees with compiled matches")

        if content["external_only"] != sorted(crosswalk["EXTERNAL_ONLY"]):
            raise EvidenceError("External-only set disagrees with crosswalk")

    return result


def _summary(result: Record) -> str:
    if "content" not in result:
        return ", ".join(
            f"{k}: {len(result[k])}"
            for k in (
                "added",
                "relocated",
                "unresolved",
                "removed",
                "unconfirmed",
                "changed",
                "stale",
                "conflicts",
                "preserved",
            )
        )

    coverage = result["content"]["coverage"]
    counts = coverage["all"]
    total = counts["inventory"]

    if not total:
        return f"No local actions. External records: {coverage['external_records']}"

    metrics = ", ".join(
        f"{k}: {counts[k]}/{total}"
        for k in ("inspected", "matched", "one_to_many", "native", "reviewed", "conflicts")
    )

    return f"{metrics}, observed signatures: {coverage['observed_signatures']}\n{result['sha256']}"


def main() -> int:
    """Write one new artifact, refusing replacements and suppressing rejected data."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="operation")
    build = commands.add_parser("build")
    inputs = build.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--input", type=Path, help="Normalized evidence JSON")
    inputs.add_argument("--snapshot", type=Path, help="Inventory directory with manifest.json")
    build.add_argument("--sha256", help="Expected digest of input JSON or inventory manifest")
    build.add_argument("--reference", type=Path, help="Classic candidate JSON")
    build.add_argument("--metadata", type=Path, help="Reference revision and file hashes")
    build.add_argument("--attribution")
    build.add_argument("--crosswalk", type=Path, help="Priorities and expected candidate edges")
    diff = commands.add_parser("diff")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("candidate", type=Path)

    for command in (build, diff):
        command.add_argument("--out", type=Path, required=True)

    args = parser.parse_args()

    try:
        if args.operation == "build":
            result = _build(args)

        else:
            result = compare(read_json(args.baseline), read_json(args.candidate))

        payload = encode(result) + b"\n"
        summary = _summary(result)

    except EvidenceError as error:
        print(f"Invalid evidence: {error}. Check the supplied sources.", file=sys.stderr)

        return 2

    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        print(
            "Invalid evidence. Check schema, references, unique IDs and digests.", file=sys.stderr
        )

        return 2

    except OSError:
        print("Cannot read input. Check paths and access.", file=sys.stderr)

        return 2

    try:
        with args.out.open("xb") as output:
            output.write(payload)

    except OSError:
        print("Cannot write output. Choose a new file in a writable directory.", file=sys.stderr)

        return 2

    print(summary)

    return 0


if __name__ == "__main__":
    sys.exit(main())
