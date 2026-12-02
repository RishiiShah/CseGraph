"""PreToolUse guard for agent pilot runs.

Reads hook JSON on stdin. Denies: network commands, absolute or home paths outside
PILOT_WORKDIR (and the CseGraph venv / system bin dirs), and file tools touching
paths outside PILOT_WORKDIR. Everything else is allowed. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import sys

ALLOWED_PREFIXES = (
    "/tmp/cg_venv",
    "/dev/null",
    "/usr/bin/",
    "/bin/",
    "/usr/local/bin",
    "/opt/homebrew/bin",
    "/usr/lib",
)
NETWORK = re.compile(
    r"(?<![\w-])(curl|wget|ssh|scp|nc|telnet|ftp|rsync|sftp|pip\s+install|uv\s+pip|npm|npx|brew|gh"
    r"|git\s+(push|fetch|pull|clone|remote))(?![\w-])"
)
ABS_TOKEN = re.compile(r"(?<![\w.])((?:/|~|\$HOME)[^\s'\";|&)]*)")
FILE_TOOLS = {"Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Glob", "Grep"}


def _emit(decision: str, reason: str = "") -> None:
    out: dict[str, object] = {"hookEventName": "PreToolUse", "permissionDecision": decision}
    if reason:
        out["permissionDecisionReason"] = reason
    print(json.dumps({"hookSpecificOutput": out}))


def _inside(path: str, workdir: str) -> bool:
    expanded = os.path.expanduser(path)
    if not os.path.isabs(expanded):
        expanded = os.path.join(workdir, expanded)
    real = os.path.realpath(expanded)
    return real == workdir or real.startswith(workdir + os.sep)


def decide(event: dict[str, object], workdir: str) -> tuple[str, str]:
    tool = str(event.get("tool_name", ""))
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return "deny", "malformed tool input"
    if tool == "Bash":
        command = str(tool_input.get("command", ""))
        match = NETWORK.search(command)
        if match:
            return "deny", f"network command blocked: {match.group(0)}"
        for token in ABS_TOKEN.findall(command):
            if token.startswith(ALLOWED_PREFIXES):
                continue
            if workdir and _inside(token, workdir):
                continue
            return "deny", f"path outside workdir: {token}"
        return "allow", ""
    if tool in FILE_TOOLS:
        path = str(tool_input.get("file_path") or tool_input.get("path") or "")
        if path and workdir and not _inside(path, workdir):
            return "deny", f"path outside workdir: {path}"
    return "allow", ""


def main() -> int:
    workdir = os.path.realpath(os.environ.get("PILOT_WORKDIR", ""))
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        _emit("deny", "unparseable hook input")
        return 0
    decision, reason = decide(event, workdir)
    _emit(decision, reason)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
