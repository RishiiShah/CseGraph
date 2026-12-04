"""Competitor operations: incremental updates and hostile-input robustness.

Two aspects that lookup accuracy does not cover, run on the same tools and sandbox repositories.

incremental: each iteration appends a new uniquely named function to one tracked file, a call
to it from the same file, and a call to it from a second file; then runs the tool's own update
command and asks where the new function is defined and who calls it. Measured per iteration:
update time and peak memory, whether the new definition was found, and whether the same-file
and cross-file callers were found. This tests that updates are fast and also correct.

robustness: a synthetic repository of hostile input (syntax errors, binary and non-UTF-8 files,
a 1 MB file, a 300 KB line, deep nesting, unicode paths, symlink loops, broken links, circular
imports, 30 files defining one name, minified and malformed JavaScript, TypeScript generics).
Measured per tool: does indexing survive, how long does it take, and are the valid files still
searchable afterwards.

Run: python -m tools.benchmarks.competitor_ops --aspect all --codegraph PATH --graphify PATH
Output: benchmark_results/competitor_ops_v1.json
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.benchmarks.cochange_replay import _validate_benchmark_source
from tools.benchmarks.competitor_lookup import (
    JS_SUFFIXES,
    REPO_ROOT,
    TOOLS,
    Runner,
    Tool,
    _fresh_copy,
    classify_ambiguity,
    percentile,
)

OUT = REPO_ROOT / "benchmark_results" / "competitor_ops_v1.json"
DEFAULT_REPOS = ("sandbox/requests", "sandbox/click", "sandbox/flask", "sandbox/fastapi")
DEFAULT_JS_REPOS = ("sandbox/express", "sandbox/got")


@dataclass(frozen=True)
class ProbeEdit:
    name: str
    definition: str
    same_file_caller: str
    cross_file_caller: str


def probe_edit(language: str, iteration: int) -> ProbeEdit:
    """Source snippets for one incremental-update probe; names are unique per iteration."""
    name = f"qa_probe_fn_{iteration}"
    if language == "python":
        return ProbeEdit(
            name,
            f"\n\ndef {name}():\n    return {iteration}\n",
            f"\n\ndef qa_same_caller_{iteration}():\n    return {name}()\n",
            f"\n\ndef qa_cross_caller_{iteration}():\n    return {name}()\n",
        )
    return ProbeEdit(
        name,
        f"\nfunction {name}() {{ return {iteration}; }}\n",
        f"\nfunction qa_same_caller_{iteration}() {{ return {name}(); }}\n",
        f"\nfunction qa_cross_caller_{iteration}() {{ return {name}(); }}\n",
    )


def choose_probe_files(files: list[str], iteration: int, seed: int) -> tuple[str, str]:
    """Two distinct files for an iteration, the same every run for a given seed."""
    if len(files) < 2:
        raise ValueError("need at least two source files to probe")
    rng = random.Random(seed * 100_003 + iteration)
    first, second = rng.sample(files, 2)
    return first, second


def summarize_refresh(rows: list[dict[str, Any]]) -> dict[str, Any]:
    seconds = [float(row["seconds"]) for row in rows]
    total = len(rows)

    def rate(key: str) -> float:
        return round(sum(bool(row[key]) for row in rows) / total, 3) if total else 0.0

    return {
        "iterations": total,
        "failures": sum(1 for row in rows if row["rc"] != 0),
        "seconds_p50": round(percentile(seconds, 50), 3),
        "seconds_p95": round(percentile(seconds, 95), 3),
        "seconds_p99": round(percentile(seconds, 99), 3),
        "seconds_max": round(max(seconds), 3) if seconds else 0.0,
        "definition_rate": rate("definition_ok"),
        "same_file_rate": rate("same_file_ok"),
        "cross_file_rate": rate("cross_file_ok"),
    }


# ---------------------------------------------------------------- robustness repository


def build_robustness_repo(root: Path) -> dict[str, Any]:
    """Create a git repository of hostile but mostly valid input; return what it contains."""
    root.mkdir(parents=True, exist_ok=True)
    cases: dict[str, bytes | str] = {
        "good_core.py": "def good_target():\n    return 1\n\n\ndef other_good():\n    return 2\n",
        "good_user.py": (
            "from good_core import good_target\n\n\ndef good_caller():\n    return good_target()\n"
        ),
        "syntax_error.py": "def broken(:\n    pass\n\ndef after_broken():\n    return 1\n",
        "binary.py": bytes(range(256)) * 16,
        "latin1.py": b"# caf\xe9\ndef latin_fn():\n    return 'caf\xe9'\n",
        "empty.py": b"",
        "huge_functions.py": "".join(
            f"def gen_fn_{i}():\n    return {i}  # {'p' * 20}\n" for i in range(22_000)
        ),
        "long_line.py": "DATA = '" + "a" * 300_000 + "'\n\ndef long_line_fn():\n    return DATA\n",
        "deep_nesting.py": "x = " + "(" * 600 + "1" + ")" * 600 + "\n",
        "crlf.py": "def crlf_fn():\r\n    return 1\r\n",
        "função_ünï.py": "def função_ünï():\n    return 1\n",
        "日本語.py": "def nihongo_fn():\n    return 1\n",
        "script_noext": "#!/usr/bin/env python3\ndef shebang_fn():\n    return 1\n",
        "circular_a.py": "from circular_b import circ_b\n\ndef circ_a():\n    return circ_b()\n",
        "circular_b.py": "from circular_a import circ_a\n\ndef circ_b():\n    return 1\n",
        "bad.js": "function (\n  oops(\n",
        "minified.js": "".join(f"function m{i}(a){{return a+{i}}};" for i in range(14_000)),
        "generics.ts": (
            "export function identityGeneric<T extends object>(value: T): T { return value; }\n"
            "export class Box<T> { unwrapValue(): T { return null as unknown as T; } }\n"
        ),
        "component.jsx": (
            "export function GoodComponent() { return <div>{helperRender()}</div>; }\n"
            "function helperRender() { return 1; }\n"
        ),
        "mixed_module.mjs": "export function esmFunction() { return 1; }\n",
        "mixed_module.cjs": "function cjsFunction() { return 2; }\nmodule.exports = { cjsFunction };\n",
    }
    for index in range(30):
        cases[f"dups/dup_{index}.py"] = f"def duplicated_name():\n    return {index}\n"
    deep = "/".join(f"level{i}" for i in range(40))
    cases[f"{deep}/deep.py"] = "def deep_fn():\n    return 1\n"
    for rel, content in cases.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8", newline="")
        else:
            path.write_bytes(content)
    (root / "loop").symlink_to(".", target_is_directory=True)
    (root / "broken_link.py").symlink_to("does_not_exist.py")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    return {
        "probe_name": "good_target",
        "probe_definition": "good_core.py",
        "probe_caller": "good_user.py",
        "case_files": [*cases, "loop", "broken_link.py"],
        "valid_symbols": {
            "latin_fn": "latin1.py",
            "crlf_fn": "crlf.py",
            "função_ünï": "função_ünï.py",
            "nihongo_fn": "日本語.py",
            "shebang_fn": "script_noext",
            "deep_fn": f"{deep}/deep.py",
            "after_broken": "syntax_error.py",
            "long_line_fn": "long_line.py",
            "gen_fn_21999": "huge_functions.py",
            "identityGeneric": "generics.ts",
            "esmFunction": "mixed_module.mjs",
            "cjsFunction": "mixed_module.cjs",
        },
        "ambiguous_name": "duplicated_name",
    }


# ---------------------------------------------------------------- runners


def _source_files(repo: Path, language: str) -> list[str]:
    patterns = ["*.py"] if language == "python" else [f"*{suffix}" for suffix in JS_SUFFIXES]
    listed = subprocess.run(
        ["git", "ls-files", *patterns], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.split("\n")
    files = [
        rel
        for rel in listed
        if rel
        and not rel.endswith((".d.ts", ".d.cts", ".d.mts"))
        and "/test" not in rel
        and not rel.startswith(("test", "docs", "examples"))
        and (repo / rel).is_file()
    ]
    return files


def run_incremental(
    tool: Tool, source: Path, language: str, work: Path, iterations: int, seed: int
) -> dict[str, Any]:
    repo = work / tool.key / source.name
    _fresh_copy(source, repo)
    rc, err, seconds, rss, size = tool.index(repo)
    result: dict[str, Any] = {
        "language": language,
        "index_seconds": round(seconds, 2),
        "index_returncode": rc,
        "rows": [],
    }
    if rc != 0:
        result["index_error"] = err
        tool.cleanup()
        return result
    files = _source_files(repo, language)
    for iteration in range(iterations):
        edit = probe_edit(language, iteration)
        file_a, file_b = choose_probe_files(files, iteration, seed)
        with (repo / file_a).open("a", encoding="utf-8", newline="") as handle:
            handle.write(edit.definition + edit.same_file_caller)
        with (repo / file_b).open("a", encoding="utf-8", newline="") as handle:
            handle.write(edit.cross_file_caller)
        rc, err, seconds, rss = tool.refresh(repo)
        answer = tool.query(repo, edit.name)
        result["rows"].append(
            {
                "iteration": iteration,
                "rc": rc,
                "seconds": round(seconds, 3),
                "peak_rss_mb": round(rss / 2**20, 1),
                "definition_ok": answer.path == file_a,
                "same_file_ok": file_a in answer.callers,
                "cross_file_ok": file_b in answer.callers,
            }
        )
    result["summary"] = summarize_refresh(result["rows"])
    tool.cleanup()
    return result


def run_robustness(
    tool: Tool, work: Path, source: Path, manifest: dict[str, Any]
) -> dict[str, Any]:
    repo = work / tool.key / "robustness"
    repo.parent.mkdir(parents=True, exist_ok=True)
    # symlinks=True keeps the loop and broken link as links instead of following them.
    import shutil

    shutil.copytree(source, repo, symlinks=True, copy_function=shutil.copy)
    rc, err, seconds, rss, size = tool.index(repo)
    result: dict[str, Any] = {
        "index_returncode": rc,
        "survived": rc == 0,
        "index_seconds": round(seconds, 2),
        "index_peak_rss_mb": round(rss / 2**20, 1),
        "index_error": err if rc else "",
    }
    if rc != 0:
        tool.cleanup()
        return result
    probe = tool.query(repo, manifest["probe_name"])
    result["probe_definition_ok"] = probe.path == manifest["probe_definition"]
    result["probe_caller_ok"] = manifest["probe_caller"] in probe.callers
    found = {}
    for name, rel in manifest["valid_symbols"].items():
        answer = tool.query(repo, name)
        found[name] = answer.path == rel
    result["valid_symbols_found"] = found
    result["valid_symbols_rate"] = round(sum(found.values()) / len(found), 3)
    ambiguous = tool.query(repo, manifest["ambiguous_name"])
    result["ambiguity_outcome"] = classify_ambiguity(ambiguous)
    tool.cleanup()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--aspect", choices=("incremental", "robustness", "all"), default="all")
    parser.add_argument("--csegraph", default=str(Path(sys.executable).with_name("csegraph")))
    parser.add_argument("--codegraph")
    parser.add_argument("--codegraphcontext")
    parser.add_argument("--graphify")
    parser.add_argument("--repos", nargs="*", default=list(DEFAULT_REPOS), help="Python repos")
    parser.add_argument("--js-repos", nargs="*", default=list(DEFAULT_JS_REPOS))
    parser.add_argument("--iterations", type=int, default=25)
    parser.add_argument(
        "--slow-iterations",
        type=int,
        default=4,
        help="iterations for tools that take seconds per update (CodeGraphContext)",
    )
    parser.add_argument(
        "--slow-repos",
        nargs="*",
        default=["requests", "click", "flask", "express"],
        help="repositories the slow tools run on",
    )
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args(argv)

    plan = [(rel, "python") for rel in args.repos] + [(rel, "js") for rel in args.js_repos]
    for rel, _ in plan:
        _validate_benchmark_source(REPO_ROOT / rel)
    with tempfile.TemporaryDirectory(prefix="competitor_ops_") as tmp:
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
            "schema_version": "csegraph-competitor-ops-v1",
            "seed": args.seed,
            "incremental": {},
            "robustness": {},
        }

        def save() -> None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

        if args.aspect in ("robustness", "all"):
            source = work / "robustness_source"
            manifest = build_robustness_repo(source)
            report["robustness"]["manifest"] = {
                key: manifest[key] for key in ("probe_name", "ambiguous_name")
            } | {"cases": len(manifest["case_files"])}
            for tool in tools:
                result = run_robustness(tool, work, source, manifest)
                report["robustness"][tool.key] = result
                print(
                    json.dumps(
                        {
                            "robustness": tool.key,
                            **{k: v for k, v in result.items() if k != "valid_symbols_found"},
                        }
                    ),
                    flush=True,
                )
                save()
        if args.aspect in ("incremental", "all"):
            for rel, language in plan:
                source = REPO_ROOT / rel
                for tool in tools:
                    slow = tool.key == "codegraphcontext"
                    if slow and source.name not in args.slow_repos:
                        continue
                    count = args.slow_iterations if slow else args.iterations
                    result = run_incremental(tool, source, language, work, count, args.seed)
                    report["incremental"].setdefault(source.name, {})[tool.key] = result
                    print(
                        json.dumps(
                            {
                                "incremental": source.name,
                                "tool": tool.key,
                                **result.get(
                                    "summary", {"index_returncode": result["index_returncode"]}
                                ),
                            }
                        ),
                        flush=True,
                    )
                    save()
        report["tools"] = {tool.key: tool.version() for tool in tools}
        save()
    print(json.dumps({"report": str(args.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
