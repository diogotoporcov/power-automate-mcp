"""Check copy boundaries without normalizing, parsing operands or reserializing Robin."""

import re
from collections.abc import Iterator

from .designer import WORKSPACE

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
            unit = text[start:i].strip()

            if unit:
                yield unit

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

    if tail := text[start:].strip():
        yield tail


def body_matches(text: str, expected: int) -> bool:
    """Count logical units only within the observed lexical subset."""
    count = 0
    pending = False
    block = False
    handler = False

    try:
        for unit in _units(text):
            if _DIRECTIVE.match(unit):
                pending = True
                continue

            body = _DISABLED.sub("", unit, count=1)

            if _HEADER.fullmatch(body) or _FOOTER.fullmatch(body):
                return False

            if block and body.startswith("ON BLOCK ERROR"):
                handler = True
                block = False
                continue

            if handler:
                if body == "END":
                    handler = False

                elif body.split(maxsplit=1)[0] not in {"THROW", "REPEAT", "GOTO", "NEXT", "EXIT"}:
                    return False

                continue

            if body.startswith("/#"):
                if body.find("#/") != len(body) - 2:
                    return False

            elif not body.startswith("#") and not _ACTION.match(body):
                return False

            count += 1

            if count > expected:
                return False

            pending = False
            block = body.startswith("BLOCK ")

    except ValueError:
        return False

    return count == expected and count > 0 and not handler and not pending


def definition_matches(text: str, name: str) -> bool:
    """Require a single complete envelope, allowing only leading metadata and whitespace."""
    names = {name, name + WORKSPACE["copy_suffix"]}
    opened = False
    closed = False

    try:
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
