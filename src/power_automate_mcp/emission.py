"""Link reviewed emission capabilities to descriptive catalog records."""

import re
from typing import Self

from pydantic import Field

from .models import ActionDefinition, Contract, Key, Values

_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_QUALIFIED = re.compile(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)+", re.ASCII)


class Emission(Contract):
    """Enable a single variant and declare only facts missing from its description."""

    order: list[Key] | None = None
    optional: list[Key] = Field(default_factory=list)
    references: list[Key] = Field(default_factory=list)
    enums: dict[Key, dict[Key, str]] = Field(default_factory=dict)
    defaults: Values = Field(default_factory=dict)
    fixed: Values = Field(default_factory=dict)

    def checked(self, definition: ActionDefinition, key: str) -> Self:
        """Reject unsafe names, inconsistent bindings and unsupported policy references."""
        variant = definition.variants[key]
        fields = definition.parameters
        order = variant.parameter_order if self.order is None else self.order
        names = [fields[k].native_name for k in order]
        names.extend(definition.outputs[k].native_name for k in variant.outputs)

        if (
            sorted(order) != sorted(variant.parameter_order)
            or not _QUALIFIED.fullmatch(variant.signature)
            or any(not name or not _TOKEN.fullmatch(name) for name in names)
            or len(names) != len(set(names))
        ):
            raise ValueError("Invalid emission bindings")

        if not set(self.optional + self.references) <= set(order):
            raise ValueError("Unknown emission field")

        if any(fields[k].kind != "text" for k in self.references):
            raise ValueError("Expected a text argument")

        if self.enums.keys() != {k for k in order if fields[k].kind == "enum"}:
            raise ValueError("Missing enum bindings")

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
