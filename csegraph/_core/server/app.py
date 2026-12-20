from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent, Tool

from csegraph._core.core.serializer import to_dict
from csegraph._core.server.mcp_surface import is_blocking_mcp_tool
from csegraph._core.server.tools import CORE_MCP_TOOL_NAMES, CORE_TOOL_NAMES, TOOLS

logger = logging.getLogger("csegraph.mcp")

__all__ = [
    "CORE_TOOL_NAMES",
    "create_server",
    "run_stdio",
]


def _db_path(repo: str) -> str:
    return str(Path(repo).resolve() / ".csegraph" / "index.db")


def _validate_tool_arguments(name: str, arguments: dict[str, Any]) -> None:
    if not isinstance(arguments, dict):
        raise ValueError(f"{name} arguments must be an object")
    tool = next(tool for tool in TOOLS if tool.name == name)
    schema = tool.inputSchema
    properties = set((schema.get("properties") or {}).keys())
    unknown = sorted(set(arguments) - properties)
    if unknown:
        raise ValueError(f"Unknown arguments for {name}: {', '.join(unknown)}")
    missing = sorted(set(schema.get("required") or ()) - set(arguments))
    if missing:
        raise ValueError(f"Missing required arguments for {name}: {', '.join(missing)}")
    for key, value in arguments.items():
        _validate_value(name, key, value, schema["properties"][key])


_JSON_TYPES: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "integer": int,
    "boolean": bool,
    "array": list,
    "object": dict,
}


def _validate_value(tool: str, key: str, value: Any, spec: dict[str, Any]) -> None:
    expected = spec.get("type")
    if expected in _JSON_TYPES:
        ok = isinstance(value, _JSON_TYPES[expected])
        if expected == "integer" and isinstance(value, bool):
            ok = False
        if not ok:
            raise ValueError(f"{tool}.{key} must be of type {expected}")
    if "enum" in spec and value not in spec["enum"]:
        raise ValueError(f"{tool}.{key} must be one of: {', '.join(map(str, spec['enum']))}")
    if expected == "integer":
        if "minimum" in spec and value < spec["minimum"]:
            raise ValueError(f"{tool}.{key} must be at least {spec['minimum']}")
        if "maximum" in spec and value > spec["maximum"]:
            raise ValueError(f"{tool}.{key} must be at most {spec['maximum']}")
    if expected == "array" and isinstance(spec.get("items"), dict):
        for index, item in enumerate(value):
            _validate_value(tool, f"{key}[{index}]", item, spec["items"])


def _handle_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    bound_repo: str | None = None,
    host_platform: str | None = None,
) -> Any:
    del host_platform
    if name not in CORE_MCP_TOOL_NAMES:
        raise ValueError(f"Unknown tool: {name}")
    if bound_repo:
        if "repo" not in arguments:
            arguments = {**arguments, "repo": bound_repo}
        elif Path(arguments["repo"]).resolve() != Path(bound_repo).resolve():
            raise ValueError(f"This server is bound to {bound_repo}; repo cannot differ.")
    _validate_tool_arguments(name, arguments)
    return _dispatch_tool(name, arguments)


def _dispatch_tool(name: str, arguments: dict[str, Any]) -> Any:
    if name == "csegraph_index":
        from csegraph._core.index.services import IndexService

        repo = arguments["repo"]
        return to_dict(IndexService(_db_path(repo)).index(repo))

    if name == "csegraph_refresh":
        from csegraph._core.retrieval.freshness import FreshnessCoordinator

        repo = arguments["repo"]
        return to_dict(
            FreshnessCoordinator(_db_path(repo)).explicit_refresh(
                repo,
                task=arguments.get("task"),
                token_budget=arguments.get("token_budget", 1600),
            )
        )

    if name == "csegraph_minimal":
        from csegraph._core.retrieval.minimal import MinimalService

        repo = arguments["repo"]
        return to_dict(
            MinimalService(_db_path(repo)).first(
                task=arguments.get("task"),
                repo=repo,
            )
        )

    if name == "csegraph_context":
        from csegraph._core.core.models import ContextRequest
        from csegraph._core.retrieval.context import ContextService
        from csegraph._core.retrieval.file_context import FileContextService

        repo = arguments["repo"]
        contract = arguments.get("contract", "file")
        request = ContextRequest(
            repo=repo,
            task=arguments["task"],
            target=arguments.get("target"),
            task_kind=arguments.get("task_kind", "auto"),
            token_budget=arguments.get("token_budget"),
            source_mode=arguments.get("source_mode", "auto"),
            diagnostic=arguments.get("diagnostic", False),
            contract=contract,
        )
        if contract == "file":
            return FileContextService(_db_path(repo)).retrieve(request)
        return to_dict(ContextService(_db_path(repo)).retrieve(request))

    if name == "csegraph_graph":
        from csegraph._core.graph.queries import GraphQueryService

        repo = arguments["repo"]
        return to_dict(
            GraphQueryService(_db_path(repo)).neighborhood(
                arguments["node"],
                depth=arguments.get("depth", 1),
                relations=arguments.get("relations"),
                confidence_tiers=arguments.get("confidence_tiers"),
            )
        )

    if name == "csegraph_path":
        from csegraph._core.graph.queries import GraphQueryService

        repo = arguments["repo"]
        return to_dict(
            GraphQueryService(_db_path(repo)).shortest_path(
                arguments["source"],
                arguments["target"],
                relations=arguments.get("relations"),
                confidence_tiers=arguments.get("confidence_tiers"),
            )
        )

    raise ValueError(f"Unknown tool: {name}")


_SERVER_INSTRUCTIONS = (
    "CseGraph is a local-first context engine. Call csegraph_context directly for "
    "ordinary coding tasks. Use csegraph_minimal only for index health or orientation, "
    "then graph/path only for focused structural expansion."
)


def create_server(
    *,
    allowed_tools: list[str] | None = None,
    bound_repo: str | None = None,
    host_platform: str | None = None,
) -> Server:
    allowed_tools = CORE_TOOL_NAMES if allowed_tools is None else allowed_tools
    unknown = set(allowed_tools) - CORE_MCP_TOOL_NAMES
    if unknown:
        raise ValueError(f"Unknown tool names in --tools filter: {sorted(unknown)}")
    allowed = set(allowed_tools)
    tools = [tool for tool in TOOLS if tool.name in allowed]
    instructions = _SERVER_INSTRUCTIONS
    if bound_repo:
        instructions += f" This server is bound to repo: {bound_repo}."
    server = Server("csegraph", instructions=instructions)

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return tools

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent] | CallToolResult:
        try:
            if name not in allowed:
                raise ValueError(f"Tool '{name}' is not enabled for this server")
            if is_blocking_mcp_tool(name):
                result = await asyncio.to_thread(
                    _handle_tool,
                    name,
                    arguments,
                    bound_repo=bound_repo,
                    host_platform=host_platform,
                )
            else:
                result = _handle_tool(
                    name,
                    arguments,
                    bound_repo=bound_repo,
                    host_platform=host_platform,
                )
            return [TextContent(type="text", text=json.dumps(result, indent=2))]
        except Exception as exc:
            logger.exception("Tool %s failed", name)
            to_payload = getattr(exc, "to_payload", None)
            payload = to_payload() if callable(to_payload) else {"error": str(exc)}
            payload["tool"] = name
            return CallToolResult(
                content=[
                    TextContent(
                        type="text",
                        text=json.dumps(payload, indent=2),
                    )
                ],
                isError=True,
            )

    return server


async def run_stdio(
    *,
    allowed_tools: list[str] | None = None,
    bound_repo: str | None = None,
    host_platform: str | None = None,
) -> None:
    server = create_server(
        allowed_tools=allowed_tools,
        bound_repo=bound_repo,
        host_platform=host_platform,
    )
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())
