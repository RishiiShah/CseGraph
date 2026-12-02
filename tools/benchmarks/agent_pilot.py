"""Agent pilot v10: plan (plain tools) vs plan + CseGraph context pack, Haiku.

Primary metric = context spent per run, read from stream-json usage:
  ctx_sum   = sum over assistant turns of (input + cache_creation + cache_read) tokens
              (what the plan bills across turns; fixed overhead is identical across arms)
  ctx_peak  = max per-turn context
  turns, tool_result_chars, cost_usd_reported (plan-notional), hidden/own pass as gate.
Arms:
  plain          agent with plain tools only.
  cegraph_context  same tools; harness runs 'csegraph context <task> --format markdown
                 --token-budget ${2000}' and prepends the output to the prompt.
  cegraph_context_alt  same, with a second csegraph binary (--alt-csegraph).
  codegraph_context  same, with colbymchenry/codegraph: 'codegraph init . --local-only'
                 then 'codegraph context <task> --format markdown' (--codegraph).
Packs are labelled "Repository context" in the prompt so no arm names its tool.
Each run: fresh temp copy + seed, CseGraph index (cegraph arm only), claude -p with
--permission-mode bypassPermissions and pilot_guard.py as the only gate, then judge.
Runs use the logged-in claude.ai plan (ANTHROPIC_API_KEY unset for the child).
Global ~/.claude/CLAUDE.md loads in both arms (shared overhead).
Outputs: benchmark_results/agent_pilot_v10_<suite>.json, transcripts_v10_<suite>/
Run: python -m tools.benchmarks.agent_pilot --suite django --repeats 5 [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
SANDBOX = REPO_ROOT / "sandbox"
RESULTS = REPO_ROOT / "benchmark_results"
GUARD = REPO_ROOT / "tools" / "benchmarks" / "pilot_guard.py"
PY = "/tmp/cg_venv/bin/python"
CSEGRAPH = "/tmp/cg_venv/bin/csegraph"
MODEL = "haiku"
RUN_TIMEOUT = 900
CONTEXT_BUDGET = 2000
# CseGraph binary used for each context arm; --alt-csegraph adds "cegraph_context_alt".
BINARIES = {"cegraph_context": CSEGRAPH}
# Arms whose binary is colbymchenry/codegraph instead of csegraph (--codegraph).
CODEGRAPH_ARMS: set[str] = set()


def _replace(rel: str, old: str, new: str) -> Callable[[Path], None]:
    def apply(repo: Path) -> None:
        path = repo / rel
        text = path.read_text()
        if text.count(old) != 1:
            raise RuntimeError(f"seed anchor not unique in {rel}: {old!r}")
        path.write_text(text.replace(old, new))

    return apply


def _noop(repo: Path) -> None:
    return None


def _seed_all(*steps: Callable[[Path], None]) -> Callable[[Path], None]:
    def apply(repo: Path) -> None:
        for step in steps:
            step(repo)

    return apply


DJ_HINT = f"\nTests: run them with {PY} tests/runtests.py utils_tests.test_text (Django's runner, from the repo root).\n"
DJ_OWN = [PY, "tests/runtests.py", "utils_tests.test_text"]
DJ_HIDDEN = [PY, "tests/runtests.py", "utils_tests.test_hidden_check"]
DJ_HIDDEN_PATH = "tests/utils_tests/test_hidden_check.py"
CLICK_HINT = f"\nTests: run them with {PY} -m pytest -q (pytest is not on the default python3).\n"
CLICK_OWN = [
    PY,
    "-m",
    "pytest",
    "-q",
    "-p",
    "no:cacheprovider",
    "tests",
    "--ignore=tests/hidden_check.py",
]
CLICK_HIDDEN = [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/hidden_check.py"]

SUITES: dict[str, dict[str, dict[str, Any]]] = {
    "django": {
        "slugify-nfkc": {
            "source": SANDBOX / "django",
            "prompt": (
                "slugify with allow_unicode=True strips accents: slugify('café', allow_unicode=True) returns 'cafe' "
                "but should keep 'café'. Find the root cause and fix it. Do not edit tests."
            ),
            "seed": _replace(
                "django/utils/text.py",
                'value = unicodedata.normalize("NFKC", value)',
                'value = unicodedata.normalize("NFKD", value)',
            ),
            "test_hint": DJ_HINT,
            "hidden_path": DJ_HIDDEN_PATH,
            "hidden_cmd": DJ_HIDDEN,
            "own_cmd": DJ_OWN,
            "hidden": """import unittest

from django.utils.text import slugify


class HiddenCheck(unittest.TestCase):
    def test_unicode_keeps_accent(self):
        self.assertEqual(slugify("café", allow_unicode=True), "café")

    def test_unicode_ligature_expands(self):
        self.assertEqual(slugify("ﬁsh", allow_unicode=True), "fish")

    def test_ascii_default(self):
        self.assertEqual(slugify("Café Ünïcode"), "cafe-unicode")
""",
        },
        "rename-camel-case": {
            "source": SANDBOX / "django",
            "prompt": (
                "Rename camel_case_to_spaces to split_camel_case everywhere it is defined, imported, or used "
                "(source and tests). Keep behavior. The old name must no longer exist."
            ),
            "seed": _noop,
            "test_hint": DJ_HINT,
            "hidden_path": DJ_HIDDEN_PATH,
            "hidden_cmd": DJ_HIDDEN,
            "own_cmd": DJ_OWN,
            "hidden": """import unittest

from django.utils import text


class HiddenCheck(unittest.TestCase):
    def test_new_name_behaves(self):
        self.assertEqual(text.split_camel_case("CamelCaseTest"), "camel case test")

    def test_old_name_removed(self):
        self.assertFalse(hasattr(text, "camel_case_to_spaces"))
""",
        },
        "get-text-list-or": {
            "source": SANDBOX / "django",
            "prompt": (
                "get_text_list drops the commas for lists of three or more items: get_text_list(['a', 'b', 'c']) "
                "should be 'a, b or c'. Find the root cause and fix it. Do not edit tests."
            ),
            "seed": _replace(
                "django/utils/text.py",
                '_(", ").join(str(i) for i in list_[:-1]),',
                '_(" ").join(str(i) for i in list_[:-1]),',
            ),
            "test_hint": DJ_HINT,
            "hidden_path": DJ_HIDDEN_PATH,
            "hidden_cmd": DJ_HIDDEN,
            "own_cmd": DJ_OWN,
            "hidden": """import unittest

from django.utils.text import get_text_list


class HiddenCheck(unittest.TestCase):
    def test_three_items(self):
        self.assertEqual(get_text_list(["a", "b", "c"]), "a, b or c")

    def test_custom_last_word(self):
        self.assertEqual(get_text_list(["a", "b", "c"], "and"), "a, b and c")
""",
        },
    },
    "click": {
        "join-options-order": {
            "source": SANDBOX / "click",
            "prompt": (
                "Option help text is joined in the wrong order for options like '--verbose' and '-v' "
                "(the short form should come first). Find the root cause and fix it. Do not edit tests."
            ),
            "seed": _replace(
                "src/click/formatting.py",
                "rv.sort(key=lambda x: x[0])",
                "rv.sort(key=lambda x: -x[0])",
            ),
            "test_hint": CLICK_HINT,
            "hidden_path": "tests/hidden_check.py",
            "hidden_cmd": CLICK_HIDDEN,
            "own_cmd": CLICK_OWN,
            "hidden": """from click.formatting import join_options


def test_short_first():
    assert join_options(["--verbose", "-v"]) == ("-v, --verbose", False)


def test_slash_flag():
    assert join_options(["/debug", "--debug"]) == ("/debug, --debug", True)
""",
        },
        "strip-ansi-gone": {
            "source": SANDBOX / "click",
            "prompt": (
                "Colored text is leaking into plain output: escape codes are no longer removed. "
                "Find the root cause and fix it. Do not edit tests."
            ),
            "seed": _replace(
                "src/click/_compat.py", 'return _ansi_re.sub("", value)', "return value"
            ),
            "test_hint": CLICK_HINT,
            "hidden_path": "tests/hidden_check.py",
            "hidden_cmd": CLICK_HIDDEN,
            "own_cmd": CLICK_OWN,
            "hidden": """from click.termui import style, unstyle


def test_unstyle_removes_codes():
    assert unstyle(style("x", fg="red")) == "x"


def test_unstyle_plain_text():
    assert unstyle("\\x1b[31mred\\x1b[0m") == "red"
""",
        },
        "rename-make-str": {
            "source": SANDBOX / "click",
            "prompt": (
                "Rename click.utils.make_str to to_str everywhere it is defined, imported, or used "
                "(source and tests). Keep behavior. The old name must no longer exist."
            ),
            "seed": _noop,
            "test_hint": CLICK_HINT,
            "hidden_path": "tests/hidden_check.py",
            "hidden_cmd": CLICK_HIDDEN,
            "own_cmd": CLICK_OWN,
            "hidden": """from click import utils


def test_to_str_decodes_bytes():
    assert utils.to_str(b"a") == "a"


def test_old_name_removed():
    assert not hasattr(utils, "make_str")
""",
        },
        "join-options-count": {
            "source": SANDBOX / "click",
            "prompt": (
                "Change click.formatting.join_options to return a 3-tuple "
                "(formatted, any_prefix_is_slash, count) where count is the number of joined "
                "options, and update every caller across the codebase to unpack it while keeping "
                "existing behavior."
            ),
            "seed": _noop,
            "test_hint": CLICK_HINT,
            "hidden_path": "tests/hidden_check.py",
            "hidden_cmd": CLICK_HIDDEN,
            "own_cmd": CLICK_OWN,
            "hidden": """import click
from click.formatting import join_options
from click.testing import CliRunner


def test_join_options_returns_count():
    assert join_options(["--verbose", "-v"]) == ("-v, --verbose", False, 2)


def test_cli_help_still_works():
    @click.command()
    @click.option("-n", "--name")
    def cmd(name):
        pass

    res = CliRunner().invoke(cmd, ["--help"])
    assert res.exit_code == 0 and "-n, --name" in res.output
""",
        },
    },
}

# Harder click tasks: the symptom is reported far from the root cause, or the change spans files.
SUITES["click_hard"] = {
    "envvar-split": {
        "source": SANDBOX / "click",
        "prompt": (
            "An option declared with multiple=True and an envvar now receives a single value when "
            "the environment variable holds several: X='foo bar baz' gives ('foo bar baz',) instead "
            "of ('foo', 'bar', 'baz'). Find the root cause and fix it. Do not edit tests."
        ),
        "seed": _replace(
            "src/click/types.py",
            'return (rv or "").split(self.envvar_list_splitter)',
            "return [rv] if rv else []",
        ),
        "test_hint": CLICK_HINT,
        "hidden_path": "tests/hidden_check.py",
        "hidden_cmd": CLICK_HIDDEN,
        "own_cmd": CLICK_OWN,
        "hidden": """import click
from click.testing import CliRunner


def test_multiple_option_envvar_splits():
    @click.command()
    @click.option("--arg", multiple=True, envvar="X")
    def cmd(arg):
        click.echo("|".join(arg))

    assert CliRunner().invoke(cmd, [], env={"X": "foo bar baz"}).output == "foo|bar|baz\\n"


def test_variadic_argument_envvar_splits():
    @click.command()
    @click.argument("arg", envvar="X", nargs=-1)
    def cmd(arg):
        click.echo("|".join(arg))

    assert CliRunner().invoke(cmd, [], env={"X": "a b"}).output == "a|b\\n"
""",
    },
    "star-args-order": {
        "source": SANDBOX / "click",
        "prompt": (
            "A command with a variadic argument followed by two regular arguments assigns the "
            "last two values in reverse: invoking it with 's1 s2 x y' gives d1='y', d2='x' instead "
            "of d1='x', d2='y'. Find the root cause and fix it. Do not edit tests."
        ),
        "seed": _replace(
            "src/click/parser.py", "        rv[spos + 1 :] = reversed(rv[spos + 1 :])\n", ""
        ),
        "test_hint": CLICK_HINT,
        "hidden_path": "tests/hidden_check.py",
        "hidden_cmd": CLICK_HIDDEN,
        "own_cmd": CLICK_OWN,
        "hidden": """import click
from click.testing import CliRunner


def test_trailing_arguments_keep_order():
    @click.command()
    @click.argument("src", nargs=-1)
    @click.argument("d1")
    @click.argument("d2")
    def cmd(src, d1, d2):
        click.echo(f"{'|'.join(src)} {d1} {d2}")

    assert CliRunner().invoke(cmd, ["s1", "s2", "x", "y"]).output == "s1|s2 x y\\n"


def test_single_trailing_argument():
    @click.command()
    @click.argument("src", nargs=-1)
    @click.argument("dst")
    def cmd(src, dst):
        click.echo(f"{'|'.join(src)} {dst}")

    assert CliRunner().invoke(cmd, ["a", "b", "c"]).output == "a|b c\\n"
""",
    },
    "join-options-count": SUITES["click"]["join-options-count"],
}

FILE_PROMPT_NOTE = ""


def _env(repo: Path) -> dict[str, str]:
    env = dict(os.environ, PILOT_WORKDIR=os.path.realpath(repo))
    pkg_root = repo / "src" if (repo / "src").is_dir() else repo
    env["PYTHONPATH"] = str(pkg_root)
    return env


def _git_copy(workdir: Path, source: Path) -> Path:
    repo = workdir / "repo"
    shutil.copytree(source, repo, ignore=shutil.ignore_patterns(".git", "__pycache__", ".csegraph"))
    git = ["git", "-c", "user.email=bench@example.invalid", "-c", "user.name=bench"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "add", "-A"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "fixture"], cwd=repo, check=True)
    return repo


def _commit_seed(repo: Path) -> None:
    """Commit seeded changes so git diff does not leak the bug location."""
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True
    )
    if not status.stdout.strip():
        return
    git = ["git", "-c", "user.email=bench@example.invalid", "-c", "user.name=bench"]
    subprocess.run([*git, "add", "-A"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "fixture", "--amend"], cwd=repo, check=True)


def _judge(repo: Path, spec: dict[str, Any]) -> dict[str, Any]:
    hidden_file = repo / spec["hidden_path"]
    hidden_file.parent.mkdir(parents=True, exist_ok=True)
    hidden_file.write_text(spec["hidden"])
    hidden = subprocess.run(
        spec["hidden_cmd"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env=_env(repo),
    )
    own = subprocess.run(
        spec["own_cmd"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env=_env(repo),
    )
    lines = (hidden.stdout + hidden.stderr).strip().splitlines()
    return {
        "hidden_pass": hidden.returncode == 0,
        "own_tests_pass": own.returncode == 0,
        "hidden_summary": lines[-1] if lines else "",
    }


def _parse_stream(stdout: str) -> dict[str, Any]:
    tools: dict[str, int] = {}
    ctx: list[int] = []
    tool_chars = 0
    result: dict[str, Any] = {}
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "assistant":
            message = event.get("message", {})
            usage = message.get("usage", {})
            ctx.append(
                usage.get("input_tokens", 0)
                + usage.get("cache_creation_input_tokens", 0)
                + usage.get("cache_read_input_tokens", 0)
            )
            for block in message.get("content", []):
                if block.get("type") == "tool_use":
                    name = block.get("name", "?")
                    tools[name] = tools.get(name, 0) + 1
        elif kind == "user":
            message = event.get("message")
            if isinstance(message, dict):
                for block in message.get("content", []):
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        content = block.get("content", "")
                        tool_chars += (
                            len(content) if isinstance(content, str) else len(json.dumps(content))
                        )
        elif kind == "result":
            result = event
    usage = result.get("usage", {})
    return {
        "is_error": bool(result.get("is_error")),
        "num_turns": result.get("num_turns"),
        "ctx_turns": len(ctx),
        "ctx_first": ctx[0] if ctx else 0,
        "ctx_peak": max(ctx) if ctx else 0,
        "ctx_sum": sum(ctx),
        "tool_result_chars": tool_chars,
        "output_tokens": usage.get("output_tokens", 0),
        "cost_usd_reported": result.get("total_cost_usd"),
        "wall_s": None,
        "tool_calls": sum(tools.values()),
        "tools": tools,
        "result_tail": (result.get("result") or "")[-300:],
    }


def _claude(repo: Path, prompt: str, settings: Path, transcript: Path) -> dict[str, Any]:
    argv = [
        "env",
        "-u",
        "ANTHROPIC_API_KEY",
        "claude",
        "-p",
        prompt,
        "--model",
        MODEL,
        "--output-format",
        "stream-json",
        "--verbose",
        "--permission-mode",
        "bypassPermissions",
        "--settings",
        str(settings),
    ]
    start = time.perf_counter()
    try:
        proc = subprocess.run(
            argv,
            cwd=repo,
            capture_output=True,
            text=True,
            env=_env(repo),
            timeout=RUN_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"error": "timeout", "wall_s": round(time.perf_counter() - start, 2)}
    transcript.write_text(proc.stdout)
    record = _parse_stream(proc.stdout)
    record["wall_s"] = round(time.perf_counter() - start, 2)
    if not record["num_turns"]:
        record["error"] = proc.stderr[-300:] or "no result event"
    return record


def _tool_env(repo: Path | None = None) -> dict[str, str]:
    """Environment for context tools: telemetry off and a throwaway HOME.

    The agent itself keeps the real HOME (it needs the logged-in plan); the indexing
    tools do not, so they cannot write config or telemetry queues into the user's home.
    """
    home = Path(tempfile.gettempdir()) / "agent_pilot_tool_home"
    home.mkdir(exist_ok=True)
    base = _env(repo) if repo is not None else dict(os.environ)
    return dict(base, HOME=str(home), CODEGRAPH_TELEMETRY="0", DO_NOT_TRACK="1")


def _index(repo: Path, binary: str, codegraph: bool = False) -> dict[str, Any]:
    argv = [binary, "init", ".", "--local-only"] if codegraph else [binary, "index", "."]
    proc = subprocess.run(
        argv,
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
        env=_tool_env(repo),
    )
    return {"ok": proc.returncode == 0, "tail": (proc.stdout + proc.stderr)[-200:]}


def _context_pack(
    repo: Path, task: str, binary: str, codegraph: bool = False
) -> tuple[str, dict[str, Any]]:
    argv = [binary, "context", task, "--format", "markdown"]
    if not codegraph:
        argv += ["--token-budget", str(CONTEXT_BUDGET)]
    proc = subprocess.run(
        argv,
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env=_tool_env(repo),
    )
    pack = proc.stdout.strip()
    return pack, {"ok": proc.returncode == 0 and bool(pack), "chars": len(pack)}


def _settings(path: Path) -> None:
    hook = {"type": "command", "command": f"{sys.executable} {GUARD}"}
    path.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}))


def run_once(
    suite: str, task: str, arm: str, run_id: str, transcripts: Path, dry_run: bool
) -> dict[str, Any]:
    spec = SUITES[suite][task]
    with tempfile.TemporaryDirectory(prefix="agent_pilot_") as tmp:
        repo = _git_copy(Path(tmp), spec["source"])
        spec["seed"](repo)
        _commit_seed(repo)
        record: dict[str, Any] = {"task": task, "arm": arm}
        if arm in BINARIES:
            codegraph = arm in CODEGRAPH_ARMS
            record["index"] = _index(repo, BINARIES[arm], codegraph)
            pack, info = _context_pack(repo, spec["prompt"], BINARIES[arm], codegraph)
            record["context_pack"] = info
            suffix = f"\nRepository context (auto-retrieved):\n{pack}\n" if pack else ""
        else:
            suffix = ""
        if dry_run:
            record["judge_baseline"] = _judge(repo, spec)
            return record
        settings = Path(tmp) / "settings.json"
        _settings(settings)
        transcripts.mkdir(parents=True, exist_ok=True)
        prompt = spec["prompt"] + spec["test_hint"] + suffix
        record["agent"] = _claude(repo, prompt, settings, transcripts / f"{run_id}.jsonl")
        record["judge"] = _judge(repo, spec)
        return record


def summarize(runs: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for arm in ("plain", *BINARIES):
        rows = [r for r in runs if r["arm"] == arm and "agent" in r]
        if not rows:
            continue
        agent = [r["agent"] for r in rows]
        out[arm] = {
            "n": len(rows),
            "hidden_pass": sum(bool(r["judge"]["hidden_pass"]) for r in rows) / len(rows),
            "own_pass": sum(bool(r["judge"]["own_tests_pass"]) for r in rows) / len(rows),
            "ctx_sum_mean": statistics.mean(a["ctx_sum"] for a in agent),
            "ctx_peak_mean": statistics.mean(a["ctx_peak"] for a in agent),
            "turns_mean": statistics.mean(a["ctx_turns"] for a in agent),
            "tool_chars_mean": statistics.mean(a["tool_result_chars"] for a in agent),
            "ctx_first_mean": statistics.mean(a["ctx_first"] for a in agent),
            "cost_mean": statistics.mean((a.get("cost_usd_reported") or 0.0) for a in agent),
            "csegraph_pack_chars_mean": statistics.mean(
                (r.get("context_pack", {}).get("chars", 0)) for r in rows
            ),
        }
    base = out.get("plain")
    for arm in BINARIES:
        test = out.get(arm)
        if base and test:
            key = "delta_vs_plain_pct" if arm == "cegraph_context" else f"delta_{arm}_vs_plain_pct"
            out[key] = {
                k: round(100.0 * (test[k] - base[k]) / base[k], 1)
                for k in ("ctx_sum_mean", "ctx_peak_mean", "tool_chars_mean", "cost_mean")
                if base[k]
            }
    return out


def _version(binary: str, codegraph: bool = False) -> str:
    """Version of the csegraph package installed next to a console script, or codegraph's."""
    python = Path(binary).with_name("python")
    argv = (
        [binary, "version"]
        if codegraph
        else [str(python), "-c", "import csegraph; print(csegraph.__version__)"]
    )
    proc = subprocess.run(
        argv,
        cwd=tempfile.gettempdir(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=_tool_env(),
    )
    return proc.stdout.strip() or "unknown"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--suite", choices=sorted(SUITES), required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument(
        "--dry-run", action="store_true", help="judge seeded fixtures only; no model calls"
    )
    parser.add_argument(
        "--alt-csegraph",
        help="second csegraph binary; adds a cegraph_context_alt arm that uses it",
    )
    parser.add_argument(
        "--codegraph",
        help="colbymchenry/codegraph CLI; adds a codegraph_context arm (init + context pack)",
    )
    args = parser.parse_args(argv)
    if args.alt_csegraph:
        BINARIES["cegraph_context_alt"] = args.alt_csegraph
    if args.codegraph:
        BINARIES["codegraph_context"] = args.codegraph
        CODEGRAPH_ARMS.add("codegraph_context")
    transcripts = RESULTS / f"transcripts_v10_{args.suite}"
    runs: list[dict[str, Any]] = []
    for repeat in range(args.repeats):
        for task in SUITES[args.suite]:
            for arm in ("plain", *BINARIES):
                run_id = f"{task}__{arm}__{repeat}"
                record = run_once(args.suite, task, arm, run_id, transcripts, args.dry_run)
                record["repeat"] = repeat
                runs.append(record)
                print(json.dumps({k: record.get(k) for k in ("task", "arm", "repeat")}), flush=True)
    summary = summarize(runs)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"agent_pilot_v10_{args.suite}.json"
    out.write_text(
        json.dumps(
            {
                "suite": args.suite,
                "model": MODEL,
                "context_budget": CONTEXT_BUDGET,
                "csegraph_versions": {
                    arm: _version(b, arm in CODEGRAPH_ARMS) for arm, b in BINARIES.items()
                },
                "dry_run": args.dry_run,
                "summary": summary,
                "runs": runs,
            },
            indent=2,
        )
        + "\n"
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
