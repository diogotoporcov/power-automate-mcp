"""Exercise the release gates without contacting a package index."""

import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import tomllib
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
from zipfile import ZipFile

import check_release
import pytest
import release_candidate
import yaml
from check_release import REPOSITORY, authorize, manifest

WORKFLOW = Path(".github/workflows/release.yml")
TEST_URL = "https://test.pypi.org/legacy/"
PUBLIC_URL = "https://upload.pypi.org/legacy/"
VERSION = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
MAIN = "refs/heads/main"


@pytest.fixture(autouse=True)
def isolate_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep simulated verification results out of real job summaries."""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


def check_publishers(path: Path, text: str) -> None:
    """Bind each Trusted Publisher to the exact job, destination and filename."""
    assert path.as_posix() == ".github/workflows/release.yml"
    assert text.split("on:\n", 1)[1].split("permissions:", 1)[0].startswith("  workflow_dispatch:")
    assert not re.search(r"^  (pull_request|push):", text, re.M)
    assert "workflow_run:" in text
    assert text.startswith("name: Release\n")
    assert "workflow_dispatch' && 'rehearse" in text
    assert "needs.prepare.result == 'success'" in text
    assert text.count("pypa/gh-action-pypi-publish@") == 2
    assert text.count("id-token: write") == 3
    assert text.count("contents: write") == 1

    assert text.count("repository-url:") == 2

    for target, url in (("testpypi", TEST_URL), ("pypi", PUBLIC_URL)):
        job = text.split(f"\n  {target}:\n", 1)[1].split("\n\n", 1)[0]
        assert f"environment: {target}\n" in job
        assert "needs.prepare.result == 'success'" in job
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
        ("needs.prepare.result == 'success'", "true"),
    ):
        with pytest.raises(AssertionError):
            check_publishers(WORKFLOW, text.replace(old, new))


def test_origin() -> None:
    """Exercise trusted dispatch, PR, tag, wrong owner and version cases."""
    for target in ("rehearse", "testpypi", "pypi"):
        authorize(
            "workflow_dispatch" if target == "rehearse" else "workflow_run",
            REPOSITORY,
            MAIN,
            target,
            VERSION,
            f"v{VERSION}",
        )

    for event, repo, ref, version, tag in (
        ("pull_request", REPOSITORY, MAIN, VERSION, f"v{VERSION}"),
        ("push", REPOSITORY, f"refs/tags/v{VERSION}", VERSION, f"v{VERSION}"),
        ("workflow_dispatch", REPOSITORY, "refs/heads/other", VERSION, f"v{VERSION}"),
        ("workflow_dispatch", "fork/project", MAIN, VERSION, f"v{VERSION}"),
        ("workflow_dispatch", REPOSITORY, MAIN, VERSION, ""),
        ("workflow_dispatch", REPOSITORY, MAIN, VERSION, f"v{VERSION}.0"),
    ):
        with pytest.raises(ValueError):
            authorize(event, repo, ref, "pypi", version, tag)


@pytest.mark.parametrize("version", ["invalid", "1.0+private", "v2.0", "01.0", "1.0-rc1", "1.0 "])
def test_invalid_version(version: str) -> None:
    """Reject invalid, normalized aliases and private versions even in rehearsal."""
    with pytest.raises(ValueError):
        authorize("workflow_dispatch", REPOSITORY, MAIN, "rehearse", version, "")


def candidate(root: Path, version: str) -> Path:
    """Create a standalone project and three synthetic distributions."""
    directory = root / "dist"
    directory.mkdir()
    package = check_release.PACKAGE
    identity = f'name = "{package}"\nversion = "{version}"\n'
    (root / "pyproject.toml").write_text("[project]\n" + identity, encoding="utf-8")
    (root / "uv.lock").write_text("[[package]]\n" + identity, encoding="utf-8")
    server = json.loads(Path("server.json").read_bytes())
    server["version"] = version
    server["packages"][0]["version"] = version
    (root / "server.json").write_text(json.dumps(server), encoding="utf-8")

    base = f"power_automate_mcp-{version}"
    metadata = f"Name: {package}\nVersion: {version}\n\n".encode()

    with tarfile.open(directory / f"{base}.tar.gz", "w:gz") as archive:
        info = tarfile.TarInfo(f"{base}/PKG-INFO")
        info.size = len(metadata)
        archive.addfile(info, io.BytesIO(metadata))

    for tag in ("win_amd64", "manylinux_2_39_x86_64"):
        with ZipFile(directory / f"{base}-py3-none-{tag}.whl", "w") as wheel:
            wheel.writestr(f"{base}.dist-info/METADATA", metadata)

    return directory


def dispatch(monkeypatch: pytest.MonkeyPatch, target: str, version: str, phase: str) -> None:
    """Provide only local dispatch context and invoke the actual validator."""
    monkeypatch.setenv(
        "GITHUB_EVENT_NAME", "workflow_dispatch" if target == "rehearse" else "workflow_run"
    )
    monkeypatch.setenv("GITHUB_REF", MAIN)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("TARGET", target)
    monkeypatch.setenv("TAG", "" if target == "rehearse" else f"v{version}")
    monkeypatch.setenv("GITHUB_OUTPUT", "outputs")
    monkeypatch.setattr("sys.argv", ["check_release.py", phase])
    check_release.main()


@pytest.mark.parametrize(
    ("version", "preview"),
    [
        ("0.1.0a1", True),
        ("0.1.0b1", True),
        ("0.1.0rc1", True),
        ("0.1.0", False),
        ("1.2.3", False),
        ("10.20.30", False),
        ("0.1.0a2", True),
        ("0.2.0a1", True),
        ("0.2.0b1", True),
        ("0.2.0rc1", True),
        ("0.2.0", False),
        ("1.0.0", False),
        ("1.1.0", False),
        ("2.0.0", False),
        ("2.0.0.post1", False),
        ("2.1.0.dev1", True),
        ("1!3.4rc2.post1", True),
    ],
)
def test_promotion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, preview: bool
) -> None:
    """Promote identical bytes and check the GitHub record against project metadata."""
    directory = candidate(tmp_path, version)
    monkeypatch.chdir(tmp_path)
    files = {p.name: p.read_bytes() for p in directory.iterdir()}
    origin = "https://test-files.pythonhosted.org/"
    published = False

    def fetch(url: str, timeout: int) -> io.BytesIO:
        if url.startswith("https://api.github.com/"):
            return io.BytesIO(record.read_bytes())

        if url.startswith("https://github.com/"):
            return io.BytesIO((visible / url.split("/")[-1]).read_bytes())

        if url.startswith(origin):
            return io.BytesIO(files[url.removeprefix(origin)])

        host = check_release.INDEXES[os.environ["TARGET"]]

        if published and url == f"https://{host}/pypi/power-automate-mcp/{version}/json":
            entries = [
                {
                    "url": origin + name,
                    "filename": name,
                    "yanked": False,
                    "digests": {"sha256": hashlib.sha256(content).hexdigest()},
                }
                for name, content in files.items()
            ]
            info = {"name": check_release.PACKAGE, "version": version}
            return io.BytesIO(json.dumps({"urls": entries, "info": info}).encode())

        raise HTTPError(url, 404, "missing", Message(), None)

    monkeypatch.setattr(check_release, "urlopen", fetch)
    with pytest.raises(ValueError, match="tag"):
        authorize("workflow_run", REPOSITORY, MAIN, "testpypi", version, f"v{version}.0")

    dispatch(monkeypatch, "rehearse", version, "prepare")
    dispatch(monkeypatch, "testpypi", version, "prepare")
    sums = Path("SHA256SUMS")
    assert sums.read_text().splitlines() == [
        f"{hashlib.sha256(files[name]).hexdigest()}  {name}" for name in sorted(files)
    ]
    expected = sums.read_bytes()
    published = True
    dispatch(monkeypatch, "testpypi", version, "visible")
    origin = "https://files.pythonhosted.org/"
    dispatch(monkeypatch, "pypi", version, "visible")
    assert sums.read_bytes() == expected
    assert {p.name: p.read_bytes() for p in Path("downloaded").iterdir()} == files
    assert (
        Path("outputs").read_text().splitlines()
        == [f"version={version}", f"prerelease={str(preview).lower()}"] * 2
    )

    visible = Path("visible")
    shutil.copytree(directory, visible)
    shutil.copyfile(sums, visible / sums)
    release = {
        "tag_name": f"v{version}",
        "name": f"Power Automate MCP (Unofficial) v{version}",
        "prerelease": preview,
        "draft": False,
        "assets": [
            {
                "name": p.name,
                "browser_download_url": f"https://github.com/{REPOSITORY}/releases/download/v{version}/{p.name}",
            }
            for p in visible.iterdir()
        ],
    }
    record = Path("release.json")
    record.write_text(json.dumps(release), encoding="utf-8")
    dispatch(monkeypatch, "pypi", version, "github")

    for field, value in (
        ("prerelease", not preview),
        ("draft", True),
        ("tag_name", "other"),
        ("name", "other"),
    ):
        record.write_text(json.dumps({**release, field: value}), encoding="utf-8")

        with pytest.raises(ValueError, match="GitHub release"):
            dispatch(monkeypatch, "pypi", version, "github")

    record.write_text(json.dumps(release), encoding="utf-8")
    (visible / sums).write_bytes(b"changed")

    with pytest.raises(ValueError, match="GitHub asset"):
        dispatch(monkeypatch, "pypi", version, "github")


def test_candidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject inconsistent inputs before any promotion request."""
    directory = candidate(tmp_path, VERSION)
    monkeypatch.chdir(tmp_path)
    dispatch(monkeypatch, "rehearse", VERSION, "prepare")
    wheel = next(directory.glob("*win_amd64.whl"))
    other = f"{VERSION}.0"
    wrong = wheel.with_name(wheel.name.replace(VERSION, other))
    wheel.rename(wrong)

    with pytest.raises(ValueError, match="Incomplete"):
        manifest(directory, VERSION)

    wrong.rename(tmp_path / wrong.name)

    with pytest.raises(ValueError, match="Incomplete"):
        manifest(directory, VERSION)

    shutil.copyfile(tmp_path / wrong.name, wheel)
    sums = Path("SHA256SUMS")
    sums.write_bytes(b"changed")

    with pytest.raises(ValueError, match="Artifact changed"):
        dispatch(monkeypatch, "pypi", VERSION, "visible")

    with ZipFile(wheel, "w") as archive:
        archive.writestr(
            f"power_automate_mcp-{VERSION}.dist-info/METADATA",
            f"Name: power-automate-mcp\nVersion: {other}\n",
        )

    with pytest.raises(ValueError, match="identity"):
        manifest(directory, VERSION)

    server = Path("server.json")
    data = json.loads(server.read_bytes())
    data["packages"][0]["version"] = other
    server.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ValueError, match="Registry"):
        dispatch(monkeypatch, "rehearse", VERSION, "source")

    data["packages"][0]["version"] = VERSION
    server.write_text(json.dumps(data), encoding="utf-8")

    for name in ("uv.lock", "server.json"):
        path = Path(name)
        original = path.read_bytes()
        path.write_bytes(original.replace(VERSION.encode(), other.encode()))

        with pytest.raises(ValueError, match="mismatch"):
            dispatch(monkeypatch, "testpypi", VERSION, "source")

        path.write_bytes(original)


def test_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise occupied, absent, matching and substituted index files in memory."""
    monkeypatch.chdir(tmp_path)
    digest = hashlib.sha256(b"wheel").hexdigest()
    expected = f"{digest}  file.whl\n"
    entry = {
        "url": "https://test-files.pythonhosted.org/file.whl",
        "filename": "file.whl",
        "yanked": False,
        "digests": {"sha256": digest},
    }

    def fetch(url: str, timeout: int) -> io.BytesIO:
        if url == entry["url"]:
            return io.BytesIO(b"wheel")

        if url.startswith("https://test.pypi.org/"):
            info = {"name": check_release.PACKAGE, "version": VERSION}
            return io.BytesIO(json.dumps({"info": info, "urls": [entry]}).encode())

        raise HTTPError(url, 404, "missing", Message(), None)

    monkeypatch.setattr(check_release, "urlopen", fetch)
    check_release.verify_index("pypi", VERSION, expected, True)

    with pytest.raises(ValueError, match="already exists"):
        check_release.verify_index("testpypi", VERSION, expected, True)

    with pytest.raises(ValueError, match="differs"):
        check_release.verify_index("testpypi", VERSION, expected + expected, False)

    check_release.verify_index("testpypi", VERSION, expected, False)
    assert Path("downloaded/file.whl").read_bytes() == b"wheel"

    entry["url"] = "https://files.pythonhosted.org/file.whl"

    with pytest.raises(ValueError, match="origin"):
        check_release.verify_index("testpypi", VERSION, expected, False)


def test_checks_workflow() -> None:
    """Keep main builds promotable and PR diagnostics separate from release authority."""
    workflow = yaml.load(WORKFLOW.with_name("checks.yml").read_bytes(), Loader=yaml.BaseLoader)
    assert workflow["on"] == {
        "push": {"branches": ["main"]},
        "pull_request": "",
        "workflow_dispatch": "",
    }
    assert workflow["permissions"] == {"contents": "read"}

    concurrency = workflow["concurrency"]
    assert "github.event.pull_request.number" in concurrency["group"]
    assert "github.run_id" in concurrency["group"]
    assert "github.run_attempt == 1" in concurrency["group"]
    assert "github.event_name == 'pull_request'" in concurrency["cancel-in-progress"]
    assert "github.run_attempt == 1" in concurrency["cancel-in-progress"]

    jobs = workflow["jobs"]
    assert jobs["package"]["needs"] == "source"

    for name in ("verify", "package"):
        assert set(jobs[name]["strategy"]["matrix"]["os"]) == {"ubuntu-24.04", "windows-latest"}

    uploads = {}

    for name, job in jobs.items():
        assert "if" not in job and "continue-on-error" not in job

        for step in job["steps"]:
            if not (action := step.get("uses")):
                continue

            assert re.fullmatch(r"actions/[\w-]+@[a-f0-9]{40}", action)

            if action.startswith("actions/upload-artifact@"):
                uploads[step["with"]["name"]] = name

                if name == "package":
                    assert "github.event_name == 'push'" in step["if"]

    assert uploads == {"source": "source", "wheel-${{ runner.os }}": "package"}


def test_release_conditions() -> None:
    """Require each promotion to depend on verified success."""
    text = WORKFLOW.read_text()
    jobs = dict(
        re.findall(r"^  (\w+):\n(.*?)(?=^  \w+:|\Z)", text.split("\njobs:\n")[1], re.M | re.S)
    )
    tag = WORKFLOW.with_name("tag.yml").read_text()
    assert 'tags: ["v*"]' in tag and "permissions: {}" in tag

    for rule in (
        "github.event.created",
        "!github.event.deleted",
        "!github.event.forced",
        "github.ref_protected",
        "github.event.before ==",
    ):
        assert rule in tag

    assert "cancel-in-progress: false" in text and "uv build" not in text
    assert "github.ref == 'refs/heads/main'" in jobs["authorize"]
    assert "release_candidate.py authorize" in jobs["authorize"]
    assert "needs: authorize" in jobs["prepare"]
    assert "!cancelled() && needs.authorize.result == 'success'" in jobs["prepare"]
    assert "needs.authorize.outputs.object" in jobs["prepare"]
    assert "release_candidate.py collect" in jobs["prepare"]
    assert text.count("ref: ${{ github.sha }}") == text.count("uses: actions/checkout@")
    assert "needs.prepare.outputs.prerelease" in jobs["github_release"]
    assert '--prerelease="$PRERELEASE"' in jobs["github_release"]
    assert "actions/checkout" not in jobs["github_release"]
    assert "check_release.py github" in jobs["verify_release"]
    previous = "prepare"

    for name in (
        "testpypi",
        "check_testpypi",
        "pypi",
        "check_pypi",
        "github_release",
        "verify_release",
        "registry",
        "verify_registry",
    ):
        deps = list(dict.fromkeys(("prepare", previous)))
        body = jobs[name]
        assert f"needs: [{', '.join(deps)}]" in body
        condition = " && ".join(f"needs.{dep}.result == 'success'" for dep in deps)
        assert (
            "if: $"
            + "{{ !cancelled() && github.event_name == 'workflow_run' && "
            + condition
            + " }}"
            in body
        )
        assert "sha256sum -c ../SHA256SUMS" in body

        if "check_release.py" in body:
            assert body.index("pip install packaging") < body.index("check_release.py")

        else:
            assert f"name: intent-{name}" in body
            assert "200)" in body and "404)" in body and 'echo "write=true"' in body
            assert "Prior write intent" in body and "actions/artifacts?name=intent-" in body
            assert (
                body.count("success() && !cancelled() && steps.reconcile.outputs.write == 'true'")
                == 2
            )
            assert "git/ref/tags/$TAG" in body and "--jq .object.sha" in body
            assert "needs.prepare.outputs.object" in body
            assert 'branches/main" --jq .protected' in body and ".commit.sha" not in body

        previous = name

    assert text.count("always()") == 1 and "permissions: {}" in jobs["summary"]


@pytest.mark.parametrize("target", ["testpypi", "pypi"])
def test_visibility(target: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise transient errors, partial listings and terminal failures."""
    monkeypatch.chdir(tmp_path)
    clock = [0.0]
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    monkeypatch.setattr("time.sleep", sleep)
    codes = [404, 429, 503, 408, 0, 200, 201]
    digest = hashlib.sha256(b"x").hexdigest()
    host = "test-files" if target == "testpypi" else "files"
    file = f"https://{host}.pythonhosted.org/f"

    def fetch(url: str, timeout: float) -> io.BytesIO:
        if url == file:
            return io.BytesIO(b"x")

        code = codes.pop(0) if codes else 404

        if not code:
            raise TimeoutError

        if code >= 400:
            headers = Message()

            if code == 429:
                headers["Retry-After"] = "17"

            raise HTTPError(url, code, "error", headers, None)

        files = [{"url": file, "filename": "f", "digests": {"sha256": digest}, "yanked": False}]
        return io.BytesIO(
            json.dumps(
                {
                    "info": {"version": VERSION, "name": check_release.PACKAGE},
                    "urls": files if code == 201 else [],
                }
            ).encode()
        )

    monkeypatch.setattr(check_release, "urlopen", fetch)
    expected = f"{digest}  f\n"
    check_release.verify_index(target, VERSION, expected, False)
    assert sleeps == [5, 17, 20, 30, 30, 30]
    before = clock[0]

    for code in (401, 403, 400):
        codes.append(code)
        with pytest.raises(HTTPError):
            check_release.verify_index(target, VERSION, expected, False)

    codes.append(201)
    with pytest.raises(ValueError):
        check_release.verify_index(target, VERSION, "bad  f\n", False)
    assert clock[0] == before

    with pytest.raises(TimeoutError, match="deadline"):
        check_release.verify_index(target, VERSION, expected, False)
    assert 270 <= clock[0] - before <= 300


def test_signal() -> None:
    """Reject forged and stale release signals."""
    repo = {"full_name": REPOSITORY}
    run = {
        "event": "push",
        "head_sha": "abc",
        "path": ".github/workflows/tag.yml",
        "display_title": f"refs/tags/v{VERSION}",
        "repository": repo,
        "head_repository": repo,
        "conclusion": "success",
    }
    release_candidate.gate({"workflow_run": run}, "abc", VERSION)

    for key, bad in (
        ("event", "pull_request"),
        ("conclusion", "cancelled"),
        ("head_sha", "other"),
        ("display_title", "refs/heads/main"),
        ("head_repository", {"full_name": "fork"}),
        ("path", "other"),
    ):
        with pytest.raises(ValueError):
            release_candidate.gate({"workflow_run": {**run, key: bad}}, "abc", VERSION)


def test_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compare the entire public server record."""
    data = json.loads(Path("server.json").read_bytes())
    monkeypatch.setattr(
        check_release, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps({"server": data}).encode())
    )
    check_release.verify_service("registry", VERSION)
    data["version"] = "wrong"

    with pytest.raises(ValueError):
        check_release.verify_service("registry", VERSION)


def test_archive_provenance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject expired and modified artifacts before extraction."""
    monkeypatch.chdir(tmp_path)
    Path("dist").mkdir()
    buf = io.BytesIO()

    with ZipFile(buf, "w") as archive:
        archive.writestr("candidate", b"data")

    content = buf.getvalue()
    record = {"expired": False, "digest": "sha256:" + hashlib.sha256(content).hexdigest()}

    with pytest.raises(ValueError):
        release_candidate.unpack(record, content + b"x")

    with pytest.raises(ValueError):
        release_candidate.unpack({**record, "expired": True}, content)

    release_candidate.unpack(record, content)
    assert Path("dist/candidate").read_bytes() == b"data"


@pytest.mark.parametrize("kind", ["tag", "commit"])
def test_tag_object(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Preserve the original ref object even when peeling an annotated tag."""
    obj = "annotation" if kind == "tag" else "commit"
    current = ["commit"]

    def fetch(path: str) -> bytes:
        if path == "git/ref/tags/v" + VERSION:
            return json.dumps({"object": {"type": kind, "sha": obj}}).encode()

        assert path == "commits/refs/tags/v" + VERSION
        return json.dumps({"sha": current[0]}).encode()

    monkeypatch.setattr(release_candidate, "api", fetch)
    assert release_candidate.pin_tag("v" + VERSION, "commit") == obj
    current[0] = "moved"

    with pytest.raises(ValueError, match="moved"):
        release_candidate.pin_tag("v" + VERSION, "commit")


@pytest.mark.parametrize("head, protected", [("new", True), ("abc", False)])
def test_initial_main_gate(head: str, protected: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject a stale commit or unprotected branch at initial authorization."""
    monkeypatch.setenv("GITHUB_SHA", "abc")
    monkeypatch.setenv("GITHUB_REF_PROTECTED", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_run")
    branch = {"protected": protected, "commit": {"sha": head}}
    monkeypatch.setattr(release_candidate, "api", lambda path: json.dumps(branch).encode())

    with pytest.raises(ValueError, match="protected main"):
        release_candidate.authorize()


@pytest.mark.parametrize("branch", ["main", "other"])
def test_checks_reuse(branch: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only consume complete archives from successful main CI."""
    monkeypatch.chdir(tmp_path)
    repo = {"full_name": REPOSITORY}
    run = {
        "event": "push",
        "head_sha": "abc",
        "path": ".github/workflows/checks.yml",
        "head_branch": branch,
        "repository": repo,
        "head_repository": repo,
        "conclusion": "success",
        "status": "completed",
        "id": 42,
    }
    artifacts = []
    content = {}

    for i, name in enumerate(("source", "wheel-Windows", "wheel-Linux")):
        buf = io.BytesIO()

        with ZipFile(buf, "w") as archive:
            archive.writestr(name, b"candidate")

        content[f"actions/artifacts/{i}/zip"] = buf.getvalue()
        artifacts.append(
            {
                "name": name,
                "id": i,
                "expired": False,
                "digest": "sha256:" + hashlib.sha256(buf.getvalue()).hexdigest(),
            }
        )

    def fetch(path: str) -> bytes:
        if path.startswith("actions/workflows/checks.yml/runs?"):
            assert "head_sha=abc" in path
            return json.dumps({"workflow_runs": [run]}).encode()

        if path == "actions/runs/42/artifacts":
            return json.dumps({"artifacts": artifacts}).encode()

        return content[path]

    monkeypatch.setattr(release_candidate, "api", fetch)

    if branch != "main":
        with pytest.raises(ValueError):
            release_candidate.collect("abc")

    else:
        for change in (
            {"head_sha": "later"},
            {"event": "pull_request"},
            {"event": "workflow_dispatch"},
            {"conclusion": "cancelled"},
            {"conclusion": "failure"},
            {"conclusion": "skipped"},
        ):
            original = run.copy()
            run.update(change)

            with pytest.raises(ValueError, match="successful main Checks"):
                release_candidate.collect("abc")

            run.update(original)

        release_candidate.collect("abc")
        assert len(list(Path("dist").iterdir())) == 3
