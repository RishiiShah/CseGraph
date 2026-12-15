"""Refresh consistency: after editing files and running `refresh`, does the index equal a fresh
`index` of the same files?

For each repository: index a copy, then for each sampled file append a small function that calls
an existing name, refresh, and compare the refreshed index with a fresh index of the edited copy:
edges, symbols, and call occurrences. Any difference is a refresh bug, since both describe the
same files. Run on sandbox/ repositories only.

Run: python -m tools.benchmarks.refresh_consistency --repos sandbox/flask ... [--samples 8]
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from tools.benchmarks.cochange_replay import _validate_benchmark_source

REPO_ROOT = Path(__file__).resolve().parents[2]
SUFFIX_EDIT = {
    ".py": "\n\ndef _refresh_probe_{n}():\n    return len([])\n",
    ".js": "\n\nfunction refreshProbe{n}() {{ return String(1); }}\n",
    ".ts": "\n\nexport function refreshProbe{n}(): string {{ return String(1); }}\n",
    ".go": '\n\nfunc refreshProbe{n}() int {{ return len("") }}\n',
    ".rs": "\n\n#[allow(dead_code)]\nfn refresh_probe_{n}() -> usize {{ String::new().len() }}\n",
    ".java": None,  # appending after the closing brace is not valid Java
}


def _copy(source: Path, destination: Path) -> None:
    files = subprocess.run(["git", "ls-files", "-z"], cwd=source, capture_output=True, check=True)
    destination.mkdir(parents=True)
    subprocess.run(
        ["rsync", "-a", "--from0", "--files-from=-", "./", f"{destination}/"],
        cwd=source,
        input=files.stdout,
        check=True,
    )
    subprocess.run(["git", "init", "-q"], cwd=destination, check=True)
    subprocess.run(["git", "add", "-A"], cwd=destination, check=True)
    subprocess.run(
        ["git", "-c", "user.email=b@b", "-c", "user.name=b", "commit", "-qm", "base"],
        cwd=destination,
        check=True,
    )


def _snapshot(db: Path) -> dict[str, set[tuple[Any, ...]]]:
    import sqlite3

    conn = sqlite3.connect(db)
    try:
        return {
            "edges": set(
                conn.execute("SELECT source, target, relation, confidence_tier FROM edges")
            ),
            "symbols": set(conn.execute("SELECT id, kind, start_line, end_line FROM symbols")),
            "occurrences": set(
                conn.execute(
                    "SELECT source, target, relation, name, start_line, resolution_status "
                    "FROM edge_occurrences"
                )
            ),
        }
    finally:
        conn.close()


def run_repo(csegraph: str, source: Path, samples: int, seed: int, work: Path) -> dict[str, Any]:
    copy = work / source.name
    _copy(source, copy)
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=copy, capture_output=True, text=True, check=True
    ).stdout.split()
    editable = [rel for rel in tracked if SUFFIX_EDIT.get(Path(rel).suffix)]
    picked = random.Random(seed).sample(editable, min(samples, len(editable)))
    subprocess.run([csegraph, "index", "."], cwd=copy, capture_output=True, check=True)
    results = []
    for number, rel in enumerate(picked):
        path = copy / rel
        template = SUFFIX_EDIT[path.suffix]
        assert template is not None
        with path.open("a", encoding="utf-8") as handle:
            handle.write(template.format(n=number))
        subprocess.run([csegraph, "refresh", "."], cwd=copy, capture_output=True, check=True)
        refreshed = _snapshot(copy / ".csegraph" / "index.db")
        fresh_dir = work / f"{source.name}-fresh-{number}"
        shutil.copytree(copy, fresh_dir, ignore=shutil.ignore_patterns(".csegraph"))
        subprocess.run([csegraph, "index", "."], cwd=fresh_dir, capture_output=True, check=True)
        fresh = _snapshot(fresh_dir / ".csegraph" / "index.db")
        shutil.rmtree(fresh_dir)
        row: dict[str, Any] = {"file": rel}
        for table in ("edges", "symbols", "occurrences"):
            missing = fresh[table] - refreshed[table]
            extra = refreshed[table] - fresh[table]
            row[table] = {"missing": len(missing), "extra": len(extra)}
            if table == "edges":
                row["missing_edge_relations"] = dict(Counter(edge[2] for edge in missing))
                row["extra_edge_relations"] = dict(Counter(edge[2] for edge in extra))
        row["consistent"] = all(
            row[t]["missing"] == 0 and row[t]["extra"] == 0
            for t in ("edges", "symbols", "occurrences")
        )
        results.append(row)
    return {
        "files_edited": len(results),
        "consistent_refreshes": sum(r["consistent"] for r in results),
        "edges_missing": sum(r["edges"]["missing"] for r in results),
        "edges_extra": sum(r["edges"]["extra"] for r in results),
        "refreshes": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--repos", nargs="+", required=True)
    parser.add_argument("--samples", type=int, default=8)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--csegraph", default=str(Path(sys.executable).with_name("csegraph")))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    report: dict[str, Any] = {"repos": {}}
    with tempfile.TemporaryDirectory(prefix="refresh_consistency_") as tmp:
        for rel in args.repos:
            source = REPO_ROOT / rel
            _validate_benchmark_source(source)
            entry = run_repo(args.csegraph, source, args.samples, args.seed, Path(tmp))
            report["repos"][source.name] = entry
            print(
                json.dumps(
                    {
                        "repo": source.name,
                        "consistent": f"{entry['consistent_refreshes']}/{entry['files_edited']}",
                        "edges_missing": entry["edges_missing"],
                        "edges_extra": entry["edges_extra"],
                    }
                ),
                flush=True,
            )
    total = sum(e["files_edited"] for e in report["repos"].values())
    good = sum(e["consistent_refreshes"] for e in report["repos"].values())
    report["summary"] = {"refreshes": total, "consistent": good}
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"]))
    return 0 if good == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
