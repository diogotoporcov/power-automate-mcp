"""Exercise native operand boundaries, shared compilation and variant selection."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp import authoring, editing
from power_automate_mcp.catalog import QueryError, load_catalog
from power_automate_mcp.models import Describe, Search
from power_automate_mcp.serialization import compile_program, serialize

CATALOG = load_catalog()
BROWSER = {"var": "Browser"}
TARGET = {"var": "Target"}
WEB = {"browser": BROWSER, "element": TARGET}


def test_discovery_and_control_types() -> None:
    """Distinguish instance and control outputs from text and management tokens."""
    for category, count in (("UI automation", 36), ("Browser automation", 23)):
        assert CATALOG.search(Search(query=category)).total == count

    assert "WebAutomation.ExtractData" not in CATALOG.native_identities()
    for action, key, kind in (
        ("ui_automation.get_ui_control", "ui_control", "desktop_element"),
        ("web_automation.get_web_control", "web_control", "web_element"),
        ("ui_automation.get_window", "window_instance", "window_instance"),
        ("web_automation.launch_edge", "browser", "browser_instance"),
        ("ui_automation.extract_data_from_table", "extracted_data", "data_table"),
    ):
        description = CATALOG.describe(Describe(action=action))
        assert description.outputs[key].data_type == kind


def test_batch_can_rebind_a_control() -> None:
    """The repository symbol never becomes a read of a user variable."""
    actions: list[dict[str, Any]] = []
    for name in ("Start", "Continue"):
        ref = r"appmask['Page']['Button \'" + name + r"\' 10%']"
        actions.extend(
            [
                {
                    "action": "web_automation.get_web_control",
                    "parameters": {"element": {"element_ref": ref}},
                    "outputs": {"web_control": "Target"},
                },
                {"action": "web_automation.press_button", "parameters": WEB},
            ]
        )

    doc: dict[str, Any] = {
        "actions": actions,
        "context": {"complete": True, "variables": ["Browser"]},
    }
    result = serialize(CATALOG, doc)
    request = editing.Batch(session_id="S", subflow="Main", placement="end", **doc)
    assert result == compile_program(CATALOG, request)
    assert result.robin and result.robin.count("WebControl=> Target") == 2
    assert result.robin.count("Control: Target ") == 2
    assert result.dependencies and result.dependencies.unresolved_variables == []
    assert "appmask" not in result.dependencies.variables
    assert "Target" in result.dependencies.produced


def test_dropdown_uses_distinct_native_editors() -> None:
    """Preserve the native spelling and direct numeric read for index selection."""
    actions = [
        {
            "action": "web_automation.set_drop_down_list_value",
            "parameters": WEB
            | {"operation": "select_options_by_name", "option_names": [{"expr": "StartDate.Year"}]},
        },
        {
            "action": "web_automation.set_drop_down_list_value",
            "parameters": WEB
            | {
                "operation": "select_options_by_index",
                "option_indices": {"expr": "StartDate.Month"},
            },
        },
    ]
    result = serialize(CATALOG, {"actions": actions})
    assert result.robin and "OptionNames: $'''%StartDate.Year%'''" in result.robin
    assert "OptionsIndeces: StartDate.Month" in result.robin
    assert result.dependencies and result.dependencies.variables == [
        "Browser",
        "Target",
        "StartDate",
    ]


def test_timed_desktop_action() -> None:
    """Use the native action timeout independently of a WAIT statement."""
    params = {"element": TARGET, "simulate": True, "use_timeout": True}
    node = {"action": "ui_automation.click", "parameters": params}
    result = serialize(CATALOG, {"actions": node})
    assert result.robin == (
        "UIAutomation.Click.SimulateClickWithTimeout Element: Target Timeout: 60"
    )

    invalid = node | {"parameters": params | {"use_timeout": False, "timeout": 5}}
    assert serialize(CATALOG, {"actions": invalid}).status == "invalid"


def test_wait_in_negative_branch() -> None:
    """Use the native negative predicate and keep the timeout outside its operand list."""
    wait = {
        "action": "wait_web_automation.wait_for_web_page_content",
        "parameters": WEB,
        "timeout_seconds": {"var": "Limit"},
    }
    branch = {
        "action": "if_web_automation.if_web_page_contains",
        "parameters": WEB | {"contains_mode": "does_not_contain_element"},
        "then": [wait],
        "else": [{"action": "wait", "seconds": 1}],
    }
    result = serialize(CATALOG, {"actions": branch, "separator": "lf"})
    assert result.robin == (
        "IF (WebAutomation.IfWebPageContains.WebPageDoesNotContainElement "
        "BrowserInstance: Browser Control: Target) THEN\n"
        "    WAIT (WebAutomation.WaitForWebPageContent.WebPageToContainElement "
        "BrowserInstance: Browser Control: Target) FOR Limit\n"
        "ELSE\n    WAIT 1\nEND"
    )
    assert result.dependencies and "Limit" in result.dependencies.variables

    schema = Draft202012Validator(authoring.Request.model_json_schema())
    assert schema.is_valid({"actions": branch})
    del branch["then"]
    assert not schema.is_valid({"actions": branch})
    assert serialize(CATALOG, {"actions": branch}).status == "invalid"


def test_browser_profile_and_mouse_options() -> None:
    """Select driver launch with a custom directory, then attach by title."""
    launch = {
        "action": "web_automation.launch_chrome",
        "parameters": {
            "communication_mode": "web_driver",
            "custom_profile": True,
            "profile_path": "Profile",
            "url": "about:blank",
        },
    }
    attach = {
        "action": "web_automation.launch_edge",
        "parameters": {"launch_mode": "attach", "tab_title": "Example"},
    }
    click = {"action": "web_automation.click", "parameters": WEB | {"mouse_click": False}}
    result = serialize(CATALOG, {"actions": [launch, attach, click]})
    assert result.robin
    first, second, third = result.robin.splitlines()
    assert "LaunchChromeWithDriverCustomProfile" in first and "PiPUserDataFolderPath:" in first
    assert "AttachToEdgeByTitle" in second and "TabTitle:" in second
    assert "MouseClick: False" in third and "OffsetX:" not in third


@pytest.mark.parametrize(
    ("action", "params"),
    [
        (
            "web_automation.launch_chrome",
            {"launch_mode": "attach", "tab_title": "Form", "url": "about:blank"},
        ),
        ("web_automation.launch_edge", {"url": "about:blank", "custom_profile": True}),
        ("web_automation.launch_firefox", {"url": "about:blank", "profile_path": "Folder"}),
        ("web_automation.click", WEB | {"mouse_click": False, "offset_x": 10}),
        (
            "web_automation.press_button",
            WEB | {"wait_for_page_to_load": False, "wait_for_page_to_load_timeout": 1},
        ),
        (
            "web_automation.populate_text_field",
            WEB | {"text": "test", "use_physical_keyboard": True, "emulate_typing": True},
        ),
        (
            "web_automation.set_drop_down_list_value",
            WEB | {"operation": "select_options_by_index", "option_indices": {"expr": "Index + 1"}},
        ),
        (
            "ui_automation.focus_window",
            {"find_window_mode": "instance_or_handle", "window_instance": 12, "title": "Other"},
        ),
        ("ui_automation.click", {"element": TARGET, "simulate": True, "offset_y": 2}),
        ("ui_automation.get_ui_control", {"element": {"element_ref": "token"}}),
        ("web_automation.close_web_browser", {"browser": {"element_ref": "appmask['Page']['A']"}}),
    ],
)
def test_incompatible_fields(action: str, params: dict[str, Any]) -> None:
    """Fail before emitting partial source."""
    result = serialize(CATALOG, {"actions": {"action": action, "parameters": params}})
    assert result.status == "invalid" and result.robin is None


def test_images_are_existing_operands_only() -> None:
    """Never accept extra arguments after an image path or a control in its place."""
    operand = {"image_refs": ["imgrepo['Ready']", "imgrepo['Wait']"]}
    node = {
        "action": "wait_ui_automation.wait_for_image",
        "parameters": {"images": operand},
        "timeout_seconds": 5,
    }
    result = serialize(CATALOG, {"actions": node})
    assert result.robin and "Images: [imgrepo['Ready'], imgrepo['Wait']]" in result.robin
    assert result.dependencies and result.dependencies.variables == []

    for bad in ("imgrepo['A'] X: 2", "imgrepo['A']\n", "appmask['Page']['Ready']"):
        invalid = node | {"parameters": {"images": {"image_refs": [bad]}}}
        assert serialize(CATALOG, {"actions": invalid}).status == "invalid"

    assert (
        serialize(
            CATALOG,
            {"actions": {"action": "ui_automation.click", "parameters": {"element": operand}}},
        ).status
        == "invalid"
    )


def test_script_text_and_composition() -> None:
    """Keep a literal percentage distinct from the adjacent Classic expression."""
    script = ["function ExecuteScript() {\n  return ", {"expr": "Total"}, " + ' - 10% café';\n}"]
    action = {
        "action": "web_automation.execute_javascript",
        "parameters": {"browser": BROWSER, "javascript": script},
        "outputs": {"result": "Answer"},
    }
    result = serialize(CATALOG, {"actions": action, "separator": "lf"})
    assert result.robin and "%Total%" in result.robin and "10%% café" in result.robin
    assert result.dependencies and result.dependencies.produced == ["Answer"]


@pytest.mark.parametrize("guide_name", ["ui-automation.md", "browser-automation.md"])
def test_documented_programs(guide_name: str) -> None:
    """Compare complete published examples against their accompanying Robin."""
    guide = Path(__file__).parents[2] / "docs" / guide_name
    pairs = re.findall(
        r"\x60{3}json\n(.*?)\n\x60{3}\s+\x60{3}text\n(.*?)\n\x60{3}", guide.read_text("utf8"), re.S
    )
    assert pairs and len(pairs) == guide.read_text("utf8").count("```json")
    for payload, expected in pairs:
        result = serialize(CATALOG, json.loads(payload))
        assert result.robin and result.robin.splitlines() == expected.splitlines()


@pytest.mark.parametrize(
    ("action", "expr", "reads"),
    [
        ("ui_automation.get_ui_control", "Controls[Index]", ["Controls", "Index"]),
        ("web_automation.get_web_control", "Customer.LoginButton", ["Customer"]),
        (
            "web_automation.click",
            "Controls[Orders[Index]['ControlId']]",
            ["Browser", "Controls", "Orders", "Index"],
        ),
    ],
)
def test_picker_access(action: str, expr: str, reads: list[str]) -> None:
    """Track indexed and property operands without allowing arbitrary calculations."""
    params: dict[str, Any] = {"element": {"expr": expr}}
    if action == "web_automation.click":
        params["browser"] = BROWSER

    request = {"actions": {"action": action, "parameters": params}}
    result = serialize(CATALOG, request)
    assert result.robin and "Control: " + expr in result.robin
    assert result.dependencies and result.dependencies.variables == reads

    params["element"] = {"expr": "Controls[Index] + 1"}
    assert serialize(CATALOG, request).status == "invalid"


@pytest.mark.parametrize("choice", [False, True, None])
def test_conditional_arguments(choice: bool | None) -> None:
    """Explore omitted switches without mutating the next caller's description."""
    inputs: dict[str, Any] = {} if choice is None else {"mouse_click": choice}
    view = CATALOG.describe(Describe(action="web_automation.click", inputs=inputs))
    offsets = {"offset_x", "offset_y", "mouse_position_relative_to_element"}

    assert (offsets <= view.parameters.keys()) == (choice is not False)
    assert view.parameter_names.keys() == view.parameters.keys()
    assert view.option_names.keys() <= view.parameters.keys()

    for key, variant in view.variants.items():
        assert (offsets <= set(variant.parameter_order)) == (choice is not False)
        for names in view.authoring[key].model_dump().values():
            assert set(names) <= set(variant.parameter_order)


@pytest.mark.parametrize(
    ("action", "choices", "extra"),
    [
        ("web_automation.click", {"mouse_click": False, "offset_x": 0}, WEB),
        (
            "web_automation.click",
            {"wait_for_page_to_load": False, "wait_for_page_to_load_timeout": 5},
            WEB,
        ),
        (
            "web_automation.click",
            {"wait_for_page_to_load": False, "handle_dialog_action": "press_button"},
            WEB,
        ),
        ("web_automation.click", {"handle_dialog_action": "do_nothing", "dialog_button": ""}, WEB),
        ("ui_automation.press_button", {"use_timeout": False, "timeout": 2}, {"element": TARGET}),
        (
            "web_automation.launch_chrome",
            {"custom_profile": False, "profile_path": "Profile"},
            {"url": "about:blank"},
        ),
        (
            "web_automation.populate_text_field",
            {"use_physical_keyboard": True, "emulate_typing": True},
            WEB | {"text": "value"},
        ),
    ],
)
def test_explicit_conflicts(action: str, choices: dict[str, Any], extra: dict[str, Any]) -> None:
    """Reject fields whose enabling choices were explicitly ruled out."""
    with pytest.raises(QueryError, match="INACTIVE_INPUT|NO_VARIANT"):
        CATALOG.describe(Describe(action=action, inputs=choices))

    result = serialize(CATALOG, {"actions": {"action": action, "parameters": extra | choices}})
    assert result.status == "invalid"


def test_conditional_catalog_projection() -> None:
    """Check each signature against the original argument and output order."""
    for action in set(CATALOG.native_identities().values()):
        pair = CATALOG.authoring(action)
        assert pair
        record, _ = pair

        if not any(field.available_when for field in record.parameters.values()):
            continue

        for key, variant in record.variants.items():
            view = CATALOG.describe(Describe(action=action, inputs=variant.when))
            assert view.variants[key] == variant
            assert view.outputs.keys() == {o for v in view.variants.values() for o in v.outputs}


@pytest.mark.parametrize("field", ["element_ref", "expr", "expression"])
def test_declared_operand_intent(field: str) -> None:
    """Identical emitted text can intentionally have different dependencies."""
    params = {"element": {field: "Controls['Key']"}}
    result = serialize(
        CATALOG, {"actions": {"action": "ui_automation.get_ui_control", "parameters": params}}
    )
    assert result.robin and "Control: Controls['Key']" in result.robin
    assert result.dependencies and result.dependencies.variables == (
        [] if field == "element_ref" else ["Controls"]
    )


def test_nested_reference_diagnostics() -> None:
    """Keep discriminator names private and preserve the actual list position."""
    wait = {
        "action": "wait_ui_automation.wait_for_image",
        "parameters": {"images": {"image_refs": ["imgrepo['OK']", "appmask['private']"]}},
    }
    nested = {"action": "if_web_automation.if_web_page_contains", "parameters": WEB, "then": [wait]}
    result = serialize(CATALOG, {"actions": [nested]})
    issue = result.diagnostics[0]
    assert issue.code == "INVALID_REFERENCE"
    assert issue.path == "/actions/0/then/0/parameters/images/image_refs/1"
    assert "private" not in result.model_dump_json()


@pytest.mark.parametrize("symbol", ["imgrepo", "ImgRepo", "IMGREPO"])
def test_control_excludes_image_repository(symbol: str) -> None:
    """Reject known image operands at both contract boundaries."""
    payload = {"element_ref": symbol + "['private']"}
    schema = Draft202012Validator(authoring.ElementReference.model_json_schema())
    assert not schema.is_valid(payload)

    result = serialize(
        CATALOG,
        {"actions": {"action": "web_automation.click", "parameters": WEB | {"element": payload}}},
    )
    assert result.diagnostics[0].code == "INVALID_REFERENCE"
    assert result.diagnostics[0].path == "/actions/parameters/element/element_ref"
    assert "private" not in result.model_dump_json()


def test_download_warning() -> None:
    """Preserve the requested legacy action and explain the runtime requirement."""
    params = WEB | {"destination_folder": "Files"}
    result = serialize(
        CATALOG, {"actions": {"action": "web_automation.click_download_link", "parameters": params}}
    )
    assert result.robin and result.robin.startswith("WebAutomation.ClickDownloadLink ")
    assert [w.code for w in result.warnings] == ["LEGACY_BROWSER_REQUIRED"]


def test_nested_control_reads_and_timeouts() -> None:
    """Track branch inputs and assignments without turning a repository into a variable."""
    access = {"element": {"expr": "Controls[Index]"}}
    wait = {"action": "wait_ui_automation.wait_for_window_content", "parameters": access}
    inner = {
        "action": "if_ui_automation.if_window_contains",
        "parameters": access,
        "then": [wait, wait | {"timeout_seconds": 8}],
        "else": [{"action": "set", "variable": "Missing", "value": True}],
    }
    outer = {
        "action": "if_web_automation.if_web_page_contains",
        "parameters": WEB,
        "then": [inner],
    }

    result = serialize(CATALOG, {"actions": outer, "separator": "lf"})
    assert result.robin and result.robin.endswith("    END\nEND")
    assert result.robin.count("Controls[Index]") == 3
    assert result.robin.count(" FOR 8") == 1
    assert result.dependencies
    assert result.dependencies.variables == ["Browser", "Target", "Controls", "Index"]
    assert "Missing" in result.dependencies.produced
