"""Resolve an authoring request against one reviewed catalog variant."""

from collections.abc import Callable
from dataclasses import dataclass

from . import authoring as a
from .composition import Invalid
from .emission import Emission
from .models import ActionDefinition, ActionVariant

_COMPOUND_KINDS: dict[type[object], str] = {
    a.ImageReferences: "image_list",
    a.DotNetParameters: "dotnet_parameters",
    a.TableLiteral: "table_literal",
    a.TableRow: "table_row",
    a.TableFilters: "table_filter_rules",
    a.TableJoin: "table_join_rules",
}


@dataclass(frozen=True)
class Resolved:
    """Keep selected fields and order separate from rendering."""

    definition: ActionDefinition
    variant: ActionVariant
    policy: Emission
    inputs: dict[str, a.Argument]


type Lookup = Callable[[str], tuple[ActionDefinition, dict[str, Emission]] | None]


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

        if field.kind in ("desktop_element", "web_element"):
            if not isinstance(value, a.ElementReference | a.Variable | a.Expression):
                raise Invalid(
                    "INVALID_TYPE", base + "/" + key, "Supply element_ref, var or a control access."
                )

            continue

        if _COMPOUND_KINDS.get(type(value)) == field.kind:
            continue

        if field.kind == "image_list":
            raise Invalid("INVALID_TYPE", base + "/" + key, "Supply image_refs.")

        # Resolve reference and editor capabilities only for active native inputs.
        if (
            isinstance(value, a.Variable | a.Expression | list)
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

        if not definition.available(key, variant, values, partial=False):
            if key in node.parameters:
                raise Invalid("INACTIVE_PARAMETER", location, "Check the enabling argument.")

            values.pop(key, None)
            continue

        if key not in values and key in policy.defaults:
            values[key] = policy.defaults[key]

        if key not in values:
            if key in policy.optional:
                continue

            raise Invalid("MISSING_PARAMETER", location, "Supply the required parameter.")

        value = values[key]

        if key not in policy.editors and (
            isinstance(value, list)
            or (isinstance(value, a.Expression) and not policy.access_only(definition, key))
        ):
            raise Invalid("INVALID_TYPE", location, "Choose an input listed for this variant.")

        if isinstance(value, a.Variable) and key not in policy.references:
            raise Invalid("INVALID_REFERENCE", location, "Use a literal at this position.")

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
