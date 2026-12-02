"""Competitor lookup: CseGraph against other code-graph tools on pinned sandbox repositories.

Ground truth comes from Python's ast on git-tracked files. For each repository the
benchmark samples functions and methods whose name is defined exactly once, records
the definition, and records every file that calls that name. No tool output defines an
expectation. Each tool indexes its own fresh copy of each repository with an isolated
HOME and telemetry disabled, then answers "where is NAME defined, and which files call
it?" through its own CLI by bare name.

Tools are optional; pass the executables you have installed:
  --csegraph PATH           csegraph console script (default: next to this Python)
  --codegraph PATH          colbymchenry/codegraph CLI
  --codegraphcontext PATH   CodeGraphContext `cgc` CLI
  --graphify PATH           Graphify `graphify` CLI (code-only extraction, no LLM)

Run: python -m tools.benchmarks.competitor_lookup --codegraph PATH --graphify PATH
Output: benchmark_results/competitor_lookup_v1.json
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import tiktoken

from tools.benchmarks.cochange_replay import _validate_benchmark_source

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT = REPO_ROOT / "benchmark_results" / "competitor_lookup_v1.json"
DEFAULT_REPOS = ("sandbox/requests", "sandbox/click", "sandbox/flask", "sandbox/fastapi")
INDEX_TIMEOUT = 1800
QUERY_TIMEOUT = 120
# Names shared with built-in types or generic verbs: a call such as `x.get()` is usually
# not a call to the repository's single `get`, so these never become targets.
_COMMON_NAMES = frozenset(
    name for kind in (dict, list, str, set, bytes, object) for name in dir(kind)
) | frozenset({"get", "run", "main", "read", "write", "close", "open", "send", "load", "save"})


@dataclass(frozen=True)
class Target:
    name: str
    qualified: str
    path: str
    line: int
    callers: tuple[str, ...]


@dataclass
class Answer:
    path: str | None
    line: int | None
    callers: set[str] = field(default_factory=set)
    raw: str = ""
    seconds: float = 0.0


# ---------------------------------------------------------------- ground truth


def ground_truth(repo: Path, per_repo: int) -> tuple[list[Target], int]:
    """Sample uniquely named functions and methods with at least one calling file."""
    listed = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.split()
    defs: dict[str, list[tuple[str, int, str, str]]] = {}
    calls: dict[str, set[str]] = {}
    for rel in listed:
        try:
            tree = ast.parse((repo / rel).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, FileNotFoundError):
            continue
        _collect(tree, rel, defs, calls)
    targets = []
    for name, locations in sorted(defs.items()):
        if len(locations) != 1 or name.startswith("_") or len(name) < 4 or name in _COMMON_NAMES:
            continue
        rel, line, kind, qualified = locations[0]
        top = rel.split("/")[0]
        if kind != "function" or "test" in top or Path(rel).name.startswith("test_"):
            continue
        callers = calls.get(name)
        if callers:
            targets.append(Target(name, qualified, rel, line, tuple(sorted(callers))))
    step = max(1.0, len(targets) / per_repo)
    picked = [targets[int(i * step)] for i in range(min(per_repo, len(targets)))]
    return picked, len(listed)


def _collect(
    tree: ast.AST,
    rel: str,
    defs: dict[str, list[tuple[str, int, str, str]]],
    calls: dict[str, set[str]],
) -> None:
    stack: list[str] = []
    classes: list[str] = []

    class Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            in_class = bool(classes) and bool(stack) and stack[-1] == classes[-1]
            qualified = f"{classes[-1]}.{node.name}" if in_class else node.name
            defs.setdefault(node.name, []).append((rel, node.lineno, "function", qualified))
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            defs.setdefault(node.name, []).append((rel, node.lineno, "class", node.name))
            classes.append(node.name)
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()
            classes.pop()

        def visit_Call(self, node: ast.Call) -> None:
            func = node.func
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            else:
                name = ""
            if name and not (stack and stack[-1] == name):
                calls.setdefault(name, set()).add(rel)
            self.generic_visit(node)

    Visitor().visit(tree)


# ---------------------------------------------------------------- process helpers


@dataclass
class Runner:
    env: dict[str, str]

    def run(self, argv: list[str], cwd: Path, timeout: int) -> tuple[int, str, str, float, int]:
        """Run argv; return code, stdout, stderr, seconds, and peak RSS bytes (0 if unknown)."""
        timer = _time_prefix()
        start = time.perf_counter()
        proc = subprocess.run(
            [*timer, *argv],
            cwd=cwd,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        seconds = time.perf_counter() - start
        return proc.returncode, proc.stdout, proc.stderr, seconds, _peak_rss(proc.stderr)


def _time_prefix() -> list[str]:
    if not Path("/usr/bin/time").exists():
        return []
    return ["/usr/bin/time", "-l"] if sys.platform == "darwin" else ["/usr/bin/time", "-v"]


def _peak_rss(stderr: str) -> int:
    mac = re.search(r"(\d+)\s+maximum resident set size", stderr)
    if mac:
        return int(mac.group(1))
    gnu = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", stderr)
    return int(gnu.group(1)) * 1024 if gnu else 0


def _dir_bytes(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _version(argv: list[str], runner: Runner) -> str:
    try:
        _, out, err, _, _ = runner.run(argv, Path(tempfile.gettempdir()), 60)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    match = re.search(r"\d+\.\d+(?:\.\d+)?", out + err)
    return match.group(0) if match else "unknown"


# ---------------------------------------------------------------- tool adapters


class Tool:
    key = ""

    def __init__(self, binary: str, runner: Runner) -> None:
        self.binary = binary
        self.runner = runner

    def version(self) -> str:
        raise NotImplementedError

    def index(self, repo: Path) -> tuple[int, str, float, int, int]:
        """Index repo; return code, stderr tail, seconds, peak RSS, index bytes."""
        raise NotImplementedError

    def query(self, repo: Path, name: str) -> Answer:
        raise NotImplementedError

    def _timed(self, argv: list[str], repo: Path) -> tuple[str, str, float]:
        _, out, err, seconds, _ = self.runner.run(argv, repo, QUERY_TIMEOUT)
        return out, err, seconds


class CseGraph(Tool):
    key = "csegraph"

    def version(self) -> str:
        python = Path(self.binary).with_name("python")
        return _version(
            [str(python), "-c", "import csegraph; print(csegraph.__version__)"], self.runner
        )

    def index(self, repo: Path) -> tuple[int, str, float, int, int]:
        rc, _, err, seconds, rss = self.runner.run([self.binary, "index", "."], repo, INDEX_TIMEOUT)
        return rc, err[-400:], seconds, rss, _dir_bytes(repo / ".csegraph")

    def query(self, repo: Path, name: str) -> Answer:
        out, err, seconds = self._timed([self.binary, "graph", name, "--json"], repo)
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return Answer(None, None, raw=out + err, seconds=seconds)
        if "target" not in data:
            return Answer(None, None, raw=out, seconds=seconds)
        nodes = {node["id"]: node for node in data.get("nodes", [])}
        target = nodes.get(data["target"], {})
        edges = data.get("edges", [])
        callers = {
            nodes[edge["source"]]["path"]
            for edge in edges
            if edge["relation"] == "calls"
            and edge["target"] == data["target"]
            and edge["source"] in nodes
        } | {
            nodes[edge["target"]]["path"]
            for edge in edges
            if edge["relation"] == "tested_by"
            and edge["source"] == data["target"]
            and edge["target"] in nodes
        }
        line = (target.get("line_range") or [None])[0]
        return Answer(target.get("path"), line, callers, out, seconds)


class CodeGraph(Tool):
    key = "codegraph"

    def version(self) -> str:
        return _version([self.binary, "version"], self.runner)

    def index(self, repo: Path) -> tuple[int, str, float, int, int]:
        rc, _, err, seconds, rss = self.runner.run(
            [self.binary, "init", ".", "--local-only"], repo, INDEX_TIMEOUT
        )
        return rc, err[-400:], seconds, rss, _dir_bytes(repo / ".codegraph")

    def query(self, repo: Path, name: str) -> Answer:
        out, err, seconds = self._timed(
            [self.binary, "callers", name, "--json", "--limit", "1000"], repo
        )
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return Answer(None, None, raw=out + err, seconds=seconds)
        definitions = data.get("definitions") or []
        if len(definitions) != 1:
            return Answer(None, None, raw=out, seconds=seconds)
        definition = definitions[0]["definition"]
        callers = {
            caller["filePath"]
            for caller in definitions[0].get("callers", [])
            if "calls" in caller.get("relationships", [])
        }
        return Answer(
            definition.get("filePath"), definition.get("startLine"), callers, out, seconds
        )


class CodeGraphContext(Tool):
    key = "codegraphcontext"

    def version(self) -> str:
        return _version([self.binary, "--version"], self.runner)

    def index(self, repo: Path) -> tuple[int, str, float, int, int]:
        home = Path(self.runner.env["HOME"])
        before = _dir_bytes(home)
        rc, _, err, seconds, rss = self.runner.run([self.binary, "index", "."], repo, INDEX_TIMEOUT)
        return rc, err[-400:], seconds, rss, max(0, _dir_bytes(home) - before)

    def query(self, repo: Path, name: str) -> Answer:
        root = str(repo.resolve())
        cypher = (
            f"MATCH (f:Function {{name:'{name}'}}) WHERE f.path STARTS WITH '{root}/' "
            "OPTIONAL MATCH (c)-[:CALLS]->(f) "
            "RETURN f.path AS p, f.line_number AS l, collect(DISTINCT c.path) AS callers"
        )
        out, err, seconds = self._timed([self.binary, "query", cypher], repo)
        start = out.find("[")
        try:
            rows = json.loads(out[start:]) if start >= 0 else []
        except json.JSONDecodeError:
            rows = []
        if len(rows) != 1:
            return Answer(None, None, raw=out + err, seconds=seconds)
        row = rows[0]
        callers = {os.path.relpath(path, root) for path in (row.get("callers") or []) if path}
        return Answer(os.path.relpath(row["p"], root), row["l"], callers, out, seconds)


class Graphify(Tool):
    key = "graphify"

    def version(self) -> str:
        python = Path(self.binary).with_name("python")
        return _version(
            [str(python), "-c", "import importlib.metadata as m; print(m.version('graphifyy'))"],
            self.runner,
        )

    def index(self, repo: Path) -> tuple[int, str, float, int, int]:
        rc, _, err, seconds, rss = self.runner.run(
            [self.binary, "update", ".", "--no-cluster"], repo, INDEX_TIMEOUT
        )
        return rc, err[-400:], seconds, rss, _dir_bytes(repo / "graphify-out")

    def query(self, repo: Path, name: str) -> Answer:
        rc, out, err, seconds, _ = self.runner.run(
            [self.binary, "explain", name, "--all"], repo, QUERY_TIMEOUT
        )
        if rc != 0:
            return Answer(None, None, raw=out + err, seconds=seconds)
        return parse_graphify_explain(out, seconds)


def parse_graphify_explain(text: str, seconds: float = 0.0) -> Answer:
    """Read the definition and calling files from `graphify explain --all` output."""
    source = re.search(r"Source:\s+(\S+)\s+L(\d+)", text)
    callers = {
        match.group(2)
        for line in text.splitlines()
        if (match := re.match(r"\s*<--\s.*\[(calls|indirect_call)\].*?\s(\S+):L\d+\s*$", line))
    }
    if not source:
        return Answer(None, None, callers, text, seconds)
    return Answer(source.group(1), int(source.group(2)), callers, text, seconds)


TOOLS: dict[str, Callable[[str, Runner], Tool]] = {
    "csegraph": CseGraph,
    "codegraph": CodeGraph,
    "codegraphcontext": CodeGraphContext,
    "graphify": Graphify,
}


# ---------------------------------------------------------------- scoring


def score(target: Target, answer: Answer, encoding: tiktoken.Encoding) -> dict[str, Any]:
    truth = set(target.callers)
    found = answer.callers
    hit = len(found & truth)
    definition_ok = (
        answer.path == target.path
        and answer.line is not None
        and abs(int(answer.line) - target.line) <= 2
    )
    return {
        "name": target.name,
        "definition_ok": definition_ok,
        "definition": [answer.path, answer.line],
        "recall": hit / len(truth),
        "precision": hit / len(found) if found else None,
        "found": len(found),
        "expected": len(truth),
        "seconds": round(answer.seconds, 3),
        "tokens": len(encoding.encode(answer.raw)),
    }


def summarize(queries: list[dict[str, Any]]) -> dict[str, Any]:
    answered = [q["precision"] for q in queries if q["precision"] is not None]
    f1 = []
    for q in queries:
        precision, recall = q["precision"] or 0.0, q["recall"]
        f1.append(0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall))
    return {
        "queries": len(queries),
        "definition_rate": round(sum(q["definition_ok"] for q in queries) / len(queries), 3),
        "caller_recall": round(statistics.mean(q["recall"] for q in queries), 3),
        "caller_precision": round(statistics.mean(answered), 3) if answered else None,
        "caller_f1": round(statistics.mean(f1), 3),
        "query_p50_s": round(statistics.median(q["seconds"] for q in queries), 3),
        "tokens_mean": round(statistics.mean(q["tokens"] for q in queries), 1),
    }


# ---------------------------------------------------------------- main


def _fresh_copy(source: Path, destination: Path) -> int:
    # shutil.copy (not copy2) gives fresh timestamps, so OS temp cleaners keep the files.
    shutil.copytree(
        source,
        destination,
        symlinks=True,
        copy_function=shutil.copy,
        ignore=shutil.ignore_patterns(".csegraph", ".codegraph", "graphify-out"),
    )
    return sum(1 for path in destination.rglob("*.py") if ".git" not in path.parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--csegraph", default=str(Path(sys.executable).with_name("csegraph")))
    parser.add_argument("--codegraph")
    parser.add_argument("--codegraphcontext")
    parser.add_argument("--graphify")
    parser.add_argument("--repos", nargs="*", default=list(DEFAULT_REPOS))
    parser.add_argument("--per-repo", type=int, default=30)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args(argv)

    repos = [REPO_ROOT / rel for rel in args.repos]
    for repo in repos:
        _validate_benchmark_source(repo)
        if not repo.is_dir():
            raise SystemExit(f"missing {repo}; run tools/bootstrap_benchmark_sandbox.py first")
    encoding = tiktoken.get_encoding("o200k_base")
    with tempfile.TemporaryDirectory(prefix="competitor_lookup_") as tmp:
        work = Path(tmp)
        home = work / "home"
        home.mkdir()
        runner = Runner(
            {
                "HOME": str(home),
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "LANG": "en_US.UTF-8",
                "COLUMNS": "100000",
                "CODEGRAPH_TELEMETRY": "0",
                "DO_NOT_TRACK": "1",
            }
        )
        tools = [
            TOOLS[key](getattr(args, key), runner)
            for key in TOOLS
            if getattr(args, key) and Path(getattr(args, key)).exists()
        ]
        if not tools:
            raise SystemExit("no tool executables found")
        report: dict[str, Any] = {
            "schema_version": "csegraph-competitor-lookup-v1",
            "tools": {tool.key: tool.version() for tool in tools},
            "per_repo": args.per_repo,
            "repos": {},
            "summary": {},
        }
        per_tool: dict[str, list[dict[str, Any]]] = {tool.key: [] for tool in tools}
        for repo in repos:
            truth_copy = work / "truth" / repo.name
            _fresh_copy(repo, truth_copy)
            targets, files = ground_truth(truth_copy, args.per_repo)
            entry: dict[str, Any] = {"python_files": files, "targets": len(targets), "tools": {}}
            for tool in tools:
                copy = work / tool.key / repo.name
                seen = _fresh_copy(truth_copy, copy)
                rc, err, seconds, rss, size = tool.index(copy)
                queries = [
                    score(target, tool.query(copy, target.name), encoding) for target in targets
                ]
                per_tool[tool.key].extend(queries)
                entry["tools"][tool.key] = {
                    "python_files_at_index": seen,
                    "index_returncode": rc,
                    "index_error": err if rc else "",
                    "index_seconds": round(seconds, 2),
                    "index_peak_rss_mb": round(rss / 2**20, 1),
                    "index_mb": round(size / 2**20, 2),
                    "summary": summarize(queries) if queries else {},
                    "queries": queries,
                }
                print(
                    json.dumps(
                        {"repo": repo.name, "tool": tool.key, **entry["tools"][tool.key]["summary"]}
                    ),
                    flush=True,
                )
            report["repos"][repo.name] = entry
        for key, queries in per_tool.items():
            if queries:
                report["summary"][key] = {
                    **summarize(queries),
                    "index_seconds_total": round(
                        sum(
                            report["repos"][name]["tools"][key]["index_seconds"]
                            for name in report["repos"]
                        ),
                        2,
                    ),
                }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"summary": report["summary"], "report": str(args.output)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
