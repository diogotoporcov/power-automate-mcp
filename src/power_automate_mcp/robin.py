"""Check copy boundaries without normalizing, parsing operands or reserializing Robin."""

import re
from collections.abc import Iterator

from .designer import WORKSPACE
from .repository import references, split

_ACTION = re.compile(r"(?:[A-Z][A-Z_0-9]*|\w+(?:\.\w+)+|\*\*(?:END)?REGION)(?=\s|$)")
_DIRECTIVE = re.compile(r"@@\w+:")
_HEADER = re.compile(r"FUNCTION(?:[ \t]+(.*))?")
_FOOTER = re.compile(r"END[ \t]+FUNCTION(?:[ \t]+(.*))?")
_DISABLED = re.compile(r"DISABLE[ \t]+")


def _units(text: str) -> Iterator[str]:
    start = 0
    i = 0
    quote = ""
    prefix = True

    while i < len(text):
        char = text[i]

        if quote:
            if text.startswith(quote, i):
                i += len(quote)
                quote = ""

            elif char == "\\" and quote != "#/":
                i += 2

            else:
                i += 1

        elif char in "\r\n":
            unit = text[start:i].lstrip()

            if unit:
                yield unit if unit.startswith(("#", "**REGION")) else unit.rstrip()

            i += 1
            start = i
            prefix = True

        elif prefix and char.isspace():
            i += 1

        elif prefix and text.startswith("/#", i):
            quote = "#/"
            prefix = False
            i += 2

        elif prefix and (char == "#" or text.startswith("**REGION", i)):
            while i < len(text) and text[i] not in "\r\n":
                i += 1

        else:
            prefix = False

            if char in "'\"":
                quote = char * 3 if text.startswith(char * 3, i) else char
                i += len(quote)

            else:
                i += 1

    if quote:
        raise ValueError("Unterminated source unit")

    if tail := text[start:].lstrip():
        yield tail if tail.startswith(("#", "**REGION")) else tail.rstrip()


def definition_matches(text: str, name: str) -> bool:
    """Require a single complete envelope, allowing only leading metadata and whitespace."""
    names = {name, name + WORKSPACE["copy_suffix"]}
    opened = False
    closed = False

    try:
        text, _ = split(text)
        for unit in _units(text):
            if closed:
                return False

            if not opened and _DIRECTIVE.match(unit):
                continue

            header = _HEADER.fullmatch(unit)

            if not opened:
                if not header or not any(
                    header[1]
                    and re.fullmatch(re.escape(n) + r"(?:[ \t]+(?:GLOBAL|LOCAL))?", header[1])
                    for n in names
                ):
                    return False

                opened = True

            elif header or (unit.startswith("/#") and unit.find("#/") != len(unit) - 2):
                return False

            elif footer := _FOOTER.fullmatch(unit):
                if footer[1] is not None:
                    return False

                closed = True

    except ValueError:
        return False

    return opened and closed


def actions(text: str) -> list[str]:
    """Group directives and inline handlers with the margin they describe."""
    text, _ = split(text)
    rows: list[str] = []
    pending: list[str] = []
    block = False
    handler = False

    for unit in _units(text):
        body = _DISABLED.sub("", unit, count=1)

        if handler:
            if body == "END":
                handler = False

            elif body.split(maxsplit=1)[0] not in {"THROW", "REPEAT", "GOTO", "NEXT", "EXIT"}:
                raise ValueError("Unknown handler")

            rows[-1] += "\n" + unit
            continue

        if block and re.fullmatch(
            r"ON BLOCK ERROR REPEAT [0-9]+ TIMES WAIT [0-9]+"
            r"(?: RetryType: RetryType\.Exponential MinInterval: [0-9]+ MaxInterval: [0-9]+)?",
            body,
        ):
            rows[-1] += "\n" + unit
            continue

        if block and body == "ON BLOCK ERROR":
            handler = True
            block = False
            rows[-1] += "\n" + unit
            continue

        block = False

        if _DIRECTIVE.match(unit):
            pending.append(unit)
            continue

        if _HEADER.fullmatch(body) or _FOOTER.fullmatch(body):
            raise ValueError("Unexpected function")

        if body.startswith("/#"):
            if body.find("#/") != len(body) - 2:
                raise ValueError("Invalid comment")

        elif not body.startswith("#") and not _ACTION.match(body):
            raise ValueError("Unknown unit")

        rows.append("\n".join([*pending, unit]))
        pending.clear()
        block = body.startswith("BLOCK ")

    if handler or pending or not rows:
        raise ValueError("Incomplete source")

    return rows


def body_matches(text: str, expected: int) -> bool:
    """Count logical units only within the observed lexical subset."""
    try:
        body, repo = split(text)
        if (
            not (repo.controls or repo.images)
            and ("appmask[" in body or "imgrepo[" in body)
            and references(body)
        ):
            return False

        return len(actions(body)) == expected

    except ValueError:
        return False


def boundary(row: str) -> str:
    """Classify a delimiter from source, independent of its displayed title."""
    unit = next(u for u in _units(row) if not _DIRECTIVE.match(u))
    keyword = _DISABLED.sub("", unit, count=1).split(maxsplit=1)[0]

    if keyword in {
        "**REGION",
        "**ENDREGION",
        "IF",
        "LOOP",
        "BLOCK",
        "ELSE",
        "END",
        "SWITCH",
        "CASE",
        "DEFAULT",
    }:
        return keyword

    if keyword in {"ON", "WHILE", "FOREACH", "ELSEIF"}:
        raise ValueError("Unsupported boundary")

    return ""


class OpenBlock(ValueError):
    """The bounded window may end before the matching closer."""


def balanced(rows: list[str], *, first_block: bool = False) -> int:
    """Require complete pairs or locate the first opener's closing margin."""
    stack: list[str] = []

    for index, row in enumerate(rows, 1):
        kind = boundary(row)

        if stack and stack[-1] == "SWITCH" and kind != "CASE":
            raise ValueError("Expected a first case")

        if kind in {"**REGION", "IF", "LOOP", "BLOCK", "SWITCH"}:
            stack.append(kind)

        elif kind in {"CASE", "DEFAULT"}:
            if not stack or stack[-1] not in {"SWITCH", "CASE"}:
                raise ValueError("Unmatched switch branch")

            stack[-1] = kind

        elif kind == "ELSE":
            if not stack or stack[-1] != "IF":
                raise ValueError("Unmatched branch")

            if not re.match(r"ELSE\s+IF\s", row):
                stack[-1] = "ELSE"

        elif kind in {"**ENDREGION", "END"}:
            if not stack or (stack.pop() == "**REGION") != (kind == "**ENDREGION"):
                raise ValueError("Unmatched closer")

        if first_block and not stack:
            if index == 1:
                raise ValueError("Expected opener")

            return index

    if stack or not rows:
        raise OpenBlock("Missing closer")

    return len(rows)


def metadata(row: str) -> tuple[dict[str, str], str]:
    """Decode the leading quoted directives separately from the unmodified action."""
    values: dict[str, str] = {}
    offset = 0

    for unit in _units(row):
        if not _DIRECTIVE.match(unit):
            break

        key, _, value = unit.partition(":")
        value = value.strip()

        if key in values:
            raise ValueError("Duplicate directive")

        if key in {"@@CustomName", "@@CustomNote", "@@EnableLogging"}:
            if not re.fullmatch(r"'(?:[^'\\]|\\.)*'", value):
                raise ValueError("Unsupported directive")

            escapes = r"""\\(['"\\])""" if key == "@@CustomNote" else r"\\(['\\])"
            value = re.sub(escapes, r"\1", value[1:-1])

            if key == "@@CustomNote":
                value = re.sub(r"\\\\|\\r\\n", lambda m: "\n" if m[0] == r"\r\n" else "\\", value)

        values[key] = value
        offset += len(unit) + 1

    return values, row[offset:]


def signature(body: str) -> str | None:
    """Expose only a native action token, never a comment, operand or name."""
    match = _ACTION.match(_DISABLED.sub("", body, count=1))

    return match[0] if match else None
