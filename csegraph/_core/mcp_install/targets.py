from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Platform = Literal[
    "auto",
    "codex",
    "cursor",
    "claude-code",
    "gemini-cli",
    "kiro",
    "antigravity-cli",
    "antigravity-ide",
    "copilot",
    "vscode",
]


@dataclass(frozen=True)
class PlatformAdapter:
    path: Path
    section: str
    vscode_style: bool = False
    scope: Literal["project", "global"] = "project"
    include_cwd: bool = False


PROJECT_JSON_TARGETS: dict[str, PlatformAdapter] = {
    "claude-code": PlatformAdapter(Path(".mcp.json"), "mcpServers"),
    "cursor": PlatformAdapter(Path(".cursor") / "mcp.json", "mcpServers"),
    "gemini-cli": PlatformAdapter(Path(".gemini") / "settings.json", "mcpServers"),
    "kiro": PlatformAdapter(Path(".kiro") / "settings" / "mcp.json", "mcpServers"),
    "antigravity-cli": PlatformAdapter(
        Path(".agents") / "mcp_config.json",
        "mcpServers",
        include_cwd=True,
    ),
    "antigravity-ide": PlatformAdapter(
        Path(".gemini") / "config" / "mcp_config.json",
        "mcpServers",
        scope="global",
        include_cwd=True,
    ),
    "copilot": PlatformAdapter(Path(".vscode") / "mcp.json", "servers", vscode_style=True),
}

PLATFORMS = {"auto", "codex", "vscode", *PROJECT_JSON_TARGETS}
