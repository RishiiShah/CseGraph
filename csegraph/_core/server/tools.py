"""Public MCP tool catalog for the lean CseGraph runtime."""

from __future__ import annotations

from mcp.types import Tool

_REPO = {
    "type": "string",
    "description": "Absolute path to the repository root.",
}

TOOLS: list[Tool] = [
    Tool(
        name="csegraph_index",
        description="Build the repository index, including required lexical and resolution data.",
        inputSchema={
            "type": "object",
            "properties": {"repo": _REPO},
            "required": ["repo"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="csegraph_refresh",
        description=(
            "Atomically refresh changed files and return cascading impacted context, "
            "so no follow-up context query is required."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "repo": _REPO,
                "task": {
                    "type": "string",
                    "description": "Optional task used to prioritize pushed context.",
                },
                "token_budget": {
                    "type": "integer",
                    "minimum": 256,
                    "maximum": 16384,
                    "default": 1600,
                    "description": "Maximum tokens for the complete refresh response, including metadata.",
                },
            },
            "required": ["repo"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="csegraph_minimal",
        description=(
            "Optional index-health and repository-orientation summary. "
            "Call csegraph_context directly for ordinary tasks."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "repo": _REPO,
                "task": {
                    "type": "string",
                    "description": "Optional task used to choose one next action.",
                },
            },
            "required": ["repo"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="csegraph_context",
        description=(
            "Primary retrieval. Default contract csegraph-context-v6: whole files under a "
            "token budget, reference lines for the rest, and a count for any fan-out "
            "beyond the cap. Pass contract=symbol for the legacy csegraph-context-v5."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Coding task to retrieve context for."},
                "repo": _REPO,
                "target": {
                    "type": "string",
                    "description": "Optional symbol, node ID, or repository-relative path.",
                },
                "task_kind": {
                    "type": "string",
                    "enum": ["auto", "edit", "understand", "review", "test-impact"],
                    "default": "auto",
                },
                "contract": {
                    "type": "string",
                    "enum": ["file", "symbol"],
                    "default": "file",
                    "description": "file: csegraph-context-v6. symbol: legacy csegraph-context-v5.",
                },
                "token_budget": {
                    "type": "integer",
                    "minimum": 256,
                    "maximum": 16384,
                    "description": (
                        "Hard whole-response token budget. Default 2000 (file), 800 (symbol)."
                    ),
                },
                "source_mode": {
                    "type": "string",
                    "enum": ["auto", "always", "never"],
                    "default": "auto",
                },
                "diagnostic": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include retrieval diagnostics within the token budget.",
                },
            },
            "required": ["task", "repo"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="csegraph_graph",
        description="Inspect a focused graph neighborhood when context recommends expansion.",
        inputSchema={
            "type": "object",
            "properties": {
                "node": {"type": "string"},
                "repo": _REPO,
                "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
                "relations": {"type": "array", "items": {"type": "string"}},
                "confidence_tiers": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["node", "repo"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="csegraph_path",
        description="Find a focused shortest dependency path between two graph nodes.",
        inputSchema={
            "type": "object",
            "properties": {
                "source": {"type": "string"},
                "target": {"type": "string"},
                "repo": _REPO,
                "relations": {"type": "array", "items": {"type": "string"}},
                "confidence_tiers": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["source", "target", "repo"],
            "additionalProperties": False,
        },
    ),
]

CORE_TOOL_NAMES = [tool.name for tool in TOOLS]
CORE_MCP_TOOL_NAMES = frozenset(CORE_TOOL_NAMES)
