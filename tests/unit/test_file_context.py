from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.core.models import ContextRequest
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService
from csegraph._core.retrieval.file_context import FILE_CONTEXT_SCHEMA, FileContextService
from csegraph._core.retrieval.file_graph import file_impact, pack_files
from csegraph._core.retrieval.token_budget import DEFAULT_ENCODING, count_payload_tokens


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


def test_file_context_source_mode_never_excludes_code(tmp_path: Path):
    repo, db = _project(tmp_path)
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit helper", repo=str(repo), target="helper", source_mode="never")
    )
    assert payload["target"]["code"] is None
    assert payload["files"]
    assert all(item["form"] != "code" and "code" not in item for item in payload["files"])


def test_minimum_file_budget_keeps_required_source_before_redundant_outline(tmp_path: Path):
    repo, db = _project(tmp_path)
    payload = FileContextService(db).retrieve(
        ContextRequest(
            task="Show only the definition of helper",
            repo=str(repo),
            target="helper",
            token_budget=256,
        )
    )
    assert payload["status"] == "ready"
    assert "return 1" in payload["target"]["code"]
    assert count_payload_tokens(payload, DEFAULT_ENCODING) <= 256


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
    assert packed["status"] == "partial"


def test_ambiguous_target_lists_candidates_without_guessing(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "one.py").write_text("def main():\n    return 1\n")
    (repo / "two.py").write_text("def main():\n    return 2\n")
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit main", repo=str(repo), target="main")
    )
    assert payload["status"] == "ambiguous"
    assert payload["target"] is None
    assert payload["files"] == []
    assert payload["references"] == []
    assert len(payload["candidates"]) == 2
    assert {c["path"] for c in payload["candidates"]} == {"one.py", "two.py"}
    assert payload["next"]["tool"] == "csegraph_context"
    assert payload["next"]["arguments"] == {"contract": "file"}


def _index(tmp_path: Path, sources: dict[str, str]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    for name, source in sources.items():
        (repo / name).write_text(source)
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    return repo, db


def test_ambiguous_target_returns_code_of_same_name_definitions_only(tmp_path: Path):
    repo, db = _index(
        tmp_path,
        {
            "one.py": "def slugify(value):\n    return value.lower()\n",
            "two.py": "def slugify(text):\n    return 'two'\n",
            "three.py": "def check_slugify_unicode():\n    return 'slugify unicode'\n",
        },
    )
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Fix slugify unicode", repo=str(repo), target="slugify")
    )
    assert payload["status"] == "ambiguous"
    assert payload["target"] is None
    found = {item["path"]: item for item in payload["candidates"]}
    assert set(found) == {"one.py", "two.py"}
    assert found["one.py"]["lines"] == [1, 2]
    assert "return value.lower()" in found["one.py"]["code"]
    assert "return 'two'" in found["two.py"]["code"]
    assert payload["tokens"] == count_payload_tokens(payload, DEFAULT_ENCODING) <= 2000


def test_ambiguous_methods_return_code(tmp_path: Path):
    repo, db = _index(
        tmp_path,
        {
            "one.py": "class One:\n    def save(self):\n        return 1\n",
            "two.py": "class Two:\n    def save(self):\n        return 2\n",
        },
    )
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit save", repo=str(repo), target="save")
    )
    assert payload["status"] == "ambiguous"
    assert {item["path"] for item in payload["candidates"]} == {"one.py", "two.py"}
    assert all("def save" in item["code"] for item in payload["candidates"])


def test_ambiguous_target_source_mode_never_excludes_code(tmp_path: Path):
    repo, db = _index(
        tmp_path, {"one.py": "def main():\n    return 1\n", "two.py": "def main():\n    return 2\n"}
    )
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit main", repo=str(repo), target="main", source_mode="never")
    )
    assert len(payload["candidates"]) == 2
    assert all("code" not in item for item in payload["candidates"])


@pytest.mark.parametrize("body_lines", [60, 400])
def test_ambiguous_target_returns_all_candidate_code_or_none(tmp_path: Path, body_lines: int):
    big = "def main():\n" + "    print('a long enough line')\n" * body_lines
    repo, db = _index(tmp_path, {"one.py": "def main():\n    return 1\n", "two.py": big})
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit main", repo=str(repo), target="main", token_budget=512)
    )
    assert {item["path"] for item in payload["candidates"]} == {"one.py", "two.py"}
    assert all("code" not in item for item in payload["candidates"])
    assert payload["tokens"] == count_payload_tokens(payload, DEFAULT_ENCODING) <= 512


def test_ambiguous_target_with_many_definitions_reports_truncation(tmp_path: Path):
    repo, db = _index(tmp_path, {f"mod_{n}.py": f"def main():\n    return {n}\n" for n in range(7)})
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit main", repo=str(repo), target="main")
    )
    assert len(payload["candidates"]) == 5
    assert all("code" not in item for item in payload["candidates"])
    assert "more exist" in payload["next"]["reason"]


def test_unknown_target_never_resolves_to_a_task_match(tmp_path: Path):
    repo, db = _project(tmp_path)
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit outer", repo=str(repo), target="nosuchthing")
    )
    assert payload["status"] == "needs_target"
    assert payload["target"] is None
    assert payload["files"] == [] and payload["references"] == []
    assert [item["path"] for item in payload["candidates"]] == ["c.py"]
    assert all("code" not in item for item in payload["candidates"])
    assert "No symbol or file matches" in payload["next"]["reason"]


def test_unique_partial_target_still_resolves(tmp_path: Path):
    repo, db = _project(tmp_path)
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit it", repo=str(repo), target="help")
    )
    assert payload["target"]["name"] == "helper"


def test_refresh_attaches_file_context_for_changed_files(tmp_path: Path):
    from csegraph._core.index.services import RefreshService

    repo, db = _project(tmp_path)
    (repo / "b.py").write_text("def helper():\n    return 2\n")
    result = RefreshService(db).refresh(context_token_budget=4000)
    assert result.file_context is not None
    assert result.file_context["schema_version"] == FILE_CONTEXT_SCHEMA
    seen = {item["path"] for item in result.file_context["files"]} | {
        line.split(" ", 1)[0] for line in result.file_context["references"]
    }
    assert {"b.py", "a.py"} <= seen
    assert result.context is not None


@pytest.mark.parametrize("budget", [256, 800])
def test_file_context_budget_includes_envelope_and_omissions(tmp_path: Path, budget: int):
    repo, db = _project(tmp_path)
    payload = FileContextService(db).retrieve(
        ContextRequest(
            task="Edit helper " + "very long task " * 500,
            repo=str(repo),
            target="helper",
            token_budget=budget,
        )
    )
    assert count_payload_tokens(payload, DEFAULT_ENCODING) <= budget
    assert payload["tokens"] == count_payload_tokens(payload, DEFAULT_ENCODING)
    assert "task" in payload["metadata_omitted"]
    assert payload["forms"] == {
        "code": sum(item["form"] == "code" for item in payload["files"]),
        "outline": sum(item["form"] == "outline" for item in payload["files"]),
        "reference": len(payload["references"]),
    }


def test_file_context_compacts_many_omissions(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "base.py").write_text("def helper():\n    return 1\n")
    for number in range(80):
        (repo / f"dependent_{number:03d}.py").write_text("from base import helper\n")
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    payload = FileContextService(db).retrieve(
        ContextRequest(task="Edit base.py", repo=str(repo), target="base.py", token_budget=256)
    )
    assert count_payload_tokens(payload, DEFAULT_ENCODING) <= 256
    assert payload["tokens"] == count_payload_tokens(payload, DEFAULT_ENCODING)
    assert payload["status"] == "partial"
    returned = len(payload["files"]) + len(payload["references"])
    omitted = sum(item.get("count", 1) for item in payload["omitted"])
    assert returned + omitted + payload["more"]["count"] == 81


def test_file_context_compacts_oversized_metadata_at_minimum_budget(tmp_path: Path):
    request = ContextRequest(task="long task " * 2000, repo=str(tmp_path), token_budget=256)
    payload = FileContextService(tmp_path / "index.db")._envelope(
        request,
        status="refresh_required",
        budget=256,
        started=0,
        target={"id": "long target " * 2000, "code": "long code " * 2000},
        candidates=[{"id": "candidate " * 2000}],
        warnings=["warning " * 2000],
        next_action={"tool": "refresh", "arguments": {"repo": "repo " * 2000}},
        packed={"omitted": [{"path": "long path " * 1000} for _ in range(80)]},
    )
    assert count_payload_tokens(payload, DEFAULT_ENCODING) <= 256
    assert payload["tokens"] == count_payload_tokens(payload, DEFAULT_ENCODING)
    assert payload["omitted"][0]["count"] == 80
    assert payload["metadata_omitted"]


def test_file_context_preserves_recovery_when_task_is_oversized(tmp_path: Path):
    request = ContextRequest(task="long task " * 2000, repo=str(tmp_path), token_budget=256)
    payload = FileContextService(tmp_path / "index.db")._envelope(
        request,
        status="refresh_required",
        budget=256,
        started=0,
        next_action={"tool": "csegraph_refresh"},
    )
    assert payload["next"] == {"tool": "csegraph_refresh"}
    assert "task" in payload["metadata_omitted"]


def test_file_context_keeps_target_identity_when_code_exceeds_budget(tmp_path: Path):
    request = ContextRequest(task="edit", repo=str(tmp_path), token_budget=256)
    payload = FileContextService(tmp_path / "index.db")._envelope(
        request,
        status="ready",
        budget=256,
        started=0,
        target={"id": "helper", "path": "a.py", "code": "large code " * 2000},
    )
    assert payload["target"]["id"] == "helper"
    assert payload["target"]["code"] is None
    assert "target.code" in payload["metadata_omitted"]
    assert count_payload_tokens(payload, DEFAULT_ENCODING) <= 256
