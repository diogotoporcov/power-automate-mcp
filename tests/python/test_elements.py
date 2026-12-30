"""Exercise native control operands and lossless Designer repository transport."""

import base64
import json
import struct
import zlib
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp import authoring, editing, robin, server
from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.repository import MARKER, split
from power_automate_mcp.serialization import compile_program, serialize

CATALOG = load_catalog()


def _png(width: int = 1) -> str:
    def chunk(name: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
        )

    header = struct.pack(">IIBBBBB", width, 1, 8, 2, 0, 0, 0)
    raw = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(4)))
        + chunk(b"IEND", b"")
    )
    return base64.b64encode(raw).decode()


def test_reference_and_literal_boundaries() -> None:
    """Separate real dependencies from literals and comments."""
    source = _document()
    assert not robin.body_matches(source.replace("Submit", "Unknown", 1), 1)
    assert not robin.body_matches(source + "\nWAIT 1", 1)
    body, payload = source.split(MARKER)
    assert not robin.body_matches(body, 1)
    envelope = json.loads(payload)
    images = envelope["ImageRepositorySymbol"]
    images["Repository"] = json.dumps({"Folders": [], "Images": [{}], "Version": 1})
    assert not robin.body_matches(body + MARKER + "\n" + json.dumps(envelope), 1)
    assert robin.body_matches("SET Text TO $'''" + "\n" + MARKER + "\n'''", 1)
    assert (
        serialize(CATALOG, {"actions": {"action": "comment", "text": MARKER[2:]}}).status
        == "invalid"
    )


def test_mixed_image_dependency_identity() -> None:
    """Match every real image path and preserve changes in pixel and record data."""
    body, repository = _document().split(MARKER)
    envelope = json.loads(repository)
    record = {"Id": "opaque", "Name": "Icon", "Screenshot": _png(), "ScreenshotPath": "local.png"}
    operand = {"image_refs": ["imgrepo['Icon']"]}
    move = {"action": "mouse_and_keyboard.move_mouse_to_image", "parameters": {"images": operand}}

    payload: dict[str, Any] = {"actions": [move, move]}
    batch = editing.Batch(session_id="S", subflow="Main", placement="end", **payload)
    result = compile_program(CATALOG, batch)

    assert result == serialize(CATALOG, payload)
    assert result.robin and MARKER not in result.robin
    assert result.robin.count("imgrepo['Icon']") == 2
    source = (
        result.robin
        + "\nWAIT (UIAutomation.WaitForImage.ToAppearOnScreen Images: [imgrepo['Icon']])\n"
    )

    def document() -> str:
        envelope["ImageRepositorySymbol"]["Repository"] = json.dumps(
            {"Images": [record], "Folders": [], "Version": 1}
        )
        return source + body + MARKER + "\n" + json.dumps(envelope)

    _, expected = split(document())
    assert set(expected.images) == {"Icon"}
    with pytest.raises(ValueError):
        split(document().replace("imgrepo['Icon']", "imgrepo['Other']"))
    record["ScreenshotPath"] = "changed.png"
    with pytest.raises(ValueError):
        expected.include(split(document())[1])
    record["Screenshot"] = "not-an-image"
    with pytest.raises(ValueError):
        split(document())


def _document() -> str:
    selector = {"Elements": [], "IsCustom": True, "CustomSelector": "#submit"}
    leaf = {"Name": "Submit", "Selectors": [selector], "InstanceId": "control"}
    screen = {"Name": "Page", "Selectors": [selector], "Controls": [leaf]}
    symbol = {
        "Name": "appmask",
        "ImportMetadata": {"Type": "Local", "DesktopType": "local"},
        "Repository": json.dumps({"Screens": [screen], "Version": 1}),
    }
    envelope = {
        "ControlRepositorySymbols": [symbol],
        "ImageRepositorySymbol": {
            "Name": "imgrepo",
            "Repository": json.dumps({"Images": [], "Folders": [], "Version": 1}),
        },
    }
    return (
        "WebAutomation.GetWebControl Control: appmask['Page']['Submit'] WebControl=> Target\n"
        + MARKER
        + "\n"
        + json.dumps(envelope)
    )


def _click(element: object) -> dict[str, Any]:
    return {
        "action": "web_automation.click",
        "parameters": {"browser": {"var": "Browser"}, "element": element},
    }


def test_batch_and_portable_share_operand_rules() -> None:
    """Keep the operand intact across a complete program and count only real reads."""
    ref = r"appmask['Web Page \'Login\'']['A \\ B 10% %Role% " + "\u00e7" + "']"
    actions = [_click({"element_ref": ref}), _click({"var": "Target"}), _click({"var": "Target"})]
    payload: dict[str, Any] = {
        "actions": actions,
        "context": {"complete": True, "variables": ["Browser", "Target"]},
    }
    batch = editing.Batch(session_id="S", subflow="Main", placement="end", **payload)
    result = serialize(CATALOG, payload)
    assert result == compile_program(CATALOG, batch)
    assert result.robin and result.robin.count(ref) == 1
    assert result.robin.count("Control: Target ") == 2 and MARKER not in result.robin
    assert result.dependencies and result.dependencies.variables == ["Browser", "Target"]
    assert result.logical_count == 3
    assert (
        serialize(
            CATALOG, {"actions": actions, "context": {"complete": True, "variables": ["Browser"]}}
        ).status
        == "invalid"
    )


@pytest.mark.parametrize(
    "operand",
    [
        "session-token",
        "appmask['A'",
        "appmask['A'] # extra",
        "appmask['A']\nSET V TO 1",
        "appmask['A'] Extra: Other",
        "appmask['A']\n",
        "appmask['A']['']",
        "appmask['A'] " + MARKER,
        "appmask['A'] other['B']",
        "appmask['A']" + ("x" * 32768),
    ],
)
def test_single_operand_boundary(operand: str) -> None:
    """Reject extra syntax in both the portable schema and compiler."""
    request = {"actions": _click({"element_ref": operand})}
    assert not Draft202012Validator(authoring.Request.model_json_schema()).is_valid(request)
    result = serialize(CATALOG, request)
    assert result.status == "invalid" and result.robin is None
    assert result.diagnostics[0].path.endswith("/parameters/element/element_ref")
    assert operand not in result.model_dump_json()


def test_control_argument_is_scoped() -> None:
    """Keep native controls separate from browser instances and scalar expressions."""
    ref = {"element_ref": "Local_1['A']['B']['C']"}
    assert serialize(CATALOG, {"actions": _click(ref)}).status == "complete"
    for value in ["Submit", {"expr": "Target"}, {"var": "Not Valid"}, {"var": "X", **ref}]:
        assert serialize(CATALOG, {"actions": _click(value)}).status == "invalid"

    node = _click({"var": "Target"})
    node["parameters"]["browser"] = ref
    assert serialize(CATALOG, {"actions": node}).status == "invalid"


def test_insert_contract() -> None:
    """Advertise exclusive modes and restrict control management to the established tools."""
    tools = {tool.name: tool for tool in server._tools()}
    assert {
        k.removeprefix("desktop_ui_element_") for k in tools if k.startswith("desktop_ui_element_")
    } == {"list", "find_usages", "rename", "delete"}
    schema = Draft202012Validator(tools["desktop_action_insert"].input_schema)
    common = {"session_id": "S", "subflow": "Main", "placement": "end"}
    action = _click({"var": "Target"})
    valid: list[dict[str, Any]] = [
        {"robin": "SET A TO 1"},
        {"actions": action},
        {"actions": [action], "separator": "lf"},
    ]
    for args in valid:
        assert schema.is_valid({**common, **args})

    invalid: list[dict[str, Any]] = [
        {},
        {"actions": action, "robin": "SET A TO 1"},
        {"robin": "X", "context": {}},
        {"actions": action, "elements": {}},
        {"robin": "X", "element_ref": "E"},
    ]
    for args in invalid:
        assert not schema.is_valid({**common, **args})


def test_native_definition_integrity() -> None:
    """Ignore regenerated IDs while detecting selector changes and mismatched leaves."""
    source = _document()
    body, repo = split(source)
    assert robin.body_matches(source, 1)
    assert robin.actions(source) == robin.actions(body)
    repo.include(split(source.replace("control", "another"))[1])
    with pytest.raises(ValueError):
        repo.include(split(source.replace("#submit", "#different"))[1])
    with pytest.raises(ValueError):
        split(source.replace("['Submit']", "['Other']"))


def test_control_variables_across_native_occurrences() -> None:
    """Reuse typed controls, including waits, text field operands and read outputs."""
    desktop = {"element": {"var": "ButtonControl"}}
    web = {"browser": {"var": "Browser"}, "element": {"var": "LinkControl"}}
    program = [
        {"action": "wait_ui_automation.wait_for_window_content", "parameters": desktop},
        {
            "action": "ui_automation.get_element_details",
            "parameters": desktop,
            "outputs": {"text": "Caption"},
        },
        {
            "action": "ui_automation.populate_text_field",
            "parameters": {"element": {"var": "FieldControl"}, "text": {"var": "Caption"}},
        },
        {"action": "ui_automation.click", "parameters": desktop},
        {"action": "wait_web_automation.wait_for_web_page_content", "parameters": web},
        {
            "action": "web_automation.get_details_of_element",
            "parameters": web,
            "outputs": {"text": "LinkCaption"},
        },
        {
            "action": "web_automation.populate_text_field",
            "parameters": {
                **web,
                "element": {"var": "InputControl"},
                "text": {"var": "LinkCaption"},
            },
        },
        {"action": "web_automation.click", "parameters": web},
    ]
    result = serialize(CATALOG, {"actions": program})
    assert result.robin and len(robin.actions(result.robin)) == 8
    assert result.dependencies and result.dependencies.produced == ["Caption", "LinkCaption"]
    assert result.dependencies.unresolved_variables == [
        "ButtonControl",
        "FieldControl",
        "Browser",
        "LinkControl",
        "InputControl",
    ]
    assert result.robin.count("Element: ButtonControl") == 3
    assert result.robin.count("Control: LinkControl") == 3
    assert "TextField: FieldControl Text: Caption" in result.robin
    assert "Control: InputControl Text: LinkCaption" in result.robin


def test_send_keys_batch_and_repository() -> None:
    """Use one existing element for a direct send and a reusable control binding."""
    ref = "appmask['Page']['Submit']"
    element = {"element_ref": ref}
    get = {
        "action": "ui_automation.get_ui_control",
        "parameters": {"element": element},
        "outputs": {"ui_control": "Target"},
    }

    def send(control: dict[str, str]) -> dict[str, Any]:
        return {
            "action": "mouse_and_keyboard.send_keys",
            "parameters": {
                "variant": "focus_and_send_keys_by_control",
                "control": control,
                "text_to_send": "%Name%{Enter}",
            },
        }

    actions = [get, send(element), send({"var": "Target"}), send({"var": "GLOBAL.Target"})]
    payload: dict[str, Any] = {
        "actions": actions,
        "context": {"complete": True, "variables": ["GLOBAL.Target"]},
    }
    batch = editing.Batch(session_id="S", subflow="Main", placement="end", **payload)
    result = compile_program(CATALOG, batch)

    assert result == serialize(CATALOG, payload)
    assert result.dependencies.produced == ["Target"]
    assert result.dependencies.used == ["Target", "GLOBAL.Target"]
    assert result.robin and result.robin.count(ref) == 2 and MARKER not in result.robin
    assert result.robin.count("%%Name%%{Enter}") == 3

    _, envelope = _document().split(MARKER)
    _, repository = split(result.robin + "\n" + MARKER + envelope)
    assert len(repository.controls) == 1
    split(_document())[1].include(repository)

    with pytest.raises(ValueError):
        split(result.robin.replace(ref, "appmask['Page']['Other']") + "\n" + MARKER + envelope)
