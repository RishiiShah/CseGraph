from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

INSTRUCTION_BODY = """\
# CseGraph — Agent Instructions

CseGraph is a context engine: deliver the smallest accurate code slice for the
task, not whole-repo reads or broad grep. This repository has a csegraph index.
Use the visible csegraph MCP tools for code context instead of broad file reads
or grep scans.

## Workflow

1. Call `csegraph_context` directly with the task and target when known.
2. Use the returned compact `slices` before opening files or running text search.
3. Use `csegraph_minimal` only for explicit index-health or orientation requests.
4. Escalate to `csegraph_graph` or `csegraph_path` only when `next` recommends
   a focused structural operation.
5. Resolve ordinary tasks in one CseGraph call and structural tasks in at most two.
6. If context returns `refresh_required`, call `csegraph_refresh` before retrying.

## MCP enablement

- Use CseGraph only when this platform shows an enabled `csegraph` MCP server
  and the six CseGraph tools in its MCP/tools UI.
- If the tools are missing, ask the user to run
  `csegraph install --platform <this-platform>` and enable or approve the
  server in this platform before querying context.
- A local `.csegraph` index or another platform's MCP config is not enough;
  each host must install and enable its own CseGraph server entry.

## Tool boundary

- Use only advertised MCP tools: `csegraph_index`, `csegraph_refresh`,
  `csegraph_minimal`, `csegraph_context`, `csegraph_graph`, and
  `csegraph_path`.
- Do not invent host-specific tool names or call internal Python modules,
  SDKs, `python -c` MCP bridges, or private maintainer scripts.
- If MCP is unavailable, do not query `.csegraph/index.db` directly and do not
  use CLI context commands as a substitute for the host MCP server. Use only
  setup/health commands such as `csegraph install`, `csegraph doctor`,
  `csegraph status`, `csegraph index`, and `csegraph refresh` until this
  platform's MCP server is enabled.
"""

INSTRUCTION_FILENAMES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", "CODEX.md")

_PLATFORM_INSTRUCTION_FILES = {
    "auto": INSTRUCTION_FILENAMES,
    "codex": ("AGENTS.md", "CODEX.md"),
    "claude-code": ("CLAUDE.md",),
    "cursor": ("AGENTS.md",),
    "gemini-cli": ("GEMINI.md",),
    "kiro": ("AGENTS.md",),
    "antigravity-cli": ("AGENTS.md", "GEMINI.md"),
    "antigravity-ide": ("AGENTS.md", "GEMINI.md"),
    "copilot": ("AGENTS.md",),
    "vscode": ("AGENTS.md",),
}

RUNTIME_GITIGNORE_ENTRIES = (".csegraph/", ".csegraphinclude")


def instruction_filenames(platform: str) -> Sequence[str]:
    return _PLATFORM_INSTRUCTION_FILES.get(platform, ("AGENTS.md",))


def _hook_command(command: str, args: Sequence[str]) -> str:
    argv = [command, *args]
    if sys.platform.startswith("win"):
        command_line = subprocess.list2cmdline(argv)
        return subprocess.list2cmdline(
            ["cmd", "/D", "/C", f"{command_line} >NUL 2>NUL || exit /B 0"]
        )
    return f"{shlex.join(argv)} >/dev/null 2>&1 || true"


def _stop_refresh_hooks(command: str, repo: Path, **extra: Any) -> dict[str, Any]:
    handler = {"type": "command", "command": _hook_command(command, ["refresh", str(repo)])}
    return {"hooks": {"Stop": [{"hooks": [{**handler, **extra}]}]}}


def _claude_hooks(command: str, repo: Path) -> dict[str, Any]:
    return _stop_refresh_hooks(command, repo)


def _codex_hooks(command: str, repo: Path) -> dict[str, Any]:
    return _stop_refresh_hooks(
        command,
        repo,
        timeout=120,
        statusMessage="Refreshing CseGraph index after the agent turn",
    )


HOOK_CONFIGS: dict[str, dict[str, Any]] = {
    "claude-code": {"path": Path(".claude") / "settings.json", "build": _claude_hooks},
    "codex": {"path": Path(".codex") / "hooks.json", "build": _codex_hooks},
}


def hook_platforms(platform: str) -> Sequence[str]:
    if platform == "auto":
        return tuple(HOOK_CONFIGS)
    if platform in HOOK_CONFIGS:
        return (platform,)
    return ()


def vscode_tasks(command: str) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = [
        {
            "label": f"csegraph: {label}",
            "type": "process",
            "command": command,
            "args": [args],
            "problemMatcher": [],
        }
        for label, args in (("Build Index", "index"), ("Refresh", "refresh"), ("Status", "status"))
    ]
    tasks[0]["group"] = "build"
    return tasks


def install_next_steps(platform: str, repo: Path) -> list[str]:
    install_steps = [
        (
            f"Run `csegraph install --platform {platform}` again if you need to "
            "refresh the client config."
        ),
        (
            "Open each configured client's MCP/tools settings and enable or "
            "approve the csegraph server."
        ),
        (
            "Confirm the six CseGraph tools are visible: csegraph_index, "
            "csegraph_refresh, csegraph_minimal, csegraph_context, "
            "csegraph_graph, and csegraph_path."
        ),
    ]
    if platform == "auto":
        return install_steps + [
            (
                f"Run `csegraph doctor {repo} --platform auto --json` after "
                "each host has called a CseGraph tool."
            ),
        ]
    if platform == "vscode":
        return install_steps + [
            "Reload VS Code after installing or enabling the CseGraph extension recommendation.",
            "Confirm the CseGraph status bar and commands are available in the workspace.",
            f"Run `csegraph status {repo}` if the extension reports a stale or missing index.",
        ]
    return install_steps + [
        (
            f"Run `csegraph doctor {repo} --platform {platform} --json` after "
            "the host has called a CseGraph tool."
        ),
    ]
