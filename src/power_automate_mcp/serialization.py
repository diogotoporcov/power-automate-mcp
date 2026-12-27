"""Resolve and compose bounded classic Robin documents without a Desktop session."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Final, NoReturn

from pydantic import ValidationError

from . import authoring as a
from . import robin
from .catalog import Catalog
from .composition import (
    Invalid,
    Scope,
    Transfers,
    card_template,
    comparison_token,
    filter_operator,
    retry_line,
)
from .emission import Emission
from .models import ActionDefinition, ActionVariant

_CONTROL = re.compile(r"[\x00-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]|\r(?!\n)")
_SHORT_ROW_ESCAPES = re.compile(r"['\\%\r\n]")
_UNSUPPORTED_KEY_CHARACTERS = re.compile(r"[\\\r\n]")
_MAX_STRUCTURE_ITEMS: Final[int] = 20000
_CONNECTION_TEXT: Final[tuple[str, ...]] = ("connection_string", "provider_library_path")
_STATEMENT_TEXT: Final[tuple[str, ...]] = (*_CONNECTION_TEXT, "statement")
_TERM = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,127}|0|[1-9][0-9]{0,9}")
_RESERVED = {"true", "false", "null", "and", "or", "not"}
_FIELDS = set(
    "actions context variables subflows complete separator action variable value metadata "
    "enabled logging name note text seconds subflow body condition left right operator then "
    "cases default ignore_case else_if else index from to step item values handler "
    "parameters outputs var expr label reset message go_to timeout_seconds retry minimum maximum "
    "wait count exponential join title field_id submit_id kind columns rows rules cells "
    "root path property column items direction type input output parts".split()
)
_COMPOUND_KINDS: dict[type[object], str] = {
    a.DotNetParameters: "dotnet_parameters",
    a.TableLiteral: "table_literal",
    a.TableRow: "table_row",
    a.TableFilters: "table_filter_rules",
    a.TableJoin: "table_join_rules",
}
_DOTNET_TYPES = {
    "string": "String",
    "boolean": "Bool",
    "datatable": "Datatable",
    "datetime": "Datetime",
    "decimal": "Decimal",
    "double": "Double",
    "dynamic": "Dynamic",
    "integer": "Int",
    "list": "List",
    "long": "Long",
}
_DOTNET_DIRECTIONS = {"in": "In", "out": "Out", "in_out": "InOut"}


def _limit(path: str) -> NoReturn:
    raise Invalid("LIMIT_EXCEEDED", path, "Reduce the size, count or nesting of this fragment.")


def _shape_error(error: ValidationError, catalog: Catalog, raw: object) -> Invalid:
    issue = error.errors(include_input=False, include_context=False, include_url=False)[0]
    kind = issue["type"]
    parts: list[str] = []
    cursor = raw
    allowed: set[str] | None = None

    for key in issue["loc"]:
        if isinstance(key, int):
            parts.append(str(key))

            if isinstance(cursor, list) and key < len(cursor):
                cursor = cursor[key]

            continue

        if allowed is not None:
            if key not in allowed:
                break

            allowed = None

        elif key not in _FIELDS:
            continue

        if key in ("parameters", "outputs") and isinstance(cursor, dict):
            owner = cursor.get("action")
            pair = catalog.authoring(owner) if isinstance(owner, str) else None
            allowed = set(getattr(pair[0], key)) if pair else set()

        parts.append(key)
        cursor = cursor.get(key) if isinstance(cursor, dict) else None

    path = "".join("/" + part for part in parts)

    if kind in ("too_long", "string_too_long", "recursion_loop"):
        _limit(path)

    if "metadata" in parts:
        return Invalid(
            "UNSUPPORTED_METADATA",
            path,
            "Check the occurrence properties supported by this action.",
        )

    if kind == "string_pattern_mismatch" and path.endswith("/action"):
        return Invalid("UNKNOWN_ACTION", path, "Use a supported construct or canonical catalog ID.")

    if kind == "string_pattern_mismatch":
        return Invalid(
            "INVALID_IDENTIFIER",
            path,
            "Start with an ASCII letter and use letters, digits or underscores.",
        )

    if kind == "missing":
        return Invalid("MISSING_FIELD", path, "Supply the required field.")

    if kind == "extra_forbidden":
        return Invalid("UNKNOWN_FIELD", path, "Remove undeclared fields from this object.")

    if kind in ("too_short", "literal_error", "model_type", "list_type"):
        return Invalid(
            "INVALID_STRUCTURE", path, "Check the action shape, operator and nonempty bodies."
        )

    return Invalid("INVALID_VALUE", path, "Check the JSON type, supported syntax and bounds.")


def _bound(raw: object) -> None:
    # Stop oversized recursive inputs before model construction and error expansion.
    pending = [(raw, 0, False)]
    count = 1
    size = 0

    while pending:
        value, level, table_rows = pending.pop()
        if level > 4 * a.MAX_DEPTH:
            _limit("")

        if isinstance(value, dict | list):
            count += len(value)

            if count > _MAX_STRUCTURE_ITEMS:
                _limit("")

        if isinstance(value, dict):
            if len(value) > 64:
                _limit("")

            pending.extend(
                (v, level + 1, key == "rows" and value.get("kind") == "table")
                for key, v in value.items()
            )

        elif isinstance(value, list):
            if not table_rows and len(value) > a.MAX_ACTIONS:
                _limit("")

            pending.extend((v, level + 1, False) for v in value)

        elif isinstance(value, str):
            size += len(value)

        if size > 2 * a.MAX_BYTES:
            _limit("")


def _text(value: str, path: str) -> str:
    if _CONTROL.search(value):
        raise Invalid("INVALID_CHARACTER", path, "Use printable text, LF or CRLF.")

    return value


def _escape_quotes(text: str) -> str:
    return text.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')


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


def _identifier(name: str, path: str) -> str:
    if name.casefold() in _RESERVED:
        raise Invalid(
            "INVALID_IDENTIFIER", path, "Choose a name distinct from a literal or operator."
        )

    return name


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


@dataclass(frozen=True)
class Resolved:
    """Keep selected fields and order separate from rendering."""

    definition: ActionDefinition
    variant: ActionVariant
    policy: Emission
    inputs: dict[str, a.Argument]


type Lookup = Callable[[str], tuple[ActionDefinition, dict[str, Emission]] | None]


def _supports_interpolation(action: str, key: str) -> bool:
    if action == "scripting.run_dot_net_script":
        return key in ("script", "imports", "reference_root_path")

    if action == "database.connect":
        return key in _CONNECTION_TEXT

    return action == "database.execute_sql_statement" and key in _STATEMENT_TEXT


def resolve(lookup: Lookup, node: a.Conventional, path: str) -> Resolved:
    """Choose a unique enabled variant without changing query semantics."""
    pair = lookup(node.action)

    if not pair:
        raise Invalid(
            "UNKNOWN_ACTION", path + "/action", "Use a supported construct or canonical catalog ID."
        )

    definition, policies = pair
    fields = definition.parameters
    base = path + "/parameters"
    values = node.parameters.copy()

    if not policies:
        raise Invalid("UNSUPPORTED_ACTION", path + "/action", "This entry is descriptive only.")

    if values.keys() - fields.keys():
        raise Invalid("UNKNOWN_PARAMETER", base, "Use only parameter IDs from the catalog.")

    for key, field in fields.items():
        if key not in values and field.default is not None:
            values[key] = field.default

        if key not in values:
            continue

        value = values[key]

        if isinstance(value, a.InterpolatedText) and _supports_interpolation(node.action, key):
            continue

        if _COMPOUND_KINDS.get(type(value)) == field.kind:
            continue

        if isinstance(value, a.Access) and field.kind in (
            "column_selector",
            "integer",
            "value",
            "text",
        ):
            continue

        if (
            isinstance(value, a.Variable)
            and field.kind not in ("enum", "boolean")
            and field.native_name
        ):
            continue

        if field.kind == "column_selector":
            if type(value) is int and value < 0:
                raise Invalid("INVALID_RANGE", base + "/" + key, "Use a nonnegative column index.")

            if isinstance(value, str) and not value:
                raise Invalid("UNSUPPORTED_VALUE", base + "/" + key, "Supply a column name.")

        if not isinstance(value, str | bool | int | float) or not field.accepts(value):
            if field.kind == "enum" and isinstance(value, str):
                raise Invalid(
                    "INVALID_ENUM", base + "/" + key, "Choose one of: " + ", ".join(field.options)
                )

            raise Invalid(
                "INVALID_TYPE", base + "/" + key, "Expected catalog type " + field.kind + "."
            )

    matches = [
        (key, v)
        for key, v in definition.variants.items()
        if all(k not in values or values[k] == val for k, val in v.when.items())
    ]

    if not matches:
        raise Invalid("NO_VARIANT", base, "Change conflicting selectors.")

    if len(matches) > 1:
        raise Invalid("AMBIGUOUS_VARIANT", base, "Supply selectors to choose one variant.")

    key, variant = matches[0]
    policy = policies.get(key)

    if policy is None:
        raise Invalid("UNSUPPORTED_VARIANT", base, "Choose an emission-enabled variant.")

    for selector in variant.when:
        if selector not in values:
            raise Invalid("MISSING_PARAMETER", base + "/" + selector, "Supply this selector.")

    for key in node.parameters:
        if key not in variant.parameter_order and key not in variant.when:
            raise Invalid(
                "INACTIVE_PARAMETER",
                base + "/" + key,
                "Remove this parameter or change the selector.",
            )

    for key in variant.parameter_order:
        location = base + "/" + key

        if key not in values and key in policy.defaults:
            values[key] = policy.defaults[key]

        if key not in values:
            if key in policy.optional:
                continue

            raise Invalid("MISSING_PARAMETER", location, "Supply the required parameter.")

        value = values[key]

        if isinstance(value, a.Variable) and key not in policy.references:
            raise Invalid("INVALID_REFERENCE", location, "Use a literal at this position.")

        if isinstance(value, a.Access) and (key not in policy.references or key in policy.modifies):
            raise Invalid("INVALID_REFERENCE", location, "Use a supported input reference.")

        if key in policy.minimum and isinstance(value, int | float) and value < policy.minimum[key]:
            raise Invalid("INVALID_RANGE", location, "Value below the supported minimum.")

        if (value == "" and key not in policy.optional and key not in policy.allow_empty) or (
            key in policy.fixed and value != policy.fixed[key]
        ):
            raise Invalid(
                "UNSUPPORTED_VALUE",
                location,
                "This value lacks a reviewed encoding for the selected variant.",
            )

        if key in policy.enums and value not in policy.enums[key]:
            raise Invalid(
                "UNSUPPORTED_ENUM", location, "Supported options: " + ", ".join(policy.enums[key])
            )

    interval = policy.interval

    if interval:
        low = values.get(interval.lower)
        high = values.get(interval.upper)

        if isinstance(low, int) and isinstance(high, int):
            if low > high:
                raise Invalid(
                    "INVALID_RANGE", base + "/" + interval.upper, "Maximum is below minimum."
                )

            if interval.count and interval.allow_duplicates:
                count = values.get(interval.count)
                distinct = values.get(interval.allow_duplicates) is False

                if distinct and isinstance(count, int) and count > high - low + 1:
                    raise Invalid(
                        "INVALID_RANGE",
                        base + "/" + interval.count,
                        "Too many distinct values for this inclusive interval.",
                    )

    if node.outputs.keys() - set(variant.outputs):
        raise Invalid("UNKNOWN_OUTPUT", path + "/outputs", "Use only active output IDs.")

    for key in variant.outputs:
        if key not in node.outputs and key not in policy.optional_outputs:
            raise Invalid(
                "MISSING_OUTPUT", path + "/outputs/" + key, "Bind the output to a variable name."
            )

    return Resolved(definition, variant, policy, values)


class Document:
    """Accumulate a single request, tracking definite assignments by lexical path."""

    def __init__(self, lookup: Lookup, request: a.Request, incoming: dict[str, set[str]]) -> None:
        """Initialize per-call budgets and dependency sets."""
        self.transfers = Transfers(incoming)
        self.continue_on_error = False
        self.lookup = lookup
        self.request = request
        self.separator = "\n" if request.separator == "lf" else "\r\n"
        self.lines: list[str] = []
        self.loops = 0
        self.nodes = 0
        self.positions = 0
        self.size_bytes = 0
        self.dependencies = a.Dependencies()
        self.warnings: list[a.CompatibilityWarning] = []

    def _line(self, depth: int, text: str, *, attached: bool = False) -> None:
        line = "    " * depth + text
        self.size_bytes += len(line.encode()) + (len(self.separator) if self.lines else 0)

        if self.size_bytes > a.MAX_BYTES:
            _limit("/actions")

        if not attached:
            self.positions += 1

        self.lines.append(line)

    def _external(self, name: str, path: str, *, subflow: bool = False) -> None:
        deps = self.dependencies
        context = self.request.context
        required = deps.subflows if subflow else deps.variables
        known = context.subflows if subflow else context.variables
        missing = deps.unresolved_subflows if subflow else deps.unresolved_variables

        if name not in required:
            required.append(name)

        if name not in known and name not in missing:
            if context.complete:
                raise Invalid(
                    "UNRESOLVED_REFERENCE",
                    path,
                    "Declare the missing dependency or use a partial context.",
                )

            missing.append(name)

    def _read(self, name: str, path: str, scope: Scope) -> str:
        _identifier(name, path)

        if not scope.reachable:
            return name

        if name not in self.dependencies.used:
            if len(self.dependencies.used) >= a.MAX_ACTIONS:
                _limit(path)

            self.dependencies.used.append(name)

        if name not in scope.names:
            self._external(name, path)

        return name

    def _write(self, name: str, scope: Scope) -> None:
        if not scope.reachable:
            return

        scope.names.add(name)

        if name not in self.dependencies.produced:
            self.dependencies.produced.append(name)

    def _output(self, name: str, path: str, scope: Scope, counts: dict[str, int]) -> str:
        """Track emitted bindings in one action independently of definite assignment."""
        name = _identifier(name, path)
        self._write(name, scope)

        # Structured identifiers are ASCII. Preserve the spelling in Robin and dependencies.
        key = name.lower()
        counts[key] = counts.get(key, 0) + 1

        if counts[key] == 2:
            self.warnings.append(
                a.CompatibilityWarning(
                    code="DUPLICATE_OUTPUT_VARIABLE",
                    path=path,
                    message=(
                        "Multiple outputs of the same action are assigned to the same variable. "
                        "This may result in inconsistent behavior."
                    ),
                )
            )

        return name

    def _expression(self, text: str, path: str, scope: Scope) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_ +*/-]+", text):
            raise Invalid(
                "UNSUPPORTED_EXPRESSION",
                path,
                "Use identifiers, integers and arithmetic operators.",
            )

        tokens = re.findall(r"[A-Za-z0-9_]+|[+*/-]", text)

        if len(tokens) > 63:
            _limit(path)

        if len(tokens) % 2 == 0:
            raise Invalid(
                "UNSUPPORTED_EXPRESSION", path, "Expected alternating operands and operators."
            )

        for index, token in enumerate(tokens):
            if index % 2:
                if token not in {"+", "-", "*", "/"}:
                    raise Invalid("UNSUPPORTED_EXPRESSION", path, "Expected +, -, * or /.")

            elif not _TERM.fullmatch(token) or (token.isdigit() and int(token) > 2147483647):
                raise Invalid(
                    "UNSUPPORTED_EXPRESSION", path, "Use simple names or unsigned integers."
                )

            elif not token.isdigit():
                self._read(token, path, scope)

        return " ".join(tokens)

    def _value(self, value: a.Value, path: str, scope: Scope) -> str:
        if isinstance(value, str):
            return _literal(value, path)

        if isinstance(value, a.Variable):
            return self._read(value.var, path + "/var", scope)

        if isinstance(value, a.Expression):
            return self._expression(value.expr, path + "/expr", scope)

        if isinstance(value, a.Access):
            parts = [self._read(value.root, path + "/root", scope)]

            for position, selector in enumerate(value.path):
                location = f"{path}/path/{position}"

                if isinstance(selector, a.Property):
                    parts.append("." + _identifier(selector.property, location))
                    continue

                if isinstance(selector, str):
                    index = _key_literal(selector, location)
                else:
                    index = self._value(selector, location, scope)

                parts.append("[" + index + "]")

            return "".join(parts)

        if isinstance(value, float) and "e" in str(value):
            raise Invalid("UNSUPPORTED_VALUE", path, "Use a number in fixed notation.")

        return str(value)

    def _dotnet_parameters(
        self, parameters: a.DotNetParameters, path: str, scope: Scope
    ) -> list[str]:
        tokens = []
        names: set[str] = set()
        outputs = []

        for index, item in enumerate(parameters.items):
            location = f"{path}/items/{index}"
            name = item.name

            if name.lower() in names:
                raise Invalid("INVALID_STRUCTURE", location + "/name", "Use distinct script names.")

            names.add(name.lower())
            value = "" if isinstance(item, a.DotNetOutput) else item.input
            encoded = self._value(value, location + "/input", scope)
            tokens.append(f"@'name:{name}': {encoded}")
            tokens.append(f"@'type:{name}': {_literal(_DOTNET_TYPES[item.type], location)}")
            direction = _DOTNET_DIRECTIONS[item.direction]
            tokens.append(f"@'direction:{name}': {_literal(direction, location)}")

            if not isinstance(item, a.DotNetInput):
                outputs.append((name, item.output, location + "/output"))

        # Every input reads the scope preceding the action, even after an Out row.
        counts: dict[str, int] = {}

        for name, target, binding in outputs:
            tokens.append(f"@{name}=> {self._output(target, binding, scope, counts)}")

        return tokens

    def _editor_text(
        self, value: str | a.InterpolatedText, key: str, path: str, scope: Scope
    ) -> str:
        segments = value.parts if isinstance(value, a.InterpolatedText) else [value]
        parts = []

        for index, part in enumerate(segments):
            location = f"{path}/parts/{index}" if isinstance(value, a.InterpolatedText) else path

            if isinstance(part, a.Variable):
                parts.append("%" + self._read(part.var, location + "/var", scope) + "%")
                continue

            _text(part.replace("\t", " ") if key in ("script", "statement") else part, location)

            if key == "imports":
                # Both Desktop compilers split namespaces on CRLF even in LF documents.
                part = part.replace("\r\n", "\n").replace("\n", "\r\n")

            parts.append(_escape_quotes(part).replace("%", "%%"))

        text = "".join(parts)

        if key == "script" and not text.strip():
            raise Invalid("UNSUPPORTED_VALUE", path, "Supply script source.")

        if key in _STATEMENT_TEXT and not text:
            raise Invalid("UNSUPPORTED_VALUE", path, "Supply a nonempty database field.")

        return "$'''" + text + "'''"

    def _argument(self, value: a.Argument, path: str, scope: Scope) -> str:
        if isinstance(value, a.DotNetParameters | a.InterpolatedText):
            raise Invalid(
                "INVALID_TYPE", path, "Use this structure only in a supported editor field."
            )

        if isinstance(value, a.TableLiteral):
            if any(not column for column in value.columns) or len(set(value.columns)) != len(
                value.columns
            ):
                raise Invalid(
                    "INVALID_STRUCTURE", path + "/columns", "Use distinct, nonempty headers."
                )

            if value.rows and not value.columns:
                raise Invalid(
                    "INVALID_STRUCTURE", path + "/rows", "Supply a header for each column."
                )

            columns = [
                _key_literal(column, f"{path}/columns/{i}")
                for i, column in enumerate(value.columns)
            ]
            rows = []

            for i, row in enumerate(value.rows):
                if len(row) != len(columns):
                    raise Invalid(
                        "INVALID_STRUCTURE", f"{path}/rows/{i}", "Match the header count."
                    )

                cells = [
                    self._value(cell, f"{path}/rows/{i}/{j}", scope) for j, cell in enumerate(row)
                ]
                rows.append("[" + ", ".join(cells) + "]")

            return _table(columns, rows)

        if isinstance(value, a.TableRow):
            cells = []

            for i, cell in enumerate(value.cells):
                location = f"{path}/cells/{i}"

                if isinstance(cell, str) and not _SHORT_ROW_ESCAPES.search(cell):
                    cells.append("'" + _text(cell, location) + "'")
                else:
                    cells.append(self._value(cell, location, scope))

            return "[" + ", ".join(cells) + "]"

        if isinstance(value, a.TableFilters):
            rows = []

            for i, rule in enumerate(value.rules):
                location = f"{path}/rules/{i}"
                operator = filter_operator(rule, i, location)
                connector = _literal(rule.join.title() if rule.join else "", location)
                column = self._value(rule.column, location + "/column", scope)
                value_token = self._value(
                    rule.value if rule.value is not None else "", location + "/value", scope
                )
                rows.append(
                    f"[{connector}, {column}, {_literal(operator, location)}, {value_token}]"
                )

            return _table(["'RULE'", "'COLUMN'", "'OPERATOR'", "'VALUE'"], rows)

        if isinstance(value, a.TableJoin):
            rows = []

            for i, condition in enumerate(value.rules):
                location = f"{path}/rules/{i}"
                operator = comparison_token(condition.operator)
                left = self._value(condition.left, location + "/left", scope)
                right = self._value(condition.right, location + "/right", scope)
                rows.append(f"[{left}, {_literal(operator, location)}, {right}]")

            return _table(["'COLUMN 1'", "'OPERATOR'", "'COLUMN 2'"], rows)

        return self._value(value, path, scope)

    def _conventional(self, node: a.Conventional, path: str, scope: Scope) -> str:
        result = resolve(self.lookup, node, path)
        variant = result.variant
        policy = result.policy
        tokens = [variant.signature]

        if warning := policy.compatibility_warning:
            self.warnings.append(
                a.CompatibilityWarning(code=warning.code, path=path, message=warning.message)
            )

        for key in policy.order or variant.parameter_order:
            if key not in result.inputs:
                continue

            value = result.inputs[key]
            field = result.definition.parameters[key]
            location = path + "/parameters/" + key

            if (
                node.action == "web.invoke_web_service"
                and key == "request_body"
                and result.inputs.get("method") == "get"
                and value != ""
            ):
                self.warnings.append(
                    a.CompatibilityWarning(
                        code="HTTP_GET_REQUEST_BODY_MAY_BE_IGNORED",
                        path=location,
                        message=(
                            "The HTTP GET request body may be ignored during execution. "
                            "This behavior was observed in Power Automate Desktop 2.74.215.26322."
                        ),
                    )
                )

            notice = policy.supplementary_unicode.get(key)

            if notice and isinstance(value, str) and any(ord(c) > 0xFFFF for c in value):
                self.warnings.append(
                    a.CompatibilityWarning(code=notice.code, path=location, message=notice.message)
                )

            if isinstance(value, a.DotNetParameters):
                tokens.extend(self._dotnet_parameters(value, location, scope))
                continue

            if node.action == "scripting.run_dot_net_script" and key == "description":
                continue

            if _supports_interpolation(node.action, key) and isinstance(
                value, str | a.InterpolatedText
            ):
                encoded = self._editor_text(value, key, location, scope)

            elif key in policy.option_prefixes:
                assert isinstance(value, str)
                encoded = policy.option_prefixes[key] + "." + field.options[value]

            elif key in policy.enums:
                assert isinstance(value, str)
                encoded = policy.enums[key][value]

            else:
                encoded = self._argument(value, location, scope)

            tokens.append(f"{field.native_name}: {encoded}")

        for key in policy.modifies:
            target = result.inputs[key]
            assert isinstance(target, a.Variable)
            self._write(target.var, scope)

        counts: dict[str, int] = {}

        for key in variant.outputs:
            if key not in node.outputs:
                continue

            name = self._output(node.outputs[key], path + "/outputs/" + key, scope, counts)
            tokens.append(f"{result.definition.outputs[key].native_name}=> {name}")

        if len(tokens) == 1:
            tokens.append("_")

        statement = " ".join(tokens)

        if node.action.startswith("wait_"):
            return f"WAIT ({statement})"

        return statement

    def _condition(
        self, condition: a.Condition, path: str, scope: Scope, *, loop: bool = False
    ) -> str:
        left = self._value(condition.left, path + "/left", scope)
        return self._test(condition, path, scope, left=left, loop=loop)

    def _test(
        self,
        test: a.Condition | a.Case,
        path: str,
        scope: Scope,
        *,
        left: str | None = None,
        loop: bool = False,
    ) -> str:
        op = test.operator
        field = "value" if isinstance(test, a.Case) else "right"
        value = test.value if isinstance(test, a.Case) else test.right
        unary = op.startswith("is_")
        relational = op in ("=", "<>", ">", "<", ">=", "<=")

        if (unary or relational) and "ignore_case" in test.model_fields_set:
            raise Invalid("INACTIVE_PARAMETER", path + "/ignore_case", "Use a text predicate.")

        location = f"{path}/{field}"
        function = op.title().replace("_", "")

        if unary:
            if field in test.model_fields_set:
                raise Invalid("INACTIVE_PARAMETER", location, "Omit the second operand.")

            return f"{function}({left or ''})"

        if value is None:
            raise Invalid("MISSING_FIELD", location, "Supply the second operand.")

        right = self._value(value, location, scope)

        if relational:
            if left is None:
                return f"{op} {right}"

            return f"({left}) {op} ({right})" if loop else f"{left} {op} {right}"

        prefix = f"{left}, " if left is not None else ""

        return f"{function}({prefix}{right}, {test.ignore_case})"

    def _switch(self, node: a.Switch, path: str, scope: Scope, depth: int, level: int) -> None:
        value = self._value(node.value, path + "/value", scope)
        self._line(depth, "SWITCH " + value)
        branches = []

        for i, case in enumerate(node.cases):
            base = f"{path}/cases/{i}"
            test = self._test(case, base, scope)
            self._line(depth + 1, f"CASE {test}")

            branch = scope.copy()
            self._body(case.body, base + "/body", branch, depth + 2, level + 1)
            branches.append(branch)

        if node.default:
            self._line(depth + 1, "DEFAULT")
            branch = scope.copy()
            self._body(node.default, path + "/default", branch, depth + 2, level + 1)
            branches.append(branch)
            scope.join(branches)

        self._line(depth, "END")

    def _conditional(
        self, node: a.Conditional, path: str, scope: Scope, depth: int, level: int
    ) -> None:
        branches = []

        for index, arm in enumerate([node, *node.else_if]):
            arm_path = path if not index else f"{path}/else_if/{index - 1}"
            condition = arm.condition
            prefix = "ELSE IF" if index else "IF"
            test = self._condition(condition, arm_path + "/condition", scope)
            self._line(depth, f"{prefix} {test} THEN")

            branch = scope.copy()
            self._body(arm.then, arm_path + "/then", branch, depth + 1, level + 1)
            branches.append(branch)

        if node.otherwise:
            self._line(depth, "ELSE")
            branch = scope.copy()
            self._body(node.otherwise, path + "/else", branch, depth + 1, level + 1)
            branches.append(branch)
            scope.join(branches)

        self._line(depth, "END")

    def _filter(self, node: a.Filter, path: str, scope: Scope) -> str:
        fields = node.parameters
        base = path + "/parameters"
        source = self._value(fields.list_to_filter, base + "/list_to_filter", scope)
        rows = ["^['RULE', 'OPERATOR', 'VALUE']"]

        for index, rule in enumerate(fields.filter_parameters):
            location = f"{base}/filter_parameters/{index}"
            op = filter_operator(rule, index, location)
            connector = rule.join.title() if rule.join else ""
            operand = self._value(
                rule.value if rule.value is not None else "", location + "/value", scope
            )
            rows.append(f"[$'''{connector}''', $'''{op}''', {operand}]")

        table = "{ " + ", ".join(rows) + " }"
        name = _identifier(node.outputs.filtered_list, path + "/outputs/filtered_list")
        self._write(name, scope)

        return (
            f"Variables.FilterList ListToFilter: {source} FilterParameters: {table} "
            f"IgnoreCase: {fields.ignore_case} FilteredList=> {name}"
        )

    def _card(self, node: a.CustomDialog, path: str, scope: Scope, depth: int) -> None:
        card = node.parameters.card_template_json
        base = path + "/parameters/card_template_json"
        field = _identifier(card.field_id, base + "/field_id")
        button = _identifier(card.submit_id, base + "/submit_id")

        if field.casefold() == button.casefold():
            raise Invalid("INVALID_IDENTIFIER", base + "/submit_id", "Use distinct component IDs.")

        label = self._value(card.label, base + "/label", scope)
        initial = self._value(card.value, base + "/value", scope)
        title = self._value(card.title, base + "/title", scope)

        counts: dict[str, int] = {}
        obj = self._output(
            node.outputs.custom_form_data, path + "/outputs/custom_form_data", scope, counts
        )
        pressed = self._output(
            node.outputs.button_pressed, path + "/outputs/button_pressed", scope, counts
        )

        template = card_template(card, self.separator)
        self._line(depth, "@@statistics_Input_Text: '1'", attached=True)
        self._line(depth, "@@statistics_Action_Submit: '1'", attached=True)
        self._line(
            depth,
            f"Display.ShowCustomDialog CardTemplateJson: '''{template}''' "
            f"CustomFormData=> {obj} ButtonPressed=> {pressed} "
            f"@{field}_Label: {label} @{field}_Value: {initial} @{button}_Title: {title}",
        )

    def _handler(self, node: a.Block, path: str, scope: Scope, depth: int) -> None:
        self._line(depth, "BLOCK " + _identifier(node.name, path + "/name"))

        if node.retry:
            self._line(depth, retry_line(node.retry, path + "/retry"), attached=True)

        self._line(depth, "ON BLOCK ERROR", attached=True)

        if isinstance(node.handler, a.Jump):
            target = path + "/handler/go_to"
            name = _identifier(node.handler.go_to, target)
            self.transfers.jump(name, target, scope)
            instruction = "GOTO " + name

        else:
            instruction = {
                "throw_error": "THROW ERROR",
                "repeat_block": "REPEAT BLOCK",
                "next_action": "NEXT ACTION",
                "repeat_action": "REPEAT ACTION",
                "end_block": "",
            }[node.handler]

        self._line(depth + 1 if instruction else 0, instruction, attached=True)
        self._line(depth, "END", attached=True)

    def _transfer(
        self, node: a.Label | a.Goto | a.Return | a.Stop | a.LastError, path: str, scope: Scope
    ) -> str:
        if isinstance(node, a.Label):
            name = _identifier(node.name, path + "/name")
            self.transfers.label(name, path, scope)
            return "LABEL " + name

        if isinstance(node, a.LastError):
            name = _identifier(node.variable, path + "/variable")
            self._write(name, scope)
            return "ERROR => " + name + (" Reset: True" if node.reset else "")

        if isinstance(node, a.Goto):
            target = path + "/label"
            name = _identifier(node.label, target)
            self.transfers.jump(name, target, scope)
            line = "GOTO " + name

        elif isinstance(node, a.Stop):
            line = "EXIT Code: 0"

            if node.message is not None:
                line += " ErrorMessage: " + self._value(node.message, path + "/message", scope)

        else:
            line = "EXIT FUNCTION"

        scope.reachable = False
        return line

    def _body(self, nodes: a.Body, path: str, scope: Scope, depth: int, level: int) -> None:
        for i, node in enumerate(nodes):
            # A region shares the enclosing path. Only its child actions can fail.
            recover = self.continue_on_error and not isinstance(
                node, a.Region | a.Label | a.Goto | a.Return | a.Stop | a.LoopControl
            )
            before = scope.copy() if recover else None
            self._node(node, f"{path}/{i}", scope, depth, level)

            if before is not None:
                scope.join([before, scope])

    def _node(self, node: a.Node, path: str, scope: Scope, depth: int, level: int) -> None:
        self.nodes += 1

        if self.nodes > a.MAX_ACTIONS or level > a.MAX_DEPTH:
            _limit(path)

        if isinstance(node, a.Assignment):
            name = _identifier(node.variable, path + "/variable")
            value = self._value(node.value, path + "/value", scope)

            for line in _metadata(node.metadata, path + "/metadata"):
                self._line(depth, line, attached=True)

            prefix = "" if node.metadata.enabled else "DISABLE "
            self._line(depth, f"{prefix}SET {name} TO {value}")

            if node.metadata.enabled:
                self._write(name, scope)

        elif isinstance(node, a.Comment):
            text = _text(node.text, path + "/text")

            if (
                not text.strip()
                or "#/" in text
                or "/#" in text
                or text.lstrip().startswith("[ControlRepository][PowerAutomateDesktop]")
            ):
                raise Invalid(
                    "INVALID_COMMENT",
                    path + "/text",
                    "Use nonblank text without comment delimiters or repository headers.",
                )

            self._line(depth, f"/# {text}#/" if "\n" in text else "# " + text)

        elif isinstance(node, a.Wait):
            seconds = str(node.seconds)

            if "e" in seconds:
                raise Invalid(
                    "UNSUPPORTED_VALUE", path + "/seconds", "Use seconds in fixed notation."
                )

            self._line(depth, "WAIT " + seconds.removesuffix(".0"))

        elif isinstance(node, a.Call):
            name = _identifier(node.subflow, path + "/subflow")
            if scope.reachable:
                self._external(name, path + "/subflow", subflow=True)

            self._line(depth, "CALL " + name)

        elif isinstance(node, a.Region):
            if not re.fullmatch(r"\w+(?: \w+)*", node.name):
                raise Invalid(
                    "INVALID_IDENTIFIER", path + "/name", "Use words separated by single spaces."
                )

            self._line(depth, "**REGION " + node.name)
            self._body(node.body, path + "/body", scope, depth, level + 1)
            self._line(depth, "**ENDREGION")

        elif isinstance(node, a.Conditional):
            self._conditional(node, path, scope, depth, level)

        elif isinstance(node, a.Switch):
            self._switch(node, path, scope, depth, level)

        elif isinstance(node, a.Process):
            predicate = a.Conventional(action=node.action, parameters=dict(node.parameters))
            statement = self._conventional(predicate, path, scope)
            self._line(depth, f"IF ({statement}) THEN")
            branch = scope.copy()
            self._body(node.then, path + "/then", branch, depth + 1, level + 1)

            if node.otherwise:
                self._line(depth, "ELSE")
                fallback = scope.copy()
                self._body(node.otherwise, path + "/else", fallback, depth + 1, level + 1)
                scope.join([branch, fallback])

            self._line(depth, "END")

        elif isinstance(node, a.LoopControl):
            if not self.loops:
                raise Invalid("INVALID_STRUCTURE", path + "/action", "Use inside a loop.")

            scope.reachable = False
            self._line(depth, "EXIT LOOP" if node.action == "exit_loop" else "NEXT LOOP")

        elif isinstance(node, a.Label | a.Goto | a.Return | a.Stop | a.LastError):
            self._line(depth, self._transfer(node, path, scope))

        elif isinstance(node, a.Filter | a.CustomDialog):
            reviewed = self.lookup(node.action)

            if not reviewed:
                raise Invalid("UNKNOWN_ACTION", path + "/action", "Enable the reviewed action.")

            if "default" not in reviewed[1]:
                raise Invalid(
                    "UNSUPPORTED_VARIANT", path + "/action", "Enable the default variant."
                )

            if isinstance(node, a.Filter):
                self._line(depth, self._filter(node, path, scope))

            else:
                self._card(node, path, scope, depth)

        elif isinstance(node, a.EventWait):
            event = a.Conventional(action=node.action, parameters=dict(node.parameters))
            statement = self._conventional(event, path, scope)

            if node.timeout_seconds is not None:
                statement += " FOR " + self._value(
                    node.timeout_seconds, path + "/timeout_seconds", scope
                )

            self._line(depth, statement)

        elif isinstance(node, a.Conventional):
            statement = self._conventional(node, path, scope)

            if isinstance(node, a.DotNetScript):
                for directive in _script_directives(node, path):
                    self._line(depth, directive, attached=True)

            self._line(depth, statement)

            if node.action == "flow_control.throw_custom_error":
                scope.reachable = False

        else:
            nested = scope.copy()

            if isinstance(node, a.While):
                test = self._condition(node.condition, path + "/condition", scope, loop=True)
                self._line(depth, "LOOP WHILE " + test)

            elif isinstance(node, a.Loop):
                if node.step == 0:
                    raise Invalid("INVALID_RANGE", path + "/step", "Use a nonzero step.")

                if (
                    isinstance(node.start, int)
                    and isinstance(node.to, int)
                    and isinstance(node.step, int)
                    and (node.to - node.start) * node.step < 0
                ):
                    raise Invalid("INVALID_RANGE", path + "/to", "Check the step direction.")

                index = _identifier(node.index, path + "/index")
                start = self._value(node.start, path + "/from", scope)
                end = self._value(node.to, path + "/to", scope)
                step = self._value(node.step, path + "/step", scope)

                self._write(index, nested)
                self._line(depth, f"LOOP {index} FROM {start} TO {end} STEP {step}")

            elif isinstance(node, a.Each):
                item = _identifier(node.item, path + "/item")

                if isinstance(node.values, a.Variable):
                    collection = self._read(node.values.var, path + "/values/var", scope)

                else:
                    collection = (
                        "["
                        + ", ".join(
                            self._value(v, f"{path}/values/{i}", scope)
                            for i, v in enumerate(node.values)
                        )
                        + "]"
                    )

                self._write(item, nested)
                self._line(depth, f"LOOP FOREACH {item} IN {collection}")

            else:
                self._handler(node, path, scope, depth)

            outer_recovery = self.continue_on_error

            if isinstance(node, a.Block):
                self.continue_on_error = node.handler == "next_action"

            is_loop = isinstance(node, a.Loop | a.Each | a.While)
            self.loops += is_loop
            self._body(node.body, path + "/body", nested, depth + 1, level + 1)
            self.loops -= is_loop

            self.continue_on_error = outer_recovery

            if isinstance(node, a.Block):
                if node.handler == "end_block":
                    scope.join([scope, nested])

                else:
                    scope.reachable = nested.reachable

            self._line(depth, "END")

    def render(self) -> str:
        """Compose the full body before disclosing any source."""
        nodes = self.request.actions
        scope = Scope(set())

        if isinstance(nodes, list):
            self._body(nodes, "/actions", scope, 0, 1)

        else:
            self._node(nodes, "/actions", scope, 0, 1)

        self.transfers.check()
        return self.separator.join(self.lines)

    def result(self, source: str) -> a.Result:
        """Require complete lexical boundaries and count logical and physical lines."""
        try:
            count = robin.balanced(robin.actions(source))

            if count != self.positions:
                raise ValueError("Unexpected logical count")

        except ValueError:
            raise Invalid(
                "INVALID_STRUCTURE", "/actions", "Cannot verify fragment boundaries."
            ) from None

        return a.Result(
            status="complete",
            robin=source,
            action_count=self.nodes,
            logical_count=count,
            line_count=source.count("\n") + 1,
            dependencies=self.dependencies,
            warnings=self.warnings,
        )


def serialize(catalog: Catalog, raw: object) -> a.Result:
    """Validate one untrusted request and return an atomic structured outcome."""
    try:
        _bound(raw)

        try:
            request = a.Request.model_validate(raw)

        except ValidationError as error:
            raise _shape_error(error, catalog, raw) from None

        incoming: dict[str, set[str]] = {}

        # Reuse isolated definitions within this request, including subsequent passes.
        lookup = cache(catalog.authoring)

        # Backward jumps can introduce previously unreachable paths at earlier labels.
        for _ in range(a.MAX_ACTIONS + 1):
            document = Document(lookup, request, incoming)
            source = document.render()

            if not document.transfers.changed:
                return document.result(source)

        _limit("/actions")

    except Invalid as error:
        return a.Result(status="invalid", robin=None, diagnostics=[error.issue])
