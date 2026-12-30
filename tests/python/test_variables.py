"""Exercise scoped variable management and Classic calls without a Designer."""

from jsonschema import Draft202012Validator

from power_automate_mcp import authoring
from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()


def test_call() -> None:
    """Track named bindings in native order and preserve distinct scope identities."""
    call = {
        "action": "run_subflow",
        "subflow": "Compute",
        "inputs": {"Price": {"var": "Cost"}, "Qty": 3},
        "outputs": {"Total": "Result", "Extra": "Other"},
    }
    Draft202012Validator(authoring.Call.model_json_schema()).validate(call)
    result = serialize(CATALOG, {"actions": call})
    assert result.robin == "CALL Compute Price: Cost Qty: 3 Total=> Result Extra=> Other"
    assert result.dependencies.used == ["Cost"]
    assert result.dependencies.produced == ["Result", "Other"]

    expression = {"action": "set", "variable": "Cost", "value": {"expr": "global.Cost + Cost"}}
    result = serialize(
        CATALOG,
        {
            "actions": [expression, call],
            "context": {
                "complete": True,
                "variables": ["global.Cost", "Cost"],
                "subflows": ["Compute"],
            },
        },
    )
    assert result.dependencies.variables == ["GLOBAL.Cost", "Cost"]
    assert result.robin and result.robin.startswith("SET Cost TO GLOBAL.Cost + Cost")

    for bad in ({"Qty": 1, "qty": 2}, {"Invalid:": 1}, {"Bad": {"expr": "X%"}}):
        invalid = serialize(CATALOG, {"actions": call | {"inputs": bad}})
        assert invalid.status == "invalid" and invalid.robin is None


def test_forwarded_arguments() -> None:
    """Only read caller values and write mapped destinations."""
    call = {"action": "run_subflow", "subflow": "Forward"}
    first = call | {"inputs": {"Payload": {"expr": "GLOBAL.X + X"}}, "outputs": {"Answer": "Y"}}
    second = call | {"inputs": {"Payload": {"var": "Y"}}}
    context = {"complete": True, "variables": ["GLOBAL.X", "X"], "subflows": ["Forward"]}
    result = serialize(CATALOG, {"actions": [first, second], "context": context})
    assert result.status == "complete"
    assert result.dependencies.produced == ["Y"]
    assert result.dependencies.used == ["GLOBAL.X", "X", "Y"]

    for field in ("inputs", "outputs"):
        result = serialize(CATALOG, {"actions": call | {field: {"Payload": None}}})
        assert result.diagnostics[0].path == f"/actions/{field}/Payload"
