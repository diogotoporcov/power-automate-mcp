"""Check public Markdown links without reading arbitrary link targets or fetching URLs."""

import hashlib
import json
import posixpath
import re
import tomllib
import zipfile
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp.modes import Mode
from power_automate_mcp.server import tool_list
from tools.reference import GROUPS, TARGET, render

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


def test_decision_index() -> None:
    """Match every index row to the recorded title and lifecycle status."""
    directory = ROOT / "docs/decisions"
    index = (directory / "README.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| (\d{4}) +\| \[([^\]]+)\]\(([^)]+)\) +\| ([^|]+?) +\|$", index, re.M)
    records = {path.name: path for path in directory.glob("[0-9]*.md")}

    assert sorted(row[2] for row in rows) == sorted(records)
    assert len({row[0] for row in rows}) == len(rows)

    for number, title, filename, status in rows:
        document = records[filename].read_text(encoding="utf-8")
        (declared,) = re.findall(r"^\*\*Status:\*\* ([^·\n]+)", document, re.M)

        assert filename.startswith(f"{number}-")
        assert document.splitlines()[0] == f"# ADR {number} — {title}"
        assert declared.strip() == status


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

    # Resolve public README links locally as well, including in an unpacked sdist.
    documents["README.md"] = documents["README.md"].replace(
        "https://github.com/diogotoporcov/power-automate-mcp/blob/main/", ""
    )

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


def test_client_examples() -> None:
    """Parse each client configuration independently of tool calls."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs/configuration.md").read_text(encoding="utf-8")
    passive, editor = re.findall(r"```json\n(.*?)\n```", guide, re.DOTALL)
    (codex,) = re.findall(r"```toml\n(.*?)\n```", guide, re.DOTALL)
    entry = {"command": "C:/path/to/power-automate-mcp.exe", "args": ["--mode", "full"]}

    assert len(re.findall(r"^\[!\[.*?\]\(https://img\.shields\.io/", readme, re.M)) == 7
    assert re.findall(r"^(?:pip install|uv tool install|pipx install).*$", readme, re.M) == [
        "pip install --pre power-automate-mcp",
        "uv tool install power-automate-mcp",
        'pipx install power-automate-mcp --pip-args="--pre"',
    ]
    assert re.findall(r"^power-automate-mcp export config.*$", readme, re.M) == [
        "power-automate-mcp export config",
        "power-automate-mcp export config --output config.json",
        "power-automate-mcp export config --for codex --output config.toml",
        "power-automate-mcp export config --for claude --output config.json",
    ]
    assert json.loads(passive) == {
        "mcpServers": {"power-automate": {**entry, "args": ["--mode", "read-only"]}}
    }
    assert json.loads(editor) == {"servers": {"power-automate": {"type": "stdio", **entry}}}
    assert tomllib.loads(codex) == {
        "mcp_servers": {
            "power-automate": {
                "command": "/path/to/power-automate-mcp",
                "args": ["--mode", "headless"],
            }
        }
    }


def test_security_guidance() -> None:
    """Check the placement and links of the README security section."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", readme, re.M)
    position = headings.index("Security and privacy")
    assert headings[position - 1 : position + 2] == [
        "Get started",
        "Security and privacy",
        "Documentation",
    ]

    section = readme.split("\n## Security and privacy\n", 1)[1].split("\n## ", 1)[0]
    repository = "https://github.com/diogotoporcov/power-automate-mcp/blob/main/"
    assert f"]({repository}docs/configuration.md#access-modes)" in section
    assert f"]({repository}SECURITY.md)" in section


def test_security_mode_defaults() -> None:
    """Keep the security policy aligned with platform-specific defaults."""
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    support = security.split("\n## Scope and support\n", 1)[1].split("\n## ", 1)[0]
    assert "`full` mode on Windows" in support and "`headless` mode on other platforms" in support
    assert "](docs/configuration.md#access-modes)" in support


def test_tool_reference() -> None:
    """Verify section ownership, visibility and ordered public arguments."""
    document = TARGET.read_text(encoding="utf-8")
    assert document == render()

    groups = {"desktop_" + key: title for title, keys in GROUPS.items() for key in keys.split()}
    modes = {mode: {t.name for t in tool_list(mode)} for mode in Mode}
    assert [len(names) for names in modes.values()] == [83, 9, 6]
    assert sorted(re.findall(r"^### (desktop_\w+)$", document, re.M)) == sorted(groups)

    for tool in tool_list(Mode.FULL):
        group, body = document.split(f"\n### {tool.name}\n")
        assert group.rsplit("\n## ", 1)[1].splitlines()[0] == groups[tool.name]

        section = body.split("\n##", 1)[0].strip()
        modes_line, _, fields = section.split("\n\n", 2)
        assert modes_line == ", ".join(f"`{m}`" for m in Mode if tool.name in modes[m])

        arguments = re.findall(r"^- `(\w+)`", fields.split("\n\n", 1)[0], re.M)
        assert arguments == list(tool.input_schema["properties"])


def test_designer_arguments() -> None:
    """Check tabulated examples against request contracts without dispatching commands."""
    schemas = {tool.name: tool.input_schema for tool in tool_list(Mode.FULL)}

    for guide in ("automation.md", "debugging.md"):
        document = (ROOT / "docs" / guide).read_text(encoding="utf-8")
        calls = re.findall(r"^\| `(desktop_\w+)` +\| `(\{.*?\})`", document, re.MULTILINE)
        assert calls

        for name, arguments in calls:
            Draft202012Validator(schemas[name]).validate(json.loads(arguments))


def _contacts(text: str) -> list[str]:
    return sorted(set(re.findall(r"[\w.+-]+@[\w.-]+\.[a-z]+", text.lower())))


def _orders(text: str) -> tuple[list[str], Decimal]:
    _, header, *rows = text.splitlines()
    assert header == "Name;Financial Status;Total"

    output = ["Name,Total"]
    total = Decimal(0)

    for row in rows:
        order, status, price = row.split(";")

        if status == "paid":
            amount = Decimal(price.removeprefix("$").replace(",", ""))
            output.append(f"{order},{amount:.2f}")
            total += amount

    return output, total


def test_text_examples() -> None:
    """Compute the two expected UTF-8 lists independently."""
    names = ROOT / "examples/text-normalizer"
    source = (names / "input/customer-names.txt").read_text(encoding="utf-8")
    cleaned = [" ".join(row.split()).upper() for row in source.splitlines() if row.strip()]

    expected = (names / "expected/cleaned-names.txt").read_text(encoding="utf-8")

    assert len(cleaned) == 4
    assert cleaned == expected.splitlines()

    contacts = ROOT / "examples/contact-cleaner"
    emails = _contacts((contacts / "input/customer-contacts.txt").read_text(encoding="utf-8"))

    assert len(emails) == 4
    assert emails == (contacts / "expected/contacts.txt").read_text(encoding="utf-8").splitlines()


def test_paid_orders() -> None:
    """Compare both README samples and the exact decimal result."""
    folder = ROOT / "examples/paid-orders"
    source = (folder / "input/orders-report.csv").read_text(encoding="utf-8-sig")
    expected = (folder / "expected/paid-orders.csv").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert re.findall(r"```csv\n(.*?)\n```", readme, re.DOTALL) == [source.rstrip(), expected]
    assert _orders(source) == (expected.splitlines(), Decimal("1375.15"))
    assert len(expected.splitlines()) == 4


def test_example_archives() -> None:
    """Verify ZIP contents without extracting to disk."""
    folder = ROOT / "examples/file-organizer/input"
    files = list((folder / "incoming").iterdir())

    invoices = {
        "8E4B7C-0038.pdf": "32f7764abdaac9c53f16bd730c839cfd5e691cdc605257cfc6e00f0c9cb821c8",
        "8E4B7C-0039.PDF": "fa19c312be32abd055cf09e094e2b9a3272a7e4da7485f9c8f128e1b64044324",
    }

    for filename, digest in invoices.items():
        data = (folder / "incoming" / filename).read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest

    with zipfile.ZipFile(folder / "incoming.zip") as archive:
        assert archive.testzip() is None
        assert sorted(archive.namelist()) == sorted(f"incoming/{p.name}" for p in files)
        assert len(files) == 9

        for path in files:
            assert archive.read(f"incoming/{path.name}") == path.read_bytes()

    batch = ROOT / "examples/multi-format-file-processor"
    total = Decimal(0)

    with zipfile.ZipFile(batch / "input/incoming-batch.zip") as archive:
        assert archive.testzip() is None
        assert sorted(archive.namelist()) == [
            "incoming-batch/8E4B7C-0038.pdf",
            "incoming-batch/8E4B7C-0039.PDF",
            "incoming-batch/customer-contacts.txt",
            "incoming-batch/orders-december.csv",
            "incoming-batch/orders-november.csv",
            "incoming-batch/supplier-contacts.txt",
        ]

        for name in archive.namelist():
            data = archive.read(name)

            if name.endswith(".csv"):
                total += _orders(data.decode("utf-8-sig"))[1]

            elif name.endswith(".txt"):
                assert len(_contacts(data.decode("utf-8"))) == (2 if "supplier" in name else 4)

            else:
                assert data == (folder / "incoming" / Path(name).name).read_bytes()

    assert total == Decimal("2805.36")
    assert (batch / "expected/summary.txt").read_text(encoding="utf-8").splitlines() == [
        "Processed files: 4",
        "Unprocessed files: 2",
        f"Total collected: {total}",
    ]
