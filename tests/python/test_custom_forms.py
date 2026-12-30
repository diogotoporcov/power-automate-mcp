"""Verify the assertion editor profile."""

from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()


def test_nonblank_assertion() -> None:
    """Apply the nonblank rule only to the assertion expression."""
    for value in ("   ", [" ", "  "], "\n "):
        node = {"action": "testing.assert", "parameters": {"assert_expression": value}}
        result = serialize(CATALOG, {"actions": node})
        assert result.robin is None
        assert result.diagnostics[0].path == "/actions/parameters/assert_expression"

    fields = {"assert_expression": " valid text ", "assertion_message": "  "}
    accepted = {"action": "testing.assert", "parameters": fields}
    assert serialize(CATALOG, {"actions": accepted}).status == "complete"
