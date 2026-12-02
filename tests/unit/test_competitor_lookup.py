from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import tiktoken

from tools.benchmarks.competitor_lookup import (
    Answer,
    Target,
    ground_truth,
    main,
    parse_graphify_explain,
    score,
)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "core.py").write_text(
        "class Runner:\n"
        "    def isolated_filesystem(self):\n"
        "        return 1\n"
        "\n"
        "def render_page(x):\n"
        "    return x\n"
        "\n"
        "def unused_helper():\n"
        "    return 2\n"
        "\n"
        "def update(x):\n"
        "    return x\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "use.py").write_text(
        "from pkg.core import Runner, render_page\n"
        "\n"
        "def work():\n"
        "    Runner().isolated_filesystem()\n"
        "    return render_page(1)\n",
        encoding="utf-8",
    )
    (repo / "untracked.py").write_text("def render_page():\n    pass\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "pkg"], cwd=repo, check=True)
    return repo


def test_ground_truth_uses_tracked_unique_called_functions(tmp_path: Path) -> None:
    targets, files = ground_truth(_repo(tmp_path), per_repo=10)
    assert files == 2
    by_name = {target.name: target for target in targets}
    assert set(by_name) == {"isolated_filesystem", "render_page"}
    assert by_name["isolated_filesystem"].qualified == "Runner.isolated_filesystem"
    assert by_name["render_page"].callers == ("pkg/use.py",)
    assert by_name["render_page"].line == 5


def test_score_counts_definition_recall_and_precision() -> None:
    target = Target("f", "f", "a.py", 10, ("b.py", "c.py"))
    result = score(
        target,
        Answer("a.py", 11, {"b.py", "d.py"}, raw="x"),
        tiktoken.get_encoding("o200k_base"),
    )
    assert result["definition_ok"] is True
    assert result["recall"] == 0.5
    assert result["precision"] == 0.5


def test_parse_graphify_explain_reads_source_and_callers() -> None:
    text = (
        "Node: get_auth_from_url()\n"
        "  Source:    src/requests/utils.py L1070\n"
        "Connections (3):\n"
        "  <-- sessions.py [imports] [EXTRACTED] src/requests/sessions.py:L48\n"
        "  <-- .prepare_auth() [calls] [EXTRACTED] src/requests/models.py:L679\n"
        "  <-- test_x() [calls] [EXTRACTED] tests/test_utils.py:L473\n"
    )
    answer = parse_graphify_explain(text)
    assert (answer.path, answer.line) == ("src/requests/utils.py", 1070)
    assert answer.callers == {"src/requests/models.py", "tests/test_utils.py"}


def test_main_rejects_repositories_outside_sandbox(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="sandbox"):
        main(["--repos", "csegraph", "--output", str(tmp_path / "out.json")])
