"""Encode Classic text, positional tables and directives without document state."""

import re
from collections.abc import Callable

from . import authoring as a
from .composition import Invalid, comparison_token, filter_operator
from .emission import Editor

_CONTROL = re.compile(r"[\x00-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]|\r(?!\n)")
_SHORT_ROW_ESCAPES = re.compile(r"['\\%\r\n]")
_UNSUPPORTED_KEY_CHARACTERS = re.compile(r"[\\\r\n]")


def _text(value: str, path: str) -> str:
    if _CONTROL.search(value):
        raise Invalid("INVALID_CHARACTER", path, "Use printable text, LF or CRLF.")

    return value


def single_quoted(text: str) -> str:
    """Escape a single-quoted Robin operand without Classic interpolation."""
    return text.replace("\\", "\\\\").replace("'", "\\'")


def _escape_quotes(text: str) -> str:
    return single_quoted(text).replace('"', '\\"')


def _literal(value: str, path: str) -> str:
    text = _escape_quotes(_text(value, path))

    return "$'''" + text.replace("%", "%%") + "'''"


def _key_literal(value: str, path: str) -> str:
    if _UNSUPPORTED_KEY_CHARACTERS.search(value):
        raise Invalid(
            "UNSUPPORTED_VALUE", path, "Use a text key without backslashes or line breaks."
        )

    return "'" + _escape_quotes(_text(value, path)) + "'"


def _table(columns: list[str], rows: list[str]) -> str:
    if not columns:
        return "{ }"

    header = "^[" + ", ".join(columns) + "]"

    return "{ " + ", ".join([header, *rows]) + " }"


def _script_directives(node: a.DotNetScript, path: str) -> list[str]:
    directives = []
    summary = node.parameters.get("description")
    note = node.metadata.note

    for token, value, location in (
        ("CustomSummary", summary, "/parameters/description"),
        ("CustomNote", note, "/metadata/note"),
    ):
        if not isinstance(value, str) or not value:
            continue

        # The editor escapes backslashes and line breaks before quoting the directive.
        text = _text(value, path + location).replace("\r\n", "\n")

        if token == "CustomNote" and not text.strip():
            continue

        escaped = text.replace("\\", "\\\\").replace("\n", r"\r\n")
        directives.append(f"@@{token}: '{_escape_quotes(escaped)}'")

    return directives


def _metadata(meta: a.Metadata, path: str) -> list[str]:
    directives = []
    fields = meta.model_fields_set

    if not meta.enabled and fields - {"enabled"}:
        raise Invalid("UNSUPPORTED_METADATA", path, "Use DISABLE separately from directives.")

    if "logging" in fields:
        if meta.logging is not False:
            raise Invalid(
                "UNSUPPORTED_METADATA", path + "/logging", "Only logging off is supported."
            )

        directives.append("@@EnableLogging: 'False'")

    for field, token, value in (
        ("name", "CustomName", meta.name),
        ("note", "CustomNote", meta.note),
    ):
        if field not in fields:
            continue

        location = path + "/" + field

        if not value or not value.strip() or "\\" in value or (field == "name" and "\n" in value):
            raise Invalid(
                "UNSUPPORTED_METADATA",
                location,
                "Use nonblank text without backslashes and keep names on one line.",
            )

        if field == "note" and "'" in value:
            raise Invalid("UNSUPPORTED_METADATA", location, "Omit apostrophes in notes.")

        escaped = _text(value, location).replace("'", "\\'")

        if field == "note":
            # Match the two levels of escaping in the Designer's copied directive.
            escaped = escaped.replace("\r\n", "\n").replace("\n", r"\\r\\n")

        directives.append(f"@@{token}: '{escaped}'")

    return directives


type Render = Callable[[a.Value, str], str]


def editor_text(value: str | a.TextComposition, profile: Editor, path: str, render: Render) -> str:
    """Encode only literal runs and retain the envelope for a single expression."""
    parts: list[str] = []
    pending: list[str] = []
    origins: list[str] = []
    size = 0

    def flush() -> None:
        if not pending:
            return

        text = "".join(pending)
        checked = text.replace("\t", " ") if profile in ("source", "sql", "multiline") else text

        if invalid := _CONTROL.search(checked):
            offset = invalid.start()

            for fragment, origin in zip(pending, origins, strict=True):
                if offset < len(fragment):
                    raise Invalid("INVALID_CHARACTER", origin, "Use printable text, LF or CRLF.")

                offset -= len(fragment)

        pending.clear()
        origins.clear()

        if profile == "imports":
            text = text.replace("\r\n", "\n").replace("\n", "\r\n")

        parts.append(_escape_quotes(text).replace("%", "%%"))

    for index, part in enumerate([value] if isinstance(value, str) else value):
        origin = path if isinstance(value, str) else f"{path}/{index}"

        if isinstance(part, str):
            pending.append(part)
            origins.append(origin)
            size += len(part)

        else:
            flush()
            expression = "%" + render(part, origin) + "%"
            parts.append(expression)
            # Count whitespace removed by parsing as well as expansion during emission.
            size += max(len(part.expr) + 2, len(expression))

        if size > a.MAX_TEXT:
            raise Invalid("LIMIT_EXCEEDED", path, "Reduce the composed text length.")

    flush()
    result = "".join(parts)

    if profile == "nonblank" and not result.strip():
        raise Invalid("UNSUPPORTED_VALUE", path, "Supply text containing a non-space character.")

    if profile == "source" and not result.strip():
        raise Invalid("UNSUPPORTED_VALUE", path, "Supply script source.")

    if profile in ("sql", "required_text") and not result:
        raise Invalid("UNSUPPORTED_VALUE", path, "Supply a nonempty database field.")

    return "$'''" + result + "'''"


def table_argument(
    value: a.TableLiteral | a.TableRow | a.TableFilters | a.TableJoin, path: str, render: Render
) -> str:
    """Preserve positional row, filter and join representations."""
    if isinstance(value, a.TableLiteral):
        if any(not column for column in value.columns) or len(set(value.columns)) != len(
            value.columns
        ):
            raise Invalid("INVALID_STRUCTURE", path + "/columns", "Use distinct, nonempty headers.")

        if value.rows and not value.columns:
            raise Invalid("INVALID_STRUCTURE", path + "/rows", "Supply a header for each column.")

        columns = [
            _key_literal(column, f"{path}/columns/{i}") for i, column in enumerate(value.columns)
        ]
        rows = []

        for i, row in enumerate(value.rows):
            if len(row) != len(columns):
                raise Invalid("INVALID_STRUCTURE", f"{path}/rows/{i}", "Match the header count.")

            cells = [render(cell, f"{path}/rows/{i}/{j}") for j, cell in enumerate(row)]
            rows.append("[" + ", ".join(cells) + "]")

        return _table(columns, rows)

    if isinstance(value, a.TableRow):
        cells = []

        for i, cell in enumerate(value.cells):
            location = f"{path}/cells/{i}"

            if isinstance(cell, str) and not _SHORT_ROW_ESCAPES.search(cell):
                cells.append("'" + _text(cell, location) + "'")
            else:
                cells.append(render(cell, location))

        return "[" + ", ".join(cells) + "]"

    if isinstance(value, a.TableFilters):
        rows = []

        for i, rule in enumerate(value.rules):
            location = f"{path}/rules/{i}"
            operator = filter_operator(rule, i, location)
            connector = _literal(rule.join.title() if rule.join else "", location)
            column = render(rule.column, location + "/column")
            value_token = render(rule.value if rule.value is not None else "", location + "/value")
            rows.append(f"[{connector}, {column}, {_literal(operator, location)}, {value_token}]")

        return _table(["'RULE'", "'COLUMN'", "'OPERATOR'", "'VALUE'"], rows)

    if isinstance(value, a.TableJoin):
        rows = []

        for i, condition in enumerate(value.rules):
            location = f"{path}/rules/{i}"
            operator = comparison_token(condition.operator)
            left = render(condition.left, location + "/left")
            right = render(condition.right, location + "/right")
            rows.append(f"[{left}, {_literal(operator, location)}, {right}]")

        return _table(["'COLUMN 1'", "'OPERATOR'", "'COLUMN 2'"], rows)
