import sqlite3

from csegraph._core.status import StatusService


def test_status_reports_old_schema_instead_of_failing(tmp_path):
    db = tmp_path / "index.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT)")
        conn.executemany(
            "INSERT INTO metadata VALUES(?, ?)",
            [("schema_version", "csegraph-sqlite-v12"), ("root_dir", str(tmp_path))],
        )
    result = StatusService(db).status()
    assert result.schema_version == "csegraph-sqlite-v12"
    assert any("Schema mismatch" in warning for warning in result.warnings)
