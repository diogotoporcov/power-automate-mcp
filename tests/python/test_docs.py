"""Check public Markdown links without reading arbitrary link targets or fetching URLs."""

import posixpath
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _headings(text: str) -> set[str]:
    anchors: set[str] = set()

    for heading in re.findall(r"^#{1,6}[ \t]+(.+)$", text, re.MULTILINE):
        slug = re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")
        anchor = slug
        index = 0

        while anchor in anchors:
            index += 1
            anchor = f"{slug}-{index}"

        anchors.add(anchor)

    return anchors


def _check_links(documents: dict[str, str], files: set[str]) -> None:
    # Examples in fenced blocks can contain headings and links of their own.
    prose = {
        name: re.sub(r"^```.*?^```[ \t]*$", "", text, flags=re.MULTILINE | re.DOTALL)
        for name, text in documents.items()
    }
    anchors = {name: _headings(text) for name, text in prose.items()}

    for name, text in prose.items():
        text = re.sub(r"!\[[^\]]*\]\(https://img\.shields\.io/[^)]+\)", "badge", text)

        for link in re.findall(r"\]\(([^)]+)\)", text):
            url = urlsplit(link)

            if url.scheme or url.netloc:
                continue

            target = name

            if url.path:
                target = posixpath.normpath(
                    posixpath.join(posixpath.dirname(name), unquote(url.path))
                )

            assert target in documents or target in files, f"{name}: missing public file {link}"

            if url.fragment and target in anchors:
                assert unquote(url.fragment) in anchors[target], f"{name}: missing heading {link}"


def test_public_links() -> None:
    """Check guides and decisions, including the PR template in a checkout."""
    paths = [
        ROOT / "README.md",
        ROOT / "CONTRIBUTING.md",
        ROOT / "SECURITY.md",
        *ROOT.glob("docs/**/*.md"),
        ROOT / "examples/README.md",
        ROOT / "examples/contact-cleaner/README.md",
        ROOT / "examples/file-organizer/README.md",
        ROOT / "examples/multi-format-file-processor/README.md",
        ROOT / "examples/paid-orders/README.md",
        ROOT / "examples/text-normalizer/README.md",
        *ROOT.glob(".github/pull_request_template.md"),
    ]
    documents = {
        path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8") for path in paths
    }

    files = {
        path.relative_to(ROOT).as_posix()
        for pattern in (
            "src/power_automate_mcp/**/*.py",
            "src/power_automate_mcp/**/*.json",
            "tests/python/*.py",
            "tests/fixtures/**/*.json",
            "tools/**/*.py",
            "pyproject.toml",
            "LICENSE",
        )
        for path in ROOT.glob(pattern)
        if path.is_file()
    }

    samples = {
        "examples/contact-cleaner/expected/contacts.txt",
        "examples/contact-cleaner/input/customer-contacts.txt",
        "examples/file-organizer/input/incoming.zip",
        "examples/file-organizer/input/incoming/8E4B7C-0038.pdf",
        "examples/file-organizer/input/incoming/8E4B7C-0039.PDF",
        "examples/file-organizer/input/incoming/README",
        "examples/file-organizer/input/incoming/application.log",
        "examples/file-organizer/input/incoming/customer-list.csv",
        "examples/file-organizer/input/incoming/inventory.xml",
        "examples/file-organizer/input/incoming/meeting-notes.txt",
        "examples/file-organizer/input/incoming/monthly-report.CSV",
        "examples/file-organizer/input/incoming/sales.report.final.csv",
        "examples/multi-format-file-processor/expected/summary.txt",
        "examples/multi-format-file-processor/input/incoming-batch.zip",
        "examples/paid-orders/expected/paid-orders.csv",
        "examples/paid-orders/input/orders-report.csv",
        "examples/text-normalizer/expected/cleaned-names.txt",
        "examples/text-normalizer/input/customer-names.txt",
    }
    actual = {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "examples").rglob("*")
        if path.is_file() and path != ROOT / "examples/.gitattributes"
    }

    assert actual == samples | {name for name in documents if name.startswith("examples/")}
    _check_links(documents, files | samples)


def test_link_resolution() -> None:
    """Exercise fragments, relative paths, external references and broken links."""
    documents = {
        "README.md": "# Start\n[Here](#start) [Guide](docs/guide.md#next-step)",
        "docs/guide.md": "## Next step\n[Back](../README.md) [Web](https://example.org) "
        "[Config](../pyproject.toml)",
    }
    files = {"pyproject.toml"}

    _check_links(documents, files)

    for destination in (
        "missing.md",
        "docs/guide.md#missing",
        "#missing",
        "../private",
        ".local-research/result.md",
        "examples/private.txt",
    ):
        with pytest.raises(AssertionError, match="missing"):
            _check_links({**documents, "README.md": f"[Broken]({destination})"}, files)


@pytest.mark.parametrize(
    ("record", "action", "warning"),
    [
        ("PAD-001", "text.reverse", "REVERSE_SUPPLEMENTARY_UNICODE"),
        ("PAD-002", "web.invoke_web_service", "HTTP_GET_REQUEST_BODY_MAY_BE_IGNORED"),
        ("PAD-003", "text.replace", None),
        ("PAD-004", "date_time.get_current_date_time", "SPECIFIC_TIME_ZONE_DEPRECATION"),
    ],
)
def test_compatibility_records(record: str, action: str, warning: str | None) -> None:
    """Keep stable anchors and affected native identities in the compatibility register."""
    from power_automate_mcp.catalog import load_catalog
    from power_automate_mcp.models import Describe

    guide = (ROOT / "docs" / "compatibility.md").read_text(encoding="utf-8")
    section = guide.split(f"### {record}\n", 1)[1].split("\n##", 1)[0]
    description = load_catalog().describe(Describe(action=action))

    assert description.automation_id in section and action in section
    assert any(variant.signature in section for variant in description.variants.values())

    if warning:
        row = next(line for line in guide.splitlines() if line.startswith(f"| [{record}]"))
        assert warning in row
