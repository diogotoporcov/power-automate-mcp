"""Expose offline catalog queries through the official MCP stdio transport."""

from importlib.metadata import version

from mcp import MCPError, types
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from pydantic import ValidationError

from .catalog import Catalog, QueryError
from .models import Describe, Description, Search, SearchResult

SEARCH = "desktop_action_search"
DESCRIBE = "desktop_action_describe"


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
        return _error("INVALID_ARGUMENTS: Check required fields, types and bounds in tools/list.")
    except QueryError as error:
        return _error(str(error))

    return types.CallToolResult(
        structured_content=result.model_dump(mode="json", exclude_none=True),
        content=[types.TextContent(text=result.model_dump_json(exclude_none=True))],
    )


async def serve(catalog: Catalog) -> None:
    """Serve one stdio connection until the client closes stdin."""
    tools = [
        types.Tool(
            name=SEARCH,
            description="Search the offline action catalog without desktop access. "
            "Use the returned ID for description. Try a shorter term on a miss.",
            input_schema=Search.model_json_schema(),
            output_schema=SearchResult.model_json_schema(),
        ),
        types.Tool(
            name=DESCRIBE,
            description="Inspect offline action parameters and native signatures "
            "without desktop access. Omit inputs to see all choices before selecting a variant.",
            input_schema=Describe.model_json_schema(),
            output_schema=Description.model_json_schema(),
        ),
    ]

    async def list_tools(
        _: ServerRequestContext[dict[str, object]], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def call_tool(
        _: ServerRequestContext[dict[str, object]], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        return call(catalog, params)

    server: Server[dict[str, object]] = Server(
        "power-automate-mcp",
        title="Power Automate MCP (Unofficial)",
        version=version("power-automate-mcp"),
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())
