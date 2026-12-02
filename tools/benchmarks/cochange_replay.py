"""Git co-change replay benchmark on pinned sandbox repositories or fixtures.

Uses offline git commit history (--no-renames --name-only) to find real
multi-file commits where a source file and co-changed source/test files
(still present at HEAD) changed together, then measures whether `refresh`
and `context` surface those co-changed files.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def _validate_benchmark_source(repo_source: Path, *, repo_root: Path = REPO_ROOT) -> None:
    resolved = repo_source.resolve()
    root = repo_root.resolve()
    if resolved == root or (
        resolved.is_relative_to(root)
        and not any(
            resolved.is_relative_to((root / sub).resolve())
            for sub in ("sandbox", "benchmarks/fixtures")
        )
    ):
        raise ValueError(
            f"Benchmark source {repo_source!r} must be under sandbox/ or benchmarks/fixtures/."
        )


def _run_cmd(argv: list[str], cwd: Path, timeout: int = 180) -> tuple[int, str, str, float]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
    )
    return proc.returncode, proc.stdout, proc.stderr, (time.perf_counter() - t0) * 1000.0


def _parse_json(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def extract_paths(payload: dict[str, Any] | None) -> list[str]:
    """Extract ordered unique file paths from v5 (slices) or v6 (files) responses."""
    if not payload or not isinstance(payload, dict):
        return []
    out: list[str] = []
    for key in ("files", "slices"):
        items = payload.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    path = item.get("path")
                    if isinstance(path, str) and path and path not in out:
                        out.append(path)
    return out


def sample_cochange_commits(
    repo: Path,
    src_prefix: str = "",
    limit: int = 8,
    max_commits: int = 250,
) -> list[dict[str, Any]]:
    """Return recent non-merge commits touching >=1 source .py and >=1 other existing .py."""
    proc = subprocess.run(
        [
            "git",
            "log",
            "-n",
            str(max_commits),
            "--no-merges",
            "--no-renames",
            "--name-only",
            "--format=@@@%H|%s",
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    commits: list[dict[str, Any]] = []
    cur_sha = cur_subj = ""
    cur_files: list[str] = []

    def flush() -> None:
        if not cur_sha:
            return
        py_files = [f for f in cur_files if f.endswith(".py") and (repo / f).exists()]
        src_files = [
            f
            for f in py_files
            if f.startswith(src_prefix)
            and not Path(f).name.startswith("test_")
            and "/tests/" not in f
        ]
        if not src_files or len(py_files) < 2 or len(py_files) > 12:
            return
        primary = src_files[0]
        others = [f for f in py_files if f != primary]
        if not others:
            return
        commits.append(
            {
                "sha": cur_sha[:8],
                "subject": cur_subj,
                "primary": primary,
                "expected": others,
                "expected_tests": [f for f in others if "test" in f.lower()],
            }
        )

    for line in proc.stdout.splitlines():
        if line.startswith("@@@"):
            flush()
            if len(commits) >= limit:
                break
            cur_sha, _, cur_subj = line[3:].partition("|")
            cur_files = []
        elif line.strip():
            cur_files.append(line.strip())
    if len(commits) < limit:
        flush()
    return commits[:limit]


def perturb_symbol(path: Path) -> str | None:
    """Insert a harmless probe statement inside the first class/function definition in path."""
    text = path.read_text(errors="ignore")
    lines = text.splitlines(keepends=True)
    for idx, line in enumerate(lines):
        match = re.match(r"^(\s*)(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)\s*[\(:]", line)
        if not match:
            continue
        indent, sym = match.group(1), match.group(2)
        if sym.startswith("__"):
            continue
        for j in range(idx + 1, min(idx + 20, len(lines))):
            body = lines[j]
            if body.strip() and not body.lstrip().startswith(("#", '"""', "'''")):
                lead_match = re.match(r"^(\s*)", body)
                lead = lead_match.group(1) if lead_match else ""
                if len(lead) > len(indent):
                    new_lines = lines[:j] + [f"{lead}_csegraph_probe = 0  # probe\n"] + lines[j:]
                    path.write_text("".join(new_lines))
                    return sym
    path.write_text(text + "\n_csegraph_probe = 0\n")
    return None


def evaluate_repo(
    repo_source: Path,
    binary: str,
    *,
    src_prefix: str = "",
    limit: int = 8,
    native_file_contract: bool = False,
    token_budget: int = 2000,
) -> dict[str, Any]:
    """Run co-change replay on a disposable copy of repo_source and return summary metrics."""
    _validate_benchmark_source(repo_source, repo_root=REPO_ROOT)
    commits = sample_cochange_commits(repo_source, src_prefix=src_prefix, limit=limit)
    if not commits:
        return {"repo": str(repo_source), "commits": 0, "runs": []}

    with tempfile.TemporaryDirectory(prefix="cochange_") as tmp:
        repo = Path(tmp) / "repo"
        shutil.copytree(repo_source, repo, ignore=shutil.ignore_patterns(".csegraph"))
        rc, _, err, idx_ms = _run_cmd([binary, "index", "."], repo, timeout=300)
        if rc != 0:
            raise RuntimeError(f"index failed on {repo_source}: {err[-200:]}")

        runs: list[dict[str, Any]] = []
        for commit in commits:
            primary_file = repo / commit["primary"]
            orig_text = primary_file.read_text(errors="ignore")
            perturb_symbol(primary_file)

            _, out_r, _, ms_r = _run_cmd(
                [binary, "refresh", ".", "--task", commit["subject"], "--json"], repo
            )
            dr = _parse_json(out_r) or {}
            impacted = set(dr.get("impacted_files") or []) - {commit["primary"]}
            ref_fc = (
                set(extract_paths(dr.get("file_context"))) | set(extract_paths(dr.get("context")))
            ) - {commit["primary"]}

            argv_c = [
                binary,
                "context",
                commit["subject"],
                "--target",
                commit["primary"],
                "--token-budget",
                str(token_budget),
                "--format",
                "json",
            ]
            if native_file_contract:
                argv_c += ["--contract", "file"]
            _, out_c, _, ms_c = _run_cmd(argv_c, repo)
            dc = _parse_json(out_c) or {}
            ctx_set = set(extract_paths(dc)) - {commit["primary"]}

            exp = set(commit["expected"])
            exp_t = set(commit["expected_tests"])
            union = impacted | ref_fc | ctx_set

            runs.append(
                {
                    "sha": commit["sha"],
                    "primary": commit["primary"],
                    "expected_count": len(exp),
                    "impacted_count": len(impacted),
                    "context_count": len(ctx_set),
                    "refresh_ms": round(ms_r, 1),
                    "context_ms": round(ms_c, 1),
                    "recall_impacted": len(exp & impacted) / len(exp),
                    "recall_refresh_context": len(exp & ref_fc) / len(exp),
                    "recall_context": len(exp & ctx_set) / len(exp),
                    "precision_context": len(exp & ctx_set) / len(ctx_set) if ctx_set else 0.0,
                    "recall_union": len(exp & union) / len(exp),
                    "recall_tests": (len(exp_t & union) / len(exp_t)) if exp_t else None,
                }
            )

            primary_file.write_text(orig_text)
            _run_cmd([binary, "refresh", ".", "--json"], repo)

    test_recalls = [r["recall_tests"] for r in runs if r["recall_tests"] is not None]
    return {
        "repo": repo_source.name,
        "commits": len(runs),
        "index_ms": round(idx_ms, 1),
        "refresh_p50_ms": round(statistics.median(r["refresh_ms"] for r in runs), 1),
        "context_p50_ms": round(statistics.median(r["context_ms"] for r in runs), 1),
        "recall_impacted": round(statistics.mean(r["recall_impacted"] for r in runs), 4),
        "recall_refresh_context": round(
            statistics.mean(r["recall_refresh_context"] for r in runs), 4
        ),
        "recall_context": round(statistics.mean(r["recall_context"] for r in runs), 4),
        "precision_context": round(statistics.mean(r["precision_context"] for r in runs), 4),
        "recall_union": round(statistics.mean(r["recall_union"] for r in runs), 4),
        "recall_tests": round(statistics.mean(test_recalls), 4) if test_recalls else None,
        "median_impacted_files": statistics.median(r["impacted_count"] for r in runs),
        "runs": runs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run git co-change replay on sandbox repositories."
    )
    parser.add_argument("--binary", default=str(Path(sys.executable).with_name("csegraph")))
    parser.add_argument("--native", action="store_true", help="Pass --contract file to context.")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    targets = [
        ("sandbox/requests", "src/requests/"),
        ("sandbox/click", "src/click/"),
        ("sandbox/flask", "src/flask/"),
        ("sandbox/fastapi", "fastapi/"),
    ]
    reports = []
    for rel_repo, prefix in targets:
        repo_path = REPO_ROOT / rel_repo
        if repo_path.exists():
            reports.append(
                evaluate_repo(
                    repo_path,
                    args.binary,
                    src_prefix=prefix,
                    limit=args.limit,
                    native_file_contract=args.native,
                )
            )
    payload = {"binary": args.binary, "reports": reports}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
