"""Replay eval: does retrieved context cover the files a real commit touched?

Ground truth is git history, not a hand label. For each recent commit that
changes 2-6 Python files under ``csegraph/`` or ``tests/``:

- the task is the commit subject,
- the target is a top-level function in the first changed source file, as it
  existed in the parent commit,
- the ground truth is the other changed Python files that exist in the parent.

Each method runs against the parent tree in a scratch copy. Methods:

- ``rg``: ``rg -l`` for the target name (what an agent does without CseGraph).
- ``v5``: symbol contract (``csegraph-context-v5``) slice paths and candidates.
- ``v6``: file contract (``csegraph-context-v6``) target, files, and references.

Caveat: co-change is a proxy for "files the agent needed". It measures coverage,
not whether an agent then edits correctly. That needs live sessions.

    python tools/benchmarks/replay_eval.py --commits 30 --out benchmarks/results/replay.json
"""

from __future__ import annotations

import argparse
import ast
import json
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SOURCE_PREFIXES = ("csegraph/", "tests/")


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True
    ).stdout


def _eligible_commits(limit: int, scan: int) -> list[tuple[str, str, list[str]]]:
    shas = _git("log", f"-n{scan}", "--no-merges", "--format=%H").split()
    picked: list[tuple[str, str, list[str]]] = []
    for sha in shas:
        if len(picked) >= limit:
            break
        files = [
            line
            for line in _git(
                "show", "--name-only", "--format=", "--diff-filter=AM", sha
            ).splitlines()
            if line.endswith(".py") and line.startswith(SOURCE_PREFIXES)
        ]
        if not 2 <= len(files) <= 6:
            continue
        subject = _git("log", "-1", "--format=%s", sha).strip()
        picked.append((sha, subject, files))
    return picked


def _export_parent(sha: str, dest: Path) -> bool:
    archive = subprocess.run(["git", "-C", str(REPO), "archive", f"{sha}^"], capture_output=True)
    if archive.returncode != 0:
        return False
    dest.mkdir(parents=True)
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)
    return True


def _anchor_function(root: Path, rel_path: str) -> str | None:
    path = root / rel_path
    if not path.is_file():
        return None
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node.name
    return None


def _rg_files(root: Path, name: str) -> set[str]:
    proc = subprocess.run(
        ["rg", "-l", "--fixed-strings", name, "."],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return {line.removeprefix("./") for line in proc.stdout.splitlines() if line}


def _reachable_paths(db: str, anchor: str) -> set[str]:
    """Graph ceiling: every file within two file-hops of the anchor, no caps."""

    from csegraph._core.index.repository import ProjectIndex
    from csegraph._core.retrieval.file_graph import file_impact

    index = ProjectIndex(db)
    try:
        row = index.conn.execute("SELECT id FROM files WHERE path = ?", (anchor,)).fetchone()
        if row is None:
            return set()
        return {hit.path for hit in file_impact(index, [str(row[0])], depth=2, node_ceiling=10**9)}
    finally:
        index.close()


def _run_methods(root: Path, name: str, subject: str, anchor: str) -> dict[str, Any]:
    from csegraph._core.core.models import ContextRequest
    from csegraph._core.core.serializer import to_dict
    from csegraph._core.index.services import IndexService
    from csegraph._core.retrieval.context import ContextService
    from csegraph._core.retrieval.file_context import FileContextService
    from csegraph._core.text.compression import compact_json

    db = str(root / ".csegraph" / "index.db")
    IndexService(db).index(root)
    request = ContextRequest(task=subject, repo=str(root), target=name)

    v6 = FileContextService(db).retrieve(request)
    v6_paths = {item["path"] for item in v6["files"]} | {
        line.split(" ", 1)[0] for line in v6["references"]
    }
    if v6.get("target"):
        v6_paths.add(v6["target"]["path"])

    v5 = to_dict(
        ContextService(db).retrieve(
            ContextRequest(task=subject, repo=str(root), target=name, contract="symbol")
        )
    )
    v5_paths = {slice_["path"] for slice_ in v5.get("slices") or []} | {
        candidate["path"] for candidate in v5.get("candidates") or [] if "path" in candidate
    }

    return {
        "reachable": {"paths": sorted(_reachable_paths(db, anchor))},
        "rg": {"paths": sorted(_rg_files(root, name))},
        "v5": {
            "status": str(v5.get("status")),
            "paths": sorted(v5_paths),
            "bytes": len(compact_json(v5).encode("utf-8")),
        },
        "v6": {
            "status": str(v6.get("status")),
            "paths": sorted(v6_paths),
            "tokens": v6.get("tokens", 0),
            "bytes": len(compact_json(v6).encode("utf-8")),
            "forms": v6.get("forms", {}),
            "more": (v6.get("more") or {}).get("count", 0),
        },
    }


def _recall(paths: list[str], truth: set[str]) -> float:
    return len(truth & set(paths)) / len(truth) if truth else 0.0


def evaluate(commits: int, scan: int) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for sha, subject, changed in _eligible_commits(commits, scan):
        work = Path(tempfile.mkdtemp(prefix="replay-"))
        try:
            root = work / "parent"
            if not _export_parent(sha, root):
                continue
            anchor = changed[0]
            name = _anchor_function(root, anchor)
            if name is None:
                continue
            truth = {path for path in changed[1:] if (root / path).is_file()}
            if not truth:
                continue
            methods = _run_methods(root, name, subject, anchor)
            row = {
                "commit": sha[:9],
                "subject": subject,
                "anchor": anchor,
                "target": name,
                "truth": sorted(truth),
                "recall": {
                    method: round(_recall(data["paths"], truth), 3)
                    for method, data in methods.items()
                },
                "methods": methods,
            }
            rows.append(row)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    summary: dict[str, Any] = {}
    for method in ("reachable", "rg", "v5", "v6"):
        values = [row["recall"][method] for row in rows]
        full = sum(1 for value in values if value == 1.0)
        summary[method] = {
            "mean_recall": round(statistics.fmean(values), 3) if values else None,
            "full_recall_commits": full,
        }
    summary["v6_status"] = _count([row["methods"]["v6"]["status"] for row in rows])
    summary["v5_status"] = _count([row["methods"]["v5"]["status"] for row in rows])
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "commits_evaluated": len(rows),
        "summary": summary,
        "rows": rows,
    }


def _count(values: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--commits", type=int, default=30)
    parser.add_argument("--scan", type=int, default=400, help="Commits to scan for candidates.")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    result = evaluate(args.commits, args.scan)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(json.dumps(result["summary"], indent=2, sort_keys=True))
    print(f"commits evaluated: {result['commits_evaluated']}")


if __name__ == "__main__":
    main()
