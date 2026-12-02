"""Lookup v1: pinned checks for target lookup, cross-file relations, ambiguity, and refresh.

Expectations are hand-derived from benchmarks/fixtures/adaptive_pr source.
Tool output never defines an expectation. Each run works in a fresh temp copy.
Run: python tools/benchmarks/lookup_v1.py --csegraph PATH --native PATH
"""

from __future__ import annotations

import argparse
import functools
import json
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tiktoken

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "benchmarks" / "fixtures" / "adaptive_pr"
OUT = REPO_ROOT / "benchmark_results" / "lookup_v1.json"

SERVICE = "src/service.py"
CALLEES = {"src/math_ops.py", "src/models.py", "src/repository.py"}
CALLERS = {"src/user_handlers.py", "tests/test_service.py"}
SYMBOL_PATH = ["create_user", "save_user"]
FILE_PATH = ["src/user_handlers.py", "src/service.py", "src/repository.py"]


@dataclass
class Result:
    system: str
    check: str
    passed: bool
    detail: str


def _json(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


@functools.lru_cache(maxsize=1)
def _encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding("o200k_base")


def count_tokens(text: str) -> int:
    """Tokens an agent would receive for this response (o200k_base, as csegraph budgets use)."""
    return len(_encoding().encode(text))


class System:
    name = ""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.timings: dict[str, float] = {}
        self.query_tokens = 0

    def _run(self, op: str, argv: list[str], repeats: int = 1) -> tuple[str, str, float]:
        times: list[float] = []
        stdout = stderr = ""
        for _ in range(repeats):
            start = time.perf_counter()
            proc = subprocess.run(argv, cwd=self.repo, capture_output=True, text=True, check=False)
            times.append(time.perf_counter() - start)
            stdout, stderr = proc.stdout, proc.stderr
        median = statistics.median(times)
        self.timings[op] = median
        if op not in ("index", "refresh"):
            self.query_tokens += count_tokens(stdout + stderr)
        return stdout, stderr, median

    def _measure_rss(self, op: str, argv: list[str]) -> int | None:
        _, stderr, _ = self._run(op, ["/usr/bin/time", "-l", *argv])
        match = re.search(r"(\d+)\s+maximum resident set size", stderr)
        return int(match.group(1)) if match else None

    def index(self) -> int | None:
        return self._measure_rss("index", self.index_argv())

    def refresh(self) -> int | None:
        return self._measure_rss("refresh", self.refresh_argv())

    # Subclasses supply command lines and parsers.
    def index_argv(self) -> list[str]:
        raise NotImplementedError

    def refresh_argv(self) -> list[str]:
        raise NotImplementedError

    def target_file(self, symbol: str) -> str | None:
        raise NotImplementedError

    def callees(self, symbol: str) -> set[str] | None:
        raise NotImplementedError

    def callers(self, symbol: str) -> set[str] | None:
        raise NotImplementedError

    def path(self, source: str, target: str) -> tuple[list[str] | None, str]:
        raise NotImplementedError


class GraphLookup(System):
    """Symbol lookups through the `graph` command (same JSON schema for both systems)."""

    def __init__(self, repo: Path, binary: str) -> None:
        super().__init__(repo)
        self.binary = binary

    def index_argv(self) -> list[str]:
        return [self.binary, "index", "."]

    def refresh_argv(self) -> list[str]:
        return [self.binary, "refresh", "."]

    def _graph(self, symbol: str) -> tuple[dict[str, Any] | None, dict[str, str]]:
        stdout, _, _ = self._run("graph", [self.binary, "graph", symbol, "--json"], repeats=3)
        data = _json(stdout)
        if data is None or "target" not in data:
            return None, {}
        paths = {node["id"]: node["path"] for node in data.get("nodes", [])}
        return data, paths

    def target_file(self, symbol: str) -> str | None:
        data, paths = self._graph(symbol)
        return paths.get(data["target"]) if data else None

    def callees(self, symbol: str) -> set[str] | None:
        data, paths = self._graph(symbol)
        if data is None:
            return None
        return {
            paths[e["target"]]
            for e in data["edges"]
            if e["relation"] == "calls" and e["source"] == data["target"]
        }

    def callers(self, symbol: str) -> set[str] | None:
        data, paths = self._graph(symbol)
        if data is None:
            return None
        found = {
            paths[e["source"]]
            for e in data["edges"]
            if e["relation"] == "calls" and e["target"] == data["target"]
        }
        found |= {
            paths[e["target"]]
            for e in data["edges"]
            if e["relation"] == "tested_by" and e["source"] == data["target"]
        }
        return found


class Python(GraphLookup):
    name = "python"

    def path(self, source: str, target: str) -> tuple[list[str] | None, str]:
        stdout, stderr, _ = self._run(
            "path", [self.binary, "path", source, target, "--json"], repeats=3
        )
        data = _json(stdout)
        raw = stdout + stderr
        if data is None or not data.get("found"):
            return None, raw
        labels = [
            node["path"] if node["kind"] == "file" else node["name"] for node in data["nodes"]
        ]
        return labels, raw


class Native(GraphLookup):
    name = "native"

    def path(self, source: str, target: str) -> tuple[list[str] | None, str]:
        stdout, stderr, _ = self._run(
            "path", [self.binary, "path", source, target, "--repo", "."], repeats=3
        )
        data = _json(stdout)
        raw = stdout + stderr
        if data is None or not data.get("found"):
            return None, raw
        labels = [
            node["path"] if node["kind"] == "file" else node["name"] for node in data["nodes"]
        ]
        return labels, raw


def _check(results: list[Result], system: str, check: str, passed: bool, detail: str) -> None:
    results.append(Result(system, check, passed, detail))


def _diff(got: set[str] | None, want: set[str]) -> str:
    if got is None:
        return "no result"
    return f"missing={sorted(want - got)} extra={sorted(got - want)}"


def _copy_fixture(workdir: Path) -> Path:
    repo = workdir / "repo"
    shutil.copytree(FIXTURE, repo)
    git = ["git", "-c", "user.email=bench@example.invalid", "-c", "user.name=bench"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "add", "-A"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "fixture"], cwd=repo, check=True)
    return repo


def _mutate_rename(repo: Path) -> None:
    edits = {
        "src/repository.py": [("def save_user(", "def persist_user(")],
        "src/service.py": [
            ("import save_user", "import persist_user"),
            ("return save_user(user)", "return persist_user(user)"),
        ],
    }
    for rel, pairs in edits.items():
        path = repo / rel
        text = path.read_text()
        for old, new in pairs:
            if text.count(old) != 1:
                raise RuntimeError(f"expected one {old!r} in {rel}")
            text = text.replace(old, new)
        path.write_text(text)


def run_system(system: System, workdir: Path, rss: dict[str, int | None]) -> list[Result]:
    results: list[Result] = []
    n = system.name
    rss["index"] = system.index()
    got = system.target_file("create_user")
    _check(results, n, "target_create_user", got == SERVICE, f"got={got}")
    _check(
        results,
        n,
        "callees_create_user",
        (c := system.callees("create_user")) == CALLEES,
        _diff(c, CALLEES),
    )
    _check(
        results,
        n,
        "callers_create_user",
        (c := system.callers("create_user")) == CALLERS,
        _diff(c, CALLERS),
    )
    p, _ = system.path("create_user", "save_user")
    _check(results, n, "symbol_path_create_to_save", p == SYMBOL_PATH, f"got={p}")
    p, _ = system.path("src/user_handlers.py", "src/repository.py")
    _check(results, n, "file_path_handlers_to_repository", p == FILE_PATH, f"got={p}")
    _, raw = system.path("handle", "save_user")
    _check(
        results,
        n,
        "ambiguous_name_reported",
        "ambiguous" in raw.lower(),
        f"raw={raw.strip()[:160]!r}",
    )

    _mutate_rename(system.repo)
    rss["refresh"] = system.refresh()
    got = system.target_file("persist_user")
    _check(results, n, "refresh_new_name_found", got == "src/repository.py", f"got={got}")
    got = system.target_file("save_user")
    _check(results, n, "refresh_old_name_gone", got is None, f"got={got}")
    c = system.callees("create_user")
    _check(results, n, "refresh_callees_intact", c == CALLEES, _diff(c, CALLEES))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--csegraph", required=True, help="Python csegraph console script")
    parser.add_argument("--native", required=True, help="csegraph-native binary")
    args = parser.parse_args(argv)

    all_results: list[Result] = []
    report: dict[str, Any] = {"fixture": FIXTURE.relative_to(REPO_ROOT).as_posix(), "systems": {}}
    for cls, binary in ((Python, args.csegraph), (Native, args.native)):
        with tempfile.TemporaryDirectory(prefix="lookup_v1_") as tmp:
            repo = _copy_fixture(Path(tmp))
            system = cls(repo, binary)
            rss: dict[str, int | None] = {}
            results = run_system(system, Path(tmp), rss)
            all_results.extend(results)
            report["systems"][system.name] = {
                "checks": [r.__dict__ for r in results],
                "passed": sum(r.passed for r in results),
                "total": len(results),
                "max_rss_bytes": rss,
                "median_seconds": system.timings,
                "query_tokens": system.query_tokens,
                "tokens_per_passed_check": round(
                    system.query_tokens / max(1, sum(r.passed for r in results)), 1
                ),
            }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2) + "\n")
    for r in all_results:
        print(f"{'PASS' if r.passed else 'FAIL'} {r.system:7} {r.check:34} {r.detail}")
    for name, data in report["systems"].items():
        print(f"{name}: {data['passed']}/{data['total']} passed; rss={data['max_rss_bytes']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
