from __future__ import annotations

from pathlib import Path

import pytest

from csegraph import ContextRequest, ContextService, IndexService
from csegraph._core.retrieval.file_context import FileContextService
from csegraph._core.retrieval.token_budget import response_tokens


def _repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "leaf.py").write_text("def leaf():\n    return 1\n", encoding="utf-8")
    (repo / "mid.py").write_text(
        "from leaf import leaf\n\ndef mid():\n    return leaf()\n", encoding="utf-8"
    )
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    return repo, db


def _roles(repo: Path, db: str, task: str) -> dict[str, str]:
    result = ContextService(db).retrieve(ContextRequest(repo=str(repo), task=task))
    return {item.symbol: item.role for item in result.slices}


@pytest.mark.parametrize(
    "task",
    [
        "What calls leaf",
        "Who calls leaf?",
        "Which functions call leaf",
        "Where is leaf called",
        "Show usages of leaf",
    ],
)
def test_plain_caller_questions_return_callers(tmp_path: Path, task: str):
    repo, db = _repo(tmp_path)
    assert _roles(repo, db, task).get("mid") == "caller"


def test_file_contract_keeps_oversized_caller_as_outline(tmp_path: Path):
    repo, db = _repo(tmp_path)
    body = "".join(f"    v{i} = leaf() + {i}\n" for i in range(400))
    (repo / "mid.py").write_text(
        f"from leaf import leaf\n\ndef mid():\n{body}    return v0\n", encoding="utf-8"
    )
    IndexService(db).index(repo)

    payload = FileContextService(db).retrieve(
        ContextRequest(repo=str(repo), task="What calls leaf", contract="file")
    )

    caller = next(item for item in payload["files"] if item["path"] == "mid.py")
    assert caller["form"] == "outline"
    assert [entry["name"] for entry in caller["outline"]] == ["mid"]
    assert payload["status"] == "partial"
    assert payload["tokens"] <= payload["token_budget"]


@pytest.mark.parametrize(
    "task", ["Debug leaf and inspect its callers", "Fix a bug in leaf", "Change leaf"]
)
def test_tasks_that_change_the_target_get_its_whole_body(tmp_path: Path, task: str):
    repo, db = _repo(tmp_path)
    result = ContextService(db).retrieve(ContextRequest(repo=str(repo), task=task))
    target = next(item for item in result.slices if item.role == "target")
    assert target.code.splitlines() == ["def leaf():", "    return 1"]


def test_oversized_target_still_returns_its_callers(tmp_path: Path):
    repo, db = _repo(tmp_path)
    body = "".join(f"    v{i} = {i}\n" for i in range(400))
    (repo / "leaf.py").write_text(f"def leaf():\n{body}    return v0\n", encoding="utf-8")
    IndexService(db).index(repo)

    result = ContextService(db).retrieve(
        ContextRequest(repo=str(repo), task="Where is leaf called")
    )

    roles = {item.symbol: item.role for item in result.slices}
    assert roles == {"leaf": "target", "mid": "caller"}
    assert result.status.value == "partial"
    assert result.missing[0]["kind"] == "target_source"


def test_requested_tests_outrank_the_target_body_when_both_do_not_fit(tmp_path: Path):
    repo, db = _repo(tmp_path)
    body = "".join(f"    v{i} = {i}\n" for i in range(60))
    (repo / "leaf.py").write_text(f"def leaf():\n{body}    return v0\n", encoding="utf-8")
    (repo / "test_leaf.py").write_text(
        "from leaf import leaf\n\ndef test_leaf():\n    assert leaf() == 0\n", encoding="utf-8"
    )
    IndexService(db).index(repo)
    task = "Change leaf and verify its test behavior"
    full = ContextService(db).retrieve(ContextRequest(repo=str(repo), task=task, token_budget=4000))
    assert {item.role for item in full.slices} == {"target", "test"}

    budget = response_tokens(full) - 20
    result = ContextService(db).retrieve(
        ContextRequest(repo=str(repo), task=task, token_budget=budget)
    )

    roles = {item.symbol: item.role for item in result.slices}
    assert roles == {"leaf": "target", "test_leaf": "test"}
    assert result.slices[0].code == "def leaf():\n"
    assert result.status.value == "partial"
    assert result.next["arguments"]["token_budget"] >= response_tokens(full)
    assert response_tokens(result) <= budget


@pytest.mark.parametrize(
    "task",
    [
        "What does mid call",
        "Which functions does mid call?",
        "What does mid depend on",
        "What is called by mid",
    ],
)
def test_plain_dependency_questions_return_dependencies(tmp_path: Path, task: str):
    repo, db = _repo(tmp_path)
    roles = _roles(repo, db, task)
    assert roles.get("leaf") == "dependency"
    assert "caller" not in roles.values()
