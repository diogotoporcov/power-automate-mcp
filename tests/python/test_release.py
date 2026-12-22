"""Exercise the release gates without contacting a package index."""

import hashlib
import io
import json
import re
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError

import check_release
import pytest
from check_release import REPOSITORY, authorize, manifest

WORKFLOW = Path(".github/workflows/release.yml")
TEST_URL = "https://test.pypi.org/legacy/"
PUBLIC_URL = "https://upload.pypi.org/legacy/"
VERSION = "0.1.0a1"
MAIN = "refs/heads/main"


def check_publishers(path: Path, text: str) -> None:
    """Bind each Trusted Publisher to the exact job, destination and filename."""
    assert path.as_posix() == ".github/workflows/release.yml"
    assert text.split("on:\n", 1)[1].split("permissions:", 1)[0].startswith("  workflow_dispatch:")
    assert not re.search(r"^  (pull_request|push|workflow_run):", text, re.M)
    assert "default: rehearse" in text
    assert "needs.verify.result == 'success'" in text
    assert text.count("pypa/gh-action-pypi-publish@") == 2
    assert text.count("id-token: write") == 3
    assert text.count("contents: write") == 1

    assert text.count("repository-url:") == 2

    for target, url in (("testpypi", TEST_URL), ("pypi", PUBLIC_URL)):
        job = text.split(f"\n  {target}:\n", 1)[1].split("\n\n", 1)[0]
        assert f"environment: {target}\n" in job
        assert f"needs.prepare.result == 'success' && inputs.target == '{target}'" in job
        assert re.findall(r"repository-url: (.+)", job) == [url]
        assert "id-token: write" in job and "actions/checkout" not in job
        assert "sha256sum -c ../SHA256SUMS" in job and "skip-existing" not in job

    for action in re.findall(r"uses: (?!\./)(\S+)", text):
        assert re.fullmatch(r"[\w/-]+@[0-9a-f]{40}", action)


def test_publishers() -> None:
    """Reject swapped accounts, workflow renames and missing platform gates."""
    text = WORKFLOW.read_text(encoding="utf-8")
    check_publishers(WORKFLOW, text)

    with pytest.raises(AssertionError):
        check_publishers(WORKFLOW.with_name("other.yml"), text)

    for old, new in (
        ("environment: testpypi", "environment: pypi"),
        (TEST_URL, "https://test.upload.pypi.org/legacy/"),
        (TEST_URL, PUBLIC_URL),
        (PUBLIC_URL, TEST_URL),
        (PUBLIC_URL, "https://example.org/legacy/"),
        (TEST_URL, TEST_URL + "\n          repository-url: " + TEST_URL),
        ("needs.verify.result == 'success'", "true"),
    ):
        with pytest.raises(AssertionError):
            check_publishers(WORKFLOW, text.replace(old, new))


def test_origin() -> None:
    """Exercise trusted dispatch, PR, tag, wrong owner and version cases."""
    for target in ("rehearse", "testpypi", "pypi"):
        authorize("workflow_dispatch", REPOSITORY, MAIN, target, VERSION, f"v{VERSION}")

    for event, repo, ref, version, tag in (
        ("pull_request", REPOSITORY, MAIN, VERSION, "v0.1.0a1"),
        ("push", REPOSITORY, "refs/tags/v0.1.0a1", VERSION, "v0.1.0a1"),
        ("workflow_dispatch", REPOSITORY, "refs/heads/other", VERSION, "v0.1.0a1"),
        ("workflow_dispatch", "fork/project", MAIN, VERSION, "v0.1.0a1"),
        ("workflow_dispatch", REPOSITORY, MAIN, VERSION, ""),
        ("workflow_dispatch", REPOSITORY, MAIN, "0.1.0", "v0.1.0"),
    ):
        with pytest.raises(ValueError):
            authorize(event, repo, ref, "pypi", version, tag)


def test_candidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Detect a failed platform and a modified candidate before index access."""
    directory = tmp_path / "dist"
    directory.mkdir()
    base = f"power_automate_mcp-{VERSION}"
    (directory / f"{base}.tar.gz").touch()
    (directory / f"{base}-py3-none-win_amd64.whl").touch()

    with pytest.raises(ValueError, match="Incomplete"):
        manifest(directory, VERSION)

    linux = directory / f"{base}-py3-none-manylinux_2_39_x86_64.whl"
    linux.touch()

    for file in ("server.json", "pyproject.toml"):
        (tmp_path / file).write_bytes(Path(file).read_bytes())

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_REF", MAIN)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("TARGET", "rehearse")
    monkeypatch.setenv("TAG", "")
    monkeypatch.setattr("sys.argv", ["check_release.py", "prepare"])
    check_release.main()

    linux.write_bytes(b"changed")
    monkeypatch.setenv("TARGET", "pypi")
    monkeypatch.setenv("TAG", f"v{VERSION}")

    with pytest.raises(ValueError, match="Artifact changed"):
        check_release.main()

    server = Path("server.json")
    data = json.loads(server.read_bytes())
    data["packages"][0]["version"] = "0.1.0"
    server.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ValueError, match="Registry identity"):
        check_release.main()


def test_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise occupied, absent, matching and substituted index files in memory."""
    monkeypatch.chdir(tmp_path)
    digest = hashlib.sha256(b"wheel").hexdigest()
    expected = f"{digest}  file.whl\n"
    entry = {
        "url": "https://example.org/file.whl",
        "filename": "file.whl",
        "yanked": False,
        "digests": {"sha256": digest},
    }

    def fetch(url: str, timeout: int) -> io.BytesIO:
        if url == entry["url"]:
            return io.BytesIO(b"wheel")

        if url.startswith("https://test.pypi.org/"):
            return io.BytesIO(json.dumps({"urls": [entry]}).encode())

        raise HTTPError(url, 404, "missing", Message(), None)

    monkeypatch.setattr(check_release, "urlopen", fetch)
    check_release.verify_index("pypi", VERSION, expected, True)

    with pytest.raises(ValueError, match="already exists"):
        check_release.verify_index("testpypi", VERSION, expected, True)

    with pytest.raises(ValueError, match="differs"):
        check_release.verify_index("testpypi", VERSION, expected + expected, False)

    check_release.verify_index("testpypi", VERSION, expected, False)
    assert Path("downloaded/file.whl").read_bytes() == b"wheel"


def test_release_conditions() -> None:
    """Check every dependency and target in the workflow, including the promotion exception."""
    text = WORKFLOW.read_text(encoding="utf-8")
    jobs = dict(
        re.findall(r"^  (\w+):\n(.*?)(?=^  \w+:|\Z)", text.split("\njobs:\n")[1], re.M | re.S)
    )
    conditions = {
        "prepare": (
            "[source, verify]",
            "needs.source.result == 'success' && "
            "((inputs.target == 'pypi' && needs.verify.result == 'skipped') || "
            "(inputs.target != 'pypi' && needs.verify.result == 'success'))",
        ),
        "prerelease": (
            "[prepare, check_pypi]",
            "needs.prepare.result == 'success' && needs.check_pypi.result == 'success'",
        ),
        "registry": ("prerelease", "needs.prerelease.result == 'success'"),
    }

    for target in ("testpypi", "pypi"):
        conditions[target] = (
            "prepare",
            f"needs.prepare.result == 'success' && inputs.target == '{target}'",
        )
        conditions[f"check_{target}"] = (
            f"[prepare, {target}]",
            f"needs.prepare.result == 'success' && needs.{target}.result == 'success'",
        )

    assert set(jobs) == {"source", "verify", *conditions}
    assert "always()" not in text
    assert "    if: inputs.target != 'pypi'\n" in jobs["verify"]

    for job, (dependencies, condition) in conditions.items():
        assert f"    needs: {dependencies}\n" in jobs[job]
        assert "    if: ${{ !cancelled() && " + condition + " }}\n" in jobs[job]


def test_external_steps() -> None:
    """Require both successful prior steps and a live run at each upload or publication."""
    steps = WORKFLOW.read_text(encoding="utf-8").split("\n      - ")
    effects = (
        "actions/upload-artifact@",
        "pypa/gh-action-pypi-publish@",
        "gh release create ",
        "./mcp-publisher publish",
    )
    guarded = [step for step in steps if any(effect in step for effect in effects)]
    assert len(guarded) == 7

    for step in guarded:
        guard = "if: ${{ success() && !cancelled()"

        if "name: source\n" in step:
            guard += " && env.TARGET != 'pypi'"

        assert step.startswith(guard + " }}\n")
