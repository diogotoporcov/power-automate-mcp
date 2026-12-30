"""Strict contracts for maintained catalog data and local queries."""

import re
from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    HttpUrl,
    field_validator,
    model_validator,
)

type Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
type ActionId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")]
type Scalar = bool | str | int | FiniteFloat
type Values = dict[Key, Scalar]


def canonical_id(automation_id: str) -> str:
    """Map supported technical names to portable namespace and action components."""
    if automation_id == "Variables.CreateNewDatatable":
        return "variables.create_new_data_table"

    parts = automation_id.split(".")

    if len(parts) == 3 and parts[0] in {"If", "Wait", "While"}:
        namespace = parts[:2]

    elif len(parts) == 2:
        namespace = parts[:1]

    else:
        raise ValueError("Unsupported native namespace")

    def snake(name: str) -> str:
        if not re.fullmatch("[A-Za-z][A-Za-z0-9]*", name):
            raise ValueError("Unsupported native component")

        words = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)

        return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", words).lower()

    components = ["_".join(map(snake, namespace)), snake(parts[-1])]

    for component in components:
        if len(component) > 250 or re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[1-9]", component):
            raise ValueError("Unsafe canonical component")

    return ".".join(components)


class Contract(BaseModel):
    """Reject coercion and undeclared properties at every model boundary."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, hide_input_in_errors=True)

    def __repr_args__(self) -> tuple[()]:
        """Keep worker frames, source and nested values out of incidental debug output."""
        return ()


class Search(Contract):
    """Find actions by technical identity or localized terms."""

    query: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"\S",
        description="Nonblank name, alias, keywords, action ID, tree ID or native signature.",
        examples=["Replace text"],
    )
    limit: int = Field(
        default=20,
        ge=1,
        le=100,
        description="Maximum number of distinct actions to return.",
        examples=[10],
    )


class Describe(Contract):
    """Inspect matching signatures without applying observed defaults."""

    action: ActionId = Field(
        description="Canonical ID returned by search.", examples=["text.replace"]
    )
    inputs: Values = Field(
        default_factory=dict,
        description="Explicit choices hide inactive arguments. "
        "Omit undecided choices to explore alternatives. "
        "Use JSON Booleans for switches and option IDs for enums.",
        examples=[{"use_regex": False}],
    )


class Match(Contract):
    """Identify one action and any exact signature match."""

    id: ActionId = Field(description="Stable action ID for description requests.")
    name: str = Field(description="English action label.")
    automation_id: str = Field(description="Native tree identifier.")
    variant: Key | None = Field(default=None, description="Variant ID for an exact signature only.")


class SearchResult(Contract):
    """Rank distinct actions with an explicit result count."""

    matches: list[Match] = Field(description="Ranked actions, empty for a miss.")
    total: int = Field(ge=0, description="Number of matching actions before limiting.")


class Labels(Contract):
    """Supply display and search terms independently of native identifiers."""

    name: str | None = None
    aliases: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    parameters: dict[Key, str] = Field(default_factory=dict)
    options: dict[Key, dict[Key, str]] = Field(default_factory=dict)


_EXCEL_MAX_ROW = 1_048_576
_EXCEL_MAX_COLUMN = 16_384


def _worksheet_index(value: Scalar, limit: int) -> bool:
    """Accept one-based indices, including decimal text with leading zeros."""
    if type(value) is int:
        return 1 <= value <= limit

    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+", value):
        return False

    digits = value.lstrip("0")
    return 0 < len(digits) <= len(str(limit)) and int(digits) <= limit


def _worksheet_column(value: Scalar) -> bool:
    """Keep cell addresses and whole-row writes out of column fields."""
    if not isinstance(value, str):
        return _worksheet_index(value, _EXCEL_MAX_COLUMN)

    column = value.strip(" ")

    if re.fullmatch(r"\$?[A-Za-z]{1,3}", column):
        letters = column.removeprefix("$").upper()
        return len(letters) < 3 or letters <= "XFD"

    return _worksheet_index(column.removeprefix("+"), _EXCEL_MAX_COLUMN)


class ParameterDefinition(Contract):
    """Describe a configurable field, including selectors without native arguments."""

    description: str = Field(min_length=1, description="Purpose of the field.")
    kind: Literal[
        "boolean",
        "text",
        "enum",
        "integer",
        "number",
        "list",
        "datetime",
        "sql_connection",
        "excel_instance",
        "word_instance",
        "ftp_connection",
        "cmd_session",
        "terminal_session",
        "custom_object",
        "value",
        "variable",
        "file",
        "folder",
        "file_collection",
        "archive_sources",
        "binary",
        "xml_document",
        "xml_node",
        "data_table",
        "date_value",
        "custom_form",
        "desktop_flow",
        "flow_inputs",
        "power_fx",
        "filter_rules",
        "dotnet_parameters",
        "table_literal",
        "table_row",
        "table_filter_rules",
        "table_join_rules",
        "column_selector",
        "ocr_engine",
        "mail_messages",
        "excel_column",
        "excel_row",
        "desktop_element",
        "web_element",
        "image_list",
        "browser_instance",
        "rgb_hex",
    ] = Field(description="Accepted value family.")
    native_name: str | None = Field(
        default=None, description="Native argument, absent for selectors."
    )
    default: Scalar | None = Field(default=None, description="Observed default if known.")
    available_when: Values = Field(
        default_factory=dict, description="Required selector or argument equalities."
    )
    options: dict[Key, str] = Field(default_factory=dict, description="Option IDs and meanings.")

    def accepts(self, value: Scalar) -> bool:
        """Check an exact input type and any option membership."""
        if self.kind == "boolean":
            return isinstance(value, bool)

        if self.kind == "value":
            return True

        if self.kind == "integer":
            return type(value) is int

        if self.kind == "rgb_hex":
            return isinstance(value, str) and re.fullmatch("[0-9A-Fa-f]{6}", value) is not None

        if self.kind == "excel_column":
            return _worksheet_column(value)

        if self.kind == "excel_row":
            return _worksheet_index(value, _EXCEL_MAX_ROW)

        if self.kind == "column_selector":
            return isinstance(value, str) and bool(value) or type(value) is int and value >= 0

        if self.kind == "number":
            return type(value) in (int, float)

        if self.kind == "enum":
            return isinstance(value, str) and value in self.options

        return isinstance(value, str) and self.kind in (
            "text",
            "power_fx",
            "file",
            "folder",
            "file_collection",
            "archive_sources",
            "desktop_element",
            "web_element",
            "date_value",
        )

    @model_validator(mode="after")
    def check_options(self) -> Self:
        """Require choices for enums and validate any explicit default."""
        if (self.kind == "enum") != bool(self.options):
            raise ValueError("Only enum fields require options")

        if "default" in self.model_fields_set and (
            self.default is None or not self.accepts(self.default)
        ):
            raise ValueError("Invalid default")

        return self


class OutputDefinition(Contract):
    """Identify a native result binding."""

    data_type: Literal[
        "text",
        "boolean",
        "integer",
        "number",
        "datetime",
        "list",
        "sql_connection",
        "excel_instance",
        "word_instance",
        "ftp_connection",
        "cmd_session",
        "terminal_session",
        "custom_object",
        "data_table",
        "file",
        "folder",
        "file_list",
        "folder_list",
        "binary",
        "xml_document",
        "xml_node",
        "xml_node_list",
        "value",
        "desktop_element",
        "web_element",
        "window_instance",
        "browser_instance",
    ] = Field(description="Produced value type.")
    native_name: str = Field(description="Native output binding.")
    default_variable: str = Field(description="Suggested variable name.")


class ActionVariant(Contract):
    """Map selector equalities to one ordered native signature."""

    when: Values = Field(description="Explicit choices selecting this signature.")
    signature: str = Field(min_length=1, description="Exact native signature.")
    parameter_order: list[Key] = Field(description="Native argument IDs in serialization order.")
    outputs: list[Key] = Field(description="Output IDs in binding order.")


class ActionReference(Contract):
    """Help callers choose documentation for a specific task."""

    title: str = Field(pattern=r"\S", description="Source and subject of the document.")
    description: str = Field(pattern=r"\S", description="When to consult this reference.")
    url: HttpUrl = Field(description="Public HTTPS documentation URL.")

    @field_validator("url")
    @classmethod
    def public_url(cls, url: HttpUrl) -> HttpUrl:
        """Keep credentials out of public documentation links."""
        if url.scheme != "https" or url.username or url.password:
            raise ValueError("Expected an HTTPS URL without credentials")

        return url


class ActionRecord(Contract):
    """Keep native identities and English technical documentation together."""

    id: ActionId = Field(description="Canonical namespace and action ID.")
    automation_id: str = Field(min_length=1, description="Exact native tree ID.")
    description: str = Field(min_length=1, description="Action behavior.")
    references: list[ActionReference] = Field(
        min_length=1, description="Official documentation first, followed by optional guides."
    )

    parameters: dict[Key, ParameterDefinition] = Field(
        description="Fields by ID. An empty map confirms zero parameters."
    )
    outputs: dict[Key, OutputDefinition] = Field(description="Output bindings by ID.")
    variants: dict[Key, ActionVariant] = Field(
        min_length=1, description="Signatures by variant ID."
    )

    @field_validator("references")
    @classmethod
    def unique_links(cls, references: list[ActionReference]) -> list[ActionReference]:
        """Compare normalized URLs while preserving distinct section fragments."""
        if len({item.url for item in references}) != len(references):
            raise ValueError("Duplicate documentation URL")

        return references


class ActionDefinition(ActionRecord):
    """Validate the full catalog record before projecting a public description."""

    available_in: dict[Key, list[Key]] = Field(
        default_factory=dict, exclude_if=lambda fields: not fields
    )

    def available(
        self, key: str, variant: ActionVariant, values: Mapping[str, object], *, partial: bool
    ) -> bool:
        """Follow the validated dependency graph without assuming omitted discovery choices."""
        for parent, expected in self.parameters[key].available_when.items():
            # A selector can also be a native argument under a different variant.
            if parent in variant.when:
                if variant.when[parent] != expected:
                    return False

                continue

            if parent in values:
                if values[parent] != expected:
                    return False

            elif not partial:
                return False

            if not self.available(parent, variant, values, partial=partial):
                return False

        return True

    @model_validator(mode="after")
    def check_references(self) -> Self:
        """Reject unresolved conditions, dependency cycles and inconsistent native orders."""
        if self.id != canonical_id(self.automation_id):
            raise ValueError("Inconsistent canonical ID")

        def check(path: str, conditions: Values) -> None:
            for key, value in conditions.items():
                if key not in self.parameters or not self.parameters[key].accepts(value):
                    raise ValueError(f"{self.id}.{path}.{key} invalid selector")

        def visit(key: str, stack: set[str]) -> None:
            if key in stack:
                raise ValueError(f"{self.id}.parameters.{key}.available_when cycle")

            for parent in self.parameters[key].available_when:
                visit(parent, stack | {key})

        for key, param in self.parameters.items():
            check(f"parameters.{key}.available_when", param.available_when)

        for key in self.parameters:
            visit(key, set())

        for key, choices in self.available_in.items():
            field = self.parameters.get(key)

            if (
                not field
                or (
                    not field.native_name
                    and set(choices) != {k for k, v in self.variants.items() if key in v.when}
                )
                or field.available_when
                or not choices
                or len(set(choices)) != len(choices)
                or set(choices) - self.variants.keys()
            ):
                raise ValueError(f"{self.id}.available_in.{key} invalid variant membership")

        signatures = set()

        for key, variant in self.variants.items():
            path = f"{self.id}.variants.{key}"

            check(f"variants.{key}.when", variant.when)

            if variant.signature in signatures:
                raise ValueError(f"{path}.signature duplicated")

            signatures.add(variant.signature)

            expected = {
                k
                for k, p in self.parameters.items()
                if (p.native_name or p.kind in ("dotnet_parameters", "flow_inputs"))
                and all(
                    variant.when.get(parent) == value or parent in variant.parameter_order
                    for parent, value in p.available_when.items()
                )
                and (k not in self.available_in or key in self.available_in[k])
            }

            if set(variant.parameter_order) != expected or len(variant.parameter_order) != len(
                expected
            ):
                raise ValueError(f"{path}.parameter_order inconsistent with active arguments")

            if (
                len(set(variant.outputs)) != len(variant.outputs)
                or set(variant.outputs) - self.outputs.keys()
            ):
                raise ValueError(f"{path}.outputs invalid references")

        return self


class AuthoringInputs(Contract):
    """List parameter IDs for one emission-enabled signature."""

    references: list[Key] = Field(description="Direct var references.")
    compositions: list[Key] = Field(
        description="Accept expr or a text list of literals and expr objects."
    )
    access_only: list[Key] = Field(
        description="Restrict expr to property or indexed reads. No text lists."
    )
    modifies: list[Key] = Field(description="Require a variable identity and update its value.")


class Description(ActionRecord):
    """Show the remaining signatures and the union of their available fields."""

    authoring: dict[Key, AuthoringInputs] = Field(
        default_factory=dict,
        description="Serialization inputs by available variant ID. "
        "Omitted variants are descriptive only.",
    )
    name: str = Field(description="English action label.")
    parameter_names: dict[Key, str] = Field(description="Display labels by available parameter ID.")
    option_names: dict[Key, dict[Key, str]] = Field(
        description="Option labels by field and option ID."
    )
    status: Literal["resolved", "multiple_variants"] = Field(
        description="Signature selection state."
    )
