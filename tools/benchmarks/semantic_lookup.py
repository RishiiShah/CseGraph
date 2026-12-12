"""Caller lookup against type-resolved ground truth.

`competitor_lookup` scores callers by name, so it cannot see a false link: if CseGraph
reports `main.rs` as a caller of the repository's only `lock()` because `main.rs` calls
`mutex.lock()`, the name-based truth agrees. This benchmark takes its truth from a compiler
front end instead (rust-analyzer for Rust), so a caller counts only if the call really
resolves to that definition.

Targets are functions whose name is defined once in the repository. Common and std-shadowing
names are not excluded, because they are where false links appear. Each target is "exposed"
when some file calls a function of that name that is not this definition (by the name-based
truth), and "clean" otherwise. Exposure is the number that matters: it is the rate at which
name matching alone would be wrong.

Run: python -m tools.benchmarks.semantic_lookup --language rust --repos sandbox/rs_fd ...
Output: benchmark_results/semantic_lookup_<language>.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.benchmarks.cochange_replay import _validate_benchmark_source
from tools.benchmarks.competitor_lookup import (
    REPO_ROOT,
    TOOLS,
    Answer,
    Runner,
    Tool,
    _answers,
    _fresh_copy,
    _rust_truth,
)


@dataclass
class Target:
    name: str
    path: str
    line: int
    callers: frozenset[str]
    name_callers: frozenset[str]
    #: Files the truth could not judge: they call this name through a call javac left unresolved.
    unverifiable: frozenset[str] = frozenset()

    @property
    def exposed(self) -> bool:
        return bool(self.name_callers - self.callers)


def rust_targets(repo: Path, work: Path) -> tuple[list[Target], dict[str, Any]]:
    from tools.benchmarks.rust_semantic_truth import semantic_truth

    defs, name_calls, _ = _rust_truth(repo)
    semantic, analysed = semantic_truth(repo, work)
    by_name: dict[str, list[Any]] = {}
    for entry in semantic:
        by_name.setdefault(entry.name, []).append(entry)
    targets: list[Target] = []
    for name, entries in sorted(by_name.items()):
        syn_defs = defs.get(name, [])
        if len(entries) != 1 or len(syn_defs) != 1 or syn_defs[0][2] != "function":
            continue
        entry = entries[0]
        if entry.path != syn_defs[0][0] or abs(entry.line - syn_defs[0][1]) > 2:
            continue
        targets.append(
            Target(
                name,
                entry.path,
                entry.line,
                frozenset(entry.callers),
                frozenset(name_calls.get(name, set())),
            )
        )
    counts = {"semantic_definitions": len(semantic), "unique_targets": len(targets)}
    return targets, {**counts, "analysed": analysed}


def java_targets(repo: Path, work: Path) -> tuple[list[Target], dict[str, Any]]:
    """Targets from javac: callers are files whose calls javac resolves to the method."""
    from tools.benchmarks.competitor_lookup import java_truth_data

    return _targets_from_truth(java_truth_data(repo), "resolution_errors")


def go_targets(repo: Path, work: Path) -> tuple[list[Target], dict[str, Any]]:
    """Targets from go/types: callers are files whose calls go/types resolves to the function."""
    from tools.benchmarks.competitor_lookup import go_truth_data

    return _targets_from_truth(go_truth_data(repo), "packages_with_errors")


def _targets_from_truth(
    data: dict[str, Any], error_key: str
) -> tuple[list[Target], dict[str, Any]]:
    callers_of: dict[tuple[str, int, str], set[str]] = {}
    for def_path, def_line, name, caller, _count in data["resolved"]:
        callers_of.setdefault((def_path, def_line, name), set()).add(caller)
    name_calls = {name: set(paths) for name, paths in data["calls"].items()}
    targets: list[Target] = []
    for name, items in sorted(data["defs"].items()):
        if len(items) != 1 or items[0][2] != "function":
            continue
        path, line = items[0][0], items[0][1]
        callers = frozenset(callers_of.get((path, line, name), set()))
        targets.append(
            Target(
                name,
                path,
                line,
                callers,
                frozenset(name_calls.get(name, set())),
                frozenset(set(data["unresolved"].get(name, [])) - callers),
            )
        )
    counts = {
        "semantic_definitions": sum(
            1 for items in data["defs"].values() for item in items if item[2] == "function"
        ),
        "unique_targets": len(targets),
        "resolution_errors": data[error_key],
        "invocations": data["invocations"],
        "invocations_resolved": data["invocations_resolved"],
        "invocations_in_repo": data["invocations_in_repo"],
    }
    return targets, {**counts, "analysed": set(data["analysed"])}


ADAPTERS = {"rust": rust_targets, "java": java_targets, "go": go_targets}


def sample(targets: list[Target], per_repo: int) -> list[Target]:
    """Half exposed, half clean, evenly spaced through each group."""
    exposed = [t for t in targets if t.exposed]
    clean = [t for t in targets if not t.exposed]

    def stride(group: list[Target], count: int) -> list[Target]:
        if len(group) <= count:
            return group
        step = len(group) / count
        return [group[int(i * step)] for i in range(count)]

    half = per_repo // 2
    chosen = stride(exposed, half)
    chosen += stride(clean, per_repo - len(chosen))
    return chosen


def evaluate(
    answers: dict[str, Answer], targets: list[Target], analysed: set[str] | None = None
) -> list[dict[str, Any]]:
    """Score one tool's answers for each target against the type-resolved truth."""
    rows = []
    for target in targets:
        answer = answers.get(target.name) or Answer(None, None)
        found = set(answer.callers)
        # A caller in a file the truth never analysed (inactive cfg) cannot be judged.
        unverifiable = sorted(
            f
            for f in found
            if (analysed is not None and f not in analysed) or f in target.unverifiable
        )
        found -= set(unverifiable)
        truth = set(target.callers)
        definition_ok = answer.path == target.path and answer.line is not None
        rows.append(
            {
                "name": target.name,
                "exposed": target.exposed,
                "definition_ok": bool(definition_ok),
                "ambiguous": answer.ambiguous,
                "expected": len(truth),
                "found": len(found),
                "true_positive": len(found & truth),
                "false_links": sorted(found - truth),
                "unverifiable": unverifiable,
                "missed": sorted(truth - found),
            }
        )
    return rows


def _groups(rows: list[dict[str, Any]]) -> dict[str, Any]:
    exposed = [r for r in rows if r["exposed"]]
    clean = [r for r in rows if not r["exposed"]]
    return {
        "all": summarize(rows) if rows else None,
        "exposed": summarize(exposed) if exposed else None,
        "clean": summarize(clean) if clean else None,
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    answered = [r for r in rows if r["definition_ok"]]
    found = sum(r["found"] for r in answered)
    expected = sum(r["expected"] for r in answered)
    true_positive = sum(r["true_positive"] for r in answered)
    with_false = [r for r in answered if r["false_links"]]
    no_callers = [r for r in answered if r["expected"] == 0]
    return {
        "targets": len(rows),
        "definition_rate": round(len(answered) / len(rows), 3) if rows else None,
        "micro_precision": round(true_positive / found, 3) if found else None,
        "micro_recall": round(true_positive / expected, 3) if expected else None,
        "targets_with_a_false_link": len(with_false),
        "false_link_rate": round(len(with_false) / len(answered), 3) if answered else None,
        "no_caller_targets": len(no_callers),
        "no_caller_targets_given_callers": sum(1 for r in no_callers if r["found"]),
        "ambiguous_answers": sum(1 for r in rows if r["ambiguous"]),
        "unverifiable_callers": sum(len(r["unverifiable"]) for r in rows),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--language", choices=sorted(ADAPTERS), required=True)
    parser.add_argument("--repos", nargs="+", required=True)
    parser.add_argument("--per-repo", type=int, default=300)
    parser.add_argument("--csegraph", default=str(Path(sys.executable).with_name("csegraph")))
    parser.add_argument("--codegraph")
    parser.add_argument("--codegraphcontext")
    parser.add_argument("--graphify")
    parser.add_argument(
        "--cgc-max-files",
        type=int,
        default=1600,
        help="skip CodeGraphContext above this many source files (memory use grows quickly)",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    output = (
        args.output or REPO_ROOT / "benchmark_results" / f"semantic_lookup_{args.language}.json"
    )
    for rel in args.repos:
        _validate_benchmark_source(REPO_ROOT / rel)
    report: dict[str, Any] = {
        "language": args.language,
        "per_repo": args.per_repo,
        "tools": {},
        "repos": {},
    }
    rows_by_tool: dict[str, list[dict[str, Any]]] = {}
    with tempfile.TemporaryDirectory(prefix="semantic_lookup_") as tmp:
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
                # rustup and go need their real toolchain locations, not the throwaway HOME.
                "RUSTUP_HOME": os.environ.get("RUSTUP_HOME", str(Path.home() / ".rustup")),
                "CARGO_HOME": os.environ.get("CARGO_HOME", str(Path.home() / ".cargo")),
                "GOPATH": os.environ.get("GOPATH", str(Path.home() / "go")),
                "GOMODCACHE": os.environ.get("GOMODCACHE", str(Path.home() / "go" / "pkg" / "mod")),
            }
        )
        tools: list[Tool] = [
            TOOLS[key](getattr(args, key), runner)
            for key in TOOLS
            if getattr(args, key) and Path(getattr(args, key)).exists()
        ]
        for tool in tools:
            report["tools"][tool.key] = tool.version()
            rows_by_tool[tool.key] = []
        for rel in args.repos:
            source = REPO_ROOT / rel
            truth_copy = work / "truth" / source.name
            _fresh_copy(source, truth_copy)
            commit = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"], cwd=source, capture_output=True, text=True
            ).stdout.strip()
            targets, counts = ADAPTERS[args.language](truth_copy, work)
            analysed = counts.pop("analysed", None)
            counts["files_analysed_by_truth"] = len(analysed) if analysed is not None else None
            chosen = sample(targets, args.per_repo)
            files = int(counts.get("files_analysed_by_truth") or 0)
            entry: dict[str, Any] = {
                "commit": commit,
                **counts,
                "exposed_targets_available": sum(1 for t in targets if t.exposed),
                "targets": len(chosen),
                "tools": {},
            }
            for tool in tools:
                if tool.key == "codegraphcontext" and files > args.cgc_max_files:
                    entry["tools"][tool.key] = {"skipped": f"{files} files > --cgc-max-files"}
                    print(json.dumps({"repo": source.name, "tool": tool.key, "skipped": True}))
                    continue
                copy = work / tool.key / source.name
                _fresh_copy(source, copy)
                rc, err, seconds, _, _ = tool.index(copy)
                if rc != 0:
                    entry["tools"][tool.key] = {"index_failed": err}
                    tool.cleanup()
                    print(json.dumps({"repo": source.name, "tool": tool.key, "index_failed": rc}))
                    continue
                answers = _answers(tool, copy, [t.name for t in chosen])
                rows = evaluate(answers, chosen, analysed)
                tool.cleanup()
                shutil.rmtree(copy, ignore_errors=True)
                rows_by_tool[tool.key] += rows
                entry["tools"][tool.key] = {
                    "index_seconds": round(seconds, 2),
                    **_groups(rows),
                    "rows": rows,
                }
                print(
                    json.dumps({"repo": source.name, "tool": tool.key, **_groups(rows)["all"]}),
                    flush=True,
                )
            report["repos"][source.name] = entry
            shutil.rmtree(truth_copy, ignore_errors=True)
    report["summary"] = {key: _groups(rows) for key, rows in rows_by_tool.items() if rows}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
