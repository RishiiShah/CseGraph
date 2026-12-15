"""Prototype UserPromptSubmit hook for the agent_adoption `csegraph_hook` arm.

Reads Claude Code's hook JSON on stdin and prints `csegraph context` for the prompt, which
Claude Code adds to the agent's context. Prints nothing on any failure so the prompt goes
through unchanged. Not shipped; it measures whether a hook like codegraph's would help.
"""

from __future__ import annotations

import json
import subprocess
import sys

TIMEOUT_S = 30


def main() -> int:
    try:
        event = json.load(sys.stdin)
        prompt = str(event["prompt"])
        cwd = str(event.get("cwd") or ".")
        proc = subprocess.run(
            ["csegraph", "context", "--repo", cwd, "--format", "markdown", prompt],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return 0
    if proc.returncode == 0 and proc.stdout.strip():
        print(
            '<csegraph_context note="Task context from CseGraph for this prompt. '
            'Call csegraph_context for more.">'
        )
        print(proc.stdout.strip())
        print("</csegraph_context>")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
