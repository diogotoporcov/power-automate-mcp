"""Exercise the release gates without contacting a package index."""

import hashlib
import io
import json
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
from check_release import REPOSITORY, authorize, manifest

WORKFLOW = Path(".github/workflows/release.yml")
TEST_URL = "https://test.pypi.org/legacy/"
PUBLIC_URL = "https://upload.pypi.org/legacy/"
VERSION = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
MAIN = "refs/heads/main"


def check_publishers(path: Path, text: str) -> None:
    """Bind each Trusted Publisher to the exact job, destination and filename."""
    assert path.as_posix() == ".github/workflows/release.yml"
    assert text.split("on:\n", 1)[1].split("permissions:", 1)[0].startswith("  workflow_dispatch:")
    assert not re.search(r"^  (pull_request|push|workflow_run):", text, re.M)
    assert text.startswith("name: Release\n")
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
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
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
        if url.startswith(origin):
            return io.BytesIO(files[url.removeprefix(origin)])

        if published and url == f"https://test.pypi.org/pypi/power-automate-mcp/{version}/json":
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
        authorize("workflow_dispatch", REPOSITORY, MAIN, "testpypi", version, f"v{version}.0")

    dispatch(monkeypatch, "rehearse", version, "prepare")
    dispatch(monkeypatch, "testpypi", version, "prepare")
    sums = Path("SHA256SUMS")
    assert sums.read_text().splitlines() == [
        f"{hashlib.sha256(files[name]).hexdigest()}  {name}" for name in sorted(files)
    ]
    expected = sums.read_bytes()
    published = True
    dispatch(monkeypatch, "pypi", version, "prepare")
    assert sums.read_bytes() == expected
    assert {p.name: p.read_bytes() for p in Path("downloaded").iterdir()} == files
    assert (
        Path("outputs").read_text().splitlines()
        == [f"version={version}", f"prerelease={str(preview).lower()}"] * 3
    )

    visible = Path("visible")
    shutil.copytree(directory, visible)
    shutil.copyfile(sums, visible / sums)
    release = {
        "tagName": f"v{version}",
        "name": f"Power Automate MCP (Unofficial) v{version}",
        "isPrerelease": preview,
        "isDraft": False,
        "assets": [{"name": p.name} for p in visible.iterdir()],
    }
    record = Path("release.json")
    record.write_text(json.dumps(release), encoding="utf-8")
    dispatch(monkeypatch, "pypi", version, "github")

    for field, value in (
        ("isPrerelease", not preview),
        ("isDraft", True),
        ("tagName", "other"),
        ("name", "other"),
        ("assets", []),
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
        dispatch(monkeypatch, "pypi", VERSION, "prepare")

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
        "github_release": (
            "[prepare, check_pypi]",
            "needs.prepare.result == 'success' && needs.check_pypi.result == 'success'",
        ),
        "verify_release": (
            "[prepare, github_release]",
            "needs.prepare.result == 'success' && needs.github_release.result == 'success'",
        ),
        "registry": ("verify_release", "needs.verify_release.result == 'success'"),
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

    assert "actions/checkout" not in jobs["github_release"]
    assert '--prerelease="$PRERELEASE"' in jobs["github_release"]
    assert "needs.prepare.outputs.prerelease" in jobs["github_release"]
    assert "check_release.py github" in jobs["verify_release"]

    for body in jobs.values():
        if "check_release.py" in body:
            assert body.index("pip install packaging") < body.index("check_release.py")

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
