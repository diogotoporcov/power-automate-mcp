"""Exercise the installed executable from an independent JSON-RPC client."""

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from typing import Any

import pytest
from jsonschema import Draft202012Validator

# Raw wire objects intentionally bypass SDK and application models.
type Message = dict[str, Any]
type Send = Callable[[str, Message], Message]

pytestmark = pytest.mark.installed

MODERN = "2026-07-28"
LEGACY = "2025-11-25"
CONSOLE_TOOLS = [
    "desktop_" + s
    for s in (
        "console_open console_navigate console_refresh flow_list flow_edit flow_create "
        "flow_rename flow_copy flow_run flow_stop template_list template_create "
        "environment_current environment_list environment_select"
    ).split()
]
CLIENT = {"name": "catalog-test", "version": "1"}

SEARCH = "desktop_action_search"
DESCRIBE = "desktop_action_describe"
DISCOVER = "desktop_session_discover"
BIND = "desktop_session_bind"
LIST = "desktop_subflow_list"
SELECT = "desktop_subflow_select"
READ = "desktop_action_read"
STATUS = "desktop_designer_status"
UPDATE_VIEW = "desktop_designer_update_view"
MARKER = "synthetic_canary_987"
ACTION = "text.replace"


@contextmanager
def _client(
    cwd: Path,
    protocol: str = MODERN,
    *,
    synthetic: bool = False,
    mode: str | None = None,
    command_args: list[str] | None = None,
    client_env: dict[str, str] | None = None,
) -> Iterator[Send]:
    binary = Path(sys.executable).with_name(
        "power-automate-mcp" + (".exe" if os.name == "nt" else "")
    )
    command = os.environ.get("POWER_AUTOMATE_MCP_EXECUTABLE", str(binary))

    arguments = command_args or ([command] if mode is None else [command, "--mode", mode])

    simulated_desktop = mode in {"full", "read-only"} and sys.platform != "win32"

    if synthetic or simulated_desktop:
        python = Path(command).with_name("python.exe" if os.name == "nt" else "python")
        arguments = [str(python), "-I", str(Path(__file__).with_name("synthetic_designer.py"))]

        if simulated_desktop and not synthetic:
            arguments.append("--disabled-desktop")

        if mode:
            arguments.append(mode)

    with subprocess.Popen(
        arguments,
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env={
            **{
                k: v
                for k, v in os.environ.items()
                if k
                not in {
                    "PYTHONPATH",
                    "PYTHONHOME",
                    "POWER_AUTOMATE_MCP_POLICY",
                    "POWER_AUTOMATE_MCP_MODE",
                    "POWER_AUTOMATE_MCP_LOCALE",
                }
            },
            "POWER_AUTOMATE_MCP_DESKTOP": "disabled",
            **(client_env or {}),
        },
    ) as proc:
        stdin, stdout = proc.stdin, proc.stdout
        assert stdin and stdout and proc.stderr

        # Keep the watchdog active while the client validates successive replies.
        stopped = Event()
        inactivity_limit = 30
        deadline = monotonic() + inactivity_limit

        def watch_progress() -> None:
            while not stopped.wait(max(0, deadline - monotonic())):
                if monotonic() >= deadline:
                    proc.kill()
                    return

        watchdog = Thread(target=watch_progress, daemon=True)
        watchdog.start()
        sequence = 0

        def send(method: str, params: Message) -> Message:
            nonlocal deadline, sequence
            sequence += 1

            if protocol != LEGACY:
                params = {
                    **params,
                    "_meta": {
                        "io.modelcontextprotocol/protocolVersion": protocol,
                        "io.modelcontextprotocol/clientInfo": CLIENT,
                        "io.modelcontextprotocol/clientCapabilities": {},
                    },
                }

            message: Message = {"jsonrpc": "2.0", "method": method, "params": params}
            notification = method.startswith("notifications/")

            if not notification:
                message["id"] = sequence

            deadline = monotonic() + inactivity_limit
            print(json.dumps(message), file=stdin, flush=True)

            if notification:
                return {}

            line = stdout.readline()
            deadline = monotonic() + inactivity_limit
            assert MARKER not in line

            response: Message = json.loads(line)
            assert response["jsonrpc"] == "2.0" and response["id"] == sequence

            return response

        try:
            yield send

        finally:
            try:
                stdin.close()
                assert proc.wait(timeout=10) == 0
                assert stdout.read() == ""

                logs = proc.stderr.read()
                assert MARKER not in logs
                assert not logs

            finally:
                stopped.set()
                watchdog.join()

                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)


@pytest.mark.parametrize("protocol", [LEGACY, MODERN])
@pytest.mark.parametrize("mode", ["full", "read-only", "headless"])
def test_permissions(tmp_path: Path, protocol: str, mode: str) -> None:
    """Check every serialized hint and attempt direct calls outside each allowlist."""
    local = {
        SEARCH,
        DESCRIBE,
        "desktop_action_serialize",
        "desktop_regex_validate",
        "desktop_regex_match",
        "desktop_regex_replace",
    }
    passive = {DISCOVER, BIND, STATUS}
    additive = {
        "desktop_variable_read",
        "desktop_variable_inspect",
        "desktop_designer_save_as",
        "desktop_flow_create",
        "desktop_flow_copy",
        "desktop_template_create",
        "desktop_subflow_create",
        "desktop_subflow_paste",
    }

    def listing(send: Send) -> list[Message]:
        if protocol == LEGACY:
            send(
                "initialize", {"clientInfo": CLIENT, "capabilities": {}, "protocolVersion": LEGACY}
            )
            send("notifications/initialized", {})

        tools: list[Message] = send("tools/list", {})["result"]["tools"]
        return tools

    with _client(tmp_path, protocol, mode="full") as baseline:
        complete = listing(baseline)

    names = {t["name"] for t in complete}
    allowed = {"full": names, "read-only": local | passive, "headless": local}[mode]

    with _client(tmp_path, protocol, mode=mode) as send:
        tools = listing(send)
        assert tools == [t for t in complete if t["name"] in allowed]

        for tool in tools:
            name = tool["name"]
            readonly = name in local | passive | {
                "desktop_designer_wait",
            }
            hints = {"openWorldHint": name not in local, "readOnlyHint": readonly}

            if not readonly:
                hints.update(destructiveHint=name not in additive, idempotentHint=False)

            assert tool["annotations"] == hints

        for name in (names - allowed) | {"Desktop_flow_run", SEARCH + " ", "desktop_flow_run."}:
            for args in ({}, {"mode": "full", MARKER: True}):
                reply = send("tools/call", {"name": name, "arguments": args})
                assert reply["error"]["code"] == -32602

        if DISCOVER in allowed:
            discovery = send("tools/call", {"name": DISCOVER, "arguments": {}})
            assert discovery["result"]["structuredContent"]["status"] == "AUTOMATION_DISABLED"

        for name, arguments in [
            (SEARCH, {"query": "replace"}),
            (DESCRIBE, {"action": ACTION}),
            (
                "desktop_action_serialize",
                {"actions": {"action": "set", "variable": "X", "value": 1}},
            ),
            ("desktop_regex_validate", {"pattern": "a"}),
            ("desktop_regex_match", {"pattern": "a", "text": "a"}),
            ("desktop_regex_replace", {"pattern": "a", "text": "a", "replacement": "x"}),
        ]:
            result = send("tools/call", {"name": name, "arguments": arguments})["result"]
            assert not result.get("isError") and result["structuredContent"]

            if "regex" in name:
                assert result["structuredContent"]["status"] == "OK"


def test_installed_default_and_export(tmp_path: Path) -> None:
    """Exercise the installed platform default and launch the exported command."""
    windows = sys.platform == "win32"
    binary = Path(sys.executable).with_name(
        "power-automate-mcp.exe" if windows else "power-automate-mcp"
    )
    executable = os.environ.get("POWER_AUTOMATE_MCP_EXECUTABLE", str(binary))
    clean = {
        key: value for key, value in os.environ.items() if not key.startswith("POWER_AUTOMATE_MCP_")
    }

    with _client(tmp_path) as send:
        tools = {tool["name"] for tool in send("tools/list", {})["result"]["tools"]}
        assert len(tools) == (90 if windows else 6)

        if not windows:
            assert tools == {
                SEARCH,
                DESCRIBE,
                "desktop_action_serialize",
                *(f"desktop_regex_{operation}" for operation in ("validate", "match", "replace")),
            }
            assert (
                send("tools/call", {"name": "desktop_flow_run", "arguments": {}})["error"]["code"]
                == -32602
            )

    export = subprocess.run(
        [executable, "export", "config"],
        cwd=tmp_path,
        env=clean | {"POWER_AUTOMATE_MCP_DESKTOP": "disabled"},
        capture_output=True,
        check=True,
        timeout=20,
    )
    assert not export.stderr
    config = json.loads(export.stdout)["mcpServers"]["power-automate"]
    assert Path(config["command"]).samefile(executable)
    assert config["args"] == ["--mode", "full" if windows else "headless"]

    with _client(
        tmp_path, command_args=[config["command"], *config["args"]], client_env=config.get("env")
    ) as send:
        assert {tool["name"] for tool in send("tools/list", {})["result"]["tools"]} == tools

    if not windows:
        for mode in ("full", "read-only"):
            for args, source in ((["--mode", mode], {}), ([], {"POWER_AUTOMATE_MCP_MODE": mode})):
                result = subprocess.run(
                    [executable, *args],
                    cwd=tmp_path,
                    input=b"",
                    capture_output=True,
                    timeout=20,
                    env=clean | source | {"POWER_AUTOMATE_MCP_DESKTOP": "enabled"},
                )
                assert result.returncode == 2 and not result.stdout
                assert b"only supported on Windows" in result.stderr


@pytest.mark.parametrize("protocol", [LEGACY, MODERN])
def test_passive_cycle(tmp_path: Path, protocol: str) -> None:
    """Allow internal binding while blocking navigation even with a valid session."""
    with _client(tmp_path, protocol, synthetic=True, mode="read-only") as send:
        if protocol == LEGACY:
            send(
                "initialize", {"clientInfo": CLIENT, "capabilities": {}, "protocolVersion": LEGACY}
            )
            send("notifications/initialized", {})

        def invoke(tool: str, **args: str) -> Message:
            return send("tools/call", {"name": tool, "arguments": args})

        (candidate,) = invoke(DISCOVER)["result"]["structuredContent"]["candidates"]
        binding = invoke(BIND, candidate_id=candidate["candidate_id"])
        session = binding["result"]["structuredContent"]["session_id"]
        before = invoke(STATUS, session_id=session)["result"]

        assert before["structuredContent"]["status"] == "observed"
        assert invoke(SELECT, session_id=session, name="Review")["error"]["code"] == -32602
        assert invoke(STATUS, session_id=session)["result"] == before


def test_regex_then_catalog(tmp_path: Path) -> None:
    """Keep catalog access available after multiple native requests."""
    expected = os.environ.get("POWER_AUTOMATE_MCP_EXPECT_REGEX", "OK")

    with _client(tmp_path) as send:
        for op, extra in [
            ("validate", {}),
            ("match", {"text": "b"}),
            ("replace", {"text": "b", "replacement": "x"}),
        ]:
            result = send(
                "tools/call",
                {
                    "name": "desktop_regex_" + op,
                    "arguments": {"pattern": "a", **extra},
                },
            )["result"]["structuredContent"]
            assert result["status"] == expected

            if expected == "UNAVAILABLE":
                assert "valid" not in result

            else:
                assert result["valid"]

        catalog = send("tools/call", {"name": SEARCH, "arguments": {"query": "replace"}})
        assert catalog["result"]["structuredContent"]


def _region_program(transfer: str, depth: int) -> Message:
    move: Message = {"action": transfer}
    if transfer == "go_to":
        move["label"] = "After"

    for _ in range(depth):
        move = {"action": "region", "name": "Group", "body": [move]}

    body = [move, {"action": "set", "variable": "Y", "value": {"var": "Missing"}}]
    if transfer == "go_to":
        body.append({"action": "label", "name": "After"})

    block = {"action": "block", "name": "Guard", "handler": "next_action", "body": body}

    if transfer in ("exit_loop", "next_loop"):
        return {"action": "loop", "index": "I", "from": 1, "to": 2, "step": 1, "body": [block]}

    return block


@pytest.mark.parametrize("mode", ["discover", "direct", "legacy"])
def test_tools(tmp_path: Path, mode: str) -> None:
    """Check discovery, schemas, valid calls and private failures in each protocol mode."""
    with _client(tmp_path, LEGACY if mode == "legacy" else MODERN, mode="full") as send:
        if mode == "discover":
            info = send("server/discover", {})["result"]
            assert info["supportedVersions"] == [MODERN]
            assert (
                info["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "power-automate-mcp"
            )

        elif mode == "legacy":
            info = send(
                "initialize", {"clientInfo": CLIENT, "capabilities": {}, "protocolVersion": LEGACY}
            )["result"]
            assert info["protocolVersion"] == LEGACY

            send("notifications/initialized", {})

        tools = send("tools/list", {})["result"]["tools"]
        assert tools == send("tools/list", {})["result"]["tools"]
        outputs = {tool["name"]: tool["outputSchema"]["properties"] for tool in tools}

        for name in (STATUS, "desktop_designer_debug_status"):
            assert "commands" in outputs[name]

        for name in (
            "desktop_designer_run",
            "desktop_designer_resume",
            "desktop_designer_stop",
            "desktop_designer_step",
        ):
            assert {"reason", "phase", "dispatched"} <= outputs[name].keys()

        assert '"emission"' not in json.dumps(tools)
        assert [t["name"] for t in tools] == [
            SEARCH,
            DESCRIBE,
            DISCOVER,
            BIND,
            LIST,
            SELECT,
            READ,
            STATUS,
            UPDATE_VIEW,
            "desktop_designer_publish",
            "desktop_designer_save",
            "desktop_designer_save_as",
            "desktop_designer_discard_changes",
            "desktop_designer_close",
            "desktop_designer_debug_status",
            "desktop_designer_step",
            "desktop_breakpoint_list",
            "desktop_breakpoint_set",
            "desktop_variable_inspect",
            "desktop_variable_read",
            "desktop_designer_run",
            "desktop_designer_pause",
            "desktop_designer_resume",
            "desktop_designer_stop",
            "desktop_designer_wait",
            *CONSOLE_TOOLS,
            "desktop_flow_search",
            "desktop_variable_list",
            "desktop_variable_find_usages",
            "desktop_error_list",
            "desktop_action_goto",
            "desktop_action_select",
            "desktop_action_expand",
            "desktop_action_read_robin",
            "desktop_subflow_read",
            "desktop_variable_create",
            "desktop_variable_edit",
            "desktop_variable_delete",
            "desktop_variable_set_pinned",
            "desktop_variable_reset",
            "desktop_variable_clear_values",
            "desktop_action_panel_search",
            "desktop_action_set_favorite",
            "desktop_ui_element_list",
            "desktop_ui_element_find_usages",
            "desktop_ui_element_rename",
            "desktop_ui_element_delete",
            "desktop_subflow_create",
            "desktop_subflow_edit",
            "desktop_subflow_find_usages",
            "desktop_subflow_copy",
            "desktop_subflow_paste",
            "desktop_subflow_move",
            "desktop_subflow_sort",
            "desktop_subflow_delete",
            "desktop_subflow_close",
            "desktop_action_insert",
            "desktop_action_copy",
            "desktop_action_paste",
            "desktop_action_delete",
            "desktop_action_replace",
            "desktop_action_duplicate",
            "desktop_action_move",
            "desktop_action_properties",
            "desktop_action_set_enabled",
            "desktop_action_set_logging",
            "desktop_action_set_name",
            "desktop_action_set_note",
            "desktop_action_cut",
            "desktop_action_relocate",
            "desktop_action_undo",
            "desktop_action_redo",
            "desktop_regex_validate",
            "desktop_regex_match",
            "desktop_regex_replace",
            "desktop_action_serialize",
        ]

        validators = {}
        descriptions = {
            SEARCH: "action catalog",
            DESCRIBE: "action parameters",
            "desktop_action_serialize": "classic Robin",
            "desktop_regex_validate": ".NET pattern",
            "desktop_regex_match": ".NET matches",
            "desktop_regex_replace": ".NET replacement",
        }

        for tool in tools:
            if tool["name"] in descriptions:
                assert descriptions[tool["name"]] in tool["description"]

            elif tool["name"] in CONSOLE_TOOLS:
                assert tool["description"]

            else:
                assert "Designer" in tool["description"]

            for field in ("inputSchema", "outputSchema"):
                schema = tool[field]
                Draft202012Validator.check_schema(schema)
                assert schema["additionalProperties"] is False
                assert all(p["description"] for p in schema["properties"].values())

            validators[tool["name"]] = Draft202012Validator(tool["outputSchema"])

        for tool in tools:
            if tool["name"] in (
                "desktop_action_read_robin",
                "desktop_subflow_read",
                "desktop_action_select",
                "desktop_subflow_copy",
            ):
                states = tool["outputSchema"]["properties"]["clipboard"]["enum"]
                reads = tool["name"] in ("desktop_action_read_robin", "desktop_subflow_read")
                assert ("published" in states) is reads

        limit = tools[0]["inputSchema"]["properties"]["limit"]
        assert (limit["type"], limit["minimum"], limit["maximum"], limit["examples"]) == (
            "integer",
            1,
            100,
            [10],
        )
        assert tools[1]["inputSchema"]["properties"]["inputs"]["examples"] == [{"use_regex": False}]

        def invoke(name: str, args: Message, *, error: bool = False) -> Message:
            result: Message = send("tools/call", {"name": name, "arguments": args})["result"]
            assert result.get("isError", False) is error

            text = result["content"][0]["text"]

            if error:
                assert ":" in text and "structuredContent" not in result

                return result

            data: Message = result["structuredContent"]
            validators[name].validate(data)
            assert json.loads(text) == data

            return data

        for name, arguments in (
            ("desktop_designer_debug_status", {}),
            ("desktop_designer_step", {"target": "current", "mode": "next"}),
            ("desktop_breakpoint_list", {"subflow": "Main"}),
            ("desktop_breakpoint_list", {"subflow": "Main", "scan_from": 1201}),
            ("desktop_breakpoint_set", {"subflow": "Main", "position": 1, "enabled": True}),
            ("desktop_variable_read", {"variables": [{"name": "X", "scope": "global"}]}),
        ):
            reply = invoke(name, {"session_id": "missing", **arguments})
            assert reply["status"] == "INVALID_SESSION" and reply["dispatched"] is False

        inspect = "desktop_variable_inspect"
        selector = {"session_id": "missing", "name": MARKER, "scope": "global"}
        projected = dict(selector, operation="cell", row=8542, column="2")
        assert invoke(inspect, projected)["status"] == "INVALID_SESSION"
        assert MARKER not in json.dumps(invoke(inspect, dict(projected, column=True), error=True))

        assert invoke(inspect, selector)["status"] == "INVALID_SESSION"
        assert MARKER not in json.dumps(invoke(inspect, dict(selector, path=[True]), error=True))

        invalid = {"session_id": "missing", "variables": [{"variable_ref": "v", "name": MARKER}]}
        assert MARKER not in json.dumps(invoke("desktop_variable_read", invalid, error=True))

        serializer = "desktop_action_serialize"
        single = {"action": "set", "variable": "Price", "value": 3}

        sql_action = "database.execute_sql_statement"
        sql = {"connection": {"var": "Db"}, "statement": "SELECT 1"}
        assert invoke(SEARCH, {"query": "Execute SQL statement"})["matches"][0]["id"] == sql_action
        assert (
            invoke(DESCRIBE, {"action": sql_action})["outputs"]["result"]["data_type"]
            == "data_table"
        )

        statement = invoke(serializer, {"actions": {"action": sql_action, "parameters": sql}})
        assert statement["robin"].startswith("Database.ExecuteSqlStatement.Execute Connection: Db ")

        for name, request in ((SEARCH, {"query": ACTION}), (DESCRIBE, {"action": ACTION})):
            assert '"emission"' not in json.dumps(invoke(name, request))
            invoke(name, request | {"emission": {}}, error=True)

        action = "scripting.run_dot_net_script"
        hit = invoke(SEARCH, {"query": action})["matches"][0]
        assert "reference" not in hit and "references" not in hit

        detail = invoke(DESCRIBE, {"action": hit["id"]})
        assert "reference" not in detail
        assert len(detail["references"]) > 1

        for link in detail["references"]:
            assert set(link) == {"title", "description", "url"}

        injected = {"action": "clipboard.clear", "emission": {}}
        assert invoke(serializer, {"actions": injected})["status"] == "invalid"

        request_schema = Draft202012Validator(tools[-1]["inputSchema"])
        mixed = {"actions": {**single, "value": ["%", {"expression": "Unit * Count"}]}}
        request_schema.validate(mixed)

        for invalid_value in (
            {"expr": "X", "extra": True},
            [{"expr": "X", "expression": "Y"}],
            ["Total", [1]],
        ):
            invalid_request = {"actions": {**single, "value": invalid_value}}
            assert not request_schema.is_valid(invalid_request)
            assert invoke(serializer, invalid_request)["status"] == "invalid"

        assert invoke(serializer, mixed)["robin"] == "SET Price TO $'''%%%Unit * Count%'''"
        request_schema.validate({"actions": single})
        assert invoke(serializer, {"actions": single})["robin"] == "SET Price TO 3"

        for transfer in ("go_to", "stop_flow", "exit_subflow", "exit_loop", "next_loop"):
            for complete in (True, False):
                direct = None

                for depth in range(3):
                    program = _region_program(transfer, depth)
                    region_request = {"actions": [program], "context": {"complete": complete}}
                    result = invoke(serializer, region_request)
                    assert result["status"] == "complete"
                    assert "SET Y TO Missing" in result["robin"]
                    assert result["robin"].count("**ENDREGION") == depth

                    dependencies = result["dependencies"]
                    assert not dependencies["used"] and not dependencies["unresolved_variables"]
                    assert "Y" not in dependencies["produced"]

                    if direct is None:
                        direct = dependencies

                    else:
                        assert dependencies == direct

        desktop = Path(__file__).parents[1] / "fixtures" / "desktop_actions.json"
        gets = [
            node
            for node, _ in json.loads(desktop.read_bytes())
            if node["action"] == "web.invoke_web_service" and "method" in node["parameters"]
        ]
        assert len(gets) == 6

        payload = "synthetic GET body"
        for node in gets:
            node["parameters"]["request_body"] = payload

        warned_gets = invoke(serializer, {"actions": gets})
        assert warned_gets["status"] == "complete" and warned_gets["robin"].count(payload) == 6
        assert [w["path"] for w in warned_gets["warnings"]] == [
            f"/actions/{i}/parameters/request_body" for i in range(6)
        ]
        assert all(
            w["code"] == "HTTP_GET_REQUEST_BODY_MAY_BE_IGNORED" and payload not in w["message"]
            for w in warned_gets["warnings"]
        )

        fixtures = Path(__file__).parents[1] / "fixtures"

        for filename in (
            "authoring.json",
            "desktop_actions.json",
            "native_actions.json",
            "classic_calls.json",
            "custom_forms.json",
        ):
            for node, expected in json.loads((fixtures / filename).read_bytes()):
                request = {"actions": node, "separator": "lf"}
                request_schema.validate(request)
                result = invoke(serializer, request)
                assert result["status"] == "complete" and result["robin"] == expected

        actions = {
            node["action"]
            for node, _ in json.loads((fixtures / "native_actions.json").read_bytes())
        }

        for action in sorted(actions):
            hit = invoke(SEARCH, {"query": action})["matches"][0]
            assert hit["id"] == action
            assert invoke(DESCRIBE, {"action": action})["id"] == action

        increment = {
            "action": "variables.increase_variable",
            "parameters": {"value": {"var": "Price"}, "increment_value": 1.25},
        }
        mutation = {"actions": [single, increment], "context": {"complete": True}}
        request_schema.validate(mutation)
        changed = invoke(serializer, mutation)
        assert changed["robin"].endswith(
            "Variables.IncreaseVariable Value: Price IncrementValue: 1.25"
        )
        assert changed["dependencies"]["used"] == changed["dependencies"]["produced"] == ["Price"]

        for query in ("Variables.CreateNewList", "System.Ping", "If.System.IfProcess"):
            hit = invoke(SEARCH, {"query": query})["matches"][0]
            description = invoke(DESCRIBE, {"action": hit["id"]})
            assert description["automation_id"] == query

        path_action = "file.get_path_part"
        outputs = invoke(DESCRIBE, {"action": path_action})["outputs"]
        stem = outputs["file_name_without_extension"]
        extension = outputs["extension"]

        assert stem["native_name"] == "FileNameWithoutExtension"
        assert stem["default_variable"] == "FileNameNoExtension"
        assert extension["native_name"] == "Extension"
        assert extension["default_variable"] == "FileExtension"

        split_path = {
            "action": path_action,
            "parameters": {"file": "sample.txt"},
            "outputs": {
                "file_name_without_extension": "NomeEscolhido",
                "extension": "ExtensaoEscolhida",
            },
        }
        result = invoke(serializer, {"actions": split_path})

        assert result["status"] == "complete" and not result["warnings"]
        assert result["robin"] == (
            "File.GetPathPart File: $'''sample.txt''' "
            "FileNameWithoutExtension=> NomeEscolhido Extension=> ExtensaoEscolhida"
        )

        replace = {
            "action": "text.replace",
            "parameters": {
                "text": {"var": "Price"},
                "find": "3",
                "replacement": "4",
                "use_regex": True,
            },
            "outputs": {"result": "Result"},
        }
        batch = {"actions": [single, replace]}
        request_schema.validate(batch)
        serialized = invoke(serializer, batch)
        assert serialized["status"] == "complete"
        assert serialized["robin"].startswith(
            "SET Price TO 3\r\nText.Replace.ReplaceTextWithRegex "
        )
        assert serialized["dependencies"]["variables"] == []
        assert serialized["warnings"] == []

        reverse = {
            "action": "text.reverse",
            "parameters": {"text": "A🙂B"},
            "outputs": {"result": "Reversed"},
        }
        warned = invoke(serializer, {"actions": [reverse] * 500})
        assert warned["status"] == "complete" and warned["diagnostics"] == []
        assert warned["action_count"] == warned["logical_count"] == warned["line_count"] == 500
        assert warned["dependencies"]["produced"] == ["Reversed"]
        assert (
            warned["robin"].splitlines()
            == ["Text.Reverse Text: $'''A🙂B''' ReversedText=> Reversed"] * 500
        )
        assert [w["path"] for w in warned["warnings"]] == [
            f"/actions/{index}/parameters/text" for index in range(500)
        ]
        assert all(w["code"] == "REVERSE_SUPPLEMENTARY_UNICODE" for w in warned["warnings"])

        excessive = invoke(serializer, {"actions": [reverse] * 501})
        assert excessive["diagnostics"][0]["code"] == "LIMIT_EXCEEDED"
        assert excessive["robin"] is None and not excessive["warnings"]

        invalid = invoke(
            serializer, {"actions": [single, {"action": "comment", "text": MARKER + "#/"}]}
        )
        assert invalid["robin"] is None
        assert invalid["diagnostics"][0]["path"] == "/actions/1/text"
        invoke(serializer, {"actions": single | {MARKER: MARKER}})
        invoke("desktop_regex_match", {"pattern": MARKER, "text": "", "limit": True}, error=True)

        for tool in tools:
            properties = tool["inputSchema"]["properties"]

            if tool["name"] == "desktop_regex_replace":
                option = properties["activate_escape_sequences"]
                assert option["type"] == "boolean" and option["default"] is False

            elif tool["name"].startswith("desktop_regex_"):
                assert "activate_escape_sequences" not in properties

        pattern = r"(?<id>\d+)"
        validation = invoke("desktop_regex_validate", {"pattern": pattern})
        args = {"pattern": pattern, "text": "😀42"}
        hits = invoke("desktop_regex_match", args)
        preview = invoke("desktop_regex_replace", {**args, "replacement": "[${id}]"})

        assert validation["status"] == hits["status"] == preview["status"] == "OK"
        assert validation["groups"] == [{"name": "id", "number": 1}]
        assert hits["matches"][0]["index"] == 2
        assert preview["result"] == "😀[42]"

        for enabled, expected in [(False, r"João\nMaria"), (True, "João\nMaria")]:
            escaped = invoke(
                "desktop_regex_replace",
                {
                    "pattern": ",",
                    "text": "João,Maria",
                    "replacement": r"\n",
                    "activate_escape_sequences": enabled,
                },
            )
            assert escaped["status"] == "OK" and escaped["result"] == expected

        invalid_template = invoke(
            "desktop_regex_replace",
            {
                "pattern": "a",
                "text": "b",
                "replacement": "$" + "9" * 18,
            },
        )
        assert invalid_template["status"] == "INVALID_REPLACEMENT"

        emoji = invoke("desktop_regex_replace", {"pattern": ".", "text": "😀", "replacement": "$&"})
        assert emoji["result"] == "😀" and emoji["replacement_count"] == 2

        disabled = send("tools/call", {"name": "desktop_console_open", "arguments": {}})["result"]
        assert (
            disabled["isError"] and disabled["structuredContent"]["status"] == "AUTOMATION_DISABLED"
        )

        assert invoke(DISCOVER, {}) == {"status": "AUTOMATION_DISABLED", "candidates": []}
        assert invoke(BIND, {"candidate_id": MARKER})["status"] == "INVALID_CANDIDATE"
        assert invoke(STATUS, {"session_id": MARKER})["status"] == "INVALID_SESSION"
        assert (
            invoke(UPDATE_VIEW, {"session_id": MARKER, "panels": {"actions": False}})["status"]
            == "INVALID_SESSION"
        )

        examples: dict[str, Message] = {
            "designer_run": {},
            "designer_pause": {"target": "current"},
            "designer_resume": {"target": "current"},
            "designer_stop": {"target": "current"},
            "designer_wait": {},
            "designer_publish": {},
            "designer_save": {},
            "designer_save_as": {"name": "New flow"},
            "designer_discard_changes": {},
            "designer_close": {"on_unsaved": "refuse"},
            "flow_search": {"query": "Wait"},
            "variable_list": {},
            "variable_create": {"name": "Sample", "scope": "global", "group": "input"},
            "variable_edit": {
                "variable_ref": MARKER,
                "sensitive": True,
                "clear_default": True,
                "name": "Customer",
                "merge_if_exists": True,
            },
            "variable_delete": {"variable_ref": MARKER},
            "variable_set_pinned": {"variable_ref": MARKER, "pinned": True},
            "variable_reset": {"variable_ref": MARKER},
            "variable_clear_values": {},
            "variable_find_usages": {"variable_ref": MARKER},
            "error_list": {},
            "action_goto": {"hit_ref": MARKER},
            "action_expand": {"subflow": "Local", "position": 2, "expanded": False},
            "action_select": {"subflow": "Global", "mode": "clear"},
            "action_read_robin": {"subflow": "Main", "scope": "all"},
            "subflow_read": {"subflow": "Main"},
            "action_panel_search": {"query": "variable"},
            "action_set_favorite": {"action_ref": MARKER, "favorite": True},
            "ui_element_list": {},
            "ui_element_find_usages": {"element_ref": MARKER},
            "ui_element_rename": {"element_ref": MARKER, "new_name": "Example"},
            "ui_element_delete": {"element_ref": MARKER},
            "subflow_create": {"name": "Sample", "scope": "local"},
            "subflow_edit": {"subflow": "Sample", "new_name": "Review"},
            "subflow_find_usages": {"subflow": "Sample"},
            "subflow_copy": {"subflow": "Sample"},
            "subflow_paste": {"copy_ref": MARKER},
            "subflow_move": {"subflow": "Sample", "direction": "up"},
            "subflow_sort": {"sort_order": "ascending"},
            "subflow_delete": {"subflow": "Sample"},
            "subflow_close": {"subflow": "Sample", "scope": "others"},
            "action_insert": {"subflow": "Main", "placement": "start", "robin": "# Hello"},
            "action_copy": {"subflow": "Main", "all": True},
            "action_paste": {"subflow": "Main", "placement": "end", "copy_ref": MARKER},
            "action_delete": {"subflow": "Main", "position": 1},
            "action_replace": {"subflow": "Main", "start": 1, "end": 2, "robin": "# Hello"},
            "action_duplicate": {"subflow": "Main", "position": 1},
            "action_properties": {"subflow": "Main", "position": 1},
            "action_set_name": {"subflow": "Main", "position": 1, "name": None},
            "action_set_note": {"subflow": "Main", "position": 1, "note": "Hello"},
            "action_set_enabled": {"subflow": "Main", "position": 1, "enabled": True},
            "action_set_logging": {"subflow": "Main", "position": 1, "enabled": False},
            "action_cut": {"subflow": "Main", "position": 1},
            "action_relocate": {"subflow": "Main", "position": 1, "placement": "end"},
            "action_undo": {"subflow": "Main"},
            "action_redo": {"subflow": "Main"},
            "action_move": {"subflow": "Main", "position": 2, "direction": "up"},
        }

        for op, fields in examples.items():
            name = "desktop_" + op
            assert invoke(name, {"session_id": MARKER, **fields})["status"] == "INVALID_SESSION"
            invoke(name, {"session_id": MARKER, MARKER: MARKER}, error=True)

        invoke(BIND, {"pid": 1, "hwnd": 1}, error=True)
        invoke(BIND, {"candidate_id": 42}, error=True)
        invoke(DISCOVER, {"flow_hint": "  "}, error=True)
        assert invoke(LIST, {"session_id": MARKER})["status"] == "INVALID_SESSION"
        assert invoke(SELECT, {"session_id": MARKER, "name": MARKER})["status"] == "INVALID_SESSION"
        assert (
            invoke(READ, {"session_id": MARKER, "subflow": MARKER})["status"] == "INVALID_SESSION"
        )

        for invalid in (
            {"start": True},
            {"start": "1"},
            {"end": 5},
            {"limit": 1},
            {"cursor": "a", "start": 1},
            {MARKER: MARKER},
        ):
            invoke(READ, {"session_id": "test", "subflow": MARKER, **invalid}, error=True)

        invoke(LIST, {"session_id": "test", "limit": True}, error=True)
        invoke(SELECT, {"session_id": "test", "name": ""}, error=True)

        for query, variant in [
            ("text.replace", None),
            ("Text.Replace", None),
            ("Replace text", None),
            ("substitute", None),
            ("Text.Replace.ReplaceText", "literal"),
            ("Text.Replace.ReplaceTextWithRegex", "regex"),
        ]:
            page = invoke(SEARCH, {"query": query})
            assert page["total"] == len(page["matches"]) == 1

            match = page["matches"][0]
            assert match["id"] == ACTION and match.get("variant") == variant

        assert invoke(SEARCH, {"query": "absent"}) == {"matches": [], "total": 0}

        page = invoke(SEARCH, {"query": "TEXT", "limit": 100})
        assert page["total"] == len(page["matches"]) == 43
        assert sum(m["id"].startswith("text.") for m in page["matches"]) == 19

        for match in page["matches"]:
            described = invoke(DESCRIBE, {"action": match["id"]})
            assert described["name"] == match["name"]

        crop = invoke(DESCRIBE, {"action": "text.crop_text", "inputs": {"mode": "after"}})
        assert "end_flag" not in crop["parameters"]
        assert crop["outputs"]["found"]["data_type"] == "boolean"

        both = invoke(DESCRIBE, {"action": ACTION})
        assert set(both["variants"]) == {"literal", "regex"}
        assert both["status"] == "multiple_variants"
        assert both["parameters"]["use_regex"]["default"] is False
        assert both["parameters"]["comparison_type"]["available_when"] == {"use_regex": False}

        for regex in (False, True):
            result = invoke(DESCRIBE, {"action": ACTION, "inputs": {"use_regex": regex}})
            assert result["status"] == "resolved"
            assert list(result["variants"]) == ["regex" if regex else "literal"]

            variant = next(iter(result["variants"].values()))
            assert variant["signature"] == "Text.Replace.ReplaceText" + (
                "WithRegex" if regex else ""
            )

            order = ["text", "find", "ignore_case", "replacement", "escape_sequences"]

            if not regex:
                order.append("comparison_type")
                assert set(result["parameters"]["comparison_type"]["options"]) == {
                    "ordinal",
                    "culture_sensitive",
                }

            assert variant["parameter_order"] == order
            assert set(result["parameters"]) == set(order + ["use_regex"])

            assert variant["outputs"] == ["result"]
            assert (
                result["outputs"]
                == both["outputs"]
                == {
                    "result": {
                        "data_type": "text",
                        "native_name": "Result",
                        "default_variable": "Replaced",
                    }
                }
            )

        for bad in (False, True, 0, 101, "2", None, 2.5):
            invoke(SEARCH, {"query": MARKER, "limit": bad}, error=True)

        for args in ({MARKER: MARKER, "query": "x"}, {"query": " "}, {"query": "a" * 201}, {}):
            invoke(SEARCH, args, error=True)

        bad_inputs: object
        for bad_inputs in [
            None,
            [],
            '{"use_regex":true}',
            {MARKER: MARKER},
            {"use_regx": True},
            {"use_regex": 1},
            {"use_regex": 0},
            {"use_regex": "true"},
            {"comparison_type": MARKER},
            {"text": {MARKER: MARKER}},
            {"use_regex": True, "comparison_type": "ordinal"},
        ]:
            invoke(DESCRIBE, {"action": ACTION, "inputs": bad_inputs}, error=True)

        invoke(DESCRIBE, {"action": "unknown.action"}, error=True)
        invoke(DESCRIBE, {"action": ACTION, MARKER: MARKER}, error=True)

        for params in ({"name": MARKER}, {"name": SEARCH, "arguments": [MARKER]}):
            assert send("tools/call", params)["error"]["code"] == -32602


def _document_examples(document: str, heading: str) -> list[str]:
    path = Path(__file__).resolve().parents[2] / "docs" / document
    section = path.read_text(encoding="utf-8").split(f"\n{heading}\n", 1)[1].split("\n##", 1)[0]

    return re.findall(r"```json\n(.*?)\n```", section, re.DOTALL)


def test_guide_examples(tmp_path: Path) -> None:
    """Validate documented inspection receipts and exercise catalog requests."""
    receipts = _document_examples("debugging.md", "### Inspection receipt")
    examples = _document_examples("catalog.md", "## Look up an action")
    assert receipts and examples

    with _client(tmp_path, mode="full") as send:
        tools = send("tools/list", {})["result"]["tools"]
        viewer = next(t for t in tools if t["name"] == "desktop_variable_inspect")
        validator = Draft202012Validator(viewer["outputSchema"])

        for receipt in receipts:
            validator.validate(json.loads(receipt))

        for example in examples:
            arguments = json.loads(example)
            name = SEARCH if "query" in arguments else DESCRIBE
            result = send("tools/call", {"name": name, "arguments": arguments})["result"]
            assert not result.get("isError")
            content = result["structuredContent"]

            if name == SEARCH:
                (match,) = content["matches"]
                assert match["id"] == ACTION and match["automation_id"] == "Text.Replace"
                continue

            use_regex = arguments.get("inputs", {}).get("use_regex")

            if use_regex is None:
                assert content["status"] == "multiple_variants"
                assert set(content["variants"]) == {"literal", "regex"}
                assert content["parameters"]["use_regex"]["default"] is False

            elif use_regex:
                assert (
                    content["variants"]["regex"]["signature"] == "Text.Replace.ReplaceTextWithRegex"
                )
                assert "comparison_type" not in content["parameters"]

            else:
                assert content["variants"]["literal"]["signature"] == "Text.Replace.ReplaceText"
                assert set(content["parameters"]["comparison_type"]["options"]) == {
                    "ordinal",
                    "culture_sensitive",
                }


@pytest.mark.parametrize(
    "fixture",
    [
        "data_table_actions.json",
        "database.json",
        "dotnet_script.json",
        "excel.json",
        "word.json",
        "ftp.json",
        "email.json",
        "cmd_session.json",
        "ocr.json",
        "workstation.json",
        "terminal_emulation.json",
    ],
)
def test_native_fixtures_over_stdio(tmp_path: Path, fixture: str) -> None:
    """Exercise the independent Designer samples through the executable."""
    path = Path(__file__).parents[1] / "fixtures" / fixture
    cases = json.loads(path.read_bytes())
    name = "desktop_action_serialize"

    with _client(tmp_path, mode="headless") as send:
        tools = send("tools/list", {})["result"]["tools"]
        tool = next(item for item in tools if item["name"] == name)
        inputs = Draft202012Validator(tool["inputSchema"])
        outputs = Draft202012Validator(tool["outputSchema"])

        for case in cases:
            inputs.validate(case["request"])
            result = send("tools/call", {"name": name, "arguments": case["request"]})["result"]
            structured = result["structuredContent"]
            outputs.validate(structured)

            assert not result.get("isError")
            assert json.loads(result["content"][0]["text"]) == structured
            assert structured["robin"] == case["robin"]


def test_unsupported_version(tmp_path: Path) -> None:
    """Check the supported version hint without retrying the operation."""
    with _client(tmp_path, "2099-01-01") as send:
        error = send("tools/list", {})["error"]
        assert error["code"] == -32022
        assert error["data"]["supported"] == [MODERN]


def test_navigation_sequence(tmp_path: Path) -> None:
    """Use the wheel's transport and a synthetic surface without native input."""
    with _client(tmp_path, synthetic=True) as send:
        schemas = {
            t["name"]: Draft202012Validator(t["outputSchema"])
            for t in send("tools/list", {})["result"]["tools"]
        }

        def call(tool: str, **args: object) -> Message:
            response = send("tools/call", {"name": tool, "arguments": args})["result"]
            data: Message = response["structuredContent"]
            schemas[tool].validate(data)
            assert json.loads(response["content"][0]["text"]) == data

            return data

        (choice,) = call(DISCOVER)["candidates"]
        session = call(BIND, candidate_id=choice["candidate_id"])["session_id"]
        read = call(READ, session_id=session, subflow="Main", start=2, end=35)
        assert read["complete"] and len(read["items"]) == 25
        assert read["items"][0]["position"] == 2
        assert len({item["ref"] for item in read["items"]}) == 25
        assert read["items"][0]["block"] is None
        remaining = call(READ, session_id=session, subflow="Main", cursor=read["next_cursor"])
        assert remaining["processed"] == {"start": 27, "end": 31}
        assert remaining["next_cursor"] is None and remaining["logical_total"] == 31
        assert call(READ, session_id=session, subflow="Review")["status"] == "SELECT_SUBFLOW_FIRST"

        page = call(LIST, session_id=session, limit=2)
        tail = call(LIST, session_id=session, cursor=page["next_cursor"])
        items = page["items"] + tail["items"]
        assert len(items) == 5 and sum(row["open"] for row in items) == 4
        assert [row["inventory_index"] for row in items] == list(range(5))
        assert [row["tab_index"] for row in items] == [0, 2, None, 1, 3]
        assert page["view_revision"] and page["view_revision"] == tail["view_revision"]
        assert page["current"] == "Main" and not items[2]["open"]

        change = call(SELECT, session_id=session, name="Review")
        assert change["changed"] and change["previous"] == "Main"
        repeat = call(SELECT, session_id=session, name="Review")
        assert repeat["status"] == "already_selected" and repeat["changed"] is False
        assert (
            call(LIST, session_id=session, cursor=page["next_cursor"])["status"] == "STALE_CURSOR"
        )

        opened = call(SELECT, session_id=session, name="Validate Customer")
        assert opened["current"] == "Validate Customer"
        updated = call(LIST, session_id=session)
        assert all(item["open"] for item in updated["items"])
        assert updated["items"][2]["tab_index"] == 4
        assert updated["view_revision"] == opened["view_revision"] != change["view_revision"]
        assert call(SELECT, session_id=session, name="Main")["current"] == "Main"


@pytest.mark.parametrize("protocol", [MODERN, LEGACY])
def test_console_cycle(tmp_path: Path, protocol: str) -> None:
    """Exercise all Console tools and consume the Designer token on the same transport."""
    with _client(tmp_path, protocol, synthetic=True) as send:
        if protocol == LEGACY:
            send(
                "initialize", {"clientInfo": CLIENT, "capabilities": {}, "protocolVersion": LEGACY}
            )
            send("notifications/initialized", {})

        schemas = {
            t["name"]: Draft202012Validator(t["outputSchema"])
            for t in send("tools/list", {})["result"]["tools"]
        }
        seen = set()

        def call(tool: str, **args: object) -> Message:
            name = "desktop_" + tool
            seen.add(name)
            response = send("tools/call", {"name": name, "arguments": args})["result"]
            data: Message = response["structuredContent"]
            schemas[name].validate(data)
            assert (
                not response.get("isError") and json.loads(response["content"][0]["text"]) == data
            )

            return data

        cid = call("console_open")["console_id"]
        assert cid and call("console_open")["console_id"] == cid
        assert call("environment_current", console_id=cid)["environment"] == "Lab"
        (candidate,) = call("session_discover")["candidates"]
        assert candidate["environment_name"] == "Lab"
        bound = call("session_bind", candidate_id=candidate["candidate_id"])
        assert bound["designer"]["environment_name"] == "Lab"

        options = call("environment_list", console_id=cid, limit=1)
        assert options["environments"][0]["active"]
        tail = call("environment_list", console_id=cid, cursor=options["next_cursor"])
        other = tail["environments"][0]["environment_ref"]
        assert call("environment_select", console_id=cid, name="Lab")["changed"] is False
        switched = call("environment_select", console_id=cid, environment_ref=other)
        assert switched["changed"] and switched["console_id"] != cid
        cid = switched["console_id"]
        assert call("environment_current", console_id=cid)["environment"] == "Second"
        assert call("subflow_list", session_id=bound["session_id"])["current"] == "Main"
        (previous,) = call("session_discover")["candidates"]
        assert previous["environment_name"] == "Lab"

        result = call("flow_list", console_id=cid, query="Exam")
        (flow,) = result["items"]
        edit = call("flow_edit", console_id=cid, flow_ref=flow["flow_ref"])
        assert call("subflow_list", session_id=edit["session_id"])["current"] == "Main"

        assert not call("console_navigate", console_id=cid, page="flows")["changed"]
        assert call("console_refresh", console_id=cid)["status"] == "refreshed"
        page = call("flow_list", console_id=cid, limit=1)
        assert (
            call("flow_list", console_id=cid, cursor=page["next_cursor"])["items"][0]["name"]
            == "Sample"
        )

        copy = call("flow_copy", console_id=cid, name="Sample", new_name="Draft")
        renamed = call(
            "flow_rename", console_id=cid, flow_ref=copy["items"][0]["flow_ref"], new_name="Test"
        )
        assert renamed["items"][0]["name"] == "Test"
        started = call("flow_run", console_id=cid, name="Test")
        assert started["status"] == "started"
        assert started["items"][0]["execution_identified"] is True
        assert "private" not in json.dumps(started)
        missing = dict(started["items"][0])
        del missing["execution_identified"]
        assert not schemas["desktop_flow_run"].is_valid(started | {"items": [missing]})

        execution = started["items"][0]["flow_ref"]
        (running,) = call("flow_list", console_id=cid, query="Test")["items"]
        assert running["state"] == "running"
        assert "execution_identified" not in running
        assert call("flow_stop", console_id=cid, flow_ref=execution)["status"] == "stopped"
        assert call("flow_stop", console_id=cid, name="Test")["status"] == "already_stopped"

        unidentified = call("flow_run", console_id=cid, name="Sample")
        assert unidentified["status"] == "started"
        assert unidentified["items"][0]["execution_identified"] is False

        blank = call(
            "flow_create",
            console_id=cid,
            source="blank",
            name="Blank",
            mode="sequence",
            power_fx=False,
        )
        assert blank["session_id"] and blank["saved"] is None
        template = call("template_list", console_id=cid)["items"][0]
        created = call(
            "flow_create",
            console_id=cid,
            source="template",
            template_ref=template["template_ref"],
            name="Based",
        )
        assert call("subflow_list", session_id=created["session_id"])["current"] == "Main"
        new = call("template_create", console_id=cid, source="flow", flow_name="Sample", name="New")
        assert new["items"][0]["selectable"] is None
        assert set(CONSOLE_TOOLS) <= seen

        args = {
            "console_id": cid,
            "source": "template",
            "name": "Other",
            "template_ref": new["items"][0]["template_ref"],
        }
        failed = send("tools/call", {"name": "desktop_flow_create", "arguments": args})["result"]
        assert failed["isError"] and failed["structuredContent"]["status"] == "TEMPLATE_UNAVAILABLE"

        for tool, fields in [
            ("desktop_environment_select", {"name": "a", "environment_ref": "b"}),
            ("desktop_environment_select", {}),
            ("desktop_flow_edit", {"name": "a", "flow_ref": "b"}),
            ("desktop_flow_create", {"source": "template", "name": "a"}),
            ("desktop_flow_create", {"source": "blank", "name": "a", "template_ref": "x"}),
        ]:
            reply = send("tools/call", {"name": tool, "arguments": {"console_id": cid, **fields}})
            assert reply["result"]["isError"]


@pytest.mark.parametrize("protocol", [MODERN, LEGACY])
def test_canvas_continuation(tmp_path: Path, protocol: str) -> None:
    """Read 321 margins through real stdio, session cursors and a ten-row synthetic surface."""
    with _client(tmp_path, protocol, synthetic=True) as send:
        if protocol == LEGACY:
            send(
                "initialize", {"clientInfo": CLIENT, "capabilities": {}, "protocolVersion": LEGACY}
            )
            send("notifications/initialized", {})

        schemas = {
            t["name"]: Draft202012Validator(t["outputSchema"])
            for t in send("tools/list", {})["result"]["tools"]
        }

        def call(tool: str, **args: object) -> Message:
            response = send("tools/call", {"name": tool, "arguments": args})["result"]
            assert not response.get("isError")
            data: Message = response["structuredContent"]
            schemas[tool].validate(data)
            assert json.loads(response["content"][0]["text"]) == data
            return data

        (candidate,) = call(DISCOVER)["candidates"]
        session = call(BIND, candidate_id=candidate["candidate_id"])["session_id"]
        assert call(SELECT, session_id=session, name="Review")["current"] == "Review"
        status = call(STATUS, session_id=session)
        assert status["status"] == "observed" and status["active_subflow"] == "Review"
        assert status["flow"] == "Example" and status["environment_name"] == "Lab"
        body = call("desktop_action_read_robin", session_id=session, subflow="Review", scope="all")
        assert body["robin"] == ('/# Unicode 客戶\r\n"example" #/\r\n' * 321)
        large = call("desktop_action_read_robin", session_id=session, subflow="Large", scope="all")
        assert large["status"] == "RESPONSE_TOO_LARGE" and large["robin"] is None
        definition = call("desktop_subflow_read", session_id=session, subflow="Review")
        assert definition["robin"].startswith("FUNCTION Review")
        copied = call("desktop_action_copy", session_id=session, subflow="Main", position=1)
        assert copied["status"] == "copied" and copied["copy_ref"]
        assert "robin" not in copied and "Private" not in json.dumps(copied)
        args = dict(session_id=session, subflow="Other", copy_ref=copied["copy_ref"])
        assert (
            call("desktop_subflow_paste", session_id=session, copy_ref=copied["copy_ref"])["status"]
            == "STALE_REFERENCE"
        )
        pasted = call("desktop_action_paste", placement="start", **args)
        assert pasted["status"] == "pasted" and pasted["changed"]
        assert pasted["copy_ref"] and pasted["copy_ref"] != copied["copy_ref"]
        assert (
            call("desktop_action_paste", placement="start", **args)["status"] == "STALE_REFERENCE"
        )

        cut = call("desktop_action_cut", session_id=session, subflow="Main", position=1)
        assert cut["status"] == "cut" and cut["copy_ref"] and cut["removed"] == 1
        assert "Private" not in json.dumps(cut)
        assert (
            call(
                "desktop_action_paste",
                session_id=session,
                subflow="Other",
                placement="start",
                copy_ref=cut["copy_ref"],
            )["status"]
            == "pasted"
        )

        partial = call("desktop_action_cut", session_id=session, subflow="Main", position=2)
        assert partial["status"] == "partial" and partial["changed"] and partial["removed"] == 1
        assert partial["copy_ref"] is None and partial["clipboard"] == "external"
        assert partial["reason"] == "CLIPBOARD_CHANGED"

        first = call("desktop_action_panel_search", session_id=session, limit=1)
        assert first["entries"][0]["category_ref"] and first["next_cursor"]
        second = call(
            "desktop_action_panel_search", session_id=session, limit=1, cursor=first["next_cursor"]
        )
        (action,) = second["entries"]
        assert action["catalog_id"] == "text.replace" and action["favorite"] is False

        for changed in (True, False):
            change = call(
                "desktop_action_set_favorite",
                session_id=session,
                action_ref=action["action_ref"],
                favorite=True,
            )
            assert change["changed"] is changed and change["dispatched"] is changed

        bounds: Message = {"start": 1, "end": 321}

        for start in range(1, 322, 25):
            page = call(READ, session_id=session, subflow="Review", **bounds)
            end = min(start + 24, 321)
            assert page["complete"] and page["status"] == "complete" and not page["gaps"]
            assert page["restoration"] == "not_restored"
            assert page["processed"] == {"start": start, "end": end}
            assert [item["position"] for item in page["items"]] == list(range(start, end + 1))

            if end < 321:
                assert page["next_cursor"]
                bounds = {"cursor": page["next_cursor"]}

            else:
                assert page["logical_total"] == 321 and page["next_cursor"] is None


def test_view_update_over_stdio(tmp_path: Path) -> None:
    """Keep nested omissions through MCP and the synthetic worker boundary."""
    with _client(tmp_path, synthetic=True) as send:

        def call(tool: str, **args: object) -> Message:
            result: Message = send("tools/call", {"name": tool, "arguments": args})["result"]
            return result

        (candidate,) = call(DISCOVER)["structuredContent"]["candidates"]
        session = call(BIND, candidate_id=candidate["candidate_id"])["structuredContent"][
            "session_id"
        ]
        result = call(UPDATE_VIEW, session_id=session, panels={"actions": False})
        assert result["structuredContent"]["applied"] == ["panels.actions"]
        assert result["structuredContent"]["panels"]["actions"] is False
        invalid = call(UPDATE_VIEW, session_id=session, panels={"actions": None})
        assert invalid["isError"]


def test_regex_matrix(tmp_path: Path) -> None:
    """Check the shared Desktop fixtures through the installed command."""
    data = (Path(__file__).resolve().parents[1] / "fixtures/regex.json").read_text(encoding="utf-8")
    matrix = json.loads(data)

    with _client(tmp_path) as send:

        def call(operation: str, **arguments: object) -> Message:
            params = {"name": "desktop_regex_" + operation, "arguments": arguments}
            reply = send("tools/call", params)["result"]
            content: Message = reply["structuredContent"]
            assert json.loads(reply["content"][0]["text"]) == content

            return content

        for pattern, text, flag, template, positions, off, on in matrix["main"]:
            args = dict(
                pattern=pattern, text=text, ignore_case=flag, culture_invariant=pattern == "i"
            )
            hit = call("match", **args)
            assert [m["index"] for m in hit["matches"]] == positions
            assert call("match", limit=1, **args)["matches"] == hit["matches"][:1]

            for enabled, expected in [(False, off), (True, on)]:
                preview = call(
                    "replace", replacement=template, activate_escape_sequences=enabled, **args
                )
                assert preview["result"] == expected

        for pattern, text, template, enabled, expected in matrix["extra"]:
            result = call(
                "replace",
                pattern=pattern,
                text=text,
                replacement=template,
                activate_escape_sequences=enabled,
            )
            assert result["status"] == ("INVALID_REPLACEMENT" if expected is None else "OK")
            assert result.get("result") == expected


def test_policy_snapshot(tmp_path: Path) -> None:
    """Check both wire projections, immutable permissions and filtered discovery."""
    path = tmp_path / "operator.toml"
    path.write_text("[privacy]\nvariable_values=false", encoding="utf-8-sig")
    env = {"POWER_AUTOMATE_MCP_POLICY": str(path)}

    with _client(tmp_path, synthetic=True, client_env=env) as send:
        found = send("tools/call", {"name": DISCOVER, "arguments": {}})
        assert found["result"]["structuredContent"]["candidates"]
        path.write_text("[flows]\nallow=[]", encoding="utf-8")

        for name in ("desktop_variable_read", "desktop_variable_inspect"):
            result = send("tools/call", {"name": name, "arguments": {"policy": MARKER}})["result"]
            assert result["isError"]
            assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
            assert result["structuredContent"]["status"] == "DATA_RESTRICTED"
            assert result["structuredContent"]["dispatched"] is False

    with _client(tmp_path, synthetic=True, mode="read-only", client_env=env) as send:
        found = send("tools/call", {"name": DISCOVER, "arguments": {}})
        assert not found["result"]["structuredContent"]["candidates"]
        assert "Example" not in str(found)


def test_policy_refusals(tmp_path: Path) -> None:
    """Keep resource and destination refusals distinct on the actual MCP wire."""
    path = tmp_path / "operator.toml"
    path.write_text("[flows]\nallow=['Example']", encoding="utf-8-sig")
    env = {"POWER_AUTOMATE_MCP_POLICY": str(path)}

    with _client(tmp_path, synthetic=True, client_env=env) as send:
        opened = send("tools/call", {"name": "desktop_console_open", "arguments": {}})
        cid = opened["result"]["structuredContent"]["console_id"]

        for name, reason in ((MARKER, "RESOURCE_DENIED"), ("Example", "IDENTITY_INSUFFICIENT")):
            params = {"name": "desktop_flow_copy", "arguments": {"console_id": cid, "name": name}}
            error = send("tools/call", params)["result"]
            assert error["isError"]
            data = error["structuredContent"]
            assert json.loads(error["content"][0]["text"]) == data
            assert data["status"] == reason and data["dispatched"] is False
