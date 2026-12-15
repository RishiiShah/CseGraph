"""Release gate: is indexing slower than in the previous release?

The fixtures index in tens of milliseconds, where one timing is mostly noise: the old gate
compared one sample per fixture and failed releases 2.2.0 and 2.3.0 on noise (the same version's
median varied about 20% between rounds). This gate takes many samples of each tree and compares
medians:

* each sample is one cold in-process `IndexService.index` of a fresh copy into a fresh database
  (no parse cache), timed with `perf_counter`;
* the two trees run in alternating rounds in separate processes, each with discarded warm-up
  runs, so machine drift (thermal, other jobs) affects both alike;
* a fixture fails when the candidate's median exceeds the baseline's median by more than
  `--threshold` (default 10%).

Run: python tools/indexing_regression_gate.py --baseline-root OLD_TREE [--candidate-root .]
Exit code 1 when any fixture regresses; a JSON report goes to --output.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURES = ("benchmarks/fixtures/adaptive_pr", "benchmarks/fixtures/adaptive_js_ts")


def _worker(root: Path, fixture: Path, runs: int, warmups: int, inflate: float) -> None:
    """Print one JSON list of index times (ms) for `fixture`, using the csegraph in `root`."""
    # Import the tree under test, not an editable install of another tree.
    sys.meta_path[:] = [
        finder
        for finder in sys.meta_path
        if "editable" not in (getattr(finder, "__module__", "") + repr(finder)).lower()
    ]
    sys.path[:] = [p for p in sys.path if Path(p).resolve() != REPO_ROOT]
    sys.path.insert(0, str(root))
    import csegraph

    module_path = Path(csegraph.__file__).resolve()
    if not module_path.is_relative_to(root.resolve()):
        raise SystemExit(f"imported {module_path}, expected a module under {root}")
    from csegraph._core.index.services import IndexService

    samples = []
    with tempfile.TemporaryDirectory(prefix="index_gate_") as tmp:
        repo = Path(tmp) / "repo"
        shutil.copytree(fixture, repo, copy_function=shutil.copy)
        for number in range(warmups + runs):
            db = Path(tmp) / f"run{number}" / "index.db"
            db.parent.mkdir()
            started = time.perf_counter()
            IndexService(str(db)).index(repo)
            elapsed = time.perf_counter() - started
            if inflate:  # validation only: simulate a regression of `inflate` (0.2 = 20%)
                time.sleep(elapsed * inflate)
                elapsed *= 1 + inflate
            if number >= warmups:
                samples.append(round(elapsed * 1000, 3))
    print(json.dumps(samples))


def _samples(root: Path, fixture: Path, runs: int, warmups: int, inflate: float) -> list[float]:
    argv = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        str(root),
        str(fixture),
        str(runs),
        str(warmups),
        str(inflate),
    ]
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    result = subprocess.run(argv, capture_output=True, text=True, env=env, check=False)
    if result.returncode != 0:
        raise SystemExit(f"worker for {root} failed:\n{result.stderr[-2000:]}")
    return [float(value) for value in json.loads(result.stdout.strip().splitlines()[-1])]


def _summary(samples: list[float]) -> dict[str, float]:
    quartiles = statistics.quantiles(samples, n=4)
    return {
        "samples": len(samples),
        "median_ms": round(statistics.median(samples), 3),
        "q1_ms": round(quartiles[0], 3),
        "q3_ms": round(quartiles[2], 3),
        "min_ms": round(min(samples), 3),
    }


def compare(
    baseline: Path,
    candidate: Path,
    fixtures: list[Path],
    *,
    rounds: int,
    runs: int,
    warmups: int,
    threshold: float,
    inflate: float = 0.0,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for fixture in fixtures:
        times: dict[str, list[float]] = {"baseline": [], "candidate": []}
        for number in range(rounds):
            order = ("baseline", "candidate") if number % 2 == 0 else ("candidate", "baseline")
            for label in order:
                root = baseline if label == "baseline" else candidate
                times[label] += _samples(
                    root, fixture, runs, warmups, inflate if label == "candidate" else 0.0
                )
        base, cand = _summary(times["baseline"]), _summary(times["candidate"])
        ratio = cand["median_ms"] / base["median_ms"]
        results[str(fixture)] = {
            "baseline": base,
            "candidate": cand,
            "baseline_samples_ms": times["baseline"],
            "candidate_samples_ms": times["candidate"],
            "median_ratio": round(ratio, 3),
            "regressed": ratio > threshold,
        }
    return {
        "threshold": threshold,
        "rounds": rounds,
        "runs_per_round": runs,
        "fixtures": results,
        "passed": not any(r["regressed"] for r in results.values()),
    }


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--worker":
        root, fixture, runs, warmups, inflate = argv[1:6]
        _worker(Path(root), Path(fixture), int(runs), int(warmups), float(inflate))
        return 0
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--baseline-root", type=Path, required=True)
    parser.add_argument("--candidate-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--fixtures", nargs="+", default=list(DEFAULT_FIXTURES))
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--runs", type=int, default=5, help="timed runs per round and tree")
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--threshold", type=float, default=1.10)
    parser.add_argument("--inflate", type=float, default=0.0, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    fixtures = [(args.candidate_root / f).resolve() for f in args.fixtures]
    report = compare(
        args.baseline_root.resolve(),
        args.candidate_root.resolve(),
        fixtures,
        rounds=args.rounds,
        runs=args.runs,
        warmups=args.warmups,
        threshold=args.threshold,
        inflate=args.inflate,
    )
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    for fixture, result in report["fixtures"].items():
        verdict = "REGRESSED" if result["regressed"] else "ok"
        print(
            f"{verdict:9} {Path(fixture).name}: candidate median {result['candidate']['median_ms']} ms"
            f" / baseline {result['baseline']['median_ms']} ms = {result['median_ratio']}"
        )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
