"""Public MCP tool names. The tool count and schema-size guardrails live in the tests."""

from __future__ import annotations

from csegraph._core.server.tools import CORE_MCP_TOOL_NAMES

EXPECTED_MCP_TOOL_NAMES = CORE_MCP_TOOL_NAMES


def is_blocking_mcp_tool(name: str) -> bool:
    return name in EXPECTED_MCP_TOOL_NAMES
