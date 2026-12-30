"""Resolve and compose bounded classic Robin documents without a Desktop session."""

import re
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
    filter_operator,
    retry_line,
)
from .expressions import RESERVED, parse
from .operands import (
    _literal,
    _metadata,
    _script_directives,
    _text,
    editor_text,
    single_quoted,
    table_argument,
)
from .resolution import Lookup, resolve

_MAX_STRUCTURE_ITEMS: Final[int] = 20000
_FIELDS = set(
    "actions context variables subflows complete separator action variable value metadata "
    "enabled logging name note text seconds subflow body condition left right operator then "
    "cases default ignore_case else_if else index from to step item values handler "
    "parameters inputs outputs var expr expression "
    "label reset message go_to timeout_seconds retry minimum maximum "
    "wait count exponential join title desktop_flow wait_for_flow_to_complete id "
    "field_id submit_id kind columns rows rules cells "
    "column items direction type input output element_ref image_refs".split()
)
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


def shape_error(error: ValidationError, catalog: Catalog, raw: object) -> Invalid:
    """Expose only known argument locations and static messages."""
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

        if (
            key in ("inputs", "outputs")
            and isinstance(cursor, dict)
            and cursor.get("action") == "run_subflow"
        ):
            bindings = cursor.get(key)
            allowed = (
                {
                    argument
                    for argument in bindings
                    if isinstance(argument, str)
                    and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,127}", argument)
                }
                if isinstance(bindings, dict)
                else set()
            )

        elif key in ("parameters", "outputs") and isinstance(cursor, dict):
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

    if "image_refs" in parts and kind != "extra_forbidden":
        return Invalid("INVALID_REFERENCE", path, "Supply a complete native image reference.")

    if path.endswith("/element_ref"):
        return Invalid("INVALID_REFERENCE", path, "Supply one complete native control operand.")

    if path.endswith("/desktop_flow/id"):
        return Invalid("INVALID_IDENTIFIER", path, "Supply the complete native FlowId GUID.")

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


def bound_input(raw: object) -> None:
    """Stop oversized recursive inputs before model construction and error expansion."""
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


def _identifier(name: str, path: str) -> str:
    if name.lower().startswith("global."):
        return "GLOBAL." + _identifier(name[7:], path)

    if name.casefold() in RESERVED:
        raise Invalid("INVALID_IDENTIFIER", path, "Choose a name distinct from a reserved word.")

    return name


def _empty_text(value: a.Argument) -> bool:
    return not any(value) if isinstance(value, list) else value == ""


def _supplementary(value: a.Argument) -> bool:
    for part in value if isinstance(value, list) else [value]:
        if isinstance(part, a.Expression):
            part = part.expr

        if isinstance(part, str) and any(ord(c) > 0xFFFF for c in part):
            return True

    return False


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

        if name not in missing and not any(
            name == ("GLOBAL." + item[7:] if item.lower().startswith("global.") else item)
            for item in known
        ):
            if context.complete:
                raise Invalid(
                    "UNRESOLVED_REFERENCE",
                    path,
                    "Declare the missing dependency or use a partial context.",
                )

            missing.append(name)

    def _read(self, name: str, path: str, scope: Scope) -> str:
        name = _identifier(name, path)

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

    def _expression(
        self,
        value: a.Expression,
        path: str,
        scope: Scope,
        *,
        group: bool = False,
        access_only: bool = False,
    ) -> str:
        path += "/expression" if isinstance(value, a.LongExpression) else "/expr"
        operand = parse(value.expr, path)

        if access_only and not operand.access:
            raise Invalid(
                "INVALID_TYPE", path, "Use a property or indexed read, or pass a direct var."
            )

        for name in operand.reads:
            self._read(name, path, scope)

        return f"({operand.source})" if group and operand.predicate else operand.source

    def _value(self, value: a.InputValue, path: str, scope: Scope, *, group: bool = False) -> str:
        if isinstance(value, list):
            return editor_text(value, "text", path, lambda part, loc: self._value(part, loc, scope))

        if isinstance(value, str):
            return _literal(value, path)

        if isinstance(value, a.Variable):
            return self._read(value.var, path + "/var", scope)

        if isinstance(value, a.Expression):
            return self._expression(value, path, scope, group=group)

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

    def _argument(self, value: a.Argument, path: str, scope: Scope) -> str:
        if isinstance(value, a.TableLiteral | a.TableRow | a.TableFilters | a.TableJoin):
            return table_argument(value, path, lambda part, loc: self._value(part, loc, scope))

        if isinstance(value, a.ImageReferences):
            return "[" + ", ".join(value.image_refs) + "]"

        if isinstance(value, a.ElementReference):
            return value.element_ref

        assert not isinstance(value, a.DotNetParameters)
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
                policy.http_body
                and key == policy.http_body.body
                and result.inputs.get(policy.http_body.method) == "get"
                and not _empty_text(value)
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

            if notice and _supplementary(value):
                self.warnings.append(
                    a.CompatibilityWarning(code=notice.code, path=location, message=notice.message)
                )

            if isinstance(value, a.DotNetParameters):
                tokens.extend(self._dotnet_parameters(value, location, scope))
                continue

            if isinstance(node, a.DotNetScript) and key == "description":
                continue

            if field.kind == "power_fx":
                if not isinstance(value, str) or not value.strip():
                    raise Invalid(
                        "INVALID_TYPE", location, "Supply Power Fx source as a nonempty string."
                    )

                _text(value.replace("\t", " "), location)
                encoded = "$fx'" + single_quoted(value) + "'"

            elif isinstance(value, a.Expression):
                encoded = self._expression(
                    value, location, scope, access_only=key not in policy.editors
                )

            elif key in policy.editors and isinstance(value, str | list):
                encoded = editor_text(
                    value,
                    policy.editors[key],
                    location,
                    lambda part, loc: self._value(part, loc, scope),
                )

                if (
                    _empty_text(value)
                    and key not in policy.optional
                    and key not in policy.allow_empty
                ):
                    raise Invalid("UNSUPPORTED_VALUE", location, "Supply nonempty text.")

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

        if policy.terminal:
            scope.reachable = False

        if policy.wait:
            return f"WAIT ({statement})"

        return statement

    def _condition(
        self, condition: a.Condition, path: str, scope: Scope, *, loop: bool = False
    ) -> str:
        left = self._value(condition.left, path + "/left", scope, group=not loop)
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

        right = self._value(value, location, scope, group=not loop)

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

    def _bindings(
        self,
        tokens: list[str],
        inputs: dict[str, a.InputValue],
        outputs: dict[str, str],
        path: str,
        scope: Scope,
        *,
        prefix: str = "",
    ) -> None:
        base = path + "/parameters" if prefix else path
        seen: set[str] = set()
        counts: dict[str, int] = {}

        for key, argument in inputs.items():
            location = base + "/inputs/" + key
            _identifier(key, location)

            if key.lower() in seen:
                raise Invalid("INVALID_STRUCTURE", location, "Use distinct argument names.")

            seen.add(key.lower())
            tokens.extend((prefix + key + ":", self._value(argument, location, scope)))

        for key, target in outputs.items():
            location = path + "/outputs/" + key
            _identifier(key, location)

            if key.lower() in seen:
                raise Invalid("INVALID_STRUCTURE", location, "Use distinct argument names.")

            seen.add(key.lower())
            tokens.extend((prefix + key + "=>", self._output(target, location, scope, counts)))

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

            tokens = ["CALL", name]
            self._bindings(tokens, node.inputs, node.outputs, path, scope)
            self._line(depth, " ".join(tokens))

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

        elif isinstance(node, a.Process | a.CatalogCondition):
            branch = scope.copy()
            predicate = (
                node
                if isinstance(node, a.CatalogCondition)
                else a.Conventional(action=node.action, parameters=dict(node.parameters))
            )
            statement = self._conventional(predicate, path, branch)
            self._line(depth, f"IF ({statement}) THEN")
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

        elif isinstance(node, a.Filter | a.CustomDialog | a.RunFlow | a.TestFlow):
            reviewed = self.lookup(node.action)

            if not reviewed:
                raise Invalid("UNKNOWN_ACTION", path + "/action", "Enable the reviewed action.")

            if "default" not in reviewed[1]:
                raise Invalid(
                    "UNSUPPORTED_VARIANT", path + "/action", "Enable the default variant."
                )

            if isinstance(node, a.RunFlow | a.TestFlow):
                flow = node.parameters.desktop_flow
                name = _text(flow.name, path + "/parameters/desktop_flow/name")

                if not name.strip():
                    raise Invalid(
                        "INVALID_IDENTIFIER",
                        path + "/parameters/desktop_flow/name",
                        "Supply the display name.",
                    )

                signature = reviewed[0].variants["default"].signature
                tokens = [signature, f"FlowId: '{flow.id}'"]

                if isinstance(node, a.RunFlow):
                    wait = node.parameters.wait_for_flow_to_complete

                    if not wait and node.outputs:
                        raise Invalid(
                            "INVALID_STRUCTURE",
                            path + "/outputs",
                            "Wait for completion to bind outputs.",
                        )

                    tokens.append(f"WaitToComplete: {wait}")

                self._bindings(
                    tokens, node.parameters.inputs, node.outputs, path, scope, prefix="@"
                )
                self._line(depth, "@@flowname: '" + single_quoted(name) + "'", attached=True)
                self._line(depth, " ".join(tokens))

            elif isinstance(node, a.Filter):
                self._line(depth, self._filter(node, path, scope))

            else:
                self._card(node, path, scope, depth)

        elif isinstance(node, a.EventWait | a.CatalogWait):
            event = (
                node
                if isinstance(node, a.CatalogWait)
                else a.Conventional(action=node.action, parameters=dict(node.parameters))
            )
            # FOR follows the output bindings in Robin, but reads the incoming scope.
            timeout_scope = scope.copy() if isinstance(node.timeout_seconds, a.Variable) else scope
            statement = self._conventional(event, path, scope)

            if node.timeout_seconds is not None:
                statement += " FOR " + self._value(
                    node.timeout_seconds, path + "/timeout_seconds", timeout_scope
                )

            self._line(depth, statement)

        elif isinstance(node, a.Conventional):
            statement = self._conventional(node, path, scope)

            if isinstance(node, a.DotNetScript):
                for directive in _script_directives(node, path):
                    self._line(depth, directive, attached=True)

            self._line(depth, statement)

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
        bound_input(raw)

        try:
            request = a.Request.model_validate(raw)

        except ValidationError as error:
            raise shape_error(error, catalog, raw) from None

        return compile_program(catalog, request)

    except Invalid as error:
        return a.Result(status="invalid", robin=None, diagnostics=[error.issue])


def compile_program(catalog: Catalog, request: a.Request) -> a.Result:
    """Compile a validated program for a portable result or a single insertion."""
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
