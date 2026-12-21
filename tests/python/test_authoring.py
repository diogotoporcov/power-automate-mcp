"""Exercise catalog variants, loop ownership and branch scope."""

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp import authoring
from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
SCHEMA = Draft202012Validator(authoring.Request.model_json_schema())
SET = {"action": "set", "variable": "X", "value": -1.5}


@pytest.mark.parametrize(
    "value",
    [
        -2147483649,
        -2147483649.0,
        -2147483648,
        -2147483648.0,
        2147483647,
        2147483647.0,
        2147483648,
        2147483648.0,
        1,
        1.0,
        -1.0,
        0.0,
        -0.0,
        0.5,
        -0.25,
        1e2,
        True,
        "007",
    ],
)
def test_numeric_schema(value: object) -> None:
    """A mathematically integral JSON number must respect the signed integer bounds."""
    raw = {"actions": SET | {"value": value}}
    accepted = SCHEMA.is_valid(raw)
    result = serialize(CATALOG, raw)
    assert (result.status == "complete") == accepted

    if not accepted:
        with pytest.raises(ValueError):
            authoring.Request.model_validate(raw)


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan"), 1e-7])
def test_non_fixed_number(value: float) -> None:
    """Reject nonfinite and exponential Robin literals."""
    assert serialize(CATALOG, {"actions": SET | {"value": value}}).status == "invalid"
