"""Check local transfers and render structured operands for classic Robin."""

import json
from dataclasses import dataclass

from . import authoring as a


class Invalid(ValueError):
    """Carry only static messages and trusted paths across the public boundary."""

    def __init__(self, code: str, path: str, message: str) -> None:
        """Build a redacted machine-readable failure."""
        super().__init__(code)
        self.issue = a.Diagnostic(code=code, path=path, message=message)


@dataclass
class Scope:
    """Track definite names and whether execution can reach the next statement."""

    names: set[str]
    reachable: bool = True

    def copy(self) -> "Scope":
        """Start a nested path with independent assignments."""
        return Scope(self.names.copy(), self.reachable)

    def join(self, paths: list["Scope"]) -> None:
        """Combine only paths that reach the next statement."""
        continuing = [path.names for path in paths if path.reachable]
        self.reachable = bool(continuing)
        self.names = set.intersection(*continuing) if continuing else set()


class Transfers:
    """Collect jumps within this fragment and intersect their incoming scopes."""

    def __init__(self, incoming: dict[str, set[str]]) -> None:
        """Start a new pass with the known incoming edges from later statements."""
        self.incoming = incoming
        self.labels: dict[str, str] = {}
        self.targets: list[tuple[str, str]] = []
        self.changed = False

    def label(self, name: str, path: str, scope: Scope) -> None:
        """Join any jumps with fallthrough at the label."""
        key = name.casefold()

        if key in self.labels:
            raise Invalid("DUPLICATE_LABEL", path + "/name", "Use each label once.")

        self.labels[key] = path.rpartition("/")[0]

        if key in self.incoming:
            scope.join([scope, Scope(self.incoming[key])])

    def jump(self, name: str, path: str, scope: Scope) -> None:
        """Record an edge, even when its source only requires structural validation."""
        key = name.casefold()
        self.targets.append((key, path))

        if not scope.reachable:
            return

        previous = self.incoming.get(key)
        names = scope.names.copy() if previous is None else previous & scope.names

        if previous != names:
            self.incoming[key] = names
            self.changed |= key in self.labels

    def check(self) -> None:
        """Reject missing targets and jumps into another lexical body."""
        for name, path in self.targets:
            parent = self.labels.get(name)

            if parent is None:
                raise Invalid("UNKNOWN_LABEL", path, "Declare the label in this fragment.")

            if not path.startswith(parent + "/"):
                raise Invalid(
                    "INVALID_JUMP", path, "Jump within this body or to an enclosing body."
                )


def retry_line(retry: a.Retry, path: str) -> str:
    """Encode a bounded fixed or exponential block retry policy."""
    line = f"ON BLOCK ERROR REPEAT {retry.count} TIMES WAIT {retry.wait}"
    low, high = retry.minimum, retry.maximum

    if retry.exponential:
        if low is None or high is None or low > high:
            raise Invalid("INVALID_RANGE", path, "Supply ordered minimum and maximum intervals.")

        return line + f" RetryType: RetryType.Exponential MinInterval: {low} MaxInterval: {high}"

    if {"minimum", "maximum"} & retry.model_fields_set:
        raise Invalid("INACTIVE_PARAMETER", path, "Intervals require exponential backoff.")

    return line


_COMPARISONS = {
    "=": "Equal",
    "<>": "NotEqual",
    ">": "GreaterThan",
    ">=": "GreaterThanOrEqual",
    "<": "LessThan",
    "<=": "LessThanOrEqual",
}


def comparison_token(operator: a.Comparison) -> str:
    """Return the native token for a comparison."""
    return _COMPARISONS[operator]


def filter_operator(rule: a.FilterRule | a.TableFilterRule, index: int, path: str) -> str:
    """Check rule arity and the placement of logical connectors."""
    if (not index and "join" in rule.model_fields_set) or (index and not rule.join):
        raise Invalid("INVALID_STRUCTURE", path + "/join", "Join each rule after the first.")

    if rule.operator.startswith("is_"):
        if "value" in rule.model_fields_set:
            raise Invalid("INACTIVE_PARAMETER", path + "/value", "Omit the unary operand.")

    elif rule.value is None:
        raise Invalid("MISSING_FIELD", path + "/value", "Supply the comparison operand.")

    return _COMPARISONS.get(rule.operator, rule.operator.title().replace("_", ""))


def card_template(card: a.Card, separator: str) -> str:
    """Keep literal values outside the Adaptive Card JSON template."""
    field, button = card.field_id, card.submit_id
    template = {
        "type": "AdaptiveCard",
        "version": "1.4",
        "id": "AdaptiveCard",
        "body": [
            {
                "type": "Input.Text",
                "id": field,
                "value": "${" + field + "_Value}",
                "label": "${" + field + "_Label}",
            }
        ],
        "actions": [{"type": "Action.Submit", "id": button, "title": "${" + button + "_Title}"}],
    }

    return json.dumps(template, indent=2).replace('"', r"\"").replace("\n", separator)
