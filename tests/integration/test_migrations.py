from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest

from csegraph import IndexRequiredError, IndexService
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.schema import SCHEMA_USER_VERSION, SCHEMA_VERSION

EXPECTED_TABLES = {
    "metadata",
    "files",
    "symbols",
    "edges",
    "imports",
    "import_bindings",
    "edge_occurrences",
    "summaries",
    "module_lookup",
    "symbol_lookup",
    "lexical_documents",
    "lexical_index",
    "refresh_leases",
    "file_edges",
}


def _old_index(path: Path, marker: str = "preserve-me") -> bytes:
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(
            f"""
            CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO metadata VALUES('schema_version', 'csegraph-sqlite-v10');
            CREATE TABLE legacy_payload (value TEXT NOT NULL);
            INSERT INTO legacy_payload VALUES('{marker}');
            """
        )
    return path.read_bytes()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    return repo


@pytest.mark.parametrize("lease_state", ["owned", "other-owner", "missing-table"])
def test_index_lease_check_closes_connection(tmp_path: Path, monkeypatch, lease_state):
    from csegraph._core.index import services

    db = tmp_path / "index.db"
    conn = sqlite3.connect(db)
    try:
        if lease_state != "missing-table":
            conn.execute("CREATE TABLE refresh_leases (repo_root, owner, expires_at)")
            conn.execute(
                "INSERT INTO refresh_leases VALUES (?, ?, ?)",
                ("repo", "owner" if lease_state == "owned" else "other", time.time() + 60),
            )
            conn.commit()
        # Retain the connection so garbage collection cannot hide a leaked handle.
        monkeypatch.setattr(services.sqlite3, "connect", lambda _path: conn)
        assert services._target_lease_owned(db, "repo", "owner") == (lease_state == "owned")
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")
    finally:
        conn.close()


def test_old_schema_is_never_migrated(tmp_path: Path):
    db = tmp_path / "old.db"
    _old_index(db)
    index = ProjectIndex(db)
    try:
        with pytest.raises(IndexRequiredError) as exc_info:
            index.initialize_schema()
    finally:
        index.close()

    with sqlite3.connect(db) as conn:
        version = conn.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
        marker = conn.execute("SELECT value FROM legacy_payload").fetchone()
    assert version == ("csegraph-sqlite-v10",)
    assert marker == ("preserve-me",)
    assert exc_info.value.to_payload()["next"]["tool"] == "csegraph_index"


def test_index_replaces_old_database_with_valid_current_schema(tmp_path: Path):
    repo = _repo(tmp_path)
    db = repo / ".csegraph" / "index.db"
    db.parent.mkdir()
    _old_index(db)

    IndexService(db).index(repo)

    with sqlite3.connect(db) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if not row[0].startswith(("sqlite_", "lexical_index_"))
        }
        views = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")}
        version = conn.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
        user_version = conn.execute("PRAGMA user_version").fetchone()
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        foreign_keys = conn.execute("PRAGMA foreign_key_check").fetchall()

    assert tables == EXPECTED_TABLES
    assert views == {"entities"}
    assert version == (SCHEMA_VERSION,)
    assert user_version == (SCHEMA_USER_VERSION,)
    assert integrity == ("ok",)
    assert foreign_keys == []
    assert not list(db.parent.glob(f".{db.name}.*.building*"))


LEXICAL_TRIGGERS = {"lexical_documents_ai", "lexical_documents_ad", "lexical_documents_au"}
_INSERT_DOCUMENT = (
    "INSERT INTO lexical_documents(node_id, name, path, signature, docstring, summary, source)"
    " VALUES(?, ?, 'app.py', '', '', '', '')"
)


def _matches(index: ProjectIndex, term: str) -> list[str]:
    rows = index.conn.execute(
        "SELECT node_id FROM lexical_index WHERE lexical_index MATCH ?", (term,)
    )
    return [row["node_id"] for row in rows]


def _lexical_triggers(index: ProjectIndex) -> set[str]:
    rows = index.conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'lexical_documents'"
    )
    return {row["name"] for row in rows}


def _index_names(index: ProjectIndex) -> set[str]:
    rows = index.conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name GLOB 'idx_*'"
    )
    return {str(row["name"]) for row in rows}


def test_lexical_documents_triggers_keep_fts_in_sync(tmp_path: Path):
    assert SCHEMA_VERSION == "csegraph-sqlite-v13"
    assert SCHEMA_USER_VERSION == 13
    index = ProjectIndex(tmp_path / "index.db")
    try:
        index.initialize_schema()
        index.conn.execute(_INSERT_DOCUMENT, ("symbol:alpha", "alpha"))
        index.conn.commit()
        assert _matches(index, "alpha") == ["symbol:alpha"]

        index.conn.execute(
            "UPDATE lexical_documents SET name = 'beta' WHERE node_id = 'symbol:alpha'"
        )
        index.conn.commit()
        assert _matches(index, "alpha") == []
        assert _matches(index, "beta") == ["symbol:alpha"]

        index.conn.execute("DELETE FROM lexical_documents WHERE node_id = 'symbol:alpha'")
        index.conn.commit()
        assert _matches(index, "beta") == []
        assert _lexical_triggers(index) == LEXICAL_TRIGGERS
    finally:
        index.close()


def test_bulk_lexical_build_rebuilds_fts_and_restores_triggers(tmp_path: Path):
    index = ProjectIndex(tmp_path / "index.db")
    try:
        index.initialize_schema()
        index.begin_bulk_lexical_write()
        index.conn.execute(_INSERT_DOCUMENT, ("symbol:bulk", "bulk_target"))
        assert _matches(index, "bulk_target") == []
        index.finish_bulk_lexical_write()
        assert _matches(index, "bulk_target") == ["symbol:bulk"]
        assert _lexical_triggers(index) == LEXICAL_TRIGGERS
    finally:
        index.close()


def test_v12_foreign_key_deletes_use_occurrence_indexes(tmp_path: Path):
    db = tmp_path / "index.db"
    index = ProjectIndex(db)
    try:
        index.initialize_schema()
        file_plan = [
            str(row["detail"])
            for row in index.conn.execute(
                "EXPLAIN QUERY PLAN DELETE FROM files WHERE id = ?",
                ("file::app.py",),
            )
        ]
        symbol_plan = [
            str(row["detail"])
            for row in index.conn.execute(
                "EXPLAIN QUERY PLAN DELETE FROM symbols WHERE id = ?",
                ("symbol::app.py::function::run",),
            )
        ]
    finally:
        index.close()

    assert not any("SCAN edge_occurrences" in detail for detail in file_plan)
    assert not any("SCAN edge_occurrences" in detail for detail in symbol_plan)
    assert any("idx_edge_occurrences_source_file" in detail for detail in file_plan)
    assert any("idx_edge_occurrences_enclosing_symbol" in detail for detail in symbol_plan)


def test_bulk_build_defers_and_restores_secondary_indexes(tmp_path: Path):
    index = ProjectIndex(tmp_path / "index.db")
    try:
        index.initialize_schema()
        expected = _index_names(index)
        index.begin_bulk_secondary_index_write()
        deferred = _index_names(index)
        index.finish_bulk_secondary_index_write()
        restored = _index_names(index)
    finally:
        index.close()
    assert expected
    assert deferred == set()
    assert restored == expected


def test_disposable_build_restores_durable_pragmas_before_publish(tmp_path: Path):
    db = tmp_path / "index.db"
    index = ProjectIndex(db)
    try:
        index.begin_disposable_build()
        assert index.conn.execute("PRAGMA journal_mode").fetchone()[0] == "memory"
        assert index.conn.execute("PRAGMA synchronous").fetchone()[0] == 0

        index.initialize_schema()
        index.finish_disposable_build()

        assert index.conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert index.conn.execute("PRAGMA synchronous").fetchone()[0] == 2
        assert index.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        index.close()


@pytest.mark.parametrize("failing_step", ["finalization", "write"])
def test_failed_rebuild_preserves_old_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing_step: str
):
    repo = _repo(tmp_path)
    db = repo / ".csegraph" / "index.db"
    db.parent.mkdir()
    before = _old_index(db)

    def fail(*_args, **_kwargs):
        raise RuntimeError("injected failure")

    if failing_step == "finalization":
        monkeypatch.setattr(ProjectIndex, "finish_disposable_build", fail, raising=False)
    else:
        monkeypatch.setattr("csegraph._core.index.writer._write_parsed_files", fail)

    with pytest.raises(RuntimeError, match="injected failure"):
        IndexService(db).index(repo)

    assert db.read_bytes() == before
    assert not list(db.parent.glob(f".{db.name}.*.building*"))
