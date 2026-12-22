"""Accept only an immutable candidate from Checks on the authorized main commit."""

import hashlib
import io
import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from check_release import REPOSITORY, note, public_version


def api(path: str) -> bytes:
    """Read a repository resource using the job token."""
    return subprocess.check_output(["gh", "api", f"repos/{REPOSITORY}/{path}"])


def trusted(run: dict[str, Any], sha: str, workflow: str) -> bool:
    """Bind the successful push to the official workflow and commit."""
    return bool(
        run["event"] == "push"
        and run["path"] == f".github/workflows/{workflow}.yml"
        and run["head_repository"]["full_name"] == REPOSITORY
        and run["repository"]["full_name"] == REPOSITORY
        and run["head_sha"] == sha
        and run["conclusion"] == "success"
    )


def gate(event: dict[str, Any], sha: str, version: str) -> None:
    """Verify the tag signal before fetching any artifacts."""
    signal = event["workflow_run"]

    if not trusted(signal, sha, "tag") or signal["display_title"] != f"refs/tags/v{version}":
        raise ValueError("Untrusted release signal")


def unpack(artifact: dict[str, Any], content: bytes) -> None:
    """Check GitHub's archive digest and extract one flat file."""
    if artifact["expired"] or artifact["digest"] != "sha256:" + hashlib.sha256(content).hexdigest():
        raise ValueError("Expired or corrupt Checks artifact")

    with ZipFile(io.BytesIO(content)) as archive:
        (name,) = archive.namelist()

        if Path(name).name != name or name in {".", ".."}:
            raise ValueError("Unexpected artifact member")

        with (Path("dist") / name).open("xb") as file:
            file.write(archive.read(name))


def collect(sha: str) -> None:
    """Wait for a concurrent main build, never select a PR or rebuild on promotion."""
    query = f"actions/workflows/checks.yml/runs?event=push&branch=main&head_sha={sha}"
    for _ in range(120):
        runs = json.loads(api(query))["workflow_runs"]

        if runs and runs[0]["status"] == "completed":
            break

        time.sleep(15)

    else:
        raise TimeoutError("Wait for main Checks to finish before retrying")

    run = runs[0]

    if not trusted(run, sha, "checks") or run["head_branch"] != "main":
        raise ValueError("Require successful main Checks for this commit")

    path = f"actions/runs/{run['id']}/artifacts"
    artifacts = json.loads(api(path))["artifacts"]
    Path("dist").mkdir()

    for name in ("source", "wheel-Windows", "wheel-Linux"):
        (artifact,) = [a for a in artifacts if a["name"] == name]
        unpack(artifact, api(f"actions/artifacts/{artifact['id']}/zip"))

    note(
        f"Reused Checks [{run['id']}](https://github.com/{REPOSITORY}/actions/runs/{run['id']})"
        f" for {sha}: Windows and Linux"
    )


def pin_tag(tag: str, sha: str) -> str:
    """Keep the ref object for subsequent checks and compare the peeled commit."""
    obj = json.loads(api(f"git/ref/tags/{tag}"))["object"]

    if (
        obj["type"] not in {"commit", "tag"}
        or json.loads(api(f"commits/refs/tags/{tag}"))["sha"] != sha
    ):
        raise ValueError("Tag moved")

    return str(obj["sha"])


def authorize() -> None:
    """Pin the tag object and require the protected main commit."""
    sha = os.environ["GITHUB_SHA"]
    version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    public_version(version)
    tag = f"v{version}"
    event = os.environ["GITHUB_EVENT_NAME"]

    branch = json.loads(api("branches/main"))

    if (
        os.environ["GITHUB_REF_PROTECTED"] != "true"
        or branch["protected"] is not True
        or branch["commit"]["sha"] != sha
    ):
        raise ValueError("Expected protected main HEAD")

    if event == "workflow_run":
        gate(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()), sha, version)
        obj = pin_tag(tag, sha)

        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            print(f"object={obj}", file=output)

    elif event != "workflow_dispatch":
        raise ValueError("Unexpected trigger")


if __name__ == "__main__":
    if sys.argv[1:] == ["authorize"]:
        authorize()

    elif sys.argv[1:] == ["collect"]:
        collect(os.environ["GITHUB_SHA"])

    else:
        raise ValueError("Expected authorize or collect")
