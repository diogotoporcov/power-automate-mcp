"""Typed panel and subflow commands and their observable identities."""

from typing import Annotated, Any, Final, Literal, Self

from pydantic import ConfigDict, Field, JsonValue, model_validator

from .designer import WORKSPACE
from .models import Contract

type Token = Annotated[str, Field(min_length=1, max_length=100)]
type Name = Annotated[str, Field(min_length=1, max_length=256, pattern=r"\S")]
type Position = Annotated[int, Field(ge=1, le=2147483647)]
type Scope = Literal["global", "local"]
type Group = Literal["input", "output", "flow"]
type Severity = Literal["warning", "error"]


class Bound(Contract):
    """Operate on one bound window."""

    session_id: Token = Field(description="Opaque Designer session on this connection.")


class Page(Bound):
    """Repeat the same filters with the returned continuation."""

    limit: int = Field(default=25, ge=1, le=100, description="Maximum records returned.")
    cursor: Token | None = Field(default=None, description="Continue a verified inventory.")


type SortBy = Literal["original_order", "name"]
type SortOrder = Literal["ascending", "descending"]
type Direction = Literal["up", "down", "top", "bottom"]
type CloseScope = Literal["current", "others", "left", "right", "all"]


class Panel(Page):
    """Browse installed actions or search the native hierarchy, including category matches."""

    query: str = Field(
        default="", max_length=256, description="Native search text. Empty browses categories."
    )
    view: Literal["all", "favorites"] = Field(default="all", description="Actions panel tab.")
    category_ref: Token | None = Field(
        default=None, description="List children of this category in the same search."
    )


class Favorite(Bound):
    """Set one action star. This changes the user's favorites across flows."""

    action_ref: Token = Field(description="Individual action from the Actions panel.")
    favorite: bool = Field(description="Desired star state.")


class Elements(Page):
    """Browse the UI elements repository, optionally searching descendants."""

    query: str = Field(default="", max_length=256, description="Case-insensitive name fragment.")
    parent_ref: Token | None = Field(
        default=None, description="Restrict to this repository branch."
    )


class ElementUsages(Page):
    """Find native references to one repository element."""

    element_ref: Token = Field(description="Repository entry from desktop_ui_element_list.")


class DeleteElement(Bound):
    """Delete only an explicitly authorized unused repository leaf."""

    element_ref: Token = Field(description="Exact repository leaf to delete.")


class RenameElement(Bound):
    """Rename one repository leaf in the Designer."""

    element_ref: Token = Field(description="Exact repository leaf to rename.")
    new_name: Name = Field(description="Requested element name.")


class Create(Bound):
    """Create a subflow in the open draft."""

    name: Name = Field(description="New subflow name.")
    scope: Scope | None = Field(
        default=None, description="Optional creation scope. Omit for the native default."
    )


class Target(Bound):
    """Address a unique logical subflow."""

    subflow: Name = Field(description="Exact subflow name.")


class Edit(Target):
    """Edit the subflow name, preserving its scope."""

    new_name: Name = Field(description="Requested subflow name.")


class SubflowUsages(Page):
    """Find native usages through the subflow dropdown."""

    subflow: Name = Field(description="Exact subflow to locate.")


class Copy(Target):
    """Copy a whole subflow, replacing the system clipboard and leaving its contents there."""


class Paste(Bound):
    """Paste a complete subflow previously copied from this Designer on this connection."""

    copy_ref: Token = Field(
        description="Receipt from desktop_subflow_copy for the current clipboard."
    )


class Move(Target):
    """Move a subflow in manual order without changing presentation settings."""

    direction: Direction = Field(description="Manual position change.")


class Sort(Bound):
    """Inspect or update the dropdown sort settings independently."""

    sort_by: SortBy | None = Field(default=None, description="Sort key. Omit to preserve.")
    sort_order: SortOrder | None = Field(
        default=None, description="Sort direction. Omit to preserve."
    )


class Delete(Target):
    """Permanently delete the explicitly authorized unused subflow and its contents."""


class Close(Target):
    """Close tabs relative to an open tab without deleting subflows."""

    scope: CloseScope = Field(default="current", description="Tab set relative to the named tab.")


def _variable_schema(schema: dict[str, Any]) -> None:
    """Match flat addresses and scope-specific settings on the public wire."""
    fields = schema["properties"]
    null = {"type": "null"}
    text = {"type": "string"}
    for key, description in {
        "target_name": "Exact current name when addressing without variable_ref.",
        "variable_ref": "Opaque reference from the latest variable list in this session.",
        "scope": "Global or local ownership. Omit with variable_ref.",
        "subflow": "Exact owner of a local variable only.",
        "group": "Variable category. Omit with variable_ref.",
        "name": "New internal name. Conflicts require explicit merge consent."
        if "merge_if_exists" in fields
        else "New internal name.",
        "pinned": "Desired pin state.",
        "data_type": "Default type for Flow or declared global argument type.",
        "clear_default": "Clear a Text input or a Text or Number Flow default.",
        "default_value": "Literal default. Omit to preserve. Use JSON collections directly.",
        "sensitive": "Mark the variable as sensitive or explicitly remove the marking.",
        "optional": "Allow a global input to be omitted.",
        "external_name": "External name of a global argument.",
        "description": "Description of a global argument.",
    }.items():
        if key in fields:
            fields[key]["description"] = description

    named = "target_name" in fields
    common = {"group": text, "target_name": text, "variable_ref": null} if named else {}
    rules: list[dict[str, Any]] = []
    selectors = []

    for scope in ("local", "global"):
        owner = {"scope": {"const": scope}, "subflow": text if scope == "local" else null}
        required = ["scope", "group"] + (["target_name"] if named else [])

        if scope == "local":
            required.append("subflow")

        selectors.append({"properties": {**common, **owner}, "required": required})

    if named:
        selectors.append(
            {
                "required": ["variable_ref"],
                "properties": {
                    "variable_ref": text,
                    "scope": null,
                    "group": null,
                    "target_name": null,
                    "subflow": null,
                },
            }
        )

    rules.append({"oneOf": selectors})

    if "sensitive" in fields:
        for group in ("input", "output", "flow"):
            for scope in ("local", "global"):
                disabled: set[str] = set()

                if scope == "local" or group == "flow":
                    disabled.update(("external_name", "description", "optional"))

                if group == "output":
                    disabled.update(("default_value", "optional"))

                if scope == "local" and group != "flow":
                    disabled.update(("data_type", "default_value"))

                if disabled:
                    rules.append(
                        {
                            "if": {
                                "required": ["group", "scope"],
                                "properties": {
                                    "group": {"const": group},
                                    "scope": {"const": scope},
                                },
                            },
                            "then": {"properties": dict.fromkeys(sorted(disabled), null)},
                        }
                    )

        if named:
            rules.append(
                {
                    "anyOf": [
                        {"required": [k], "properties": {k: {"not": null}}}
                        for k in ("name", *Settings.model_fields)
                    ]
                    + [
                        {
                            "required": ["clear_default"],
                            "properties": {"clear_default": {"const": True}},
                        }
                    ]
                }
            )

            rules.append(
                {
                    "if": {
                        "required": ["merge_if_exists"],
                        "properties": {"merge_if_exists": {"const": True}},
                    },
                    "then": {"required": ["name"], "properties": {"name": text}},
                }
            )

            rules.append(
                {
                    "if": {
                        "required": ["clear_default"],
                        "properties": {"clear_default": {"const": True}},
                    },
                    "then": {
                        "properties": {
                            "default_value": null,
                            "data_type": {"enum": ["text", "number", None]},
                            "group": {"enum": ["input", "flow", None]},
                        },
                        "not": {
                            "required": ["group"],
                            "properties": {"group": {"const": "input"}},
                            "anyOf": [
                                {"properties": {"scope": {"const": "local"}}},
                                {
                                    "required": ["data_type"],
                                    "properties": {"data_type": {"const": "number"}},
                                },
                            ],
                        },
                    },
                }
            )

        for kind, value_type in (
            ("text", "string"),
            ("number", "number"),
            ("boolean", "boolean"),
            ("list", "array"),
            ("custom_object", "object"),
            ("datatable", "array"),
        ):
            test: dict[str, Any] = {"const": kind}
            needs_type = named or kind != "text"

            if not needs_type:
                test = {"enum": [kind, None]}

            rules.append(
                {
                    "if": {
                        "properties": {"data_type": test},
                        "required": ["data_type"] if needs_type else [],
                    },
                    "then": {"properties": {"default_value": {"type": [value_type, "null"]}}},
                }
            )

        rules.append(
            {
                "if": {
                    "required": ["data_type"],
                    "properties": {"data_type": {"enum": list(INSTANCES)}},
                },
                "then": {
                    "properties": {
                        "default_value": null,
                        "group": {"enum": ["input", "output", None]},
                    }
                },
            }
        )
        rules.append(
            {
                "if": {
                    "required": ["data_type"],
                    "properties": {"data_type": {"const": "datatable"}},
                },
                "then": {
                    "properties": {
                        "default_value": {
                            "items": {"type": "object", "additionalProperties": {"type": "string"}}
                        }
                    }
                },
            }
        )

    schema["allOf"] = rules


INSTANCES: Final[dict[str, str]] = {
    "browser": "Browser",
    "excel": "Excel",
    "word": "Word",
    "powerpoint": "PowerPoint",
    "outlook": "Outlook",
    "access": "Access",
    "terminal": "Terminal",
}
type DefaultValue = str | int | float | bool | list[JsonValue] | dict[str, JsonValue]


def accepts(kind: str, value: DefaultValue) -> bool:
    """Treat booleans, numbers and structured constants as distinct JSON types."""
    if kind == "datatable":
        return isinstance(value, list) and all(
            isinstance(row, dict) and all(isinstance(cell, str) for cell in row.values())
            for row in value
        )

    if kind == "number":
        return type(value) in (int, float)

    return type(value) is {"text": str, "boolean": bool, "list": list, "custom_object": dict}.get(
        kind
    )


class Settings(Contract):
    """Supply only configuration changes. Null preserves a setting."""

    @model_validator(mode="after")
    def type_matches(self) -> Self:
        """Defer to the current type only when editing without a new type."""
        if (
            self.default_value is not None
            and self.data_type
            and not accepts(self.data_type, self.default_value)
        ):
            raise ValueError("Incompatible default type")

        return self

    data_type: (
        Literal[
            "text",
            "number",
            "boolean",
            "list",
            "custom_object",
            "datatable",
            "browser",
            "excel",
            "word",
            "powerpoint",
            "outlook",
            "access",
            "terminal",
        ]
        | None
    ) = None
    default_value: DefaultValue | None = Field(None, repr=False)
    external_name: Name | None = Field(None, repr=False)
    description: str | None = Field(None, max_length=4096, repr=False)
    sensitive: bool | None = None
    optional: bool | None = None

    def compatible_fields(self, scope: Scope, group: Group) -> bool:
        """Check the resolved native form before opening it."""
        if group == "flow" and self.data_type in INSTANCES:
            return False

        if scope == "local" or group == "flow":
            if any(v is not None for v in (self.external_name, self.description, self.optional)):
                return False

        if group == "output" and (self.optional is not None or self.default_value is not None):
            return False

        if scope == "local" and group != "flow":
            return self.data_type is None and self.default_value is None

        return True


class CreateVariable(Bound, Settings):
    """Create an input or output in the draft. Local arguments require subflow."""

    model_config = ConfigDict(json_schema_extra=_variable_schema)

    scope: Scope
    group: Literal["input", "output"]
    subflow: Name | None = None
    name: Name

    @model_validator(mode="after")
    def owner(self) -> Self:
        """Require a unique owner and the matching form fields."""
        if (self.scope == "local") != bool(self.subflow) or not self.compatible_fields(
            self.scope, self.group
        ):
            raise ValueError("Incompatible variable configuration")

        if self.default_value is not None and not accepts(
            self.data_type or "text", self.default_value
        ):
            raise ValueError("Invalid default type")

        return self


class VariableTarget(Bound):
    """Use a current reference or an exact target_name, group and scope."""

    model_config = ConfigDict(json_schema_extra=_variable_schema)

    variable_ref: Token | None = None
    target_name: Name | None = None
    scope: Scope | None = None
    group: Group | None = None
    subflow: Name | None = None

    @model_validator(mode="after")
    def address(self) -> Self:
        """Prevent mixed selectors."""
        if self.variable_ref:
            if any((self.target_name, self.scope, self.group, self.subflow)):
                raise ValueError("Mixed variable address")

        elif not (self.target_name and self.group and self.scope) or (
            self.scope == "local"
        ) != bool(self.subflow):
            raise ValueError("Incomplete variable address")

        return self


class EditVariable(VariableTarget, Settings):
    """Edit a variable in the draft. Supply name to rename. Merging requires explicit consent."""

    name: Name | None = None
    clear_default: bool | None = False
    merge_if_exists: bool = Field(
        False,
        strict=True,
        description=(
            "Allow a native merge during rename. Requires name. "
            "Properties and sensitivity can be lost."
        ),
    )

    def compatible_fields(self, scope: Scope, group: Group) -> bool:
        """Limit removal to editors with a writable scalar default."""
        if self.clear_default and not (
            group == "flow"
            or (scope == "global" and group == "input" and self.data_type != "number")
        ):
            return False

        return super().compatible_fields(scope, group)

    @model_validator(mode="after")
    def patch(self) -> Self:
        """Resolve conditional fields again for opaque references."""
        if self.merge_if_exists and not self.name:
            raise ValueError("Merging requires a name")

        if self.scope and self.group and not self.compatible_fields(self.scope, self.group):
            raise ValueError("Incompatible setting")

        if self.clear_default:
            if self.default_value is not None or self.data_type not in (None, "text", "number"):
                raise ValueError("Incompatible default removal")

        elif not self.name and all(getattr(self, key) is None for key in Settings.model_fields):
            raise ValueError("Missing change")

        return self


class DeleteVariable(VariableTarget):
    """Delete one argument after exact confirmation. May break references."""

    group: Literal["input", "output"] | None = None


class PinVariable(VariableTarget):
    """Set the desired pin state of one variable."""

    pinned: bool


class ResetVariable(VariableTarget):
    """Reset a Flow variable when the native command is enabled."""

    group: Literal["flow"] | None = None


class ClearValues(Bound):
    """Clear current Designer variable values while preserving defaults."""


VariableCommand = (
    CreateVariable | EditVariable | DeleteVariable | PinVariable | ResetVariable | ClearValues
)


TOOLS: Final[dict[str, type[Bound]]] = {
    "desktop_variable_create": CreateVariable,
    "desktop_variable_edit": EditVariable,
    "desktop_variable_delete": DeleteVariable,
    "desktop_variable_set_pinned": PinVariable,
    "desktop_variable_reset": ResetVariable,
    "desktop_variable_clear_values": ClearValues,
    "desktop_action_panel_search": Panel,
    "desktop_action_set_favorite": Favorite,
    "desktop_ui_element_list": Elements,
    "desktop_ui_element_find_usages": ElementUsages,
    "desktop_ui_element_rename": RenameElement,
    "desktop_ui_element_delete": DeleteElement,
    "desktop_subflow_create": Create,
    "desktop_subflow_edit": Edit,
    "desktop_subflow_find_usages": SubflowUsages,
    "desktop_subflow_copy": Copy,
    "desktop_subflow_paste": Paste,
    "desktop_subflow_move": Move,
    "desktop_subflow_sort": Sort,
    "desktop_subflow_delete": Delete,
    "desktop_subflow_close": Close,
}

Usage = ElementUsages | SubflowUsages
Browse = Panel | Elements
Mutation = (
    VariableCommand
    | Favorite
    | DeleteElement
    | RenameElement
    | Create
    | Edit
    | Copy
    | Paste
    | Move
    | Sort
    | Delete
    | Close
)
Request = Browse | Usage | Mutation


class Entry(Contract):
    """One contextual native row. Path excludes the row itself."""

    name: Name
    path: list[str]
    kind: Literal["category", "action", "group", "element"]
    automation_id: str | None = None
    catalog_id: str | None = None
    technology: Literal["desktop", "web"] | None = None
    role: Literal["computer", "window", "page"] | None = None
    available: bool | None = None
    favorite: bool | None = None
    action_ref: Token | None = None
    category_ref: Token | None = None
    element_ref: Token | None = None


class Receipt(Contract):
    """Private clipboard generation, owner and original subflow."""

    generation: int
    owner: int
    name: Name

    @property
    def paste_name(self) -> str:
        """Return the only generated name verified for an unambiguous paste."""
        return self.name + WORKSPACE["copy_suffix"]


def remaining(names: list[str], target: str, scope: CloseScope) -> list[str]:
    """Derive expected survivors from the observed tab strip."""
    index = names.index(target)

    match scope:
        case "current":
            return names[:index] + names[index + 1 :]

        case "others":
            return [target]

        case "left":
            return names[index:]

        case "right":
            return names[: index + 1]

        case "all":
            return []
