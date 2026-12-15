"""Rebuild the file-level graph (``file_edges``) from symbol edges, imports and test naming."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path, PurePosixPath

_TOKEN = re.compile(r"[A-Za-z_][\w./-]*")


def rebuild(conn: sqlite3.Connection, root_dir: str | None) -> None:
    """Recompute the file graph from symbol edges and resolved imports.

    Set-based: two statements, no per-file loop. Self-file edges are dropped.
    Endpoints that are not indexed files are dropped.
    """

    conn.execute("DELETE FROM file_edges")
    conn.execute(
        """
        INSERT INTO file_edges(source_file_id, target_file_id, relation, weight)
        SELECT sf, tf, relation, COUNT(*)
        FROM (
            SELECT COALESCE(ss.file_id, e.source) AS sf,
                   COALESCE(ts.file_id, e.target) AS tf,
                   e.relation AS relation
            FROM edges AS e
            LEFT JOIN symbols AS ss ON ss.id = e.source
            LEFT JOIN symbols AS ts ON ts.id = e.target
            WHERE e.relation IN (
                'calls', 'decorates', 'imports', 'inherits', 'tested_by'
            )
        )
        WHERE sf <> tf
          AND sf IN (SELECT id FROM files)
          AND tf IN (SELECT id FROM files)
        GROUP BY sf, tf, relation
        """
    )
    conn.execute(
        """
        INSERT INTO file_edges(source_file_id, target_file_id, relation, weight)
        SELECT file_id, resolved_file_id, 'imports', COUNT(*)
        FROM imports
        WHERE resolved_file_id IS NOT NULL
          AND resolved_file_id <> file_id
        GROUP BY file_id, resolved_file_id
        ON CONFLICT(source_file_id, target_file_id, relation)
        DO UPDATE SET weight = MAX(file_edges.weight, excluded.weight)
        """
    )
    _link_named_tests(conn)
    _link_test_mentions(conn, root_dir)


def _link_named_tests(conn: sqlite3.Connection) -> None:
    """Pair tests/.../test_<stem>.py with <stem>.py.

    Tests that exercise a module through the CLI or a subprocess have no
    import edge. When several modules share the basename, keep the one whose
    directory best matches the test's directory under tests/; skip ties so a
    shared name like utils.py does not link every copy.
    """

    candidates: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for row in conn.execute(
        """
        SELECT t.id AS test_id, t.path AS test_path, m.id AS module_id, m.path AS module_path
        FROM files AS t
        JOIN files AS m ON m.name = substr(t.name, 6)
        WHERE substr(t.name, 1, 5) = 'test_'
          AND t.path LIKE 'tests/%'
          AND m.path NOT LIKE 'tests/%'
          AND m.path NOT LIKE '%/tests/%'
        """
    ):
        key = (str(row["test_id"]), str(row["test_path"]))
        candidates.setdefault(key, []).append((str(row["module_id"]), str(row["module_path"])))
    rows: list[tuple[str, str]] = []
    for (test_id, test_path), modules in candidates.items():
        if len(modules) == 1:
            rows.append((test_id, modules[0][0]))
            continue
        test_dirs = PurePosixPath(test_path).parts[1:-1]
        scores = [(_shared_dir_suffix(test_dirs, path), module_id) for module_id, path in modules]
        best = max(score for score, _ in scores)
        winners = [module_id for score, module_id in scores if score == best]
        if best > 0 and len(winners) == 1:
            rows.append((test_id, winners[0]))
    if rows:
        conn.executemany(
            """
            INSERT INTO file_edges(source_file_id, target_file_id, relation, weight)
            VALUES(?, ?, 'named_test', 1)
            ON CONFLICT(source_file_id, target_file_id, relation) DO NOTHING
            """,
            rows,
        )


def _link_test_mentions(conn: sqlite3.Connection, root_dir: str | None) -> None:
    """Link tests whose text names a module by dotted name or repo path.

    Covers CLI and subprocess tests that the name pairing misses. Reads each
    test file once per rebuild; skips files that cannot be read.
    """

    if not root_dir:
        return
    modules: dict[str, str] = {}
    for row in conn.execute(
        "SELECT id, path FROM files WHERE path NOT LIKE 'tests/%' AND path NOT LIKE '%/tests/%'"
    ):
        rel = str(row["path"])
        if not rel.endswith(".py"):
            continue
        modules[rel] = str(row["id"])
        dotted = rel[:-3].replace("/", ".")
        if dotted.endswith(".__init__"):
            dotted = dotted[: -len(".__init__")]
        modules.setdefault(dotted, str(row["id"]))
    rows: list[tuple[str, str, str, int]] = []
    for test in conn.execute("SELECT id, path FROM files WHERE path LIKE 'tests/%'"):
        try:
            text = (Path(root_dir) / str(test["path"])).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        hits: dict[str, int] = {}
        for token in _TOKEN.findall(text):
            target = modules.get(token)
            if target is not None:
                hits[target] = hits.get(target, 0) + 1
        for target, count in hits.items():
            rows.append((str(test["id"]), target, "mentions", count))
    if rows:
        conn.executemany(
            """
            INSERT INTO file_edges(source_file_id, target_file_id, relation, weight)
            VALUES(?, ?, ?, ?)
            ON CONFLICT(source_file_id, target_file_id, relation) DO NOTHING
            """,
            rows,
        )


def _shared_dir_suffix(test_dirs: tuple[str, ...], module_path: str) -> int:
    """Count trailing directory names shared by a test and a module path."""

    module_dirs = PurePosixPath(module_path).parts[:-1]
    count = 0
    for test_part, module_part in zip(reversed(test_dirs), reversed(module_dirs), strict=False):
        if test_part != module_part:
            break
        count += 1
    return count
