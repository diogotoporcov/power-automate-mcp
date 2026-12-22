"""Gate Alpha promotion and verify files returned by a public index."""

import hashlib
import json
import os
import sys
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

REPOSITORY = "diogotoporcov/power-automate-mcp"
PACKAGE = "power-automate-mcp"
INDEXES = {"testpypi": "test.pypi.org", "pypi": "pypi.org"}


def authorize(event: str, repository: str, ref: str, target: str, version: str, tag: str) -> None:
    """Accept only manual dispatch on the release branch."""
    if (event, repository, ref) != ("workflow_dispatch", REPOSITORY, "refs/heads/main"):
        raise ValueError("Untrusted source")

    if target not in {"rehearse", *INDEXES} or version != "0.1.0a1":
        raise ValueError("Unexpected release")

    if target != "rehearse" and tag != f"v{version}":
        raise ValueError("Expected the Alpha tag")


def manifest(directory: Path, version: str) -> str:
    """Require both validated wheels and exactly one canonical source."""
    base = f"power_automate_mcp-{version}"
    names = {
        f"{base}.tar.gz",
        f"{base}-py3-none-win_amd64.whl",
        f"{base}-py3-none-manylinux_2_39_x86_64.whl",
    }

    if {path.name for path in directory.iterdir()} != names:
        raise ValueError("Incomplete or unexpected distribution set")

    return "".join(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
        for path in sorted(directory.iterdir())
    )


def verify_index(target: str, version: str, expected: str, publishing: bool) -> None:
    """Fail closed on occupied versions and compare downloaded bytes after upload."""
    host = INDEXES[target]

    try:
        with urlopen(f"https://{host}/pypi/{PACKAGE}/{version}/json", timeout=30) as response:
            files = json.load(response)["urls"]

    except HTTPError as error:
        if publishing and error.code == 404:
            return

        raise

    if publishing:
        raise ValueError("Version already exists. Inspect all files before recovery.")

    actual = []
    downloaded = {}

    for item in files:
        with urlopen(item["url"], timeout=60) as response:
            data = response.read()

        digest = hashlib.sha256(data).hexdigest()

        if item["yanked"] or item["digests"]["sha256"] != digest:
            raise ValueError("Invalid index file")

        downloaded[item["filename"]] = data
        actual.append(f"{digest}  {item['filename']}\n")

    if sorted(actual) != sorted(expected.splitlines(keepends=True)) or set(downloaded) != {
        line.split("  ", 1)[1] for line in expected.splitlines()
    }:
        raise ValueError("Index differs from reviewed files")

    destination = Path("downloaded")
    destination.mkdir()

    for name, data in downloaded.items():
        (destination / name).write_bytes(data)


def main() -> None:
    """Run in a read-only job on the reviewed commit."""
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    server = json.loads(Path("server.json").read_text(encoding="utf-8"))
    target = os.environ["TARGET"]

    authorize(
        os.environ["GITHUB_EVENT_NAME"],
        os.environ["GITHUB_REPOSITORY"],
        os.environ["GITHUB_REF"],
        target,
        version,
        os.environ["TAG"],
    )

    if (
        project["name"] != PACKAGE
        or server["name"] != f"io.github.{REPOSITORY}"
        or server["version"] != version
        or server["packages"]
        != [
            {
                "registryType": "pypi",
                "identifier": PACKAGE,
                "version": version,
                "transport": {"type": "stdio"},
            }
        ]
    ):
        raise ValueError("Registry identity mismatch")

    if sys.argv[1] == "source":
        return

    expected = manifest(Path("dist"), version)
    checksums = Path("SHA256SUMS")

    if sys.argv[1] == "prepare" and target != "pypi":
        checksums.write_bytes(expected.encode())

    elif checksums.read_bytes() != expected.encode():
        raise ValueError("Artifact changed")

    if sys.argv[1] == "prepare":
        if target == "pypi":
            verify_index("testpypi", version, expected, False)

        if target in INDEXES:
            verify_index(target, version, expected, True)

    else:
        verify_index(target, version, expected, False)


if __name__ == "__main__":
    main()
