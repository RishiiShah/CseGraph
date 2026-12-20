import json
import subprocess
from pathlib import Path

from tools.benchmarks.agent_adoption import _log_prompt_hooks, invokes, parse_stream


def _assistant(*blocks: dict, tokens: int = 10, output_tokens: int = 5) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "message": {
                "usage": {"input_tokens": tokens, "output_tokens": output_tokens},
                "content": list(blocks),
            },
        }
    )


def _tool(name: str, **payload: str) -> dict:
    return {"type": "tool_use", "name": name, "input": payload}


def test_parse_stream_counts_each_way_of_using_the_tool() -> None:
    lines = [
        json.dumps({"type": "system", "subtype": "hook_response", "output": "OK"}),
        _assistant(_tool("Grep", pattern="slugify")),
        _assistant(_tool("mcp__codegraph__codegraph_explore", query="slugify"), tokens=20),
        _assistant(_tool("Bash", command="codegraph explore slugify")),
        _assistant(_tool("Skill", skill="codegraph")),
        "not json",
        json.dumps({"type": "result", "num_turns": 5, "result": "done"}),
    ]
    agent = parse_stream("\n".join(lines), "codegraph")
    assert agent["tool_mcp_calls"] == 1
    assert agent["tool_shell_calls"] == 1
    assert agent["tool_skill_loads"] == 1
    assert agent["tool_used"] is True
    assert agent["first_tool_turn"] == 2
    assert agent["tool_calls"] == 4
    assert agent["exploratory_calls"] == 1
    assert agent["exploratory_ratio"] == 0.25
    assert agent["output_tokens"] == 20
    assert agent["ctx_sum"] == 50
    assert agent["ctx_peak"] == 20
    assert agent["num_turns"] == 5
    assert "hook_context_chars" not in agent


def test_shell_mentions_of_the_index_are_not_uses() -> None:
    assert not invokes('grep -rn "x" . --exclude-dir=.git --exclude-dir=.codegraph', "codegraph")
    assert not invokes("cat graphify-out/GRAPH_REPORT.md", "graphify")
    assert not invokes("ls -d .codegraph 2>/dev/null; grep -rn x .", "codegraph")
    assert invokes('codegraph explore "join options"', "codegraph")
    assert invokes("cd src && graphify callers join_options | head", "graphify")
    assert invokes("FOO=1 /tmp/bin/csegraph status .", "csegraph")
    assert invokes('echo "$(graphify def foo)"', "graphify")


def test_parse_stream_without_a_tool_word_counts_no_use() -> None:
    stream = _assistant(_tool("Bash", command="codegraph explore x"))
    agent = parse_stream(stream, None)
    assert agent["tool_used"] is False
    assert agent["tool_calls"] == 1


def test_logged_prompt_hook_keeps_output_and_records_it(tmp_path: Path) -> None:
    log = tmp_path / "hook log.txt"
    settings = {
        "hooks": {
            "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "printf 'it''s'"}]}]
        }
    }
    _log_prompt_hooks(settings, log)
    command = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    proc = subprocess.run(["sh", "-c", command], capture_output=True, text=True, check=False)
    assert proc.returncode == 0
    assert proc.stdout == "its"
    assert log.read_text() == "its"


def test_logged_prompt_hook_keeps_failure_status(tmp_path: Path) -> None:
    log = tmp_path / "hook.log"
    settings = {
        "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "exit 2"}]}]}
    }
    _log_prompt_hooks(settings, log)
    command = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert subprocess.run(["sh", "-c", command], check=False).returncode == 2
