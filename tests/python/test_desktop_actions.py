"""Compare the expanded catalog with synthetic cases in captured argument order."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from power_automate_mcp import authoring, robin
from power_automate_mcp.catalog import QueryError, load_catalog
from power_automate_mcp.models import Describe, Search, Values
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
SCHEMA = Draft202012Validator(authoring.Request.model_json_schema())
FIXTURES = Path(__file__).parents[1] / "fixtures" / "desktop_actions.json"
CASES: list[tuple[dict[str, Any], str]] = json.loads(FIXTURES.read_bytes())
NATIVE_CASES: list[tuple[dict[str, Any], str]] = json.loads(
    FIXTURES.with_name("native_actions.json").read_bytes()
)
SET = {"action": "set", "variable": "X", "value": 1}
READ = {"action": "set", "variable": "Y", "value": {"var": "X"}}
JUMP = {"action": "go_to", "label": "Continue"}
LABEL = {"action": "label", "name": "Continue"}
STOP = {"action": "stop_flow"}
BLOCK = {"action": "block", "name": "Guard", "body": [SET], "handler": {"go_to": "Continue"}}
CLOSED = {"complete": True}


def _example(action: str, variant: str = "default") -> dict[str, Any]:
    return next(
        node
        for node, _ in CASES
        if node["action"] == action and node["parameters"].get("variant", "default") == variant
    )


@pytest.mark.parametrize(
    ("action", "variant", "key", "native", "suggestion"),
    [
        ("clipboard.get_text", "default", "text", "Text", "ClipboardText"),
        ("folder.create", "default", "folder", "Folder", "NewFolder"),
        ("folder.get_subfolders", "default", "subfolders", "Subfolders", "Folders"),
        ("file.read_text_from_file", "read_text", "content", "Content", "FileContents"),
        ("file.read_text_from_file", "read_text_as_list", "contents", "Contents", "FileContents"),
        *[
            (f"xml.get_xml_element_{field}", f"get_element_{field}{suffix}", key, native, name)
            for field, name in (("attribute", "XmlAttributeValue"), ("value", "XmlElementValue"))
            for suffix, key, native in (
                ("", "text_value", "TextValue"),
                ("_as_boolean", "boolean_value", "BooleanValue"),
                ("_as_date_time", "date_time_value", "DateTimeValue"),
                ("_as_numeric", "numeric_value", "NumericValue"),
            )
        ],
    ],
)
def test_output_suggestions(
    action: str, variant: str, key: str, native: str, suggestion: str
) -> None:
    """Keep Designer suggestions separate from the active Robin binding."""
    inputs: Values = {} if variant == "default" else {"variant": variant}
    description = CATALOG.describe(Describe(action=action, inputs=inputs))

    assert description.status == "resolved"
    assert set(description.outputs) == {key}
    assert description.outputs[key].native_name == native
    assert description.outputs[key].default_variable == suggestion

    node = _example(action, variant) | {"outputs": {key: "ChosenName"}}
    result = serialize(CATALOG, {"actions": node})

    assert result.status == "complete" and not result.warnings
    assert result.robin and result.robin.endswith(f" {native}=> ChosenName")
    assert result.dependencies.produced == ["ChosenName"]


@pytest.mark.parametrize(("node", "native"), CASES + NATIVE_CASES)
def test_native_order(node: dict[str, Any], native: str) -> None:
    """Exercise each new signature and verify active fields, bindings and failure atomicity."""
    request = {"actions": node, "separator": "lf"}
    SCHEMA.validate(request)
    result = serialize(CATALOG, request)
    assert result.status == "complete" and result.robin == native
    assert result.logical_count == robin.balanced(robin.actions(native))

    args = node["parameters"]
    selectors = {key: args[key] for key in ("variant", "send_click", "search_mode") if key in args}
    description = CATALOG.describe(Describe(action=node["action"], inputs=selectors))
    assert description.status == "resolved"
    assert set(args) <= description.parameters.keys()
    assert set(node.get("outputs", {})) == description.outputs.keys()

    bad = node | {"parameters": args | {"undeclared": "extra"}}
    failed = serialize(CATALOG, {"actions": [SET, bad]})
    assert failed.status == "invalid" and failed.robin is None
    assert not failed.dependencies.used and not failed.dependencies.produced


def test_inventory() -> None:
    """Count distinct native signatures separately from structured delimiters."""
    actions = CATALOG.native_identities()
    assert len(actions) == 317
    signatures = [
        v.signature
        for key in actions.values()
        for v in CATALOG.describe(Describe(action=key)).variants.values()
    ]
    assert len(signatures) == len(set(signatures)) == 950
    assert len(CASES) == 140
    assert len(NATIVE_CASES) == 67
    assert CATALOG.inventory() == (317, 950, 950)
    assert sum(sig.startswith("Web.") for sig in signatures) == 42
    assert CATALOG.search(Search(query="Filter list")).matches[0].id == "variables.filter_list"


@pytest.mark.parametrize("action", ["web.invoke_web_service", "web.download_from_web"])
def test_http_destinations(action: str) -> None:
    """Do not allow saving into a folder using an in-memory response mode."""
    node = _example(action, "request" if action.startswith("web.invoke") else "download")
    args = node["parameters"] | {"destination_folder": "target"}
    assert serialize(CATALOG, {"actions": node | {"parameters": args}}).status == "invalid"

    with pytest.raises(QueryError, match="INACTIVE_INPUT"):
        CATALOG.describe(
            Describe(
                action=action, inputs={"variant": args["variant"], "destination_folder": "target"}
            )
        )


def test_upload() -> None:
    """A file path cannot stand in for the attachment table."""
    node = _example("web.invoke_web_service", "post_upload")
    args = node["parameters"]
    result = serialize(CATALOG, {"actions": node | {"parameters": args | {"attachments": "a.csv"}}})
    assert result.diagnostics[0].path == "/actions/parameters/attachments"

    for key, value in [("method", "post"), ("connection_timeout", True), ("encoding", "unknown")]:
        invalid = node | {"parameters": args | {key: value}}
        assert serialize(CATALOG, {"actions": invalid}).status == "invalid"


@pytest.mark.parametrize(
    "end", [STOP, {"action": "exit_subflow"}, _example("flow_control.throw_custom_error")]
)
def test_transfers(end: dict[str, Any]) -> None:
    """Keep checking syntax after termination without reporting dead reads."""
    branch = {
        "action": "if",
        "condition": {"left": 1, "operator": "=", "right": 1},
        "then": [end],
        "else": [SET],
    }
    result = serialize(CATALOG, {"actions": [branch, READ], "context": CLOSED})
    assert result.status == "complete" and not result.dependencies.unresolved_variables
    assert serialize(CATALOG, {"actions": [end, READ], "context": CLOSED}).dependencies.used == []
    assert serialize(CATALOG, {"actions": [end, {"action": "next_loop"}]}).status == "invalid"


def test_label_join() -> None:
    """A bypassed assignment cannot satisfy a read after the target."""
    for program in [[JUMP, SET, LABEL, READ], [BLOCK, LABEL, READ]]:
        result = serialize(CATALOG, {"actions": program, "context": CLOSED})
        assert result.diagnostics[0].code == "UNRESOLVED_REFERENCE"

    forward = [SET, JUMP, STOP, LABEL, READ]
    assert serialize(CATALOG, {"actions": forward, "context": CLOSED}).status == "complete"

    backward = [
        {"action": "go_to", "label": "Start"},
        LABEL,
        READ,
        STOP,
        {"action": "label", "name": "Start"},
        JUMP,
    ]
    assert (
        serialize(CATALOG, {"actions": backward, "context": CLOSED}).diagnostics[0].code
        == "UNRESOLVED_REFERENCE"
    )


@pytest.mark.parametrize(
    ("nodes", "code"),
    [
        ([JUMP], "UNKNOWN_LABEL"),
        ([LABEL, LABEL], "DUPLICATE_LABEL"),
        ([JUMP, {"action": "region", "name": "Nested", "body": [LABEL]}], "INVALID_JUMP"),
        ([BLOCK], "UNKNOWN_LABEL"),
    ],
)
def test_invalid_jump(nodes: list[dict[str, Any]], code: str) -> None:
    """Resolve all local jumps even in open variable contexts."""
    result = serialize(CATALOG, {"actions": nodes})
    assert result.robin is None and result.diagnostics[0].code == code


@pytest.mark.parametrize(
    "mode", ["end_block", "next_action", "repeat_block", "repeat_action", "throw_error"]
)
def test_retry(mode: str) -> None:
    """Preserve one logical block header across retry and recovery directives."""
    retry = {"count": 1, "wait": 2, "exponential": True, "minimum": 2, "maximum": 360}
    guard = BLOCK | {"handler": mode, "retry": retry}
    result = serialize(CATALOG, {"actions": guard})
    assert result.logical_count == 3 and result.robin
    assert (
        "ON BLOCK ERROR REPEAT 1 TIMES WAIT 2 "
        "RetryType: RetryType.Exponential MinInterval: 2 MaxInterval: 360" in result.robin
    )

    invalid = guard | {"retry": retry | {"minimum": 361}}
    assert serialize(CATALOG, {"actions": invalid}).status == "invalid"


def test_filter_rules() -> None:
    """Check every operator, reference and connector, including inactive operands."""
    node = _example("variables.filter_list")
    params = node["parameters"]
    operators = {
        "=": "Equal",
        "<>": "NotEqual",
        ">": "GreaterThan",
        ">=": "GreaterThanOrEqual",
        "<": "LessThan",
        "<=": "LessThanOrEqual",
    }
    for op in (
        "contains",
        "not_contains",
        "starts_with",
        "not_starts_with",
        "ends_with",
        "not_ends_with",
        "is_empty",
        "is_not_empty",
        "is_blank",
        "is_not_blank",
    ):
        operators[op] = op.title().replace("_", "")

    for op, token in operators.items():
        rule: dict[str, Any] = {"operator": op}
        if not op.startswith("is_"):
            rule["value"] = {"var": "Needle"}

        args = params | {"filter_parameters": [rule]}
        result = serialize(CATALOG, {"actions": node | {"parameters": args}})
        assert result.robin and "$'''" + token + "'''" in result.robin
        assert ("Needle" in result.dependencies.used) == ("value" in rule)

    for rules in [
        [],
        [{"operator": "is_empty", "value": 1}],
        [{"operator": "="}],
        [{"operator": "is_blank", "join": "or"}],
        [{"operator": "is_empty"}] * 2,
    ]:
        bad = node | {"parameters": params | {"filter_parameters": rules}}
        assert serialize(CATALOG, {"actions": bad}).status == "invalid"


def test_card_template() -> None:
    """Keep raw JSON out of the card and validate component names."""
    node = _example("display.show_custom_dialog")
    reviewed = CATALOG.authoring(node["action"])
    assert reviewed is not None
    assert reviewed[1]["default"].optional_outputs == ["custom_form_data", "button_pressed"]

    unbound = serialize(CATALOG, {"actions": node | {"outputs": {}}})
    assert unbound.robin and "=>" not in unbound.robin
    assert not unbound.dependencies.produced

    template = node["parameters"]["card_template_json"]

    for value in [
        "{}",
        template | {"actions": [{"type": "Action.Submit", "id": "Answer"}]},
        template | {"body": [{"type": "Input.Text", "id": "X\nEND"}]},
    ]:
        bad = node | {"parameters": {"card_template_json": value}}
        assert serialize(CATALOG, {"actions": bad}).status == "invalid"

    card = template | {"body": [template["body"][0] | {"value": {"var": "Seed"}}]}
    result = serialize(CATALOG, {"actions": node | {"parameters": {"card_template_json": card}}})
    assert result.dependencies.used == ["Seed"] and result.logical_count == 1


def test_xml_mutation() -> None:
    """A document mutation consumes and produces the same reference."""
    node = _example("xml.set_element_attribute")
    name = node["parameters"]["document"]["var"]
    result = serialize(CATALOG, {"actions": node})
    assert result.dependencies.used == result.dependencies.produced == [name]
    assert serialize(CATALOG, {"actions": node, "context": CLOSED}).status == "invalid"


def test_time_zone_warning() -> None:
    """Warn only for the specific time zone mode observed in Designer."""
    action = "date_time.get_current_date_time"
    current = _example(action, "current")
    windows = _example(action, "windows")
    result = serialize(CATALOG, {"actions": [windows, current, windows]})
    assert result.status == "complete"
    (warning,) = result.warnings
    assert warning.code == "SPECIFIC_TIME_ZONE_DEPRECATION"
    assert warning.path == "/actions/1"

    failed = serialize(CATALOG, {"actions": [current, JUMP]})
    assert failed.robin is None and not failed.warnings


def test_event_timeout() -> None:
    """Keep the wait modifier outside the native argument list."""
    node = _example("wait_file.wait_for_file", "created")
    dynamic = node | {"timeout_seconds": {"var": "Seconds"}}
    result = serialize(CATALOG, {"actions": dynamic})
    assert result.robin and result.robin.endswith(") FOR Seconds")
    assert "Seconds" in result.dependencies.used

    for value in [0, -1, True, 1.5, "5"]:
        bad = {"actions": node | {"timeout_seconds": value}}
        assert not SCHEMA.is_valid(bad)
        assert serialize(CATALOG, bad).status == "invalid"


def _region(*nodes: dict[str, Any]) -> dict[str, Any]:
    return {"action": "region", "name": "Group", "body": list(nodes)}


def _guard(*nodes: dict[str, Any], handler: str = "next_action") -> dict[str, Any]:
    return BLOCK | {"handler": handler, "body": list(nodes)}


@pytest.mark.parametrize("complete", [True, False])
@pytest.mark.parametrize(
    "move",
    [JUMP, STOP, {"action": "exit_subflow"}, {"action": "exit_loop"}, {"action": "next_loop"}],
)
def test_region_transfers(move: dict[str, Any], complete: bool) -> None:
    """Visual grouping cannot restore fallthrough after an unconditional transfer."""
    direct = None
    for transfer in (move, _region(move), _region(_region(move))):
        program = _guard(transfer, READ, LABEL)

        if move["action"] in ("exit_loop", "next_loop"):
            program = {
                "action": "loop",
                "index": "I",
                "from": 1,
                "to": 2,
                "step": 1,
                "body": [program],
            }

        request = {"actions": [program], "context": {"complete": complete}}
        result = serialize(CATALOG, request)
        assert result.status == "complete" and result.robin and "SET Y TO X" in result.robin
        assert not result.dependencies.used and "Y" not in result.dependencies.produced
        assert serialize(CATALOG, request) == result

        if direct is None:
            direct = result.dependencies

        else:
            assert result.dependencies == direct


def test_region_recovery_paths() -> None:
    """Recover failed child actions and keep reachable labels and branch fallthrough."""
    conditional = {
        "action": "if",
        "condition": {"left": 1, "operator": "=", "right": 1},
        "then": [STOP],
    }
    reverse = {
        "action": "text.reverse",
        "parameters": {"text": "hello"},
        "outputs": {"result": "X"},
    }

    for nodes in [
        [_region(SET), READ],
        [_region(reverse), READ],
        [_region(conditional), READ],
        [_region(JUMP), LABEL, READ],
        [_region(JUMP, LABEL, READ)],
        [_guard(_region(STOP), handler="end_block"), READ],
        [_guard(_region(SET), handler="throw_error"), READ],
    ]:
        program = _guard(*nodes)
        partial = serialize(CATALOG, {"actions": program})
        assert partial.dependencies.unresolved_variables == ["X"]
        assert "Y" in partial.dependencies.produced

        closed = serialize(CATALOG, {"actions": program, "context": CLOSED})
        assert closed.diagnostics[0].code == "UNRESOLVED_REFERENCE"

    normal = serialize(CATALOG, {"actions": _region(SET, READ), "context": CLOSED})
    assert normal.status == "complete" and normal.dependencies.used == ["X"]


@pytest.mark.parametrize("handler", ["throw_error", "end_block", "next_action"])
def test_nested_region_recovery(handler: str) -> None:
    """Inner handlers own the protected body and outer recovery resumes after it."""
    inner = _guard(_region(STOP), READ, handler=handler)
    result = serialize(CATALOG, {"actions": _guard(inner, SET), "context": CLOSED})
    assert result.status == "complete" and result.dependencies.produced == ["X"]

    dead = _guard(_region(STOP), {"action": "next_loop"}, handler=handler)
    invalid = serialize(CATALOG, {"actions": dead})
    assert invalid.robin is None and invalid.diagnostics[0].code == "INVALID_STRUCTURE"


GET_WARNING = "HTTP_GET_REQUEST_BODY_MAY_BE_IGNORED"


@pytest.mark.parametrize(
    "variant",
    [
        "request",
        "save_to_file",
        "save_to_folder",
        "use_auth",
        "use_auth_save_to_file",
        "use_auth_save_to_folder",
    ],
)
@pytest.mark.parametrize(
    "body", ["private sample", "Olá 世界", "first\r\nsecond", {"var": "Payload"}]
)
def test_get_body_warning(variant: str, body: str | dict[str, str]) -> None:
    """Preserve the body and report only static compatibility information."""
    node = _example("web.invoke_web_service", variant)
    args = node["parameters"] | {"request_body": body, "url": "http://127.0.0.1/private"}
    request = {"actions": node | {"parameters": args}}
    result = serialize(CATALOG, request)
    assert result.status == "complete" and result.robin
    assert "Method: Web.Method.Get" in result.robin
    encoded = "Payload" if isinstance(body, dict) else "$'''" + body + "'''"
    assert "RequestBody: " + encoded in result.robin

    (warning,) = result.warnings
    assert warning.code == GET_WARNING
    assert warning.path == "/actions/parameters/request_body"
    assert warning.message == (
        "The HTTP GET request body may be ignored during execution. "
        "This behavior was observed in Power Automate Desktop 2.74.215.26322."
    )


def test_get_warning_exclusions() -> None:
    """Only a configured GET with a potentially nonempty body needs the notice."""
    for node, native in CASES:
        if not node["action"].startswith("web."):
            continue

        args = node["parameters"]
        if "method" not in args:
            result = serialize(CATALOG, {"actions": node, "separator": "lf"})
            assert result.robin == native and not result.warnings
            continue

        omitted = {k: v for k, v in args.items() if k != "request_body"}
        alternatives = [omitted, args | {"request_body": ""}]
        alternatives.extend(
            args | {"method": method, "request_body": "sample"}
            for method in ("connect", "head", "delete", "options", "trace", "patch")
        )

        for parameters in alternatives:
            result = serialize(CATALOG, {"actions": node | {"parameters": parameters}})
            assert result.status == "complete" and not result.warnings


def test_compatibility_warning_order() -> None:
    """Respect the traversal order, nested pointers and atomic diagnostics."""
    reverse = {"action": "text.reverse", "parameters": {"text": "😀"}, "outputs": {"result": "X"}}
    clock = _example("date_time.get_current_date_time", "current")
    get = _example("web.invoke_web_service", "request")
    get = get | {"parameters": get["parameters"] | {"request_body": {"var": "X"}}}

    duplicate = get | {"outputs": dict.fromkeys(get["outputs"], "X")}
    program = [reverse, _guard(duplicate, clock), get]
    result = serialize(CATALOG, {"actions": program})
    assert [(w.code, w.path) for w in result.warnings] == [
        ("REVERSE_SUPPLEMENTARY_UNICODE", "/actions/0/parameters/text"),
        (GET_WARNING, "/actions/1/body/0/parameters/request_body"),
        ("DUPLICATE_OUTPUT_VARIABLE", "/actions/1/body/0/outputs/response"),
        ("SPECIFIC_TIME_ZONE_DEPRECATION", "/actions/1/body/1"),
        (GET_WARNING, "/actions/2/parameters/request_body"),
    ]

    invalid = serialize(CATALOG, {"actions": [*program, JUMP]})
    assert invalid.status == "invalid" and not invalid.warnings and invalid.robin is None


def test_recovery_scope() -> None:
    """A failed assignment cannot satisfy a later read under next-action recovery."""
    block = BLOCK | {"body": [SET, READ], "handler": "next_action"}
    result = serialize(CATALOG, {"actions": block, "context": CLOSED})
    assert result.diagnostics[0].code == "UNRESOLVED_REFERENCE"

    jump = {"action": "region", "name": "Nested", "body": [SET, JUMP]}
    resolved = serialize(CATALOG, {"actions": [jump, LABEL, READ], "context": CLOSED})
    assert resolved.status == "complete"


def test_upload_reference() -> None:
    """Uploading requires a table reference, including for one attachment."""
    node = _example("web.invoke_web_service", "post_upload")
    for value in ["file.txt", 1, True, ["file.txt"]]:
        args = node["parameters"] | {"attachments": value}
        result = serialize(CATALOG, {"actions": node | {"parameters": args}})
        assert result.status == "invalid" and result.robin is None


def test_category_search() -> None:
    """Keep category results ahead of incidental token hits even on the default page."""
    page = CATALOG.search(Search(query="Text"))
    assert page.total == 43
    assert all(hit.id.startswith("text.") for hit in page.matches[:19])

    for category, count in (("HTTP", 2), ("Message boxes", 7), ("Windows services", 6)):
        assert CATALOG.search(Search(query=category)).total == count


@pytest.mark.parametrize(
    "action",
    [
        "file.get_temp_path",
        "clipboard.get_text",
        "clipboard.clear",
        "if_flow_control.if_safe_stop",
    ],
)
def test_explicit_empty_policy(action: str) -> None:
    """An explicitly empty policy enables the recorded signature, including special syntax."""
    reviewed = CATALOG.authoring(action)
    assert reviewed is not None
    definition, policies = reviewed
    assert policies["default"].model_dump(exclude_unset=True) == {}
    assert "emission" not in definition.variants["default"].model_dump()

    (case,) = [(node, text) for node, text in CASES if node["action"] == action]
    node, expected = case
    result = serialize(CATALOG, {"actions": node, "separator": "lf"})
    assert result.status == "complete" and result.robin == expected


def test_script_literals_and_references() -> None:
    """Preserve native source escaping and track only explicit PAD references."""
    action = "scripting.run_powershell_script"
    source = "Write-Output \"ação 100%\"\nWrite-Output 'C:\\test\\%Marker%'"
    parameters = {"variant": "run_script", "script": source}
    literal = {"action": action, "parameters": parameters}
    reference = {"action": action, "parameters": parameters | {"script": {"var": "Code"}}}

    result = serialize(CATALOG, {"actions": [literal, reference], "separator": "lf"})
    assert result.dependencies.used == ["Code"]
    assert result.robin == (
        "Scripting.RunPowershellScript.RunScript Script: $'''Write-Output \\\"ação 100%%\\\"\n"
        r"Write-Output \'C:\\test\\%%Marker%%\''''"
        "\nScripting.RunPowershellScript.RunScript Script: Code"
    )


@pytest.mark.parametrize(
    ("action", "parameters", "code"),
    [
        (
            "mouse_and_keyboard.send_keys",
            {"variant": "focus_and_send_keys_by_control"},
            "MISSING_PARAMETER",
        ),
        (
            "scripting.run_python_script",
            {"variant": "cpython", "python_code": "print(1)"},
            "MISSING_PARAMETER",
        ),
        (
            "scripting.run_python_script",
            {"variant": "ironpython_34", "python_path": "runtime"},
            "INACTIVE_PARAMETER",
        ),
        ("cryptography.hash_text_with_key", {"hash_key": "literal"}, "INVALID_TYPE"),
        (
            "pdf.extract_text_from_pdf",
            {"variant": "extract_text", "page_number": 1},
            "INACTIVE_PARAMETER",
        ),
    ],
)
def test_native_boundaries(action: str, parameters: Values, code: str) -> None:
    """Reject incomplete targets, inactive fields and literal keys before emission."""
    node = {"action": action, "parameters": parameters}
    result = serialize(CATALOG, {"actions": [SET, node]})

    assert result.robin is None
    assert result.diagnostics[0].code == code


@pytest.mark.parametrize(
    "node",
    [
        node
        for node, _ in NATIVE_CASES
        if node["action"].startswith("pdf.") and "from_page_number" in node["parameters"]
    ],
    ids=lambda node: node["action"],
)
@pytest.mark.parametrize(
    ("lower", "upper", "invalid_field"),
    [
        (2, 8, None),
        (2, 2, None),
        (8, 2, "to_page_number"),
        (0, 2, "from_page_number"),
        ({"var": "StartPage"}, 2, None),
        (8, {"var": "EndPage"}, None),
    ],
)
def test_pdf_page_range(
    node: dict[str, Any],
    lower: int | dict[str, str],
    upper: int | dict[str, str],
    invalid_field: str | None,
) -> None:
    """Check inclusive page limits without comparing unresolved references."""
    parameters = node["parameters"] | {"from_page_number": lower, "to_page_number": upper}
    result = serialize(CATALOG, {"actions": [SET, node | {"parameters": parameters}]})

    if invalid_field:
        assert result.status == "invalid" and result.robin is None
        assert not result.dependencies.used and not result.dependencies.produced

        (diagnostic,) = result.diagnostics
        assert diagnostic.code == "INVALID_RANGE"
        assert diagnostic.path == f"/actions/1/parameters/{invalid_field}"
        return

    assert result.status == "complete" and result.robin

    for argument, value in (("FromPageNumber", lower), ("ToPageNumber", upper)):
        expected = value["var"] if isinstance(value, dict) else value
        assert f"{argument}: {expected}" in result.robin


def test_pdf_merge_order_warning() -> None:
    """Keep the supplied list reference and warn only on successful serialization."""
    ((merge, expected),) = [pair for pair in NATIVE_CASES if pair[0]["action"] == "pdf.merge_files"]
    result = serialize(CATALOG, {"actions": [SET, merge], "separator": "lf"})

    assert result.status == "complete" and result.robin == f"SET X TO 1\n{expected}"
    assert result.dependencies.used == ["Files", "TestKey"]

    (warning,) = result.warnings
    assert warning.code == "PDF_MERGE_DOCUMENT_ORDER"
    assert warning.path == "/actions/1"

    failed = serialize(CATALOG, {"actions": [merge, JUMP]})
    assert failed.robin is None and not failed.warnings


def _send(**parameters: object) -> dict[str, Any]:
    return {
        "action": "mouse_and_keyboard.send_keys",
        "parameters": {"variant": "focus_and_send_keys_by_control", **parameters},
    }


def test_send_keys_discovery_and_reads() -> None:
    """Resolve active editors and collect only operand roots in emission order."""
    key = "focus_and_send_keys_by_control"
    action = "mouse_and_keyboard.send_keys"
    assert CATALOG.search(Search(query="Send keys")).matches[0].id == action

    description = CATALOG.describe(Describe(action=action, inputs={"variant": key}))
    inputs = description.authoring[key]
    assert inputs.references == ["text_to_send", "control", "delay_between_keystrokes"]
    assert inputs.compositions == ["text_to_send"]
    assert inputs.access_only == ["control", "delay_between_keystrokes"]
    assert set(description.parameters) == {
        "variant",
        *inputs.references,
        "send_text_as_hardware_keys",
    }
    assert description.parameters["control"].kind == "desktop_element"
    assert description.parameters["delay_between_keystrokes"].default == 10
    assert description.parameters["send_text_as_hardware_keys"].default is False

    node = _send(
        text_to_send=[
            {"expr": "Customer.Name"},
            " ",
            {"expression": "Products[Index]['Price'] * Quantity"},
        ],
        control={"expr": "Controls[ControlIndex]"},
        delay_between_keystrokes={"var": "KeyboardDelay"},
    )
    reads = [
        "Customer",
        "Products",
        "Index",
        "Quantity",
        "Controls",
        "ControlIndex",
        "KeyboardDelay",
    ]
    partial = serialize(CATALOG, {"actions": node})
    assert partial.dependencies.used == partial.dependencies.unresolved_variables == reads
    assert partial.robin == (
        "MouseAndKeyboard.SendKeys.FocusAndSendKeysByControl "
        "TextToSend: $'''%Customer.Name% %Products[Index]['Price'] * Quantity%''' "
        "SendTextAsHardwareKeys: False Control: Controls[ControlIndex] "
        "DelayBetweenKeystrokes: KeyboardDelay"
    )

    context = {"complete": True, "variables": reads}
    assert serialize(CATALOG, {"actions": node, "context": context}).robin == partial.robin
    assert serialize(CATALOG, {"actions": node, "context": CLOSED}).robin is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ({"var": "CustomerName"}, "CustomerName"),
        ({"expr": "Price * Quantity"}, "Price * Quantity"),
        ([{"expression": "GLOBAL.Customer.Name"}], "$'''%GLOBAL.Customer.Name%'''"),
        (
            ["ação 😀 %Name%", {"expr": "Rows[I + 1].Name"}, "{Tab}10%{Enter}"],
            "$'''ação 😀 %%Name%%%Rows[I + 1].Name%{Tab}10%%{Enter}'''",
        ),
        ("'{Backspace}'", r"$'''\'{Backspace}\''''"),
    ],
)
def test_send_keys_text(text: object, expected: str) -> None:
    """Keep the text envelope independent of keyboard notation."""
    node = _send(text_to_send=text, control={"expr": "Form.Controls[Offsets[I] + 1]"})
    result = serialize(CATALOG, {"actions": node})

    assert result.robin == (
        f"MouseAndKeyboard.SendKeys.FocusAndSendKeysByControl TextToSend: {expected} "
        "SendTextAsHardwareKeys: False Control: Form.Controls[Offsets[I] + 1] "
        "DelayBetweenKeystrokes: 10"
    )


@pytest.mark.parametrize(
    "override",
    [
        {"control": "Target"},
        {"control": [{"expr": "Target"}]},
        {"control": {"element_ref": "imgrepo['Icon']"}},
        {"control": {"element_ref": "token"}},
        {"control": {"element_ref": "appmask['Broken'"}},
        {"control": {"expr": "A + B"}},
        {"text_to_send": ""},
        {"text_to_send": 42},
        {"delay_between_keystrokes": -1},
        {"delay_between_keystrokes": True},
        {"delay_between_keystrokes": 1.5},
        {"delay_between_keystrokes": {"expr": "Delay + 1"}},
        {"send_text_as_hardware_keys": 1},
        {"send_text_as_hardware_keys": {"var": "Flag"}},
        {"window_instance": 1},
        {"title": "Invalid"},
        {"class": "Invalid"},
    ],
)
def test_send_keys_invalid(override: dict[str, Any]) -> None:
    """Fail the entire program for an invalid operand or inactive target."""
    parameters = {"control": {"var": "Target"}, "text_to_send": "x"} | override
    result = serialize(CATALOG, {"actions": [SET, _send(**parameters)]})

    assert result.status == "invalid" and result.robin is None
    assert not result.dependencies.used and not result.dependencies.produced


def test_send_keys_defaults_and_required_fields() -> None:
    """Match explicit defaults for every target and require both control and text."""
    for node, _ in NATIVE_CASES:
        if node["action"] != "mouse_and_keyboard.send_keys":
            continue

        parameters = node["parameters"].copy()
        parameters.pop("delay_between_keystrokes")
        parameters.pop("send_text_as_hardware_keys")
        implicit = serialize(CATALOG, {"actions": node | {"parameters": parameters}})
        parameters.update(delay_between_keystrokes=10, send_text_as_hardware_keys=False)
        explicit = serialize(CATALOG, {"actions": node | {"parameters": parameters}})

        assert implicit.status == "complete" and implicit.robin == explicit.robin

    for incomplete in (_send(text_to_send="x"), _send(control={"var": "Target"})):
        result = serialize(CATALOG, {"actions": incomplete})
        assert result.diagnostics[0].code == "MISSING_PARAMETER"


def test_move_mouse_to_image() -> None:
    """Preserve search order, track numeric reads and separate selection from movement."""
    action = "mouse_and_keyboard.move_mouse_to_image"
    assert CATALOG.search(Search(query="Move mouse to image")).matches[0].id == action

    missing = serialize(CATALOG, {"actions": {"action": action, "parameters": {}}})
    assert missing.diagnostics[0].code == "MISSING_PARAMETER"

    selectors: Values = {"search_mode": "subregion", "send_click": True}
    description = CATALOG.describe(Describe(action=action, inputs=selectors))
    assert description.status == "resolved"
    assert description.parameters["timeout"].default == 5
    assert description.parameters["occurrence"].native_name == "Occurence"
    inputs = description.authoring["click_image_of_subregion"]
    assert inputs.references == inputs.access_only
    assert "images" not in inputs.references and not inputs.compositions

    images = ["imgrepo['Second']", "imgrepo['First']", "imgrepo['Second']"]
    parameters = {
        **selectors,
        "images": {"image_refs": images},
        "x1": {"var": "LeftEdge"},
        "y1": 0,
        "x2": {"expr": "Bounds[Index].Right"},
        "y2": 500,
        "offset_y": -4,
        "timeout": 0,
        "seconds_before_click": {"var": "Delay"},
    }
    node = {"action": action, "parameters": parameters}
    result = serialize(CATALOG, {"actions": node})

    assert result.robin and "Images: [" + ", ".join(images) + "]" in result.robin
    assert "OffsetX: 0 OffsetY: -4" in result.robin
    assert "Timeout: 0 ClickType: MouseAndKeyboard.ClickType.LeftClick" in result.robin
    assert result.dependencies.used == ["LeftEdge", "Bounds", "Index", "Delay"]
    assert serialize(CATALOG, {"actions": node, "context": CLOSED}).robin is None


@pytest.mark.parametrize(
    "change",
    [
        {"images": {"element_ref": "appmask['Page']['Button']"}},
        {"images": {"image_refs": ["appmask['Page']['Button']"]}},
        {"images": {"image_refs": []}},
        {"images": {"var": "Image"}},
        {"images": "Marker"},
        {"search_mode": "subregion"},
        {"x1": 1},
        {"send_click": "true"},
        {"click_type": "right_click"},
        {"seconds_before_click": 1},
        {"send_click": True, "seconds_before_click": -1},
        {"occurrence": 0},
        {"offset_x": True},
        {"tolerance": -1},
        {"movement_style": "slow"},
        {"search_algorithm": {"var": "Algorithm"}},
        {"timeout": -1},
    ],
)
def test_invalid_image_target(change: dict[str, Any]) -> None:
    """Reject malformed image operands and inconsistent or out-of-range settings."""
    action = "mouse_and_keyboard.move_mouse_to_image"
    parameters = {"images": {"image_refs": ["imgrepo['Marker']"]}} | change
    result = serialize(CATALOG, {"actions": {"action": action, "parameters": parameters}})

    assert result.status == "invalid" and result.robin is None
