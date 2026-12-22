"""Gate package promotion and verify files returned by a public index."""

import hashlib
import json
import math
import os
import socket
import sys
import tarfile
import time
import tomllib
from collections.abc import Callable
from email.parser import BytesHeaderParser
from email.utils import parsedate_to_datetime
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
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
    """Accept only the release workflow or a manual rehearsal on the release branch."""
    if (repository, ref) != (REPOSITORY, "refs/heads/main") or event != (
        "workflow_dispatch" if target == "rehearse" else "workflow_run"
    ):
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


class Pending(Exception):
    """An expected object is not visible yet."""


def note(message: str) -> None:
    """Write safe diagnostics to the log and workflow summary."""
    print(message, flush=True)

    if path := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(path).open("a", encoding="utf8") as stream:
            print(message + "\n", file=stream)


def wait(service: str, version: str, probe: Callable[[Callable[[str], bytes]], None]) -> None:
    """Bound propagation delays across metadata and all downloads."""
    end = time.monotonic() + 300
    attempt = 0

    def read(url: str) -> bytes:
        remaining = end - time.monotonic()

        if remaining <= 0:
            raise TimeoutError

        with urlopen(url, timeout=min(30, remaining)) as response:
            if hasattr(response, "geturl") and service in INDEXES and response.geturl() != url:
                raise ValueError("Unexpected index redirect")

            return bytes(response.read())

    while time.monotonic() < end:
        attempt += 1
        delay = (5, 10, 20, 30)[min(attempt - 1, 3)]
        label = f"{service} {version} attempt {attempt}"

        try:
            probe(read)

        except HTTPError as error:
            if error.code not in {404, 408, 429, 500, 502, 503, 504}:
                raise

            reason = f"HTTP {error.code}"
            header = error.headers.get("Retry-After")

            if header:
                seconds = (
                    int(header)
                    if header.isdecimal()
                    else math.ceil(parsedate_to_datetime(header).timestamp() - time.time())
                )
                delay = max(seconds, delay)

        except (TimeoutError, ConnectionError, Pending, URLError, IncompleteRead) as error:
            if isinstance(error, URLError) and not (
                isinstance(error.reason, (TimeoutError, ConnectionError))
                or isinstance(error.reason, socket.gaierror)
                and error.reason.errno == socket.EAI_AGAIN
            ):
                raise

            reason = "partial listing" if isinstance(error, Pending) else type(error).__name__

        else:
            if time.monotonic() <= end:
                note(f"{label}: verified")
                return

            break

        remaining = end - time.monotonic()
        note(f"{label}: {reason}, next delay {delay}s, {remaining:.1f}s remaining")

        if delay >= remaining:
            break

        time.sleep(delay)

    raise TimeoutError(
        f"{service} {version}: visibility deadline reached. Inspect files and retry verification."
    )


def verify_index(target: str, version: str, expected: str, publishing: bool) -> None:
    """Separate a one-shot availability check from post-upload reconciliation."""
    endpoint = f"https://{INDEXES[target]}/pypi/{PACKAGE}/{version}/json"

    if publishing:
        try:
            with urlopen(endpoint, timeout=30):
                raise ValueError("Version already exists")

        except HTTPError as error:
            if error.code != 404:
                raise

        return

    lines = expected.splitlines()
    wanted = {name: digest for digest, name in (line.split("  ", 1) for line in lines)}

    if len(wanted) != len(lines):
        raise ValueError("Index differs from reviewed files")

    def probe(read: Callable[[str], bytes]) -> None:
        release = json.loads(read(endpoint))

        if release["info"]["version"] != version or release["info"]["name"] != PACKAGE:
            raise ValueError("Unexpected index version or project")

        downloaded = {}
        host = "test-files.pythonhosted.org" if target == "testpypi" else "files.pythonhosted.org"

        for item in release["urls"]:
            name = item["filename"]
            url = urlsplit(item["url"])

            if url.scheme != "https" or url.netloc != host:
                raise ValueError("Unexpected download origin")

            if (
                name not in wanted
                or name in downloaded
                or item["yanked"]
                or item["digests"]["sha256"] != wanted[name]
            ):
                raise ValueError("Index differs from reviewed files")

            data = read(item["url"])

            if hashlib.sha256(data).hexdigest() != wanted[name]:
                raise ValueError("Invalid index file")

            downloaded[name] = data

        if downloaded.keys() != wanted.keys():
            raise Pending

        destination = Path("downloaded")
        destination.mkdir(exist_ok=True)

        for name, data in downloaded.items():
            (destination / name).write_bytes(data)

    wait(target, version, probe)


def verify_service(service: str, version: str) -> None:
    """Reconcile public records without write credentials."""

    def probe(read: Callable[[str], bytes]) -> None:
        if service == "registry":
            url = "https://registry.modelcontextprotocol.io/v0.1/servers/"
            url += f"io.github.{REPOSITORY.replace('/', '%2F')}/versions/{version}"

            if json.loads(read(url))["server"] != json.loads(Path("server.json").read_bytes()):
                raise ValueError("Registry record mismatch")

            return

        tag = f"v{version}"
        data = json.loads(read(f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{tag}"))

        if (
            data["tag_name"] != tag
            or data["draft"] is not False
            or data["prerelease"] is not public_version(version).is_prerelease
            or data["name"] != f"Power Automate MCP (Unofficial) {tag}"
        ):
            raise ValueError("GitHub release mismatch")

        files = {p.name: p for p in Path("dist").iterdir()}
        files["SHA256SUMS"] = Path("SHA256SUMS")
        seen: set[str] = set()

        for asset in data["assets"]:
            name = asset["name"]
            url = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}"

            if name not in files or name in seen or unquote(asset["browser_download_url"]) != url:
                raise ValueError("Unexpected GitHub asset")

            if read(asset["browser_download_url"]) != files[name].read_bytes():
                raise ValueError("GitHub asset mismatch")

            seen.add(name)

        if seen != files.keys():
            raise Pending

    wait(service, version, probe)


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
        os.getenv("TAG", f"v{version}"),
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

    if sys.argv[1] == "prepare":
        checksums.write_bytes(expected.encode())

    elif checksums.read_bytes() != expected.encode():
        raise ValueError("Artifact changed")

    if sys.argv[1] == "prepare":
        if output := os.environ.get("GITHUB_OUTPUT"):
            with Path(output).open("a", encoding="utf-8") as stream:
                print(f"version={version}", file=stream)
                print(
                    f"prerelease={str(public_version(version).is_prerelease).lower()}", file=stream
                )

    elif sys.argv[1] in {"github", "registry"} and target == "pypi":
        verify_service(sys.argv[1], version)

    elif sys.argv[1] == "visible":
        verify_index(target, version, expected, False)

    else:
        raise ValueError("Unexpected release phase")


if __name__ == "__main__":
    try:
        main()

    except HTTPError as error:
        note(f"Verification failed with HTTP {error.code}. Check service access.")
        raise

    except (TimeoutError, ValueError) as error:
        note(f"Verification stopped: {error}. Inspect the original candidate before recovery.")
        raise
