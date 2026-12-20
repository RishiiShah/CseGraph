"""Agent adoption: with each code-graph tool installed the way its own installer leaves a
project, does the agent use it, and does that change the work?

Unlike agent_pilot (v10), nothing is put in the prompt by the harness. Each arm reproduces the
tool's default install inside a throwaway copy of the repository, at project scope so nothing is
written to the user's home:

  plain              no tool.
  csegraph           `csegraph index` + `csegraph install --platform claude-code`
                     (.mcp.json, CLAUDE.md, .claude/settings.json).
  codegraph          `codegraph init` + `codegraph install --target claude --location local
                     --yes` (.mcp.json with alwaysLoad, .claude/settings.json with tool
                     auto-allow and the UserPromptSubmit `codegraph prompt-hook`,
                     .claude/CLAUDE.md).
  codegraph_nohook   the same without the prompt hook, to separate the agent choosing to call
                     the tool from the hook pushing context into every prompt.
  graphify           `graphify update .` + `graphify install --platform claude` (a skill and a
                     CLAUDE.md rule; the installer writes them to ~/.claude, copied here into the
                     project's .claude/skills and CLAUDE.md).

The agent runs `claude -p` with `--strict-mcp-config` and only its arm's MCP servers, the tool's
CLI on PATH, the logged-in plan (ANTHROPIC_API_KEY unset), and pilot_guard.py as a PreToolUse
gate. Installers run with a throwaway HOME. Measured per run: whether and how often the agent used
the tool (MCP calls, shell commands naming it, skill loads), whether the prompt hook injected
context, turns, context tokens, and the hidden tests.

Run: python -m tools.benchmarks.agent_adoption --suite django --repeats 2 --models haiku sonnet
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from tools.benchmarks.agent_pilot import GUARD, RESULTS, SUITES, _commit_seed, _git_copy, _judge

RUN_TIMEOUT = 1200
ARMS = ("plain", "csegraph", "codegraph", "codegraph_nohook", "graphify")
# Prototypes of possible CseGraph install changes, each one change on top of `csegraph`.
PROTOTYPE_ARMS = ("csegraph_alwaysload", "csegraph_hook")
PROMPT_HOOK = Path(__file__).with_name("csegraph_prompt_hook.py")
TOOL_WORDS = {"csegraph": "csegraph", "codegraph": "codegraph", "graphify": "graphify"}


class Tools:
    def __init__(self, csegraph: str, codegraph: str, graphify: str) -> None:
        self.csegraph = Path(csegraph)
        self.codegraph = Path(codegraph)
        self.graphify = Path(graphify)

    def path_for(self, arm: str) -> str:
        extra = {
            "csegraph": self.csegraph.parent,
            "csegraph_alwaysload": self.csegraph.parent,
            "csegraph_hook": self.csegraph.parent,
            "codegraph": self.codegraph.parent,
            "codegraph_nohook": self.codegraph.parent,
            "graphify": self.graphify.parent,
        }.get(arm)
        base = os.environ.get("PATH", "/usr/bin:/bin")
        return f"{extra}:{base}" if extra else base


def _installer_env(path: str) -> dict[str, str]:
    home = Path(tempfile.mkdtemp(prefix="adoption_home_"))
    return dict(os.environ, HOME=str(home), PATH=path, CODEGRAPH_TELEMETRY="0", DO_NOT_TRACK="1")


def _run(argv: list[str], cwd: Path, env: dict[str, str], timeout: int = 900) -> dict[str, Any]:
    proc = subprocess.run(
        argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, check=False
    )
    return {"ok": proc.returncode == 0, "tail": (proc.stdout + proc.stderr)[-300:]}


def _log_prompt_hooks(settings: dict[str, Any], log: Path) -> None:
    """Copy each UserPromptSubmit hook's stdout to `log`, keeping its output and exit status.

    `claude -p` stream-json reports SessionStart hooks but not UserPromptSubmit ones, so the
    harness has to observe what the hook injected itself.
    """
    for group in settings.get("hooks", {}).get("UserPromptSubmit", []):
        for hook in group.get("hooks", []):
            if hook.get("type") == "command":
                inner = hook["command"].replace("'", "'\\''")
                hook["command"] = f"/bin/bash -o pipefail -c '{inner} | tee -a \"{log}\"'"


def setup_arm(arm: str, repo: Path, tools: Tools, hook_log: Path | None = None) -> dict[str, Any]:
    """Install `arm`'s tool into `repo` as its installer would. Returns setup records.

    With `hook_log`, prompt hooks also append their output there (outside the repository).
    """
    path = tools.path_for(arm)
    env = _installer_env(path)
    records: dict[str, Any] = {}
    if arm.startswith("csegraph"):
        records["index"] = _run([str(tools.csegraph), "index", "."], repo, env)
        records["install"] = _run(
            [str(tools.csegraph), "install", ".", "--platform", "claude-code"], repo, env
        )
        if arm == "csegraph_alwaysload":
            mcp = repo / ".mcp.json"
            data = json.loads(mcp.read_text())
            for server in data.get("mcpServers", {}).values():
                server["alwaysLoad"] = True
            mcp.write_text(json.dumps(data, indent=2))
        elif arm == "csegraph_hook":
            settings = repo / ".claude" / "settings.json"
            data = json.loads(settings.read_text()) if settings.is_file() else {}
            hook = {"type": "command", "command": f"{sys.executable} {PROMPT_HOOK}"}
            data.setdefault("hooks", {}).setdefault("UserPromptSubmit", []).append(
                {"hooks": [hook]}
            )
            if hook_log is not None:
                _log_prompt_hooks(data, hook_log)
            settings.parent.mkdir(exist_ok=True)
            settings.write_text(json.dumps(data, indent=2))
    elif arm in {"codegraph", "codegraph_nohook"}:
        records["index"] = _run([str(tools.codegraph), "init", ".", "--local-only"], repo, env)
        records["install"] = _run(
            [str(tools.codegraph), "install", "--target", "claude", "--location", "local", "--yes"],
            repo,
            env,
        )
        settings = repo / ".claude" / "settings.json"
        if settings.is_file():
            data = json.loads(settings.read_text())
            if arm == "codegraph_nohook":
                data.pop("hooks", None)
            elif hook_log is not None:
                _log_prompt_hooks(data, hook_log)
            settings.write_text(json.dumps(data, indent=2))
    elif arm == "graphify":
        records["index"] = _run([str(tools.graphify), "update", ".", "--no-cluster"], repo, env)
        records["install"] = _run(
            [str(tools.graphify), "install", "--platform", "claude"], repo, env
        )
        claude_home = Path(env["HOME"]) / ".claude"
        skills = claude_home / "skills"
        if skills.is_dir():
            shutil.copytree(skills, repo / ".claude" / "skills", dirs_exist_ok=True)
        rule = claude_home / "CLAUDE.md"
        if rule.is_file():
            target = repo / "CLAUDE.md"
            existing = target.read_text() if target.is_file() else ""
            target.write_text(existing + rule.read_text())
    _commit_setup(repo)
    return records


def _commit_setup(repo: Path) -> None:
    """Commit the install so the agent's `git diff` shows only its own edits."""
    _commit_seed(repo)


def _mcp_config(arm: str, repo: Path, scratch: Path) -> Path:
    config = scratch / "mcp.json"
    project = repo / ".mcp.json"
    if arm != "plain" and arm != "graphify" and project.is_file():
        shutil.copy(project, config)
    else:
        config.write_text(json.dumps({"mcpServers": {}}))
    return config


def _guard_settings(scratch: Path) -> Path:
    path = scratch / "guard.json"
    hook = {"type": "command", "command": f"{sys.executable} {GUARD}"}
    path.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}))
    return path


_SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|&\n()]|\$\(|`")


def invokes(command: str, word: str) -> bool:
    """True if a shell segment of `command` runs the `word` executable.

    Mentions that are not a run, such as `grep --exclude-dir=.csegraph` or `cat graphify-out/x`,
    do not count.
    """
    for segment in _SEGMENT_SPLIT.split(command):
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = segment.split()
        while tokens and ("=" in tokens[0] or tokens[0] in {"env", "command", "exec", "time"}):
            tokens = tokens[1:]
        if tokens and os.path.basename(tokens[0]) == word:
            return True
    return False


def parse_stream(stdout: str, word: str | None) -> dict[str, Any]:
    """Turns, context tokens, every tool call, and the tool's own use within them."""
    tool_counts: dict[str, int] = {}
    ctx: list[int] = []
    output_tokens = 0
    mcp_calls = shell_calls = skill_loads = exploratory_calls = 0
    first_tool_turn: int | None = None
    result: dict[str, Any] = {}
    turn = 0
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "assistant":
            turn += 1
            usage = event.get("message", {}).get("usage", {})
            output_tokens += int(usage.get("output_tokens", 0))
            ctx.append(
                usage.get("input_tokens", 0)
                + usage.get("cache_creation_input_tokens", 0)
                + usage.get("cache_read_input_tokens", 0)
            )
            for block in event.get("message", {}).get("content", []):
                if block.get("type") != "tool_use":
                    continue
                name = str(block.get("name", "?"))
                tool_counts[name] = tool_counts.get(name, 0) + 1
                if name in {"Read", "Grep", "Glob"}:
                    exploratory_calls += 1
                payload = json.dumps(block.get("input", {}))
                used = False
                if word and name.startswith(f"mcp__{word}"):
                    mcp_calls += 1
                    used = True
                elif (
                    word
                    and name.lower() == "bash"
                    and invokes(str(block.get("input", {}).get("command", "")), word)
                ):
                    shell_calls += 1
                    used = True
                elif word and name == "Skill" and word in payload:
                    skill_loads += 1
                    used = True
                if used and first_tool_turn is None:
                    first_tool_turn = turn
        elif kind == "result":
            result = event
    total_calls = sum(tool_counts.values())
    return {
        "is_error": bool(result.get("is_error")),
        "num_turns": result.get("num_turns"),
        "ctx_sum": sum(ctx),
        "ctx_peak": max(ctx) if ctx else 0,
        "output_tokens": output_tokens,
        "tool_calls": total_calls,
        "exploratory_calls": exploratory_calls,
        "exploratory_ratio": round(exploratory_calls / total_calls, 3) if total_calls else 0.0,
        "tools": tool_counts,
        "tool_mcp_calls": mcp_calls,
        "tool_shell_calls": shell_calls,
        "tool_skill_loads": skill_loads,
        "tool_used": (mcp_calls + shell_calls + skill_loads) > 0,
        "first_tool_turn": first_tool_turn,
        "cost_usd_reported": result.get("total_cost_usd"),
        "result_tail": (result.get("result") or "")[-300:],
    }


def run_once(
    suite: str, task: str, arm: str, model: str, tools: Tools, transcripts: Path, run_id: str
) -> dict[str, Any]:
    spec = SUITES[suite][task]
    record: dict[str, Any] = {"task": task, "arm": arm, "model": model}
    with tempfile.TemporaryDirectory(prefix="agent_adoption_") as tmp:
        scratch = Path(tmp)
        repo = _git_copy(scratch, spec["source"])
        spec["seed"](repo)
        _commit_seed(repo)
        hook_log = scratch / "prompt_hook.log"
        record["setup"] = setup_arm(arm, repo, tools, hook_log)
        argv = [
            "env", "-u", "ANTHROPIC_API_KEY", f"PATH={tools.path_for(arm)}",
            "CODEGRAPH_TELEMETRY=0", "DO_NOT_TRACK=1",
            "claude", "-p", spec["prompt"] + spec["test_hint"],
            "--model", model,
            "--output-format", "stream-json", "--verbose",
            "--permission-mode", "bypassPermissions",
            "--settings", str(_guard_settings(scratch)),
            "--mcp-config", str(_mcp_config(arm, repo, scratch)),
            "--strict-mcp-config",
        ]  # fmt: skip
        env = dict(os.environ, PILOT_WORKDIR=os.path.realpath(repo))
        pkg_root = repo / "src" if (repo / "src").is_dir() else repo
        env["PYTHONPATH"] = str(pkg_root)
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                argv, cwd=repo, env=env, capture_output=True, text=True,
                timeout=RUN_TIMEOUT, check=False,
            )  # fmt: skip
            transcripts.mkdir(parents=True, exist_ok=True)
            (transcripts / f"{run_id}.jsonl").write_text(proc.stdout)
            agent = parse_stream(proc.stdout, TOOL_WORDS.get(arm.split("_")[0]))
            if not agent["num_turns"]:
                agent["error"] = proc.stderr[-300:] or "no result event"
        except subprocess.TimeoutExpired:
            agent = {"error": "timeout"}
        agent["hook_context_chars"] = len(hook_log.read_text()) if hook_log.is_file() else 0
        agent["wall_s"] = round(time.perf_counter() - started, 1)
        record["agent"] = agent
        record["judge"] = _judge(repo, spec)
    return record


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for model in sorted({r["model"] for r in runs}):
        for arm in ARMS + PROTOTYPE_ARMS:
            rows = [
                r
                for r in runs
                if r["model"] == model and r["arm"] == arm and "num_turns" in r["agent"]
            ]
            if not rows:
                continue
            agents = [r["agent"] for r in rows]
            out[f"{model}/{arm}"] = {
                "runs": len(rows),
                "runs_using_tool": sum(a["tool_used"] for a in agents),
                "tool_calls_mean": round(
                    statistics.mean(
                        a["tool_mcp_calls"] + a["tool_shell_calls"] + a["tool_skill_loads"]
                        for a in agents
                    ),
                    2,
                ),
                "runs_with_hook_context": sum(a["hook_context_chars"] > 0 for a in agents),
                "hidden_pass": sum(bool(r["judge"]["hidden_pass"]) for r in rows),
                "turns_mean": round(statistics.mean(a["num_turns"] or 0 for a in agents), 1),
                "tool_calls_all_mean": round(statistics.mean(a["tool_calls"] for a in agents), 1),
                "ctx_sum_mean": round(statistics.mean(a["ctx_sum"] for a in agents)),
                "wall_s_mean": round(statistics.mean(a["wall_s"] for a in agents), 1),
            }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--suite", choices=sorted(SUITES), required=True)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--models", nargs="+", default=["haiku"])
    parser.add_argument("--arms", nargs="+", default=list(ARMS), choices=ARMS + PROTOTYPE_ARMS)
    parser.add_argument("--tasks", nargs="+")
    parser.add_argument("--csegraph", required=True)
    parser.add_argument("--codegraph", required=True)
    parser.add_argument("--graphify", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    tools = Tools(args.csegraph, args.codegraph, args.graphify)
    output = args.output or RESULTS / f"agent_adoption_{args.suite}.json"
    transcripts = output.with_suffix("").with_name(output.stem + "_transcripts")
    tasks = args.tasks or list(SUITES[args.suite])
    runs: list[dict[str, Any]] = []
    for repeat in range(args.repeats):
        for model in args.models:
            for task in tasks:
                for arm in args.arms:
                    run_id = f"{model}__{task}__{arm}__{repeat}"
                    record = run_once(args.suite, task, arm, model, tools, transcripts, run_id)
                    record["repeat"] = repeat
                    runs.append(record)
                    agent = record["agent"]
                    print(
                        json.dumps(
                            {
                                "run": run_id,
                                "used_tool": agent.get("tool_used"),
                                "mcp": agent.get("tool_mcp_calls"),
                                "shell": agent.get("tool_shell_calls"),
                                "hook_chars": agent.get("hook_context_chars"),
                                "pass": record["judge"]["hidden_pass"],
                                "error": agent.get("error"),
                            }
                        ),
                        flush=True,
                    )
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text(json.dumps({"suite": args.suite, "runs": runs}, indent=2))
    report = {"suite": args.suite, "summary": summarize(runs), "runs": runs}
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
