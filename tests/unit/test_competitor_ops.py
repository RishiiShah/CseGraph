from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from tools.benchmarks.competitor_ops import (
    ProbeEdit,
    build_robustness_repo,
    choose_probe_files,
    probe_edit,
    summarize_refresh,
)


def test_python_probe_defines_and_calls_unique_names() -> None:
    edit = probe_edit("python", 7)
    assert isinstance(edit, ProbeEdit)
    assert edit.name == "qa_probe_fn_7"
    for source in (edit.definition, edit.same_file_caller, edit.cross_file_caller):
        ast.parse(source)
    assert f"def {edit.name}" in edit.definition
    assert f"{edit.name}(" in edit.same_file_caller
    assert f"{edit.name}(" in edit.cross_file_caller
    assert edit.same_file_caller != edit.cross_file_caller


def test_javascript_probe_uses_plain_function_syntax() -> None:
    edit = probe_edit("js", 3)
    assert edit.definition.strip().startswith("function qa_probe_fn_3")
    assert "export" not in edit.definition + edit.same_file_caller + edit.cross_file_caller


def test_probe_names_are_unique_per_iteration() -> None:
    names = {probe_edit("python", i).name for i in range(50)}
    assert len(names) == 50


def test_choose_probe_files_is_deterministic_and_distinct() -> None:
    files = [f"src/m{i}.py" for i in range(20)]
    first = choose_probe_files(files, iteration=4, seed=11)
    second = choose_probe_files(files, iteration=4, seed=11)
    assert first == second
    assert first[0] != first[1]
    assert set(first) <= set(files)
    assert choose_probe_files(files, iteration=5, seed=11) != first


def test_choose_probe_files_needs_two_files() -> None:
    with pytest.raises(ValueError, match="two"):
        choose_probe_files(["only.py"], iteration=0, seed=1)


def test_summarize_refresh_reports_percentiles_and_correctness() -> None:
    rows = [
        {
            "seconds": 1.0,
            "rc": 0,
            "definition_ok": True,
            "same_file_ok": True,
            "cross_file_ok": False,
        },
        {
            "seconds": 2.0,
            "rc": 0,
            "definition_ok": True,
            "same_file_ok": True,
            "cross_file_ok": True,
        },
        {
            "seconds": 3.0,
            "rc": 1,
            "definition_ok": False,
            "same_file_ok": False,
            "cross_file_ok": False,
        },
        {
            "seconds": 4.0,
            "rc": 0,
            "definition_ok": True,
            "same_file_ok": False,
            "cross_file_ok": False,
        },
    ]
    summary = summarize_refresh(rows)
    assert summary["iterations"] == 4
    assert summary["failures"] == 1
    assert summary["seconds_p50"] == 2.5
    assert summary["definition_rate"] == 0.75
    assert summary["same_file_rate"] == 0.5
    assert summary["cross_file_rate"] == 0.25


def test_robustness_repo_contains_every_hostile_case(tmp_path: Path) -> None:
    manifest = build_robustness_repo(tmp_path / "repo")
    repo = tmp_path / "repo"
    names = {path.name for path in repo.rglob("*") if path.is_file() or path.is_symlink()}
    for expected in manifest["case_files"]:
        assert (repo / expected).exists() or (repo / expected).is_symlink(), expected
    assert "good_core.py" in names and "good_user.py" in names
    assert any(not name.isascii() for name in names), "needs a non-ASCII filename"
    assert (repo / "syntax_error.py").read_text().startswith("def broken(")
    assert b"\x00" in (repo / "binary.py").read_bytes()
    assert (repo / "latin1.py").read_bytes().count(b"\xe9") >= 1
    assert (repo / "huge_functions.py").stat().st_size > 1_000_000
    assert (repo / "loop").is_symlink()
    assert (repo / "broken_link.py").is_symlink() and not (repo / "broken_link.py").exists()
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.split("\n")
    assert "good_core.py" in tracked


def test_robustness_manifest_names_the_resilience_probe(tmp_path: Path) -> None:
    manifest = build_robustness_repo(tmp_path / "repo")
    assert manifest["probe_name"] == "good_target"
    assert manifest["probe_definition"] == "good_core.py"
    assert manifest["probe_caller"] == "good_user.py"
    good = (tmp_path / "repo" / "good_core.py").read_text()
    assert "def good_target" in good
