"""Immutable operator rules for native display names and desktop data."""

import stat
import tomllib
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import BeforeValidator, Field, ValidationError

from .models import Contract

type Name = Annotated[str, Field(min_length=1, pattern=r"\S")]
type Category = Literal[
    "variable_values", "action_source", "clipboard", "ui_elements", "diagnostics"
]


class Refusal(Exception):
    """Carry only a fixed reason across the dispatch boundary."""

    def __init__(self, code: str, dispatched: bool | None = False) -> None:
        """Record dispatch evidence separately from the decision."""
        self.code = code
        self.dispatched = dispatched


class Privacy(Contract):
    """Group desktop reads and transfers by the information they expose."""

    variable_values: bool = True
    action_source: bool = True
    clipboard: bool = True
    ui_elements: bool = True
    diagnostics: bool = True


class Scoped(Contract):
    """Match one exact pair of native display labels."""

    environment: Name
    name: Name


def _array(value: object) -> object:
    return tuple(value) if isinstance(value, list) else value


type Entries[T] = Annotated[tuple[T, ...], BeforeValidator(_array)]


class Rules[T](Contract):
    """Distinguish a missing allowlist from an empty one."""

    allow: Entries[T] | None = None
    deny: Entries[T] = ()

    @property
    def active(self) -> bool:
        """Indicate whether unknown labels must be withheld."""
        return self.allow is not None or bool(self.deny)

    def permits(self, *keys: T) -> bool:
        """Apply every veto before considering any grant."""
        return not any(key in self.deny for key in keys) and (
            self.allow is None or any(key in self.allow for key in keys)
        )


class Policy(Contract):
    """Hold the immutable connection snapshot."""

    privacy: Privacy = Privacy()
    environments: Rules[Name] = Rules[Name]()
    flows: Rules[Name | Scoped] = Rules[Name | Scoped]()

    def restricts_destinations(self, environment: str | None) -> bool:
        """An automatic name must be safe for every possible flow in this environment."""
        return self.flows.allow is not None or any(
            isinstance(rule, str) or not environment or rule.environment == environment
            for rule in self.flows.deny
        )

    def require_data(self, categories: tuple[Category, ...]) -> None:
        """Reject an operation if any required category is disabled."""
        for category in categories:
            if not getattr(self.privacy, category):
                raise Refusal("DATA_RESTRICTED")

    def environment(self, name: str | None) -> bool:
        """Decide whether to issue a reference to an environment."""
        return not self.environments.active or bool(
            name and name.strip() and self.environments.permits(name)
        )

    def require(self, environment: str | None, flow: str | None = None) -> None:
        """Require a complete pair for every flow rule, including deny-only rules."""
        if not self.environments.active and not self.flows.active:
            return

        if not environment or not environment.strip():
            raise Refusal("IDENTITY_INSUFFICIENT")

        if not self.environment(environment):
            raise Refusal("RESOURCE_DENIED")

        if flow is not None and self.flows.active:
            if not flow.strip():
                raise Refusal("IDENTITY_INSUFFICIENT")

            if not self.flows.permits(flow, Scoped(environment=environment, name=flow)):
                raise Refusal("RESOURCE_DENIED")

    def visible(self, environment: str | None, flow: str) -> bool:
        """Filter discovery with the same rules used for dispatch."""
        try:
            self.require(environment, flow)

        except Refusal:
            return False

        return True


UNRESTRICTED: Final[Policy] = Policy()


class InvalidPolicy(ValueError):
    """A startup failure safe to display in the CLI."""


def _read_policy(source: Path) -> Policy | str:
    """Classify failures without retaining parser exceptions or untrusted locations."""
    if not source.is_absolute():
        return "Use an absolute file path."

    try:
        if not stat.S_ISREG(source.stat().st_mode):
            return "Select a regular file."

        data = source.read_bytes()

    except FileNotFoundError:
        return "The policy file was not found."

    except (OSError, ValueError):
        return "Check the file path and read permissions."

    try:
        document = tomllib.loads(data.decode("utf-8-sig"))

    except UnicodeDecodeError:
        return "Save the file as UTF-8."

    except (ValueError, RecursionError, OverflowError):
        return "Check TOML syntax and duplicate keys."

    try:
        return Policy.model_validate(document)

    except ValidationError as error:
        issues = error.errors(include_input=False, include_context=False, include_url=False)

        if any(issue["type"] == "extra_forbidden" for issue in issues):
            return "Remove unknown policy fields."

        if any(issue["type"] in ("bool_type", "tuple_type") for issue in issues):
            return "Use booleans for privacy switches and arrays for allow and deny."

        return "Check rule structure, nonblank names and environment/name pairs."


def load_policy(path: str | None) -> Policy:
    """Read only an explicitly configured absolute file. Suppress parser evidence."""
    if path is None:
        return UNRESTRICTED

    result = _read_policy(Path(path))

    if isinstance(result, str):
        raise InvalidPolicy(f"INVALID_POLICY. {result} Check POWER_AUTOMATE_MCP_POLICY.")

    return result
