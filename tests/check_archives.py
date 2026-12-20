"""Check distribution boundaries after a clean build."""

import tarfile
import zipfile
from email.parser import BytesHeaderParser
from pathlib import Path


def _verify(names: list[str], expected: set[str]) -> None:
    actual = set(names)

    if len(actual) != len(names):
        raise ValueError("Duplicate archive entry")

    if actual != expected:
        raise ValueError(
            f"Unexpected files: {actual - expected}, missing files: {expected - actual}"
        )


def _verify_license(metadata: bytes, license_text: bytes) -> None:
    headers = BytesHeaderParser().parsebytes(metadata)

    if headers.get_all("License-Expression") != ["GPL-3.0-only"]:
        raise ValueError("Unexpected SPDX license expression")

    if headers.get_all("License-File") != ["LICENSE"]:
        raise ValueError("Unexpected license file declaration")

    if license_text != Path("LICENSE").read_bytes():
        raise ValueError("Packaged license differs from checkout")


def main() -> None:
    """Require exactly the reviewed runtime files and public source material."""
    dist = Path("dist")
    (wheel,) = dist.glob("power_automate_mcp-*.whl")
    (source,) = dist.glob("power_automate_mcp-*.tar.gz")
    release = source.name.removesuffix(".tar.gz")

    runtime = {
        "power_automate_mcp/" + name
        for name in (
            "__init__.py",
            "__main__.py",
            "canvas.py",
            "catalog.py",
            "console.py",
            "automation/console.py",
            "automation/environments.py",
            "automation/library.py",
            "automation/commands.py",
            "data/console/en-US.json",
            "models.py",
            "server.py",
            "environment.py",
            "sessions.py",
            "explore.py",
            "management.py",
            "automation/functions.py",
            "automation/trees.py",
            "robin.py",
            "editing.py",
            "automation/authoring.py",
            "automation/properties.py",
            "automation/selection.py",
            "automation/panels.py",
            "automation/clipboard.py",
            "automation/workspace.py",
            "subflows.py",
            "designer.py",
            "view.py",
            "automation/__init__.py",
            "automation/canvas.py",
            "automation/reading.py",
            "automation/interaction.py",
            "automation/navigation.py",
            "automation/worker.py",
            "automation/runtime.py",
            "automation/windows.py",
            "automation/uia.py",
            "data/designer/en-US.json",
            "data/locales/en-US/text.json",
            "data/actions/text/replace.json",
        )
    }

    metadata = {
        f"{release}.dist-info/{name}"
        for name in ("WHEEL", "METADATA", "entry_points.txt", "RECORD", "licenses/LICENSE")
    }

    documents = {
        "docs/catalog.md",
        "README.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "docs/architecture.md",
        "docs/engineering.md",
        "docs/decisions/README.md",
        "docs/decisions/0001-single-python-distribution.md",
        "docs/decisions/0002-core-and-transport-separation.md",
        "docs/decisions/0003-data-driven-action-catalog.md",
        "docs/decisions/0004-strict-validation-at-external-boundaries.md",
        "docs/decisions/0005-native-designer-interaction.md",
        "docs/decisions/0006-persistent-windows-worker.md",
    }

    public = documents | {
        "LICENSE",
        "tests/test_builder.py",
        "tests/test_console.py",
        "tests/fixtures/catalog/baseline.json",
        "tests/fixtures/catalog/partial.json",
        "tools/__init__.py",
        "tools/catalog/__init__.py",
        "tools/catalog/__main__.py",
        "tools/catalog/ingest.py",
        "tools/catalog/models.py",
        "tools/catalog/compiler.py",
        "tools/catalog/compare.py",
        ".editorconfig",
        ".prettierrc.json",
        "uv.lock",
        "pyproject.toml",
        "pyproject.toml.orig",
        "PKG-INFO",
        "tests/check_archives.py",
        "tests/check_install.py",
        "tests/test_canvas.py",
        "tests/test_editing.py",
        "tests/test_explore.py",
        "tests/test_management.py",
        "tests/test_view.py",
        "tests/test_catalog.py",
        "tests/test_docs.py",
        "tests/test_stdio.py",
        "tests/test_sessions.py",
        "tests/test_subflows.py",
        "tests/test_interaction.py",
        "tests/synthetic_designer.py",
    }

    with zipfile.ZipFile(wheel) as binary:
        _verify([n for n in binary.namelist() if not n.endswith("/")], runtime | metadata)

        _verify_license(
            binary.read(f"{release}.dist-info/METADATA"),
            binary.read(f"{release}.dist-info/licenses/LICENSE"),
        )

        for path in runtime:
            if binary.read(path) != (Path("src") / path).read_bytes():
                raise ValueError(f"Wheel differs from source: {path}")

    sources = {"src/" + path for path in runtime}

    with tarfile.open(source) as archive:
        if any(not (entry.isfile() or entry.isdir()) for entry in archive):
            raise ValueError("Unexpected source archive member type")

        _verify(
            [m.name for m in archive if not m.isdir()],
            {f"{release}/{n}" for n in public | sources},
        )

        info = archive.extractfile(f"{release}/PKG-INFO")
        license_file = archive.extractfile(f"{release}/LICENSE")

        if info is None or license_file is None:
            raise ValueError("Missing source metadata or license")

        _verify_license(info.read(), license_file.read())

        for path in documents | sources:
            member = archive.extractfile(f"{release}/{path}")

            if member is None or member.read() != Path(path).read_bytes():
                raise ValueError(f"Source archive differs from checkout: {path}")


if __name__ == "__main__":
    main()
