"""Typed evidence, separate from the complete records accepted by the server."""

from graphlib import TopologicalSorter
from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, model_validator

from power_automate_mcp.models import ActionDefinition, Contract, Key, Labels

type Name = Annotated[str, Field(min_length=1, pattern=r"\S")]
type Digest = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
type Permission = Literal["unknown", "private", "approved"]
type Kind = Literal["Action", "Condition", "Wait", "While"]


class Citation(Contract):
    """Public reference metadata retained from a local comparison."""

    url: Name = Field(pattern=r"^https?://")
    version: Name
    license: Name
    scope: str
    comparison: str


class Source(Contract):
    """Identify a dataset independently of its location on disk."""

    name: Name
    revision: Name
    method: Name = "declared"
    version: Name | None = None
    limitations: list[str] = Field(default_factory=list)
    scope: Name | None = None
    execution_mode: Name | None = None
    build: str | None = None
    locale: str | None = None
    attribution: Name | None = None
    license: str | None = None
    redistribution: Permission = "unknown"
    references: list[Citation] = Field(default_factory=list)


class Control(Contract):
    """A captured widget, which may be decorative or part of a nested editor."""

    id: str
    label: str
    control: Name
    enabled: bool
    visible: bool
    offscreen: bool
    parent: list[str]
    container: str | None = None
    source: str
    confidence: str
    data_type: str
    required: str | bool
    value_state: Literal[
        "observed",
        "loading",
        "protected",
        "withheld",
        "redacted",
        "empty",
        "unknown",
        "unavailable",
        "disabled",
        "absent",
        "not_applicable",
    ]
    value: str | bool | int | float | None = None
    option_state: str | None = None
    options: list[str] | None = None

    @model_validator(mode="after")
    def check_value(self) -> Self:
        """Never retain a payload accompanying a hidden value."""
        if self.value_state not in {"empty", "observed"} and self.value is not None:
            raise ValueError("Unexpected value for observation state")

        return self


class Transition(Contract):
    """An observed change, without inferring a general visibility rule."""

    trigger: Name
    previous: str | int | bool
    selected: str | int | bool
    added: list[str]
    removed: list[str]
    changed: dict[str, JsonValue]
    equivalent: bool | None = None
    state_hash: Digest | None = None


class Form(Contract):
    """Keep widget evidence distinct from known action parameters."""

    status: Name
    dependency_state: Name
    fields: list[Control]
    dependencies: list[Transition] = Field(default_factory=list)
    patterns: list[str] = Field(default_factory=list)
    title: str = ""
    help: str = ""


class Parameter(Contract):
    """Partial input or output facts. Omitted properties remain unknown."""

    native_name: Name | None = None
    data_type: Name | None = None
    description: str | None = None
    required: bool | None = None
    default: str | bool | int | float | None = None
    options: list[str] | None = None
    unit: str | None = None
    minimum: int | float | None = None
    maximum: int | float | None = None
    section: str | None = None
    state: Literal[
        "unknown", "unavailable", "disabled", "absent", "redacted", "not_applicable", "available"
    ] = "unknown"
    available_when: dict[Key, str | bool] = Field(default_factory=dict)
    visible_when: dict[Key, str | bool] = Field(default_factory=dict)
    default_variable: str | None = None

    @model_validator(mode="after")
    def bounds(self) -> Self:
        """Reject inverted bounds and invalid redactions."""
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Invalid limits")

        if self.state == "redacted" and self.default is not None:
            raise ValueError("Redacted default")

        return self


class Native(Contract):
    """One observed signature with ordered native arguments and bindings."""

    signature: Name
    arguments: list[Name]
    outputs: list[Name]
    confidence: Name
    source: Name

    @model_validator(mode="after")
    def unique_bindings(self) -> Self:
        """Keep native order while rejecting repeated bindings."""
        for names in (self.arguments, self.outputs):
            if len(set(names)) != len(names):
                raise ValueError("Duplicate native binding")

        return self


class Review(Contract):
    """An explicit technical review with a separate redistribution decision."""

    definition: ActionDefinition
    locales: dict[Name, Labels]
    redistribution: Permission


class Node(Contract):
    """Identity shared by inventory groups and leaves."""

    id: Name
    path: list[Name]
    enabled: bool | None = None
    label: str | None = None
    help: str | None = None
    sources: list[str] = Field(default_factory=list)


class Observation(Node):
    """An inventory leaf with independent, optional evidence for each capability."""

    priority: Name | None = None
    aliases: list[Name] = Field(default_factory=list)
    requires_license: bool | None = None
    requires_connection: bool | None = None
    form: Form | None = None
    parameters: dict[Key, Parameter] | None = None
    outputs: dict[Key, Parameter] | None = None
    variants: list[Native] = Field(default_factory=list)
    review: Review | None = None
    verification: dict[
        Name, dict[Literal["rendering", "insertion", "readback", "execution"], Name]
    ] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_links(self) -> Self:
        """Validate local references without inferring missing values."""
        if self.review and self.review.definition.automation_id != self.id:
            raise ValueError("Review targets a different native ID")

        signatures = {v.signature for v in self.variants}

        if len(signatures) != len(self.variants):
            raise ValueError("Duplicate native signature")

        if self.review:
            signatures.update(v.signature for v in self.review.definition.variants.values())

        if self.verification.keys() - signatures:
            raise ValueError("Unbound verification")

        parameters = self.parameters or {}
        dependencies = {
            key: field.visible_when.keys() | field.available_when.keys()
            for key, field in parameters.items()
        }

        for field in [*parameters.values(), *(self.outputs or {}).values()]:
            for conditions in (field.visible_when, field.available_when):
                for key, value in conditions.items():
                    selector = parameters.get(key)

                    if (
                        selector is None
                        or (selector.data_type == "boolean" and not isinstance(value, bool))
                        or (selector.data_type == "text" and not isinstance(value, str))
                        or (selector.options is not None and value not in selector.options)
                    ):
                        raise ValueError("Invalid conditional reference")

        TopologicalSorter(dependencies).prepare()

        return self


class Candidate(Contract):
    """Untrusted technical reference facts, never an executable template."""

    id: Name
    kind: Kind
    selector: Name | None = None
    inputs: list[Parameter] | None = None
    outputs: list[Parameter] | None = None


class Dataset(Contract):
    """Independent local and external evidence for an explicit scan scope."""

    source: Source
    complete: bool
    actions: list[Observation]
    categories: list[Node] = Field(default_factory=list)
    anchors: dict[str, str] = Field(default_factory=dict)
    reference: Source | None = None
    candidates: list[Candidate] = Field(default_factory=list)
