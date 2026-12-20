"""Competitor lookup: CseGraph against other code-graph tools on pinned sandbox repositories.

Ground truth comes from real parsers, never from a tool: Python's `ast` for Python and the
TypeScript compiler API for JavaScript and TypeScript. For each repository the benchmark
samples functions and methods whose name is defined exactly once, records the definition,
and records every file that calls that name. It also samples names defined more than once,
to see whether a tool reports the ambiguity or silently picks one definition.

Each tool indexes its own fresh copy of each repository with an isolated HOME and telemetry
disabled, then answers "where is NAME defined, and which files call it?" through its own CLI
by bare name. Measured per tool and repository: definition rate, caller recall and precision,
ambiguity handling, query latency percentiles, cold index time, peak memory, index size, and
(optionally) whether a second index of the same files gives identical answers.

Tools are optional; pass the executables you have installed:
  --csegraph PATH           csegraph console script (default: next to this Python)
  --codegraph PATH          colbymchenry/codegraph CLI
  --codegraphcontext PATH   CodeGraphContext `cgc` CLI
  --graphify PATH           Graphify `graphify` CLI (code-only extraction, no LLM)

JavaScript and TypeScript truth needs `node` and the `typescript` package on NODE_PATH.

Run: python -m tools.benchmarks.competitor_lookup --codegraph PATH --graphify PATH
Output: benchmark_results/competitor_lookup_v1.json
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import os
import re
import shutil
import signal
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
INDEX_TIMEOUT = 3600
QUERY_TIMEOUT = 180
JS_TRUTH_SCRIPT = Path(__file__).with_name("js_ground_truth.cjs")
JAVA_TRUTH_SOURCE = Path(__file__).with_name("java_ground_truth") / "JavaTruth.java"
GO_TRUTH_DIR = Path(__file__).with_name("go_ground_truth")
GO_TRUTH_BIN = GO_TRUTH_DIR / "bin" / "go_ground_truth"
RUST_TRUTH_DIR = Path(__file__).with_name("rust_ground_truth")
RUST_TRUTH_BIN = RUST_TRUTH_DIR / "target" / "release" / "rust_ground_truth"
JS_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")
_RUST_SKIP = re.compile(r"(^|/)(target|vendor)/")
_GO_SKIP = re.compile(r"(^|/)(vendor|testdata|node_modules)/")
_JAVA_SKIP = re.compile(r"(^|/)(target|build|vendor|\.git)/|(^|/)module-info\.java$")
_JS_SKIP = re.compile(
    r"(^|/)(node_modules|dist|build|vendor|coverage)/|\.d\.(ts|cts|mts)$|\.min\.js$"
)
# Names shared with built-in types or generic verbs: a call such as `x.get()` is usually
# not a call to the repository's single `get`, so these never become targets.
_COMMON_NAMES = (
    frozenset(name for kind in (dict, list, str, set, bytes, object) for name in dir(kind))
    | frozenset({"get", "run", "main", "read", "write", "close", "open", "send", "load", "save"})
    | frozenset(
        {
            "map",
            "filter",
            "forEach",
            "push",
            "pop",
            "then",
            "catch",
            "finally",
            "call",
            "apply",
            "bind",
            "slice",
            "splice",
            "join",
            "split",
            "replace",
            "test",
            "exec",
            "log",
            "emit",
            "once",
            "next",
            "resolve",
            "reject",
            "keys",
            "values",
            "entries",
            "assign",
            "create",
            "toString",
            "valueOf",
            "match",
            "trim",
            "concat",
            "includes",
            "some",
            "every",
            "reduce",
            "find",
            "sort",
            "reverse",
            "shift",
            "unshift",
            "parse",
            "stringify",
            "require",
            "describe",
            "expect",
            "it",
            "before",
            "after",
            "end",
        }
    )
)


@dataclass(frozen=True)
class Target:
    name: str
    qualified: str
    path: str
    line: int
    callers: tuple[str, ...]
    #: First line of the definition including decorators; a tool may report this or `line`.
    start_line: int = 0


@dataclass(frozen=True)
class GroundTruth:
    targets: list[Target]
    ambiguous: tuple[str, ...]
    files: int


@dataclass
class Answer:
    path: str | None
    line: int | None
    callers: set[str] = field(default_factory=set)
    raw: str = ""
    seconds: float = 0.0
    ambiguous: bool = False
    definitions: int = 0


# ---------------------------------------------------------------- statistics


def percentile(values: list[float], pct: float) -> float:
    """Linear-interpolated percentile; 0.0 for an empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct / 100.0
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def json_object(text: str) -> dict[str, Any] | None:
    """The JSON object embedded in text, ignoring surrounding noise such as `time` output."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def classify_ambiguity(answer: Answer) -> str:
    """For a name with several definitions: did the tool say so, pick one, or find nothing?"""
    if answer.ambiguous or answer.definitions > 1:
        return "reported"
    if answer.path is not None:
        return "silent"
    return "missing"


def same_answer(a: Answer, b: Answer) -> bool:
    return (a.path, a.line, a.callers, a.ambiguous) == (b.path, b.line, b.callers, b.ambiguous)


# ---------------------------------------------------------------- ground truth


def ground_truth(repo: Path, per_repo: int, language: str = "python") -> GroundTruth:
    """Sample uniquely named called functions, and names defined more than once."""
    if language == "python":
        defs, calls, files = _python_truth(repo)
    elif language == "rust":
        defs, calls, files = _rust_truth(repo)
    elif language == "java":
        defs, calls, files = _java_truth(repo)
    elif language == "go":
        defs, calls, files = _go_truth(repo)
    else:
        defs, calls, files = _javascript_truth(repo)
    return _select(defs, calls, per_repo, files)


def _select(
    defs: dict[str, list[tuple[Any, ...]]],
    calls: dict[str, set[str]],
    per_repo: int,
    files: int,
) -> GroundTruth:
    targets: list[Target] = []
    duplicated: list[str] = []
    for name, locations in sorted(defs.items()):
        if name.startswith("_") or len(name) < 4 or name in _COMMON_NAMES:
            continue
        functions = [loc for loc in locations if loc[2] == "function"]
        usable = [loc for loc in functions if not _is_test_path(loc[0])]
        if len(locations) == 1 and len(functions) == 1 and len(usable) == 1:
            rel, line, _, qualified, *rest = usable[0]
            callers = calls.get(name)
            if callers:
                start = rest[0] if rest else line
                targets.append(Target(name, qualified, rel, line, tuple(sorted(callers)), start))
        elif len(usable) >= 2:
            duplicated.append(name)
    step = max(1.0, len(targets) / per_repo)
    picked = [targets[int(i * step)] for i in range(min(per_repo, len(targets)))]
    cap = max(1, per_repo // 2)
    dup_step = max(1.0, len(duplicated) / cap)
    picked_dups = tuple(duplicated[int(i * dup_step)] for i in range(min(cap, len(duplicated))))
    return GroundTruth(picked, picked_dups, files)


def _is_test_path(rel: str) -> bool:
    top = rel.split("/")[0]
    name = Path(rel).name
    return "test" in top or name.startswith("test_") or ".test." in name or ".spec." in name


def _python_truth(
    repo: Path,
) -> tuple[dict[str, list[tuple[Any, ...]]], dict[str, set[str]], int]:
    listed = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.split()
    defs: dict[str, list[tuple[Any, ...]]] = {}
    calls: dict[str, set[str]] = {}
    for rel in listed:
        try:
            tree = ast.parse((repo / rel).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, FileNotFoundError, ValueError, RecursionError):
            continue
        _collect(tree, rel, defs, calls)
    return defs, calls, len(listed)


def java_truth_data(repo: Path) -> dict[str, Any]:
    """Run tools/benchmarks/java_ground_truth/JavaTruth.java over the repo's tracked files."""
    listed = [
        rel
        for rel in subprocess.run(
            ["git", "ls-files", "*.java"], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.split("\n")
        if rel and not _JAVA_SKIP.search(rel)
    ]
    proc = subprocess.run(
        ["java", "-Xmx6g", str(JAVA_TRUTH_SOURCE), str(repo)],
        input=json.dumps(listed),
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"java ground truth failed: {proc.stderr[-400:]}")
    data = json.loads(proc.stdout)
    data["listed"] = len(listed)
    return data


def go_truth_data(repo: Path) -> dict[str, Any]:
    """Run tools/benchmarks/go_ground_truth (go/packages and go/types) over the repo."""
    if not GO_TRUTH_BIN.is_file():
        subprocess.run(
            ["go", "build", "-o", str(GO_TRUTH_BIN), "."],
            cwd=GO_TRUTH_DIR,
            check=True,
            capture_output=True,
        )
    listed = [
        rel
        for rel in subprocess.run(
            ["git", "ls-files", "*.go"], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.split("\n")
        if rel and not _GO_SKIP.search(rel)
    ]
    proc = subprocess.run(
        [str(GO_TRUTH_BIN), str(repo)],
        input=json.dumps(listed),
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
        env={**os.environ, "GOFLAGS": "-mod=mod"},
    )
    if proc.returncode != 0:
        raise RuntimeError(f"go ground truth failed: {proc.stderr[-400:]}")
    data = json.loads(proc.stdout)
    data["listed"] = len(listed)
    return data


def _go_truth(
    repo: Path,
) -> tuple[dict[str, list[tuple[Any, ...]]], dict[str, set[str]], int]:
    """Ground truth from go/types (tools/benchmarks/go_ground_truth)."""
    data = go_truth_data(repo)
    defs = {name: [tuple(item) for item in items] for name, items in data["defs"].items()}
    calls = {name: set(paths) for name, paths in data["calls"].items()}
    return defs, calls, data["listed"]


def _java_truth(
    repo: Path,
) -> tuple[dict[str, list[tuple[Any, ...]]], dict[str, set[str]], int]:
    """Ground truth from javac (tools/benchmarks/java_ground_truth)."""
    data = java_truth_data(repo)
    defs = {name: [tuple(item) for item in items] for name, items in data["defs"].items()}
    calls = {name: set(paths) for name, paths in data["calls"].items()}
    return defs, calls, data["listed"]


def _rust_truth(
    repo: Path,
) -> tuple[dict[str, list[tuple[Any, ...]]], dict[str, set[str]], int]:
    """Ground truth from the `syn` parser (tools/benchmarks/rust_ground_truth)."""
    if not RUST_TRUTH_BIN.is_file():
        subprocess.run(
            ["cargo", "build", "--release", "--manifest-path", str(RUST_TRUTH_DIR / "Cargo.toml")],
            check=True,
            capture_output=True,
        )
    listed = [
        rel
        for rel in subprocess.run(
            ["git", "ls-files", "*.rs"], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.split("\n")
        if rel and not _RUST_SKIP.search(rel)
    ]
    proc = subprocess.run(
        [str(RUST_TRUTH_BIN), str(repo)],
        input=json.dumps(listed),
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"rust ground truth failed: {proc.stderr[-300:]}")
    data = json.loads(proc.stdout)
    defs = {name: [tuple(item) for item in items] for name, items in data["defs"].items()}
    calls = {name: set(paths) for name, paths in data["calls"].items()}
    return defs, calls, len(listed)


def _javascript_truth(
    repo: Path,
) -> tuple[dict[str, list[tuple[Any, ...]]], dict[str, set[str]], int]:
    patterns = [f"*{suffix}" for suffix in JS_SUFFIXES]
    listed = [
        rel
        for rel in subprocess.run(
            ["git", "ls-files", *patterns], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.split("\n")
        if rel and not _JS_SKIP.search(rel)
    ]
    proc = subprocess.run(
        ["node", str(JS_TRUTH_SCRIPT), str(repo)],
        input=json.dumps(listed),
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"js ground truth failed: {proc.stderr[-300:]}")
    data = json.loads(proc.stdout)
    defs = {name: [tuple(item) for item in items] for name, items in data["defs"].items()}
    calls = {name: set(paths) for name, paths in data["calls"].items()}
    return defs, calls, len(listed)  # type: ignore[return-value]


def _collect(
    tree: ast.AST,
    rel: str,
    defs: dict[str, list[tuple[Any, ...]]],
    calls: dict[str, set[str]],
) -> None:
    stack: list[str] = []
    classes: list[str] = []

    class Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            in_class = bool(classes) and bool(stack) and stack[-1] == classes[-1]
            qualified = f"{classes[-1]}.{node.name}" if in_class else node.name
            start = min([d.lineno for d in node.decorator_list], default=node.lineno)
            defs.setdefault(node.name, []).append((rel, node.lineno, "function", qualified, start))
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
    #: Kill a command whose process group exceeds this resident memory. A tool that
    #: allocates without bound would otherwise swap the whole machine and ruin every
    #: later timing. The kill returns code 137.
    memory_cap_mb: int = 9000

    def run(self, argv: list[str], cwd: Path, timeout: int) -> tuple[int, str, str, float, int]:
        """Run argv; return code, stdout, stderr, seconds, and peak RSS bytes (0 if unknown).

        A timeout returns code 124 and a memory-cap kill returns 137; both kill the process
        group.

        Peak RSS is the larger of the process group's summed resident memory, sampled every
        0.25 s, and `time`'s figure. `time` reports only the largest single process, so for a
        tool that works in subprocesses (Graphify starts one per CPU) it understated the total
        by half or more.
        """
        timer = _time_prefix()
        start = time.perf_counter()
        proc = subprocess.Popen(
            [*timer, *argv],
            cwd=cwd,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        note = ""
        code: int | None = None
        out = err = ""
        group_peak_mb = 0.0
        while code is None:
            try:
                out, err = proc.communicate(timeout=0.25)
                code = proc.returncode
            except subprocess.TimeoutExpired:
                group_mb = _group_rss_mb(proc.pid)
                group_peak_mb = max(group_peak_mb, group_mb)
                if time.perf_counter() - start > timeout:
                    note, code = "timeout", 124
                elif group_mb > self.memory_cap_mb:
                    note, code = f"memory cap {self.memory_cap_mb} MB exceeded", 137
                if code is not None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    out, err = proc.communicate()
        seconds = time.perf_counter() - start
        if note:
            err = f"{err}\nkilled: {note}"
        return code, out, err, seconds, max(_peak_rss(err), int(group_peak_mb * 2**20))


def _group_rss_mb(pgid: int) -> float:
    """Resident memory, in MB, of every process in a process group."""
    try:
        listing = subprocess.run(
            ["ps", "-axo", "pgid=,rss="], capture_output=True, text=True, check=False
        ).stdout
    except OSError:
        return 0.0
    total = 0
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == str(pgid):
            total += int(parts[1])
    return total / 1024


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


def dir_bytes(path: Path) -> int:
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
    #: Tools whose every call costs seconds of startup answer many names in one call.
    batched = False

    def __init__(self, binary: str, runner: Runner) -> None:
        self.binary = binary
        self.runner = runner

    def version(self) -> str:
        raise NotImplementedError

    def index(self, repo: Path) -> tuple[int, str, float, int, int]:
        """Index repo; return code, stderr tail, seconds, peak RSS, index bytes."""
        raise NotImplementedError

    def refresh(self, repo: Path) -> tuple[int, str, float, int]:
        """Update the index after files changed; return code, stderr tail, seconds, peak RSS."""
        raise NotImplementedError

    def query(self, repo: Path, name: str) -> Answer:
        raise NotImplementedError

    def query_many(self, repo: Path, names: list[str]) -> dict[str, Answer]:
        return {name: self.query(repo, name) for name in names}

    def cleanup(self) -> None:
        return None

    def _timed(self, argv: list[str], repo: Path) -> tuple[int, str, str, float]:
        rc, out, err, seconds, _ = self.runner.run(argv, repo, QUERY_TIMEOUT)
        return rc, out, err, seconds


class CseGraph(Tool):
    key = "csegraph"

    def version(self) -> str:
        python = Path(self.binary).with_name("python")
        return _version(
            [str(python), "-c", "import csegraph; print(csegraph.__version__)"], self.runner
        )

    def index(self, repo: Path) -> tuple[int, str, float, int, int]:
        rc, _, err, seconds, rss = self.runner.run([self.binary, "index", "."], repo, INDEX_TIMEOUT)
        return rc, err[-400:], seconds, rss, dir_bytes(repo / ".csegraph")

    def refresh(self, repo: Path) -> tuple[int, str, float, int]:
        rc, _, err, seconds, rss = self.runner.run(
            [self.binary, "refresh", "."], repo, INDEX_TIMEOUT
        )
        return rc, err[-400:], seconds, rss

    def query(self, repo: Path, name: str) -> Answer:
        _, out, err, seconds = self._timed([self.binary, "graph", name, "--json"], repo)
        # Results arrive on stdout; errors, including "ambiguous", arrive as JSON on stderr.
        data = json_object(out) or json_object(err)
        if data is None:
            return Answer(None, None, raw=out + err, seconds=seconds)
        if "target" not in data:
            ambiguous = "ambiguous" in str(data.get("error", ""))
            return Answer(
                None,
                None,
                raw=out + err,
                seconds=seconds,
                ambiguous=ambiguous,
                definitions=2 * ambiguous,
            )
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
        return Answer(target.get("path"), line, callers, out, seconds, definitions=1)


class CodeGraph(Tool):
    key = "codegraph"

    def version(self) -> str:
        return _version([self.binary, "version"], self.runner)

    def index(self, repo: Path) -> tuple[int, str, float, int, int]:
        rc, _, err, seconds, rss = self.runner.run(
            [self.binary, "init", ".", "--local-only"], repo, INDEX_TIMEOUT
        )
        return rc, err[-400:], seconds, rss, dir_bytes(repo / ".codegraph")

    def refresh(self, repo: Path) -> tuple[int, str, float, int]:
        rc, _, err, seconds, rss = self.runner.run([self.binary, "sync", "."], repo, INDEX_TIMEOUT)
        return rc, err[-400:], seconds, rss

    def query(self, repo: Path, name: str) -> Answer:
        _, out, err, seconds = self._timed(
            [self.binary, "callers", name, "--json", "--limit", "1000"], repo
        )
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return Answer(None, None, raw=out + err, seconds=seconds)
        definitions = data.get("definitions") or []
        if len(definitions) != 1:
            return Answer(
                None,
                None,
                raw=out,
                seconds=seconds,
                ambiguous=bool(data.get("ambiguous")) or len(definitions) > 1,
                definitions=len(definitions),
            )
        definition = definitions[0]["definition"]
        callers = {
            caller["filePath"]
            for caller in definitions[0].get("callers", [])
            if "calls" in caller.get("relationships", [])
        }
        return Answer(
            definition.get("filePath"),
            definition.get("startLine"),
            callers,
            out,
            seconds,
            definitions=1,
        )


class CodeGraphContext(Tool):
    key = "codegraphcontext"
    batched = True

    def version(self) -> str:
        return _version([self.binary, "--version"], self.runner)

    def index(self, repo: Path) -> tuple[int, str, float, int, int]:
        home = Path(self.runner.env["HOME"])
        before = dir_bytes(home)
        rc, _, err, seconds, rss = self.runner.run([self.binary, "index", "."], repo, INDEX_TIMEOUT)
        return rc, err[-400:], seconds, rss, max(0, dir_bytes(home) - before)

    def refresh(self, repo: Path) -> tuple[int, str, float, int]:
        rc, _, err, seconds, rss = self.runner.run(
            [self.binary, "update", "."], repo, INDEX_TIMEOUT
        )
        return rc, err[-400:], seconds, rss

    def cleanup(self) -> None:
        subprocess.run(["pkill", "-f", "codegraphcontext.core.falkor_worker"], check=False)

    def _rows(self, repo: Path, cypher: str) -> tuple[list[dict[str, Any]], str, float]:
        _, out, err, seconds = self._timed([self.binary, "query", cypher], repo)
        start = out.find("[")
        try:
            rows = json.loads(out[start:]) if start >= 0 else []
        except json.JSONDecodeError:
            rows = []
        return rows, out + err, seconds

    def query_many(self, repo: Path, names: list[str]) -> dict[str, Answer]:
        root = str(repo.resolve())
        safe = [name for name in names if re.fullmatch(r"[A-Za-z_$][\w$]*", name)]
        answers = {name: Answer(None, None) for name in names}
        for offset in range(0, len(safe), 150):
            chunk = safe[offset : offset + 150]
            listed = ", ".join(f"'{name}'" for name in chunk)
            cypher = (
                f"MATCH (f:Function) WHERE f.name IN [{listed}] "
                f"AND f.path STARTS WITH '{root}/' "
                "OPTIONAL MATCH (c)-[:CALLS]->(f) "
                "RETURN f.name AS n, f.path AS p, f.line_number AS l, "
                "collect(DISTINCT c.path) AS callers"
            )
            rows, raw, seconds = self._rows(repo, cypher)
            grouped: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                grouped.setdefault(str(row.get("n")), []).append(row)
            each = seconds / max(1, len(chunk))
            for name in chunk:
                found = grouped.get(name, [])
                text = json.dumps(found)
                if len(found) == 1:
                    row = found[0]
                    callers = {
                        os.path.relpath(path, root) for path in (row.get("callers") or []) if path
                    }
                    answers[name] = Answer(
                        os.path.relpath(row["p"], root),
                        row["l"],
                        callers,
                        text,
                        each,
                        definitions=1,
                    )
                else:
                    answers[name] = Answer(
                        None,
                        None,
                        raw=text,
                        seconds=each,
                        ambiguous=len(found) > 1,
                        definitions=len(found),
                    )
        return answers

    def query(self, repo: Path, name: str) -> Answer:
        return self.query_many(repo, [name])[name]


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
        return rc, err[-400:], seconds, rss, dir_bytes(repo / "graphify-out")

    def refresh(self, repo: Path) -> tuple[int, str, float, int]:
        rc, _, err, seconds, rss = self.runner.run(
            [self.binary, "update", ".", "--no-cluster"], repo, INDEX_TIMEOUT
        )
        return rc, err[-400:], seconds, rss

    def query(self, repo: Path, name: str) -> Answer:
        rc, out, err, seconds, _ = self.runner.run(
            [self.binary, "explain", name, "--all"], repo, QUERY_TIMEOUT
        )
        if rc == 3:
            return Answer(None, None, raw=out + err, seconds=seconds, ambiguous=True, definitions=2)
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
    return Answer(source.group(1), int(source.group(2)), callers, text, seconds, definitions=1)


TOOLS: dict[str, Callable[[str, Runner], Tool]] = {
    "csegraph": CseGraph,
    "codegraph": CodeGraph,
    "codegraphcontext": CodeGraphContext,
    "graphify": Graphify,
}


# ---------------------------------------------------------------- scoring


def get_token_encoder(name: str = "o200k_base") -> Any | None:
    try:
        return tiktoken.get_encoding(name)
    except Exception:
        return None


def count_tokens(text: str, encoding: Any | None = None) -> int:
    if encoding is not None:
        return len(encoding.encode(text))
    return max(1, math.ceil(len(text) / 3))


def score(
    target: Target,
    answer: Answer,
    encoding: Any | None,
    *,
    baseline_tokens: int | None = None,
) -> dict[str, Any]:
    truth = set(target.callers)
    found = answer.callers
    hit = len(found & truth)
    first = (target.start_line or target.line) - 2
    definition_ok = (
        answer.path == target.path
        and answer.line is not None
        and first <= int(answer.line) <= target.line + 2
    )
    tokens = count_tokens(answer.raw, encoding)
    row: dict[str, Any] = {
        "name": target.name,
        "definition_ok": definition_ok,
        "definition": [answer.path, answer.line],
        "recall": hit / len(truth),
        "precision": hit / len(found) if found else None,
        "found": len(found),
        "expected": len(truth),
        "seconds": round(answer.seconds, 3),
        "tokens": tokens,
    }
    if baseline_tokens is not None and baseline_tokens > 0:
        row["baseline_tokens"] = baseline_tokens
        row["compression_ratio"] = round(baseline_tokens / max(1, tokens), 2)
    return row


def summarize(
    queries: list[dict[str, Any]], latencies: list[float] | None = None
) -> dict[str, Any]:
    answered = [q["precision"] for q in queries if q["precision"] is not None]
    f1 = []
    for q in queries:
        precision, recall = q["precision"] or 0.0, q["recall"]
        f1.append(0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall))
    seconds = latencies if latencies else [q["seconds"] for q in queries]
    correct_defs = sum(1 for q in queries if q["definition_ok"])
    total_tokens = sum(q["tokens"] for q in queries)
    ratios = [q["compression_ratio"] for q in queries if q.get("compression_ratio") is not None]
    summary: dict[str, Any] = {
        "queries": len(queries),
        "definition_rate": round(sum(q["definition_ok"] for q in queries) / len(queries), 3),
        "caller_recall": round(statistics.mean(q["recall"] for q in queries), 3),
        "caller_precision": round(statistics.mean(answered), 3) if answered else None,
        "caller_f1": round(statistics.mean(f1), 3),
        "query_p50_s": round(percentile(seconds, 50), 3),
        "query_p95_s": round(percentile(seconds, 95), 3),
        "query_p99_s": round(percentile(seconds, 99), 3),
        "tokens_mean": round(statistics.mean(q["tokens"] for q in queries), 1),
        "tokens_per_correct": round(total_tokens / correct_defs, 1) if correct_defs else None,
    }
    if ratios:
        summary["compression_ratio_mean"] = round(statistics.mean(ratios), 2)
    return summary


def ambiguity_summary(outcomes: list[str]) -> dict[str, Any]:
    total = len(outcomes)
    counts = {kind: outcomes.count(kind) for kind in ("reported", "silent", "missing")}
    return {
        "names": total,
        **counts,
        "reported_rate": round(counts["reported"] / total, 3) if total else None,
        "silent_rate": round(counts["silent"] / total, 3) if total else None,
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
    return sum(1 for path in destination.rglob("*") if path.is_file() and ".git" not in path.parts)


def _answers(tool: Tool, repo: Path, names: list[str]) -> dict[str, Answer]:
    return tool.query_many(repo, names) if tool.batched else {n: tool.query(repo, n) for n in names}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--csegraph", default=str(Path(sys.executable).with_name("csegraph")))
    parser.add_argument("--codegraph")
    parser.add_argument("--codegraphcontext")
    parser.add_argument("--graphify")
    parser.add_argument("--repos", nargs="*", default=list(DEFAULT_REPOS), help="Python repos")
    parser.add_argument("--js-repos", nargs="*", default=[], help="JavaScript/TypeScript repos")
    parser.add_argument("--rust-repos", nargs="*", default=[], help="Rust repos")
    parser.add_argument("--java-repos", nargs="*", default=[], help="Java repos")
    parser.add_argument("--go-repos", nargs="*", default=[], help="Go repos")
    parser.add_argument("--per-repo", type=int, default=30)
    parser.add_argument(
        "--determinism", action="store_true", help="index a second copy and compare every answer"
    )
    parser.add_argument(
        "--determinism-max-files",
        type=int,
        default=1200,
        help="skip the determinism pass on repositories with more source files",
    )
    parser.add_argument(
        "--cgc-max-files",
        type=int,
        default=1600,
        help="skip CodeGraphContext above this many source files (memory use grows quickly)",
    )
    parser.add_argument("--latency-samples", type=int, default=8)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args(argv)

    plan = (
        [(rel, "python") for rel in args.repos]
        + [(rel, "js") for rel in args.js_repos]
        + [(rel, "rust") for rel in args.rust_repos]
        + [(rel, "java") for rel in args.java_repos]
        + [(rel, "go") for rel in args.go_repos]
    )
    for rel, _ in plan:
        _validate_benchmark_source(REPO_ROOT / rel)
        if not (REPO_ROOT / rel).is_dir():
            raise SystemExit(f"missing {rel}; run tools/bootstrap_benchmark_sandbox.py first")
    encoding = get_token_encoder("o200k_base")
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
            "schema_version": "csegraph-competitor-lookup-v2",
            "tools": {tool.key: tool.version() for tool in tools},
            "per_repo": args.per_repo,
            "repos": {},
            "summary": {},
        }
        per_tool: dict[str, list[dict[str, Any]]] = {tool.key: [] for tool in tools}
        per_tool_latency: dict[str, list[float]] = {tool.key: [] for tool in tools}
        per_tool_amb: dict[str, list[str]] = {tool.key: [] for tool in tools}
        per_tool_det: dict[str, list[bool]] = {tool.key: [] for tool in tools}
        for rel, language in plan:
            repo = REPO_ROOT / rel
            truth_copy = work / "truth" / repo.name
            _fresh_copy(repo, truth_copy)
            truth = ground_truth(truth_copy, args.per_repo, language)
            names = [target.name for target in truth.targets]
            commit = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True
            ).stdout.strip()
            entry: dict[str, Any] = {
                "language": language,
                "commit": commit,
                "source_files": truth.files,
                "targets": len(truth.targets),
                "ambiguous_names": len(truth.ambiguous),
                "tools": {},
            }
            for tool in tools:
                if tool.key == "codegraphcontext" and truth.files > args.cgc_max_files:
                    entry["tools"][tool.key] = {
                        "skipped": f"{truth.files} source files exceeds --cgc-max-files "
                        f"{args.cgc_max_files}"
                    }
                    print(
                        json.dumps({"repo": repo.name, "tool": tool.key, "skipped": True}),
                        flush=True,
                    )
                    continue
                copy = work / tool.key / repo.name
                seen = _fresh_copy(truth_copy, copy)
                rc, err, seconds, rss, size = tool.index(copy)
                result: dict[str, Any] = {
                    "files_at_index": seen,
                    "index_returncode": rc,
                    "index_error": err if rc else "",
                    "index_seconds": round(seconds, 2),
                    "index_peak_rss_mb": round(rss / 2**20, 1),
                    "index_mb": round(size / 2**20, 2),
                }
                if rc != 0:
                    entry["tools"][tool.key] = result
                    tool.cleanup()
                    print(
                        json.dumps({"repo": repo.name, "tool": tool.key, "index_failed": rc}),
                        flush=True,
                    )
                    continue
                answers = _answers(tool, copy, names)
                queries = [score(t, answers[t.name], encoding) for t in truth.targets]
                sample = (
                    [tool.query(copy, name).seconds for name in names[: args.latency_samples]]
                    if tool.batched
                    else []
                )
                amb_answers = _answers(tool, copy, list(truth.ambiguous))
                outcomes = [classify_ambiguity(amb_answers[name]) for name in truth.ambiguous]
                per_tool[tool.key].extend(queries)
                per_tool_latency[tool.key].extend(sample or [q["seconds"] for q in queries])
                per_tool_amb[tool.key].extend(outcomes)
                result["summary"] = summarize(queries, sample or None) if queries else {}
                result["ambiguity"] = ambiguity_summary(outcomes)
                result["queries"] = queries
                if args.determinism and truth.files <= args.determinism_max_files:
                    again = work / f"{tool.key}-again" / repo.name
                    _fresh_copy(truth_copy, again)
                    rc2, _, _, _, _ = tool.index(again)
                    second = _answers(tool, again, names) if rc2 == 0 else {}
                    same = [
                        name in second and same_answer(answers[name], second[name])
                        for name in names
                    ]
                    result["determinism"] = {
                        "compared": len(same),
                        "identical_rate": round(sum(same) / len(same), 3) if same else None,
                    }
                    per_tool_det[tool.key].extend(same)
                    shutil.rmtree(again, ignore_errors=True)
                tool.cleanup()
                shutil.rmtree(copy, ignore_errors=True)
                entry["tools"][tool.key] = result
                print(
                    json.dumps({"repo": repo.name, "tool": tool.key, **result.get("summary", {})}),
                    flush=True,
                )
            report["repos"][repo.name] = entry
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        for key, queries in per_tool.items():
            if not queries:
                continue
            indexed = [
                report["repos"][name]["tools"][key]
                for name in report["repos"]
                if "index_seconds" in report["repos"][name]["tools"].get(key, {})
            ]
            report["summary"][key] = {
                **summarize(queries, per_tool_latency[key] or None),
                "ambiguity": ambiguity_summary(per_tool_amb[key]),
                "index_seconds_total": round(sum(r["index_seconds"] for r in indexed), 2),
                "index_peak_rss_mb_max": max((r["index_peak_rss_mb"] for r in indexed), default=0),
                "determinism_identical_rate": (
                    round(sum(per_tool_det[key]) / len(per_tool_det[key]), 3)
                    if per_tool_det[key]
                    else None
                ),
                "determinism_compared": len(per_tool_det[key]),
            }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"summary": report["summary"], "report": str(args.output)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
