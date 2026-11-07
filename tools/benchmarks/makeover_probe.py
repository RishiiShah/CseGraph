"""Makeover probe: pinned latency, SQL, and payload baseline for CseGraph.

Runs against a copy of a git revision so the working tree is never touched.

    python tools/benchmarks/makeover_probe.py --rev HEAD --runs 5 \
        --out benchmarks/results/baseline.json

Probes (each repeated ``--runs`` times; run 1 is reported as cold, the rest as warm):

- ``index``: ``csegraph index`` in a fresh subprocess.
- ``refresh``: one deterministic edit, then ``csegraph refresh --json``.
- ``context``: ``csegraph context`` on a function near ``--target-lines`` long.
- ``rg``: ``rg -n <symbol>`` over the same tree.
- ``impact_bfs``: in-process ``build_impact_context`` over ``--seeds`` symbols,
  counting every SQL statement issued on the connection.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
EDIT_MARKER = "\n# makeover-probe edit\n"


def _run(cmd: list[str], cwd: Path) -> tuple[float, subprocess.CompletedProcess[str]]:
    start = time.perf_counter()
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    return (time.perf_counter() - start) * 1000.0, proc


def _export(rev: str, dest: Path) -> str:
    if rev == "WORKTREE":
        # Tracked plus untracked-but-not-ignored files: the tree a user would commit.
        listing = (
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(REPO),
                    "ls-files",
                    "-z",
                    "--cached",
                    "--others",
                    "--exclude-standard",
                ],
                capture_output=True,
                check=True,
            )
            .stdout.decode("utf-8")
            .split("\0")
        )
        dest.mkdir(parents=True)
        for rel in filter(None, listing):
            source = REPO / rel
            if source.is_file() and not source.is_symlink():
                target = dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        return (
            "worktree+"
            + subprocess.run(
                ["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        )
    archive = subprocess.run(
        ["git", "-C", str(REPO), "archive", rev],
        capture_output=True,
        check=True,
    ).stdout
    dest.mkdir(parents=True)
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive, check=True)
    commit = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--short", rev],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return commit


def _pick_target(root: Path, want_lines: int) -> tuple[str, int, str]:
    best: tuple[int, str, int, str] | None = None
    for path in sorted((root / "csegraph").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                length = node.end_lineno - node.lineno + 1
                gap = abs(length - want_lines)
                rel = path.relative_to(root).as_posix()
                if best is None or (gap, rel, node.name) < (best[0], best[1], best[2]):
                    best = (gap, rel, length, node.name)
    assert best is not None, "no functions found"
    return best[3], best[2], best[1]


def _stats(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return {"median": round(statistics.median(ordered), 2), "p95": round(p95, 2)}


def _split_cold_warm(values: list[float]) -> dict[str, Any]:
    out: dict[str, Any] = {"cold_ms": round(values[0], 2), "runs": len(values)}
    if len(values) > 1:
        out["warm_ms"] = _stats(values[1:])
    return out


def _impact_bfs(db: Path, root: Path, seeds: int) -> dict[str, Any]:
    sys.path.insert(0, str(root))
    try:
        from csegraph._core.index.repository import ProjectIndex
        from csegraph._core.retrieval.impact_context import build_impact_context
    finally:
        sys.path.pop(0)

    index = ProjectIndex(db)
    try:
        ids = [
            str(row[0])
            for row in index.conn.execute("SELECT id FROM symbols ORDER BY id").fetchall()
        ]
        stride = max(1, len(ids) // max(1, seeds))
        chosen = ids[::stride][:seeds]
        statements: list[str] = []
        index.conn.set_trace_callback(statements.append)
        start = time.perf_counter()
        response = build_impact_context(index, str(root), chosen, token_budget=1600)
        elapsed = (time.perf_counter() - start) * 1000.0
        index.conn.set_trace_callback(None)
    finally:
        index.close()
    from csegraph._core.core.serializer import to_dict

    payload = json.dumps(to_dict(response) if response is not None else {}, sort_keys=True)
    slices = len(response.slices) if response is not None else 0
    return {
        "seeds": len(chosen),
        "sql_statements": len(statements),
        "ms": round(elapsed, 2),
        "slices": slices,
        "status": str(getattr(response, "status", None)),
        "payload_bytes": len(payload.encode("utf-8")),
    }


def _file_bfs(
    db: Path,
    root: Path,
    seeds: int,
    token_budget: int,
    single_file: str | None = None,
) -> dict[str, Any]:
    sys.path.insert(0, str(root))
    try:
        from csegraph._core.index.repository import ProjectIndex
        from csegraph._core.retrieval.file_graph import file_impact, pack_files
    finally:
        sys.path.pop(0)

    index = ProjectIndex(db)
    try:
        ids = [
            str(row[0])
            for row in index.conn.execute("SELECT id FROM symbols ORDER BY id").fetchall()
        ]
        stride = max(1, len(ids) // max(1, seeds))
        chosen = ids[::stride][:seeds]
        if single_file is not None:
            chosen = [
                str(row[0])
                for row in index.conn.execute(
                    "SELECT id FROM symbols WHERE file_id = ? ORDER BY id LIMIT 1",
                    (f"file::{single_file}",),
                ).fetchall()
            ]
        file_ids = sorted(
            {
                str(row[0])
                for row in index.conn.execute(
                    "SELECT DISTINCT file_id FROM symbols WHERE id IN ({})".format(
                        ",".join("?" for _ in chosen)
                    ),
                    tuple(chosen),
                ).fetchall()
            }
        )
        statements: list[str] = []
        index.conn.set_trace_callback(statements.append)
        start = time.perf_counter()
        hits = file_impact(index, file_ids)
        traversal_ms = (time.perf_counter() - start) * 1000.0
        traversal_sql = len(statements)
        start = time.perf_counter()
        payload = pack_files(root, hits, token_budget=token_budget, index=index)
        pack_ms = (time.perf_counter() - start) * 1000.0
        index.conn.set_trace_callback(None)
    finally:
        index.close()
    body = json.dumps(payload, sort_keys=True)
    return {
        "seed_files": len(file_ids),
        "candidates": len(hits),
        "sql_statements": traversal_sql,
        "traversal_ms": round(traversal_ms, 2),
        "pack_ms": round(pack_ms, 2),
        "token_budget": token_budget,
        "tokens": payload["tokens"],
        "files_included": len(payload["files"]),
        "forms": payload["forms"],
        "references": len(payload["references"]),
        "omitted": len(payload["omitted"]),
        "status": payload["status"],
        "payload_bytes": len(body.encode("utf-8")),
    }


def _environment() -> dict[str, str]:
    return {
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(),
        "machine": platform.machine(),
    }


def probe(rev: str, runs: int, target_lines: int, seeds: int, rg_symbol: str) -> dict[str, Any]:
    work = Path(tempfile.mkdtemp(prefix="makeover-probe-"))
    try:
        root = work / "repo"
        commit = _export(rev, root)
        cs = [sys.executable, "-m", "csegraph._cli.main"]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(root)

        def csegraph(*args: str) -> tuple[float, subprocess.CompletedProcess[str]]:
            start = time.perf_counter()
            proc = subprocess.run(
                [*cs, *args],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            return (time.perf_counter() - start) * 1000.0, proc

        target, target_len, target_path = _pick_target(root, target_lines)
        db = root / ".csegraph" / "index.db"
        index_ms: list[float] = []
        refresh_ms: list[float] = []
        context_ms: list[float] = []
        context_bytes: list[int] = []
        context_status: list[str] = []
        rg_ms: list[float] = []
        rg_hits = 0
        refresh_pushed: list[int] = []

        for _ in range(runs):
            shutil.rmtree(root / ".csegraph", ignore_errors=True)
            ms, proc = csegraph("index", str(root))
            if proc.returncode:
                raise RuntimeError(f"index failed: {proc.stderr}")
            index_ms.append(ms)

            edited = root / target_path
            original = edited.read_text(encoding="utf-8")
            edited.write_text(
                original + EDIT_MARKER + f"def _probe_{len(refresh_ms)}():\n    return 0\n",
                encoding="utf-8",
            )
            ms, proc = csegraph("refresh", str(root), "--json")
            if proc.returncode:
                raise RuntimeError(f"refresh failed: {proc.stderr}")
            refresh_ms.append(ms)
            try:
                body = json.loads(proc.stdout)
                refresh_pushed.append(len(((body.get("context") or {}).get("slices")) or []))
            except json.JSONDecodeError:
                refresh_pushed.append(-1)
            edited.write_text(original, encoding="utf-8")
            csegraph("index", str(root))

            ms, proc = csegraph(
                "context",
                f"Edit {target}",
                "--repo",
                str(root),
                "--target",
                target,
                "--format",
                "json",
            )
            if proc.returncode:
                raise RuntimeError(f"context failed: {proc.stderr}")
            context_ms.append(ms)
            context_bytes.append(len(proc.stdout.encode("utf-8")))
            try:
                context_status.append(str(json.loads(proc.stdout).get("status")))
            except json.JSONDecodeError:
                context_status.append("unparsed")

            start = time.perf_counter()
            rg = subprocess.run(
                ["rg", "-n", rg_symbol, "."],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            rg_ms.append((time.perf_counter() - start) * 1000.0)
            rg_hits = len(rg.stdout.splitlines())

        csegraph("index", str(root))
        impact = _impact_bfs(db, root, seeds)
        file_impact_probe = {
            str(budget): _file_bfs(db, root, seeds, token_budget=budget)
            for budget in (800, 1600, 4000)
        }
        file_impact_probe["single_file_1600"] = _file_bfs(
            db, root, seeds, token_budget=1600, single_file=target_path
        )
        file_count = sum(1 for p in root.rglob("*") if p.is_file() and ".csegraph" not in p.parts)

        return {
            "commit": commit,
            "environment": _environment(),
            "fixture": {
                "source": "git archive " + rev,
                "files": file_count,
                "target": {"symbol": target, "path": target_path, "lines": target_len},
                "rg_symbol": rg_symbol,
            },
            "commands": {
                "index": "csegraph index <repo>",
                "refresh": "csegraph refresh <repo> --json (after 1 appended edit)",
                "context": f"csegraph context 'Edit {target}' --repo <repo> --target {target} --format json",
                "rg": f"rg -n {rg_symbol} .",
                "impact_bfs": f"build_impact_context(seeds={seeds}, token_budget=1600)",
            },
            "runs": runs,
            "index": _split_cold_warm(index_ms),
            "refresh": {**_split_cold_warm(refresh_ms), "slices_pushed": refresh_pushed},
            "context": {
                **_split_cold_warm(context_ms),
                "status": context_status,
                "payload_bytes": context_bytes,
            },
            "rg": {**_split_cold_warm(rg_ms), "hits": rg_hits},
            "impact_bfs": impact,
            "file_impact": file_impact_probe,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--rev",
        default="HEAD",
        help="git revision to archive, or WORKTREE to copy the uncommitted tree",
    )
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--target-lines", type=int, default=128)
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--rg-symbol", default="impact_context")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    result = probe(args.rev, args.runs, args.target_lines, args.seeds, args.rg_symbol)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
