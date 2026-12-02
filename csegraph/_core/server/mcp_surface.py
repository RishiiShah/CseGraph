"""Public MCP tool names. The tool count and schema-size guardrails live in the tests."""

from __future__ import annotations

EXPECTED_MCP_TOOL_NAMES = frozenset(
    {
        "csegraph_index",
        "csegraph_refresh",
        "csegraph_minimal",
        "csegraph_context",
        "csegraph_graph",
        "csegraph_path",
    }
)


def is_blocking_mcp_tool(name: str) -> bool:
    return name in EXPECTED_MCP_TOOL_NAMES
