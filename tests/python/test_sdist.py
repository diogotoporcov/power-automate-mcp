"""Build a source archive with unrelated files sharing release metadata names."""

import shutil
import subprocess
import sys
import tarfile
from pathlib import Path


def test_root_metadata(tmp_path: Path) -> None:
    """Include only the two reviewed root files, even with matching basenames below."""
    project = tmp_path / "project"
    probe = project / "packaging-probe"
    probe.mkdir(parents=True)
    metadata = ("server.json", "CHANGELOG.md")

    for name in (
        *metadata,
        "pyproject.toml",
        "README.md",
        "LICENSE",
        "examples/file-organizer/input/incoming/application.log",
    ):
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(name, target)

    shutil.copytree("licenses", project / "licenses")
    (probe / "server.json").write_text("{}", encoding="utf-8")
    (probe / "CHANGELOG.md").write_text("# Synthetic", encoding="utf-8")

    output = tmp_path / "archives"
    subprocess.run(
        [sys.executable, "-m", "hatchling", "build", "-t", "sdist", "-d", output],
        cwd=project,
        check=True,
    )
    (source,) = output.glob("*.tar.gz")
    root = source.name.removesuffix(".tar.gz")

    with tarfile.open(source) as archive:
        for name in metadata:
            (entry,) = [item for item in archive if item.name.endswith("/" + name)]
            assert entry.isfile() and entry.name == f"{root}/{name}"

            member = archive.extractfile(entry)
            assert member is not None and member.read() == Path(name).read_bytes()
