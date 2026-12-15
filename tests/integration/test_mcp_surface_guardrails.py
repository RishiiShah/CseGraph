"""CI guardrails for the locked six-tool MCP surface."""

import json

from csegraph._core.server.mcp_surface import EXPECTED_MCP_TOOL_NAMES
from csegraph._core.server.tools import CORE_TOOL_NAMES, TOOLS

MAX_MCP_TOOL_SCHEMA_BYTES = 5_000


def test_mcp_surface_counts_names_and_schema_budget():
    names = {tool.name for tool in TOOLS}
    assert len(TOOLS) == 6
    assert names == EXPECTED_MCP_TOOL_NAMES == set(CORE_TOOL_NAMES)
    listing = [
        {"name": t.name, "description": t.description, "inputSchema": t.inputSchema} for t in TOOLS
    ]
    assert len(json.dumps(listing, sort_keys=True).encode("utf-8")) <= MAX_MCP_TOOL_SCHEMA_BYTES
    assert all(tool.inputSchema["additionalProperties"] is False for tool in TOOLS)
