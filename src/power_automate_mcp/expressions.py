"""Recognize bounded Classic expressions without evaluating them or loading Desktop."""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import NoReturn

from .composition import Invalid

_INVALID_CHARACTER = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]")
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,127}")
_NUMBER = re.compile(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
_TOKEN = re.compile(rf"{_NUMBER.pattern}|[A-Za-z][A-Za-z0-9_]*|<>|!=|<=|>=|[()+*/.,:[\]<>=-]")
_CALLS = {
    "Contains": 3,
    "StartsWith": 3,
    "EndsWith": 3,
    "IsEmpty": 1,
    "IsNotEmpty": 1,
    "IsBlank": 1,
}
_RELATIONS = {"=", "<>", "<", ">", "<=", ">="}
_POWER = {
    "OR": 1,
    "AND": 2,
    **dict.fromkeys(_RELATIONS, 3),
    "+": 4,
    "-": 4,
    "*": 5,
    "/": 5,
    "mod": 5,
}
_KEYWORDS = {v.lower(): v for v in ("True", "False", "AND", "OR", "NOT", "mod")}
RESERVED = frozenset(_KEYWORDS) | {"from", "input", "label", "null", "output", "to"}
_MAX_TOKENS = 63
_MAX_DEPTH = 16


@dataclass(frozen=True, slots=True)
class Operand:
    """Keep native spelling and ordered read sites separate from document scope."""

    source: str
    reads: tuple[str, ...] = ()
    predicate: bool = False
    access: bool = False


def _syntax(path: str) -> NoReturn:
    raise Invalid("INVALID_EXPRESSION", path, "Check operands, separators and closing delimiters.")


def _unsupported(path: str) -> NoReturn:
    raise Invalid(
        "UNSUPPORTED_EXPRESSION",
        path,
        "Use a supported Classic expression without outer percent signs.",
    )


def _limit(path: str) -> NoReturn:
    raise Invalid("LIMIT_EXCEEDED", path, "Reduce expression length, token count or nesting.")


def _string(text: str, start: int, path: str) -> tuple[str, int]:
    # A percent inside a quoted token is data, including consecutive percents.
    delimiter = text[start]
    index = start + 1
    chars = ["'"]

    while index < len(text):
        char = text[index]
        index += 1

        if char == delimiter:
            return "".join(chars) + "'", index

        if char == "\\" and index < len(text) and text[index] in "\\'\"":
            char = text[index]
            index += 1

        if char in "\\'\"":
            chars.append("\\")

        chars.append(char)

    _syntax(path)


def _number(token: str, path: str) -> str:
    # Expand only after bounding the exponent. Never round a value to fit the target.
    try:
        value = Decimal(token)

    except InvalidOperation:
        _unsupported(path)

    exponent = value.as_tuple().exponent

    if not isinstance(exponent, int) or not -28 <= exponent <= 9 or value > 2147483647:
        _unsupported(path)

    return format(value, "f")


def _scan(text: str, path: str) -> list[str]:
    tokens: list[str] = []
    index = 0

    while index < len(text):
        if text[index] == " ":
            index += 1
            continue

        if len(tokens) >= _MAX_TOKENS:
            _limit(path)

        if text[index] in "'\"":
            token, index = _string(text, index, path)

        else:
            match = _TOKEN.match(text, index)

            if not match:
                _unsupported(path)

            token = match[0]
            index = match.end()

            if _NUMBER.fullmatch(token):
                token = _number(token, path)

            elif token == "!=":
                token = "<>"

            else:
                token = _KEYWORDS.get(token.lower(), token)

        tokens.append(token)

    return [*tokens, ""]


class _Parser:
    def __init__(self, tokens: list[str], path: str) -> None:
        self.tokens = tokens
        self.path = path
        self.index = 0

    @property
    def current(self) -> str:
        return self.tokens[self.index]

    def take(self, expected: str | None = None) -> str:
        token = self.current

        if not token or (expected and token != expected):
            _syntax(self.path)

        self.index += 1
        return token

    def expression(self, depth: int = 0, minimum: int = 1) -> Operand:
        if depth > _MAX_DEPTH:
            _limit(self.path)

        left = self.atom(depth)

        while (power := _POWER.get(self.current, 0)) >= minimum:
            op = self.take()

            if op in _RELATIONS and left.predicate:
                _unsupported(self.path)

            right = self.expression(depth + 1, power + 1)
            left = Operand(
                f"{left.source} {op} {right.source}", left.reads + right.reads, power <= 3
            )

        return left

    def atom(self, depth: int) -> Operand:
        token = self.take()

        if token in ("+", "-", "NOT"):
            value = self.expression(depth + 1, 6)
            prefix = "NOT " if token == "NOT" else token
            return Operand(prefix + value.source, value.reads)

        if token == "(":
            inner = self.expression(depth + 1)
            self.take(")")
            return Operand(f"({inner.source})", inner.reads, access=inner.access)

        if token.startswith("'") or token[0].isdigit() or token in ("True", "False"):
            return Operand(token)

        if not _NAME.fullmatch(token) or token.lower() in RESERVED:
            _syntax(self.path)

        if self.current == "(":
            return self.call(token, depth)

        if token.lower() == "global" and self.current == ".":
            self.take()
            member = self.take()

            if not _NAME.fullmatch(member) or member.lower() in RESERVED:
                _syntax(self.path)

            token = "GLOBAL." + member

        access = self.current in (".", "[")
        source = token
        reads: tuple[str, ...] = (token,)

        while self.current in (".", "["):
            if self.take() == ".":
                name = self.take()

                if not _NAME.fullmatch(name) or name.lower() in RESERVED:
                    _unsupported(self.path)

                source += "." + name
                continue

            start = self.expression(depth + 1)
            selector = start.source
            reads += start.reads

            if self.current == ":":
                self.take()
                end = self.expression(depth + 1)

                if not selector.isdigit() or not end.source.isdigit():
                    _unsupported(self.path)

                selector += ":" + end.source

            self.take("]")
            source += "[" + selector + "]"

        return Operand(source, reads, access=access)

    def call(self, name: str, depth: int) -> Operand:
        if name not in _CALLS:
            _unsupported(self.path)

        self.take("(")
        args = [self.expression(depth + 1)]

        while self.current == ",":
            self.take()
            args.append(self.expression(depth + 1))

        self.take(")")

        if len(args) != _CALLS[name]:
            _unsupported(self.path)

        return Operand(
            name + "(" + ", ".join(a.source for a in args) + ")",
            tuple(r for a in args for r in a.reads),
        )


def parse(text: str, path: str) -> Operand:
    """Consume one expression body, rejecting trailing syntax before recording any reads."""
    if len(text) > 512:
        _limit(path)

    if _INVALID_CHARACTER.search(text):
        _unsupported(path)

    parser = _Parser(_scan(text, path), path)
    result = parser.expression()

    if parser.current:
        _syntax(path)

    return result
