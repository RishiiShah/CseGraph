from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tools.benchmarks.cochange_replay import (
    evaluate_repo,
    extract_paths,
    perturb_symbol,
    sample_cochange_commits,
)


def _init_git_repo(repo: Path) -> None:
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "src" / "core.py").write_text(
        "def compute(x: int) -> int:\n    return x + 1\n", encoding="utf-8"
    )
    (repo / "src" / "caller.py").write_text(
        "from src.core import compute\n\ndef run(x: int) -> int:\n    return compute(x)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_core.py").write_text(
        "from src.caller import run\n\ndef test_run() -> None:\n    assert run(1) == 2\n",
        encoding="utf-8",
    )
    git = ["git", "-c", "user.email=test@example.com", "-c", "user.name=Test"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "add", "-A"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "init"], cwd=repo, check=True)

    (repo / "src" / "core.py").write_text(
        "def compute(x: int) -> int:\n    return x + 2\n", encoding="utf-8"
    )
    (repo / "tests" / "test_core.py").write_text(
        "from src.caller import run\n\ndef test_run() -> None:\n    assert run(1) == 3\n",
        encoding="utf-8",
    )
    subprocess.run([*git, "add", "-A"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "update compute and test"], cwd=repo, check=True)


def test_extract_paths_supports_v5_and_v6():
    assert extract_paths({"files": [{"path": "a.py"}, {"path": "b.py"}, {"path": "a.py"}]}) == [
        "a.py",
        "b.py",
    ]
    assert extract_paths({"slices": [{"path": "c.py"}]}) == ["c.py"]
    assert extract_paths(None) == []


def test_sample_cochange_and_evaluate_fixture_repo(tmp_path: Path):
    fixture = Path(__file__).resolve().parents[2] / "benchmarks" / "fixtures" / "adaptive_pr"
    assert fixture.exists()

    # Build a synthetic git fixture inside tmp_path to test commit sampling & perturbation.
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    commits = sample_cochange_commits(repo, src_prefix="src/", limit=5)
    assert len(commits) == 2
    assert commits[0]["subject"] == "update compute and test"
    assert commits[0]["primary"] == "src/core.py"
    assert commits[0]["expected"] == ["tests/test_core.py"]

    sym = perturb_symbol(repo / "src" / "core.py")
    assert sym == "compute"
    assert "_csegraph_probe = 0" in (repo / "src" / "core.py").read_text(encoding="utf-8")

    # Verify evaluate_repo rejects repo root and accepts allowed benchmark fixtures.
    try:
        evaluate_repo(
            Path(__file__).resolve().parents[2], str(Path(sys.executable).with_name("csegraph"))
        )
    except ValueError:
        pass
    else:
        raise AssertionError("Expected evaluate_repo to reject repository root")
