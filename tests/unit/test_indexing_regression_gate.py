"""The release indexing gate compares medians of many runs and catches an injected slowdown.

Both sides run the same tree here, so the thresholds are wide: these tests check the gate's
logic, not this machine's timing noise (measured separately; see docs/benchmarks.md).
"""

from __future__ import annotations

from pathlib import Path

from tools.indexing_regression_gate import REPO_ROOT, compare, main


def _fixture(tmp_path: Path) -> Path:
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    (fixture / "a.py").write_text(
        "def f():\n    return g()\n\ndef g():\n    return 1\n", encoding="utf-8"
    )
    return fixture


def test_same_tree_passes_and_reports_every_sample(tmp_path: Path) -> None:
    report = compare(
        REPO_ROOT, REPO_ROOT, [_fixture(tmp_path)], rounds=2, runs=2, warmups=1, threshold=3.0
    )
    assert report["passed"] is True
    (result,) = report["fixtures"].values()
    assert len(result["baseline_samples_ms"]) == 4
    assert len(result["candidate_samples_ms"]) == 4
    assert result["baseline"]["samples"] == 4


def test_an_injected_slowdown_fails_the_gate(tmp_path: Path) -> None:
    report = compare(
        REPO_ROOT,
        REPO_ROOT,
        [_fixture(tmp_path)],
        rounds=2,
        runs=2,
        warmups=1,
        threshold=1.5,
        inflate=2.0,  # the candidate takes three times as long
    )
    assert report["passed"] is False
    (result,) = report["fixtures"].values()
    assert result["regressed"] is True
    assert result["median_ratio"] > 1.5


def test_main_exits_nonzero_and_writes_the_report(tmp_path: Path) -> None:
    output = tmp_path / "gate.json"
    code = main(
        [
            "--baseline-root",
            str(REPO_ROOT),
            "--fixtures",
            str(_fixture(tmp_path)),
            "--rounds",
            "2",
            "--runs",
            "1",
            "--warmups",
            "0",
            "--threshold",
            "1.5",
            "--inflate",
            "2.0",
            "--output",
            str(output),
        ]
    )
    assert code == 1
    assert output.is_file()
