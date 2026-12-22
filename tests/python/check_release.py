"""Gate package promotion and verify files returned by a public index."""

import hashlib
import json
import os
import sys
import tarfile
import tomllib
from email.parser import BytesHeaderParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import ZipFile

from packaging.version import Version

REPOSITORY = "diogotoporcov/power-automate-mcp"
PACKAGE = "power-automate-mcp"
INDEXES = {"testpypi": "test.pypi.org", "pypi": "pypi.org"}


def public_version(value: str) -> Version:
    """Require exact public spelling so tags, indexes and filenames agree."""
    version = Version(value)

    if version.local is not None or str(version) != value or len(value) > 255:
        raise ValueError("Expected a canonical public version supported by the Registry")

    return version


def authorize(event: str, repository: str, ref: str, target: str, version: str, tag: str) -> None:
    """Accept only manual dispatch on the release branch."""
    if (event, repository, ref) != ("workflow_dispatch", REPOSITORY, "refs/heads/main"):
        raise ValueError("Untrusted source")

    public_version(version)

    if target not in {"rehearse", *INDEXES}:
        raise ValueError("Unexpected release")

    if target != "rehearse" and tag != f"v{version}":
        raise ValueError("Expected the exact v<project.version> tag")


def verify_metadata(path: Path, version: str) -> None:
    """Bind each archive to its expected internal package identity."""
    base = f"power_automate_mcp-{version}"

    if path.suffix == ".whl":
        with ZipFile(path) as wheel:
            (name,) = [n for n in wheel.namelist() if n.endswith(".dist-info/METADATA")]

            if name != f"{base}.dist-info/METADATA":
                raise ValueError("Unexpected wheel metadata path")

            raw = wheel.read(name)

    else:
        with tarfile.open(path, "r:gz") as archive:
            (entry,) = [m for m in archive if m.name.endswith("/PKG-INFO")]

            if entry.name != f"{base}/PKG-INFO" or not entry.isfile():
                raise ValueError("Unexpected source metadata path")

            member = archive.extractfile(entry)

            if member is None:
                raise ValueError("Missing source metadata")

            raw = member.read()

    headers = BytesHeaderParser().parsebytes(raw)

    if headers.get_all("Name") != [PACKAGE] or headers.get_all("Version") != [version]:
        raise ValueError("Distribution identity mismatch")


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

    for path in directory.iterdir():
        verify_metadata(path, version)

    return "".join(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
        for path in sorted(directory.iterdir())
    )


def verify_index(target: str, version: str, expected: str, publishing: bool) -> None:
    """Fail closed on occupied versions and compare downloaded bytes after upload."""
    host = INDEXES[target]

    try:
        with urlopen(f"https://{host}/pypi/{PACKAGE}/{version}/json", timeout=30) as response:
            release = json.load(response)

    except HTTPError as error:
        if publishing and error.code == 404:
            return

        raise

    if publishing:
        raise ValueError("Version already exists. Inspect all files before recovery.")

    if release["info"]["version"] != version or release["info"]["name"] != PACKAGE:
        raise ValueError("Unexpected index version or project")

    actual = []
    downloaded = {}

    file_host = "test-files.pythonhosted.org" if target == "testpypi" else "files.pythonhosted.org"

    for item in release["urls"]:
        url = urlsplit(item["url"])

        if url.scheme != "https" or url.netloc != file_host:
            raise ValueError("Unexpected download origin")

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


def verify_github(version: str) -> None:
    """Compare GitHub metadata and every downloaded asset to the approved candidate."""
    release = json.loads(Path("release.json").read_bytes())
    tag = f"v{version}"
    files = {p.name: p for p in Path("dist").iterdir()}
    files["SHA256SUMS"] = Path("SHA256SUMS")
    assets = [item["name"] for item in release["assets"]]

    if (
        release["tagName"] != tag
        or release["name"] != f"Power Automate MCP (Unofficial) {tag}"
        or release["isDraft"] is not False
        or release["isPrerelease"] is not public_version(version).is_prerelease
        or sorted(assets) != sorted(files)
        or {p.name for p in Path("visible").iterdir()} != files.keys()
    ):
        raise ValueError("GitHub release mismatch")

    for name, original in files.items():
        if (Path("visible") / name).read_bytes() != original.read_bytes():
            raise ValueError("GitHub asset mismatch")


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

    lock = tomllib.loads(Path("uv.lock").read_text(encoding="utf-8"))
    locked = [p["version"] for p in lock["package"] if p["name"] == PACKAGE]

    if locked != [version]:
        raise ValueError("Lock version mismatch")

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

        if output := os.environ.get("GITHUB_OUTPUT"):
            with Path(output).open("a", encoding="utf-8") as stream:
                print(f"version={version}", file=stream)
                print(
                    f"prerelease={str(public_version(version).is_prerelease).lower()}", file=stream
                )

    elif sys.argv[1] == "github" and target == "pypi":
        verify_github(version)

    elif sys.argv[1] == "visible":
        verify_index(target, version, expected, False)

    else:
        raise ValueError("Unexpected release phase")


if __name__ == "__main__":
    main()
