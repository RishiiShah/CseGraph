from __future__ import annotations

from pathlib import Path

from csegraph._core.core.models import ContextRequest
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService
from csegraph._core.retrieval.file_context import FILE_CONTEXT_SCHEMA, FileContextService
from csegraph._core.retrieval.file_graph import file_impact, pack_files


def _project(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "b.py").write_text("def helper():\n    return 1\n")
    (repo / "a.py").write_text("from b import helper\n\ndef entry():\n    return helper()\n")
    (repo / "c.py").write_text("import a\n\ndef outer():\n    return a.entry()\n")
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    return repo, db


def test_file_contract_is_default_and_covers_dependents(tmp_path: Path):
    repo, db = _project(tmp_path)
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit helper", repo=str(repo), target="helper")
    )
    assert payload["schema_version"] == FILE_CONTEXT_SCHEMA == "csegraph-context-v6"
    assert payload["token_budget"] == 2000
    assert payload["status"] == "ready"
    assert payload["target"]["path"] == "b.py"
    paths = {item["path"] for item in payload["files"]} | {
        line.split(" ", 1)[0] for line in payload["references"]
    }
    assert paths == {"b.py", "a.py", "c.py"}
    assert "def helper():" in payload["target"]["code"]
    changed = next(item for item in payload["files"] if item["path"] == "b.py")
    assert changed["form"] in {"code", "outline"}


def test_unresolved_task_returns_needs_target_with_candidates(tmp_path: Path):
    repo, db = _project(tmp_path)
    payload = FileContextService(db).retrieve(
        ContextRequest(task="zzz qqq nothing matches", repo=str(repo))
    )
    assert payload["status"] == "needs_target"
    assert payload["files"] == [] and payload["references"] == []


def test_reference_fanout_cap_reports_count_by_distance(tmp_path: Path):
    repo, db = _project(tmp_path)
    index = ProjectIndex(db)
    try:
        hits = file_impact(
            index, [str(index.conn.execute("SELECT id FROM files WHERE path='b.py'").fetchone()[0])]
        )
        packed = pack_files(repo, hits, token_budget=10_000, index=index, max_references=1)
    finally:
        index.close()
    assert packed["more"]["count"] == len(hits) - 1
    assert sum(packed["more"]["by_distance"].values()) == packed["more"]["count"]
    assert len(packed["files"]) + len(packed["references"]) == 1
