"""Link reviewed emission capabilities to descriptive catalog records."""

import re
from typing import Literal, Self

from pydantic import Field

from .models import ActionDefinition, Contract, Key, Values

_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_QUALIFIED = re.compile(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)+", re.ASCII)


class WarningPolicy(Contract):
    """Supply a stable code and a static message for a reviewed compatibility risk."""

    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$", max_length=128)
    message: str = Field(min_length=1, max_length=512)


class InclusiveRange(Contract):
    """Relate integer endpoints and an optional count of distinct draws."""

    lower: Key
    upper: Key
    count: Key | None = None
    allow_duplicates: Key | None = None

    def check(self, definition: ActionDefinition, order: list[str]) -> None:
        """Require active integer fields and a paired Boolean switch."""
        integers = [self.lower, self.upper]

        if (self.count is None) != (self.allow_duplicates is None):
            raise ValueError("Incomplete draw policy")

        if self.count is not None:
            integers.append(self.count)

        if len(set(integers)) != len(integers) or any(
            k not in order or definition.parameters[k].kind != "integer" for k in integers
        ):
            raise ValueError("Invalid interval fields")

        switch = self.allow_duplicates

        if switch is not None and (
            switch not in order or definition.parameters[switch].kind != "boolean"
        ):
            raise ValueError("Invalid duplicate switch")


type Editor = Literal["text", "multiline", "imports", "source", "sql", "required_text", "nonblank"]


class HttpBody(Contract):
    """Identify a body whose compatibility depends on a selectable verb."""

    method: Key
    body: Key


class Emission(Contract):
    """Enable a single variant and declare only facts missing from its description."""

    editors: dict[Key, Editor] = Field(default_factory=dict)
    wait: bool = False
    terminal: bool = False
    http_body: HttpBody | None = None
    order: list[Key] | None = None
    optional: list[Key] = Field(default_factory=list)
    allow_empty: list[Key] = Field(default_factory=list)
    optional_outputs: list[Key] = Field(default_factory=list)
    modifies: list[Key] = Field(default_factory=list)
    interval: InclusiveRange | None = None
    minimum: dict[Key, int] = Field(default_factory=dict)
    references: list[Key] = Field(default_factory=list)
    compatibility_warning: WarningPolicy | None = None
    supplementary_unicode: dict[Key, WarningPolicy] = Field(default_factory=dict)
    enums: dict[Key, dict[Key, str]] = Field(default_factory=dict)
    option_prefixes: dict[Key, str] = Field(default_factory=dict)
    defaults: Values = Field(default_factory=dict)
    fixed: Values = Field(default_factory=dict)

    def access_only(self, definition: ActionDefinition, key: str) -> bool:
        """Allow a property or indexed read in a scalar input without a text editor."""
        return (
            key in self.references
            and key not in self.editors
            and key not in self.modifies
            and definition.parameters[key].kind
            in (
                "text",
                "value",
                "integer",
                "column_selector",
                "excel_column",
                "excel_row",
                "mail_messages",
                "desktop_element",
                "web_element",
            )
        )

    def checked(self, definition: ActionDefinition, key: str) -> Self:
        """Reject unsafe names, inconsistent bindings and unsupported policy references."""
        variant = definition.variants[key]
        fields = definition.parameters
        order = variant.parameter_order if self.order is None else self.order
        # Dynamic parameter rows have no single native argument name.
        names = [
            fields[k].native_name
            for k in order
            if fields[k].kind not in ("dotnet_parameters", "flow_inputs")
        ]
        names.extend(definition.outputs[k].native_name for k in variant.outputs)

        if (
            sorted(order) != sorted(variant.parameter_order)
            or not _QUALIFIED.fullmatch(variant.signature)
            or any(not name or not _TOKEN.fullmatch(name) for name in names)
            or len(names) != len(set(names))
        ):
            raise ValueError("Invalid emission bindings")

        for field, profile in self.editors.items():
            if (
                field not in order
                or field in self.modifies
                or field in self.fixed
                or fields[field].kind not in ("text", "file", "folder", "value")
                or (
                    profile != "text"
                    and fields[field].kind != "text"
                    and not (profile == "multiline" and fields[field].kind == "value")
                )
            ):
                raise ValueError("Invalid text editor binding")

        if self.http_body is not None and (
            self.http_body.body not in self.editors
            or self.http_body.method not in order
            or "get" not in fields[self.http_body.method].options
        ):
            raise ValueError("Invalid HTTP body binding")

        if self.interval:
            self.interval.check(definition, order)

        referenced_fields = set(self.references).union(self.supplementary_unicode)

        if not referenced_fields.union(self.optional) <= set(order):
            raise ValueError("Unknown emission field")

        if any(key not in order or not fields[key].accepts("") for key in self.allow_empty):
            raise ValueError("Invalid empty text field")

        if not set(self.optional_outputs) <= set(variant.outputs):
            raise ValueError("Unknown optional output")

        for field in order:
            if (
                fields[field].kind
                in (
                    "list",
                    "variable",
                    "browser_instance",
                    "sql_connection",
                    "excel_instance",
                    "word_instance",
                    "ftp_connection",
                    "cmd_session",
                    "terminal_session",
                    "ocr_engine",
                    "mail_messages",
                    "custom_object",
                    "datetime",
                    "binary",
                    "xml_document",
                    "xml_node",
                    "data_table",
                )
                and field not in self.references
            ):
                raise ValueError("Missing reference policy")

        if any(fields[k].kind in ("boolean", "enum") for k in self.references):
            raise ValueError("Invalid reference field")

        if any(
            k not in self.references
            or k in self.optional
            or fields[k].kind not in ("data_table", "list", "variable", "xml_node", "xml_document")
            for k in self.modifies
        ):
            raise ValueError("Invalid mutation target")

        if any(
            k not in order or fields[k].kind not in ("integer", "number", "column_selector")
            for k in self.minimum
        ):
            raise ValueError("Invalid numeric bound")

        if any(fields[k].kind != "text" for k in self.supplementary_unicode):
            raise ValueError("Expected a text argument")

        if self.enums.keys() & self.option_prefixes.keys():
            raise ValueError("Duplicate enum policy")

        if self.enums.keys() | self.option_prefixes.keys() != {
            k for k in order if fields[k].kind == "enum"
        }:
            raise ValueError("Missing enum bindings")

        for field, prefix in self.option_prefixes.items():
            if not _QUALIFIED.fullmatch(prefix) or any(
                not _TOKEN.fullmatch(option) for option in fields[field].options.values()
            ):
                raise ValueError("Invalid native enum component")

        for field, options in self.enums.items():
            if not options or options.keys() - fields[field].options.keys():
                raise ValueError("Unknown emission option")

            if any(not _QUALIFIED.fullmatch(token) for token in options.values()):
                raise ValueError("Invalid native enum")

        for mapping in (self.defaults, self.fixed):
            for field, value in mapping.items():
                if field not in order or not fields[field].accepts(value):
                    raise ValueError("Invalid emission value")

        return self.model_copy(deep=True)
