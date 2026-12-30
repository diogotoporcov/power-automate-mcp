"""Expose catalog queries, Designer sessions and subflow navigation through MCP stdio."""

from importlib.metadata import version
from typing import Final

from mcp import MCPError, types
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from pydantic import TypeAdapter, ValidationError

from . import authoring, debugging, editing, execution, explore, lifecycle, management, regex_tools
from .access import Refusal
from .canvas import ReadActions
from .catalog import Catalog, QueryError
from .composition import Invalid
from .console import CREATION, TOOLS, FromTemplate, Operation, Result, RunResult
from .models import Contract, Describe, Description, Search, SearchResult
from .modes import Mode
from .policy import advertised, categories
from .serialization import bound_input, compile_program, serialize, shape_error
from .sessions import (
    ActionResult,
    Bind,
    Binding,
    DesignerStatus,
    Discover,
    Discovery,
    Sessions,
    SubflowResult,
)
from .subflows import ListSubflows, SelectSubflow
from .view import DesignerStatusRequest, UpdateView, ViewUpdateResult

_REPLY_BYTES: Final[int] = 4 * 1024 * 1024
SEARCH = "desktop_action_search"
SERIALIZE = "desktop_action_serialize"
DESCRIBE = "desktop_action_describe"
DISCOVER = "desktop_session_discover"
BIND = "desktop_session_bind"
LIST = "desktop_subflow_list"
SELECT = "desktop_subflow_select"
READ = "desktop_action_read"
STATUS = "desktop_designer_status"
UPDATE_VIEW = "desktop_designer_update_view"
INVALID = "INVALID_ARGUMENTS: Check required fields, types and bounds in tools/list."


class PolicyError(Contract):
    """A local restriction cannot be overridden by tool arguments."""

    status: str
    dispatched: bool | None
    message: str = "Local policy restriction. Ask the server operator to review access."


def _error(message: str) -> types.CallToolResult:
    return types.CallToolResult(is_error=True, content=[types.TextContent(text=message)])


def call(catalog: Catalog, params: types.CallToolRequestParams) -> types.CallToolResult:
    """Validate raw arguments before dispatch and expose only safe failures."""
    result: SearchResult | Description

    try:
        if params.name == SEARCH:
            result = catalog.search(Search.model_validate(params.arguments))

        elif params.name == DESCRIBE:
            result = catalog.describe(Describe.model_validate(params.arguments))

        else:
            raise MCPError(-32602, "Unknown tool. Refresh tools/list.")

    except ValidationError:
        # Locations in validation errors can contain untrusted property names.
        return _error(INVALID)

    except QueryError as error:
        return _error(str(error))

    return _success(result)


def _success(result: Contract, *, include_nulls: bool = False) -> types.CallToolResult:
    data = result.model_dump(mode="json", exclude_none=not include_nulls)

    return types.CallToolResult(
        is_error=isinstance(result, PolicyError) or data.get("status") == "EFFECT_UNKNOWN",
        structured_content=data,
        content=[types.TextContent(text=result.model_dump_json(exclude_none=not include_nulls))],
    )


async def session_call(
    sessions: Sessions, params: types.CallToolRequestParams
) -> types.CallToolResult:
    """Keep operational outcomes structured and untrusted validation details private."""
    result: (
        Discovery
        | Binding
        | SubflowResult
        | ActionResult
        | DesignerStatus
        | ViewUpdateResult
        | debugging.Result
        | debugging.Detail
        | execution.Result
        | lifecycle.Result
    )

    try:
        if params.name == DISCOVER:
            args = {} if params.arguments is None else params.arguments
            result = await sessions.discover(Discover.model_validate(args))

        elif params.name == BIND:
            result = await sessions.bind(Bind.model_validate(params.arguments))

        elif params.name == LIST:
            result = await sessions.subflows(ListSubflows.model_validate(params.arguments))

        elif params.name == SELECT:
            result = await sessions.subflows(SelectSubflow.model_validate(params.arguments))

        elif params.name == READ:
            result = await sessions.actions(ReadActions.model_validate(params.arguments))

        elif params.name == STATUS:
            result = await sessions.status(DesignerStatusRequest.model_validate(params.arguments))

        elif params.name in debugging.TOOLS:
            debug_model, _ = debugging.TOOLS[params.name]
            result = await sessions.debug_request(debug_model.model_validate(params.arguments))

        elif params.name in execution.TOOLS:
            command, schema, _ = execution.TOOLS[params.name]
            result = await sessions.execution_request(
                command, schema.model_validate(params.arguments)
            )

        elif params.name in lifecycle.TOOLS:
            operation, model, _ = lifecycle.TOOLS[params.name]
            result = await sessions.lifecycle_request(
                operation, model.model_validate(params.arguments)
            )

        elif params.name == UPDATE_VIEW:
            result = await sessions.update_view(UpdateView.model_validate(params.arguments))

        else:
            raise MCPError(-32602, "Unknown tool. Refresh tools/list.")

    except ValidationError:
        return _error(INVALID)

    return _success(result, include_nulls=True)


def _tools() -> list[types.Tool]:
    tools = [
        types.Tool(
            name=SEARCH,
            description="Search the action catalog without desktop access. "
            "Use the returned ID for description. Try a shorter term on a miss.",
            input_schema=Search.model_json_schema(),
            output_schema=SearchResult.model_json_schema(),
        ),
        types.Tool(
            name=DESCRIBE,
            description="Inspect action parameters and native signatures without desktop access. "
            "Omit inputs to see all choices before selecting a variant. "
            "See authoring for direct references, indexed reads and text composition by variant. "
            "Consult the linked references only when you need additional guidance.",
            input_schema=Describe.model_json_schema(),
            output_schema=Description.model_json_schema(),
        ),
        types.Tool(
            name=DISCOVER,
            description="Inspect open Windows Designers without focusing or binding them. "
            "Check the flow and environment_name, then select one candidate explicitly.",
            input_schema=Discover.model_json_schema(),
            output_schema=Discovery.model_json_schema(),
        ),
        types.Tool(
            name=BIND,
            description="Revalidate a discovered Designer without changing its view. "
            "A locale preference selects resources without changing Designer settings.",
            input_schema=Bind.model_json_schema(),
            output_schema=Binding.model_json_schema(),
        ),
        types.Tool(
            name=LIST,
            description="List available subflows, open tabs and selection in a bound Designer. "
            "May temporarily expand the dropdown. Check completeness and next_cursor.",
            input_schema=ListSubflows.model_json_schema(),
            output_schema=SubflowResult.model_json_schema(),
        ),
        types.Tool(
            name=SELECT,
            description="Switch the bound Designer to an existing subflow by exact name. "
            "May open a tab. Check the confirmed selection before continuing.",
            input_schema=SelectSubflow.model_json_schema(),
            output_schema=SubflowResult.model_json_schema(),
        ),
        types.Tool(
            name=READ,
            description="Read up to 25 numbered actions in the active Designer subflow. "
            "May activate the window and leave blocks expanded or the canvas scrolled. "
            "Check gaps, restoration and next_cursor. No parameter values.",
            input_schema=ReadActions.model_json_schema(),
            output_schema=ActionResult.model_json_schema(),
        ),
        types.Tool(
            name=STATUS,
            description="Inspect the bound Designer and commands without changing its view. "
            "Ready alone does not authorize Run. "
            "Unknown values are null.",
            input_schema=DesignerStatusRequest.model_json_schema(),
            output_schema=DesignerStatus.model_json_schema(),
        ),
        types.Tool(
            name=UPDATE_VIEW,
            description="Update requested Designer panels or the active subflow. "
            "Inspect refused and unknown fields after partial results.",
            input_schema=UpdateView.model_json_schema(),
            output_schema=ViewUpdateResult.model_json_schema(),
        ),
    ]

    for name, (_, request, description) in lifecycle.TOOLS.items():
        tools.append(
            types.Tool(
                name=name,
                description=description,
                input_schema=request.model_json_schema(),
                output_schema=lifecycle.Result.model_json_schema(),
            )
        )

    for name, (debug_model, description) in debugging.TOOLS.items():
        tools.append(
            types.Tool(
                name=name,
                description=description,
                input_schema=debug_model.model_json_schema(),
                output_schema=(
                    debugging.Detail if debug_model is debugging.Inspect else debugging.Result
                ).model_json_schema(),
            )
        )

    for name, (_, execution_model, description) in execution.TOOLS.items():
        tools.append(
            types.Tool(
                name=name,
                description=description,
                input_schema=execution_model.model_json_schema(),
                output_schema=execution.Result.model_json_schema(),
            )
        )

    for op, (model, description) in TOOLS.items():
        schema = model.model_json_schema()

        if op == Operation.CREATE:
            # MCP clients also need a flat object schema to display the arguments.
            schema.update(CREATION.json_schema())
            schema["properties"]["source"] = {
                "type": "string",
                "enum": ["blank", "template"],
                "description": "Start blank or use a selectable published template.",
            }
            schema["properties"]["template_ref"] = FromTemplate.model_json_schema()["properties"][
                "template_ref"
            ]
            schema["required"].append("source")

        tools.append(
            types.Tool(
                name=op.value,
                description=description,
                input_schema=schema,
                output_schema=(RunResult if op == Operation.RUN else Result).model_json_schema(),
            )
        )

    for name, request_type in explore.ALL_TOOLS.items():
        response = (
            editing.PropertyReport
            if issubclass(request_type, editing.Inspection)
            else editing.Report
            if name in editing.TOOLS
            else explore.VariableEditResult
            if request_type is management.EditVariable
            else explore.Managed
            if name in management.TOOLS
            else explore.Result
        )
        output = response.model_json_schema()

        if issubclass(response, explore.Result) and request_type not in (
            explore.Robin,
            explore.Definition,
        ):
            # Only Robin readers publish text through this shared response field.
            clipboard = output["properties"]["clipboard"]
            clipboard["enum"].remove("published")
            clipboard["description"] = "Independent clipboard restoration outcome."

        schema = request_type.model_json_schema()
        if request_type is editing.Insert:
            schema = TypeAdapter(editing.Insert | editing.Batch).json_schema()
            # Keep arguments discoverable for clients that only enumerate top-level fields.
            variants = schema.pop("anyOf")
            branches = [schema["$defs"].pop(v["$ref"].split("/")[-1]) for v in variants]
            properties = {k: v for branch in branches for k, v in branch["properties"].items()}
            schema.update(
                type="object",
                additionalProperties=False,
                properties=properties,
                required=[key for key in branches[0]["required"] if key in branches[1]["required"]],
                oneOf=[
                    {
                        "required": branch["required"],
                        "not": {
                            "anyOf": [
                                {"required": [key]}
                                for key in properties
                                if key not in branch["properties"]
                            ]
                        },
                    }
                    for branch in branches
                ],
            )

        tools.append(
            types.Tool(
                name=name,
                description=" ".join(
                    f"Designer. {request_type.__doc__} May change the visible view.".split()
                ),
                input_schema=schema,
                output_schema=output,
            )
        )

    for name, model_type in regex_tools.TOOLS.items():
        tools.append(
            types.Tool(
                name=name,
                description=model_type.__doc__ or name,
                input_schema=model_type.model_json_schema(),
                output_schema=regex_tools.Result.model_json_schema(),
            )
        )

    tools.append(
        types.Tool(
            name=SERIALIZE,
            description="Generate portable classic Robin. Prefer desktop_action_insert for edits. "
            "Use strings for literal text, expr for Classic expressions without "
            "percent wrappers, and lists of strings and expr objects for messages. "
            "Review dependencies before editing.",
            input_schema=authoring.Request.model_json_schema(),
            output_schema=authoring.Result.model_json_schema(),
        )
    )

    return tools


def tool_list(mode: Mode) -> list[types.Tool]:
    """Build and validate the advertised schemas without initializing a connection."""
    return advertised(_tools(), mode)


async def serve(catalog: Catalog, sessions: Sessions | None, mode: Mode = Mode.FULL) -> None:
    """Use one immutable allowlist for listing and dispatch until stdin closes."""
    native_ids = catalog.native_identities()
    tools = tool_list(mode)
    allowed = frozenset(tool.name for tool in tools)
    runtime = regex_tools.Runtime()

    async def list_tools(
        _: ServerRequestContext[dict[str, object]], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def call_tool(
        _: ServerRequestContext[dict[str, object]], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        if params.name not in allowed:
            raise MCPError(-32602, "Unknown tool. Refresh tools/list.")

        try:
            required = categories(params.name)

            if sessions is not None and required:
                sessions.policy.require_data(required)

            return await dispatch(params)

        except Refusal as denied:
            return _success(
                PolicyError(status=denied.code, dispatched=denied.dispatched), include_nulls=True
            )

        except MCPError:
            raise

        except Exception:
            # The SDK may otherwise stringify provider errors and invalid inputs.
            return _error("OPERATION_FAILED. Check the target state before retrying.")

    async def dispatch(params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name == SERIALIZE:
            reply = _success(serialize(catalog, params.arguments), include_nulls=True)

            if len(reply.model_dump_json(by_alias=True).encode()) > _REPLY_BYTES:
                issue = authoring.Diagnostic(
                    code="LIMIT_EXCEEDED", path="/actions", message="Reduce the response size."
                )

                return _success(
                    authoring.Result(status="invalid", robin=None, diagnostics=[issue]),
                    include_nulls=True,
                )

            return reply

        if params.name in regex_tools.TOOLS:
            try:
                query = regex_tools.TOOLS[params.name].model_validate(params.arguments)

            except ValidationError:
                return _error(INVALID)

            return _success(await runtime.run(params.name, query))

        if params.name in {SEARCH, DESCRIBE}:
            return call(catalog, params)

        if sessions is None:
            raise MCPError(-32602, "Unknown tool. Refresh tools/list.")

        if params.name in explore.ALL_TOOLS:
            input_type = explore.ALL_TOOLS[params.name]
            try:
                if input_type is editing.Insert and "actions" in (params.arguments or {}):
                    bound_input(params.arguments)
                    try:
                        batch = editing.Batch.model_validate(params.arguments)
                    except ValidationError as error:
                        raise shape_error(error, catalog, params.arguments) from None

                    compiled = compile_program(catalog, batch)
                    assert compiled.robin is not None
                    request: explore.Bound = editing.Insert(
                        **batch.model_dump(include=set(editing.Destination.model_fields)),
                        robin=compiled.robin,
                    )
                else:
                    request = input_type.model_validate(params.arguments)

            except Invalid as invalid:
                issue = invalid.issue
                return _error(f"{issue.code} {issue.path} {issue.message}")

            except ValidationError:
                return _error(INVALID)

            outcome = await sessions.explore(request)

            if isinstance(request, editing.Request):
                if isinstance(outcome, explore.Edited):
                    response = _success(outcome.report, include_nulls=True)

                    if len(response.model_dump_json(by_alias=True).encode()) > _REPLY_BYTES:
                        compact = outcome.report.model_copy(
                            update=dict(before=None, after=None, added=None, resolved=None)
                        )

                        return _success(compact, include_nulls=True)

                    return response

                refused = outcome.status in {
                    "INVALID_SESSION",
                    "STALE_REFERENCE",
                    "DESIGNER_BLOCKED",
                    "UNSUPPORTED_PLATFORM",
                    "DESKTOP_UNAVAILABLE",
                }
                report = (
                    editing.PropertyReport
                    if isinstance(request, editing.Inspection)
                    else editing.Report
                )(
                    status=outcome.status,
                    subflow=request.subflow,
                    dispatched=False if refused else None,
                    changed=False if refused else None,
                    clipboard="unused" if refused else "unknown",
                )

                return _success(report, include_nulls=True)

            if isinstance(outcome, explore.Managed) and isinstance(request, management.Panel):
                entries = [
                    row.model_copy(update={"catalog_id": native_ids.get(row.automation_id)})
                    if row.kind == "action" and row.automation_id
                    else row
                    for row in outcome.entries
                ]
                outcome = outcome.model_copy(update={"entries": entries})

            if params.name in management.TOOLS and not isinstance(outcome, explore.Managed):
                outcome = explore.Managed.model_validate(outcome.model_dump())

                if isinstance(request, management.Mutation) and outcome.status not in {
                    "INVALID_SESSION",
                    "STALE_REFERENCE",
                }:
                    outcome = outcome.model_copy(update={"dispatched": None})

            response = _success(outcome, include_nulls=True)

            if len(response.model_dump_json(by_alias=True).encode()) > _REPLY_BYTES:
                return _success(
                    explore.Result(status="RESPONSE_TOO_LARGE", clipboard=outcome.clipboard),
                    include_nulls=True,
                )

            return response

        if params.name in TOOLS:
            op = Operation(params.name)
            model, _description = TOOLS[op]

            try:
                raw = {} if params.arguments is None else params.arguments
                args = (
                    CREATION.validate_python(raw)
                    if op == Operation.CREATE
                    else model.model_validate(raw)
                )

            except ValidationError:
                return _error(INVALID)

            result = await sessions.console(op, args)
            reply = _success(result, include_nulls=True)
            reply.is_error = result.status.isupper()

            return reply

        return await session_call(sessions, params)

    server: Server[dict[str, object]] = Server(
        "power-automate-mcp",
        title="Power Automate MCP (Unofficial)",
        version=version("power-automate-mcp"),
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )

    try:
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())

    finally:
        await runtime.close()

        if sessions is not None:
            await sessions.close()
