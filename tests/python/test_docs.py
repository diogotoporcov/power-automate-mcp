"""Check public Markdown links without reading arbitrary link targets or fetching URLs."""

import hashlib
import json
import posixpath
import re
import shlex
import tomllib
import zipfile
from decimal import Decimal
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote, urlsplit

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp.__main__ import _parser
from power_automate_mcp.modes import Mode, Settings
from power_automate_mcp.server import tool_list
from tools.reference import TARGET, render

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
    """Match each ADR identifier and lifecycle status to its record."""
    directory = ROOT / "docs/decisions"
    index = (directory / "README.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| (\d{4}) +\| \[([^\]]+)\]\(([^)]+)\) +\| ([^|]+?) +\|$", index, re.M)
    records = {path.name: path for path in directory.glob("[0-9]*.md")}

    assert sorted(row[2] for row in rows) == sorted(records)
    assert len({row[0] for row in rows}) == len(rows)

    for number, _, filename, status in rows:
        document = records[filename].read_text(encoding="utf-8")
        (declared,) = re.findall(r"^\*\*Status:\*\* ([^·\n]+)", document, re.M)

        assert filename.startswith(f"{number}-")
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
            "global.json",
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
    """Parse client configurations and check documented commands without running them."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs/configuration.md").read_text(encoding="utf-8")
    parser = _parser()

    for language, example in re.findall(r"^```(json|toml)\n(.*?)\n^```$", guide, re.M | re.S):
        document = json.loads(example) if language == "json" else tomllib.loads(example)
        (key,) = document
        assert key in ({"mcpServers", "servers"} if language == "json" else {"mcp_servers"})
        assert isinstance(document[key], dict) and document[key]

        for server in document[key].values():
            assert server.get("type", "stdio") == "stdio"

            if key == "servers":
                assert server["type"] == "stdio"

            command, args = server["command"], server.get("args", [])
            assert isinstance(command, str)
            windows = PureWindowsPath(command).is_absolute()
            assert windows or PurePosixPath(command).is_absolute()
            assert isinstance(args, list) and all(isinstance(arg, str) for arg in args)
            options = parser.parse_args(args)
            assert not (options.command or options.version or options.json)
            env = server.get("env", {})
            assert isinstance(env, dict)
            assert all(isinstance(value, str) for value in env.values())
            Settings.resolve(options.mode or [], env, windows=windows)

    for document in (readme, guide):
        for line in re.findall(
            r"^(?:power-automate-mcp|python -m power_automate_mcp) (.+)$", document, re.M
        ):
            try:
                parser.parse_args(shlex.split(line))

            except SystemExit as error:
                # Invoking help is a valid documented command.
                if error.code != 0:
                    raise


def test_tool_reference() -> None:
    """Verify generated output, tool visibility and public argument names."""
    document = TARGET.read_text(encoding="utf-8")
    assert document == render()

    modes = {mode: {t.name for t in tool_list(mode)} for mode in Mode}
    assert set(re.findall(r"^### (desktop_\w+)$", document, re.M)) == modes[Mode.FULL]

    for tool in tool_list(Mode.FULL):
        _, body = document.split(f"\n### {tool.name}\n")
        section = body.split("\n##", 1)[0].strip()
        modes_line, _, fields = section.split("\n\n", 2)
        assert set(re.findall(r"`([\w-]+)`", modes_line)) == {
            mode for mode in Mode if tool.name in modes[mode]
        }

        arguments = re.findall(r"^- `(\w+)`", fields.split("\n\n", 1)[0], re.M)
        assert set(arguments) == set(tool.input_schema["properties"])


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

    assert cleaned == expected.splitlines()

    contacts = ROOT / "examples/contact-cleaner"
    emails = _contacts((contacts / "input/customer-contacts.txt").read_text(encoding="utf-8"))

    assert emails == (contacts / "expected/contacts.txt").read_text(encoding="utf-8").splitlines()


def test_paid_orders() -> None:
    """Compare displayed order samples and the computed result with distributed files."""
    folder = ROOT / "examples/paid-orders"
    source = (folder / "input/orders-report.csv").read_text(encoding="utf-8-sig")
    expected = (folder / "expected/paid-orders.csv").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    for sample in re.findall(r"```csv\n(.*?)\n```", readme, re.DOTALL):
        if "Name;Financial Status;Total" in sample.splitlines():
            assert sample.strip() == source.strip()

        elif sample.startswith("Name,Total\n"):
            assert sample.strip() == expected.strip()

    assert _orders(source) == (expected.splitlines(), Decimal("1375.15"))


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
