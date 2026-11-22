"""Lookup sandbox v1: definition lookup on pinned sandbox repositories.

Expectations come from the sandbox corpus (tools/benchmarks/sandbox_corpus.py),
built from direct source inspection. Each repository is copied to a temp dir
per system, so the sandbox clones are never indexed in place.
Run: python tools/benchmarks/lookup_sandbox_v1.py --csegraph PATH --native PATH
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from tools.benchmarks.lookup_v1 import count_tokens
from tools.benchmarks.sandbox_corpus import build_sandbox_corpus

LAST_RESPONSE = ""

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT = REPO_ROOT / "benchmark_results" / "lookup_sandbox_v1.json"
INDEX_TIMEOUT = 1800
QUERY_TIMEOUT = 120


def _run(argv: list[str], cwd: Path, timeout: int) -> tuple[int | None, str, str, float]:
    start = time.perf_counter()
    try:
        proc = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        return None, "", "timeout", time.perf_counter() - start
    global LAST_RESPONSE
    LAST_RESPONSE = proc.stdout + proc.stderr
    return proc.returncode, proc.stdout, proc.stderr, time.perf_counter() - start


def _rss(stderr: str) -> int | None:
    for line in stderr.splitlines():
        parts = line.split()
        if (
            len(parts) >= 2
            and parts[-2:] == ["maximum", "resident"]
            or "maximum resident set size" in line
        ):
            digits = [p for p in parts if p.isdigit()]
            if digits:
                return int(digits[0])
    return None


def _json(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


class Python:
    name = "python"

    def __init__(self, binary: str) -> None:
        self.binary = binary

    def index(self, repo: Path) -> tuple[bool, float, int | None, str]:
        code, _, err, seconds = _run(
            ["/usr/bin/time", "-l", self.binary, "index", "."], repo, INDEX_TIMEOUT
        )
        return code == 0, seconds, _rss(err), err[-300:]

    def lookup(self, repo: Path, name: str) -> tuple[str, str | None, float]:
        code, out, err, seconds = _run([self.binary, "graph", name, "--json"], repo, QUERY_TIMEOUT)
        data = _json(out) or _json(err)
        if data is None:
            return ("ambiguous" if "ambiguous" in (out + err).lower() else "error", None, seconds)
        if "ambiguous" in str(data.get("error", "")).lower():
            return ("ambiguous", None, seconds)
        if "target" not in data:
            return ("not_found", None, seconds)
        paths = {node["id"]: node["path"] for node in data.get("nodes", [])}
        return ("answer", paths.get(data["target"]), seconds)


class Native:
    name = "native"
    contract = "symbol"

    def __init__(self, binary: str) -> None:
        self.binary = binary

    def index(self, repo: Path) -> tuple[bool, float, int | None, str]:
        code, _, err, seconds = _run(
            ["/usr/bin/time", "-l", self.binary, "index", "."], repo, INDEX_TIMEOUT
        )
        return code == 0, seconds, _rss(err), err[-300:]

    def lookup(self, repo: Path, name: str) -> tuple[str, str | None, float]:
        code, out, err, seconds = _run(
            [
                self.binary,
                "context",
                f"find {name}",
                "--repo",
                ".",
                "--target",
                name,
                "--contract",
                self.contract,
            ],
            repo,
            QUERY_TIMEOUT,
        )
        raw = (out + err).strip()
        data = _json(out)
        # Ambiguity is a status, not a substring: code text in the answer can contain the word.
        if data is not None and data.get("status") == "ambiguous":
            return ("ambiguous", None, seconds)
        if data is None:
            if "ambiguous" in raw.lower():
                return ("ambiguous", None, seconds)
            return ("not_found" if "not" in raw.lower() else "error", None, seconds)
        target = data.get("target") or {}
        if not target.get("path"):
            return ("not_found", None, seconds)
        return ("answer", target["path"], seconds)


class NativeFile(Native):
    """Same lookup with the default file contract, for the contract comparison."""

    name = "native_file"
    contract = "file"


def _definitions(repo: Path, name: str) -> int:
    pattern = re.compile(rf"^\s*(?:def|class)\s+{re.escape(name)}\b", re.MULTILINE)
    return sum(len(pattern.findall(p.read_text(errors="ignore"))) for p in repo.rglob("*.py"))


def _outcome(expected: str, status: str, got: str | None) -> str:
    if status == "answer" and got == expected:
        return "correct"
    if status == "answer":
        return "silent_wrong"
    return status


def run(corpus_tasks: list[Any], systems: list[Any], work: Path) -> dict[str, Any]:
    by_repo: dict[str, list[Any]] = defaultdict(list)
    for task in corpus_tasks:
        by_repo[task.repo].append(task)
    report: dict[str, Any] = {}
    for system in systems:
        per_repo: dict[str, Any] = {}
        for repo_key, tasks in sorted(by_repo.items()):
            source = REPO_ROOT / repo_key
            copy = work / system.name / repo_key.replace("/", "__")
            shutil.copytree(source, copy, symlinks=True)
            ok, index_seconds, rss, index_err = system.index(copy)
            outcomes: Counter[str] = Counter()
            latencies: list[float] = []
            response_tokens: list[int] = []
            misses: list[dict[str, Any]] = []
            for task in tasks:
                expected = task.expected_target
                if not ok:
                    outcomes["index_failed"] += 1
                    continue
                status, got, seconds = system.lookup(copy, expected.name)
                latencies.append(seconds)
                response_tokens.append(count_tokens(LAST_RESPONSE))
                result = _outcome(expected.path, status, got)
                unique = _definitions(copy, expected.name) == 1
                outcomes[f"{result}|{'unique' if unique else 'dup'}"] += 1
                if result != "correct":
                    misses.append(
                        {"task": task.id, "expected": expected.path, "status": status, "got": got}
                    )
            per_repo[repo_key] = {
                "index_ok": ok,
                "index_seconds": round(index_seconds, 2),
                "index_max_rss_bytes": rss,
                "index_error_tail": None if ok else index_err,
                "tasks": len(tasks),
                "outcomes": dict(outcomes),
                "query_p50_s": round(statistics.median(latencies), 3) if latencies else None,
                "query_p95_s": round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 3)
                if latencies
                else None,
                "response_tokens_total": sum(response_tokens),
                "response_tokens_mean": round(statistics.mean(response_tokens), 1)
                if response_tokens
                else None,
                "misses": misses[:20],
            }
            shutil.rmtree(copy)
        report[system.name] = per_repo
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--csegraph", required=True)
    parser.add_argument("--native", required=True)
    parser.add_argument("--repos", nargs="*", help="limit to these sandbox/<name> paths")
    args = parser.parse_args(argv)
    corpus = build_sandbox_corpus(REPO_ROOT)
    tasks = [
        t for t in corpus.tasks if t.category == "definition" and t.expected_target is not None
    ]
    if args.repos:
        tasks = [t for t in tasks if t.repo in set(args.repos)]
    with tempfile.TemporaryDirectory(prefix="lookup_sandbox_") as tmp:
        report = run(
            tasks, [Python(args.csegraph), Native(args.native), NativeFile(args.native)], Path(tmp)
        )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"tasks": len(tasks), "systems": report}, indent=2) + "\n")
    for system, repos in report.items():
        totals: Counter[str] = Counter()
        for data in repos.values():
            totals.update(data["outcomes"])
        n = sum(totals.values())
        print(f"{system}: {dict(totals)} of {n}")
        tokens = sum(d["response_tokens_total"] for d in repos.values())
        correct = sum(v for k, v in totals.items() if k.startswith("correct"))
        print(
            f"{system}: response_tokens={tokens} tokens_per_correct={round(tokens / correct, 1) if correct else None}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
