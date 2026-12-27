"""Exercise the source archive boundary with a synthetic checkout."""

import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

from check_archives import _SDIST_FILES

_LOG_EXAMPLE = "examples/file-organizer/input/incoming/application.log"


def _build_source(project: Path, output: Path) -> Path:
    subprocess.run(
        [sys.executable, "-m", "hatchling", "build", "-t", "sdist", "-d", output],
        cwd=project,
        check=True,
    )
    (source,) = output.glob("*.tar.gz")

    return source


def _check_source(project: Path, source: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-I",
            "tests/python/check_archives.py",
            "--sdist-only",
            source.parent,
        ],
        cwd=project,
        capture_output=True,
        text=True,
    )


def test_source_selection_and_validation(tmp_path: Path) -> None:
    """Accept the reviewed source alone and reject unpublished matching files."""
    project = tmp_path / "project"
    real_files = {"pyproject.toml", "README.md", "tests/python/check_archives.py"}

    for name in _SDIST_FILES - {"PKG-INFO"}:
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)

        if name in real_files:
            shutil.copyfile(name, target)

        else:
            target.write_bytes(b"Synthetic packaging fixture\n")

    excluded = {
        "R7.22-REPORT.md",
        "merger.txt",
        "unrelated/server.json",
        "unrelated/CHANGELOG.md",
        "unrelated/SECURITY.md",
        ".local-research/docs/evidence.md",
        ".codex/settings.json",
        ".idea/capture.json",
        "docs/private/experiment.md",
        "docs/decisions/R7.22-REPORT.md",
        "tests/fixtures/scratch/local.json",
        "tests/python/check_release.py",
        "tests/python/release_candidate.py",
        "tests/python/test_final_annotations.py",
        "tests/python/test_release.py",
        "tests/python/test_sdist.py",
        "src/power_automate_mcp/.env.json",
        "src/power_automate_mcp/.local-research/probe.py",
        "src/power_automate_mcp/.venv/sample.py",
        "src/power_automate_mcp/.codex/settings.json",
        "src/power_automate_mcp/__pycache__/probe.py",
        "src/power_automate_mcp/unreviewed.dll",
        "src/power_automate_mcp/unreviewed.so",
        "src/dotnet/RegexEngine/preview.nupkg",
        "src/dotnet/RegexEngine/bin/Generated.cs",
        "src/dotnet/RegexEngine/obj/Generated.cs",
        "src/dotnet/RegexEngine/publish/packages.lock.json",
        "tests/dotnet/RegexEngine.Tests/TestResults/Generated.cs",
        "examples/file-organizer/input/incoming/private.log",
    }

    for name in excluded:
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"Synthetic private material\n")

    assert not (project / ".git").exists()
    source = _build_source(project, tmp_path / "reviewed")

    with tarfile.open(source) as archive:
        paths = {entry.name.partition("/")[2] for entry in archive if entry.isfile()}
        assert paths.isdisjoint(excluded)

        for name in (
            "tests/python/test_catalog.py",
            "docs/engineering.md",
            "docs/decisions/0007-native-regex.md",
            "docs/dotnet/data-tables.md",
            "tests/fixtures/catalog/baseline.json",
            "global.json",
            "Directory.Build.props",
            "src/dotnet/RegexEngine/packages.lock.json",
            "src/dotnet/RegexEngine/RegexEngine.csproj",
            "tests/dotnet/RegexEngine.Tests/RegexEngine.Tests.csproj",
            "examples/file-organizer/input/incoming/8E4B7C-0039.PDF",
            "examples/file-organizer/input/incoming/monthly-report.CSV",
            _LOG_EXAMPLE,
        ):
            assert name in paths

    result = _check_source(project, source)
    assert result.returncode == 0, result.stderr

    unexpected = "tests/fixtures/catalog/unreviewed.json"
    missing = "tests/python/test_catalog.py"
    (project / unexpected).write_text("{}", encoding="utf-8")
    (project / missing).unlink()
    source = _build_source(project, tmp_path / "unreviewed")

    result = _check_source(project, source)
    assert result.returncode != 0
    assert f"Unexpected files: ['{source.name.removesuffix('.tar.gz')}/{unexpected}']" in (
        result.stderr
    )
    assert f"missing files: ['{source.name.removesuffix('.tar.gz')}/{missing}']" in result.stderr
