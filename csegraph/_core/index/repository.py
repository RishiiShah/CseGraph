from __future__ import annotations

import contextlib
import re
import sqlite3
import time
from pathlib import Path, PurePosixPath
from typing import Dict, Iterator, List, Optional, Sequence

from csegraph._core.core.errors import IndexRequiredError
from csegraph._core.core.ids import file_node_id
from csegraph._core.index.schema import (
    METADATA_UPSERT,
    SCHEMA_DDL,
    SCHEMA_USER_VERSION,
    SCHEMA_VERSION,
)
from csegraph._core.repo_state import git_head_state
from csegraph._core.text.compression import compact_json

_TOKEN = re.compile(r"[A-Za-z_][\w./-]*")
_LEXICAL_TRIGGER_NAMES = (
    "lexical_documents_ai",
    "lexical_documents_ad",
    "lexical_documents_au",
)
# Relations whose edge is created while writing the target's file, not the source's.
_TARGET_OWNED_RELATIONS = ("tested_by", "decorates")


class ProjectIndex:
    """SQLite boundary for one csegraph repository index."""

    def __init__(self, db_path: str | Path):
        self.db_path = str(Path(db_path))
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self._lexical_trigger_sql: list[str] | None = None
        self._deferred_secondary_index_sql: list[str] | None = None
        self._disposable_build_active = False
        for pragma in (
            "PRAGMA busy_timeout = 5000",
            "PRAGMA journal_mode = WAL",
            "PRAGMA synchronous = NORMAL",
            "PRAGMA foreign_keys = ON",
            "PRAGMA temp_store = MEMORY",
            "PRAGMA cache_size = -64000",
        ):
            deadline = time.monotonic() + 5.0
            while True:
                try:
                    self.conn.execute(pragma)
                    break
                except sqlite3.OperationalError as exc:
                    if "locked" not in str(exc).lower() or time.monotonic() >= deadline:
                        self.conn.close()
                        raise
                    time.sleep(0.01)
        self._in_transaction = False

    def close(self) -> None:
        self.conn.close()

    @contextlib.contextmanager
    def atomic_write(self) -> Iterator[None]:
        if self._in_transaction:
            yield
            return

        # Commit any implicitly started transaction by Python's DB-API
        self.conn.commit()
        self.conn.execute("BEGIN IMMEDIATE")
        self._in_transaction = True
        try:
            yield
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            self._in_transaction = False

    def _commit(self) -> None:
        if not self._in_transaction:
            self.conn.commit()

    def begin_disposable_build(self) -> None:
        if self._disposable_build_active:
            raise RuntimeError("A disposable build is already active.")
        self.conn.commit()
        mode = self.conn.execute("PRAGMA journal_mode = MEMORY").fetchone()
        if mode is None or str(mode[0]).lower() != "memory":
            raise RuntimeError("Could not enable disposable build journaling.")
        self.conn.execute("PRAGMA synchronous = OFF")
        self._disposable_build_active = True

    def finish_disposable_build(self) -> None:
        if not self._disposable_build_active:
            raise RuntimeError("No disposable build is active.")
        self.conn.commit()
        self.conn.execute("PRAGMA synchronous = FULL")
        mode = self.conn.execute("PRAGMA journal_mode = DELETE").fetchone()
        if mode is None or str(mode[0]).lower() != "delete":
            raise RuntimeError("Could not restore durable build journaling.")
        with self.atomic_write():
            self.conn.execute(
                "UPDATE metadata SET value = ? WHERE key = 'schema_version'",
                (SCHEMA_VERSION,),
            )
        self._disposable_build_active = False

    def initialize_schema(self) -> None:
        existing_version = self._existing_schema_version()
        if existing_version is None and self._has_csegraph_objects():
            raise IndexRequiredError()
        if existing_version is not None and existing_version != SCHEMA_VERSION:
            raise IndexRequiredError()

        # Keep first-use schema publication atomic. Without an explicit
        # transaction, executescript can expose tables before schema_version,
        # causing a concurrent opener to misclassify a valid build as outdated.
        version_upsert = METADATA_UPSERT.replace("?", f"'{SCHEMA_VERSION}'", 1)
        try:
            self.conn.executescript(
                "BEGIN EXCLUSIVE;\n"
                f"{SCHEMA_DDL}\n"
                f"{version_upsert};\n"
                f"PRAGMA user_version = {SCHEMA_USER_VERSION};\n"
                "COMMIT;\n"
            )
        except Exception:
            self.conn.rollback()
            raise

    def _existing_schema_version(self) -> Optional[str]:
        for table_name in ("metadata", "schema_meta"):
            version = self._schema_version_from_table(table_name)
            if version is not None:
                return version

        return None

    def _schema_version_from_table(self, table_name: str) -> Optional[str]:
        if self._table_exists(table_name):
            row = self.conn.execute(
                f"SELECT value FROM {table_name} WHERE key = 'schema_version'"
            ).fetchone()
            return row["value"] if row else None

        return None

    def _table_exists(self, name: str) -> bool:
        row = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name = ?",
            (name,),
        ).fetchone()
        return row is not None

    def _has_csegraph_objects(self) -> bool:
        row = self.conn.execute(
            """
            SELECT name FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_%'
              AND name NOT LIKE 'lexical_index_%'
            LIMIT 1
            """
        ).fetchone()
        return row is not None

    def set_metadata(
        self,
        root_dir: str,
        include_roots: Optional[Sequence[str]] = None,
        indexed_untracked_paths: Optional[Sequence[str]] = None,
        dirty_indexed_paths: Optional[Sequence[str]] = None,
        file_count: int | None = None,
        symbol_count: int | None = None,
    ) -> None:
        now = time.time()
        existing = self.metadata(raise_if_empty=False)
        created_at = existing.get("created_at", str(now))
        branch, commit = git_head_state(root_dir)
        rows = {
            "schema_version": SCHEMA_VERSION,
            "root_dir": root_dir,
            "created_at": created_at,
            "updated_at": str(now),
            "built_branch": branch or "",
            "built_commit": commit or "",
            "index_revision": existing.get("index_revision", "0"),
        }
        if include_roots is not None:
            rows["include_roots"] = compact_json(list(include_roots))
        if indexed_untracked_paths is not None:
            rows["indexed_untracked_paths"] = compact_json(sorted(set(indexed_untracked_paths)))
        if dirty_indexed_paths is not None:
            rows["dirty_indexed_paths"] = compact_json(sorted(set(dirty_indexed_paths)))
        if file_count is not None:
            rows["file_count"] = str(int(file_count))
        if symbol_count is not None:
            rows["symbol_count"] = str(int(symbol_count))
        self.conn.executemany(
            """
            INSERT INTO metadata(key, value)
            VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            sorted(rows.items()),
        )
        self._commit()

    def set_refresh_summary(
        self,
        changed_files: Sequence[str],
        deleted_files: Sequence[str],
        dependent_files: Sequence[str],
    ) -> None:
        rows = {
            "last_refresh_changed_files": compact_json(sorted(set(changed_files))),
            "last_refresh_deleted_files": compact_json(sorted(set(deleted_files))),
            "last_refresh_dependent_files": compact_json(sorted(set(dependent_files))),
        }
        self.conn.executemany(
            """
            INSERT INTO metadata(key, value)
            VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            sorted(rows.items()),
        )
        self._commit()

    def index_revision(self) -> int:
        metadata = self.metadata(raise_if_empty=False)
        try:
            return max(0, int(metadata.get("index_revision", "0")))
        except (TypeError, ValueError):
            return 0

    def bump_index_revision(self) -> int:
        revision = self.index_revision() + 1
        self.conn.execute(
            """
            INSERT INTO metadata(key, value)
            VALUES('index_revision', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(revision),),
        )
        self._commit()
        return revision

    def checkpoint_git_state(self, root_dir: str) -> None:
        """Record the Git state only after the indexed graph is current."""
        branch, commit = git_head_state(root_dir)
        self.conn.executemany(
            """
            INSERT INTO metadata(key, value)
            VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (
                ("built_branch", branch or ""),
                ("built_commit", commit or ""),
                ("updated_at", str(time.time())),
            ),
        )
        self._commit()

    def metadata(self, *, raise_if_empty: bool = True) -> Dict[str, str]:
        if not self._table_exists("metadata"):
            if raise_if_empty:
                raise ValueError(
                    "No project is indexed in this database. Run csegraph index first."
                )
            return {}
        values = {
            row["key"]: row["value"] for row in self.conn.execute("SELECT key, value FROM metadata")
        }
        if raise_if_empty and "root_dir" not in values:
            raise ValueError("No project is indexed in this database. Run csegraph index first.")
        return values

    def rebuild_file_edges(self) -> None:
        """Recompute the file graph from symbol edges and resolved imports.

        Set-based: two statements, no per-file loop. Self-file edges are dropped.
        Endpoints that are not indexed files are dropped.
        """

        self.conn.execute("DELETE FROM file_edges")
        self.conn.execute(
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
        self.conn.execute(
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
        self._link_named_tests()
        self._link_test_mentions()

    def _link_named_tests(self) -> None:
        """Pair tests/.../test_<stem>.py with <stem>.py.

        Tests that exercise a module through the CLI or a subprocess have no
        import edge. When several modules share the basename, keep the one whose
        directory best matches the test's directory under tests/; skip ties so a
        shared name like utils.py does not link every copy.
        """

        candidates: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for row in self.conn.execute(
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
            scores = [
                (_shared_dir_suffix(test_dirs, path), module_id) for module_id, path in modules
            ]
            best = max(score for score, _ in scores)
            winners = [module_id for score, module_id in scores if score == best]
            if best > 0 and len(winners) == 1:
                rows.append((test_id, winners[0]))
        if rows:
            self.conn.executemany(
                """
                INSERT INTO file_edges(source_file_id, target_file_id, relation, weight)
                VALUES(?, ?, 'named_test', 1)
                ON CONFLICT(source_file_id, target_file_id, relation) DO NOTHING
                """,
                rows,
            )

    def _link_test_mentions(self) -> None:
        """Link tests whose text names a module by dotted name or repo path.

        Covers CLI and subprocess tests that the name pairing misses. Reads each
        test file once per rebuild; skips files that cannot be read.
        """

        root_dir = self.metadata(raise_if_empty=False).get("root_dir")
        if not root_dir:
            return
        modules: dict[str, str] = {}
        for row in self.conn.execute(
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
        for test in self.conn.execute("SELECT id, path FROM files WHERE path LIKE 'tests/%'"):
            try:
                text = (Path(root_dir) / str(test["path"])).read_text(
                    encoding="utf-8", errors="ignore"
                )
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
            self.conn.executemany(
                """
                INSERT INTO file_edges(source_file_id, target_file_id, relation, weight)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(source_file_id, target_file_id, relation) DO NOTHING
                """,
                rows,
            )

    def begin_bulk_lexical_write(self) -> None:
        if self._lexical_trigger_sql is not None:
            raise RuntimeError("A bulk lexical write is already active.")
        placeholders = ",".join("?" for _ in _LEXICAL_TRIGGER_NAMES)
        rows = self.conn.execute(
            f"""
            SELECT name, sql FROM sqlite_master
            WHERE type = 'trigger' AND name IN ({placeholders})
            ORDER BY name
            """,
            _LEXICAL_TRIGGER_NAMES,
        ).fetchall()
        if {str(row["name"]) for row in rows} != set(_LEXICAL_TRIGGER_NAMES):
            raise RuntimeError("The lexical synchronization triggers are incomplete.")
        self._lexical_trigger_sql = [str(row["sql"]) for row in rows]
        for name in _LEXICAL_TRIGGER_NAMES:
            self.conn.execute(f'DROP TRIGGER "{name}"')

    def finish_bulk_lexical_write(self) -> None:
        if self._lexical_trigger_sql is None:
            raise RuntimeError("No bulk lexical write is active.")
        self.conn.execute("INSERT INTO lexical_index(lexical_index) VALUES('rebuild')")
        for sql in self._lexical_trigger_sql:
            self.conn.execute(sql)
        self._lexical_trigger_sql = None

    def begin_bulk_secondary_index_write(self) -> None:
        if self._deferred_secondary_index_sql is not None:
            raise RuntimeError("A bulk secondary-index write is already active.")
        rows = self.conn.execute(
            """
            SELECT name, sql FROM sqlite_master
            WHERE type = 'index'
              AND name GLOB 'idx_*'
              AND sql IS NOT NULL
            ORDER BY name
            """
        ).fetchall()
        self._deferred_secondary_index_sql = [str(row["sql"]) for row in rows]
        for row in rows:
            self.conn.execute(f'DROP INDEX "{row["name"]}"')

    def finish_bulk_secondary_index_write(self) -> None:
        if self._deferred_secondary_index_sql is None:
            raise RuntimeError("No bulk secondary-index write is active.")
        for sql in self._deferred_secondary_index_sql:
            self.conn.execute(sql)
        self._deferred_secondary_index_sql = None

    def delete_file_payload(self, rel_path: str, remove_incoming: bool) -> List[str]:
        file_id = file_node_id(rel_path)
        file_row = self.conn.execute(
            "SELECT id FROM files WHERE id = ?",
            (file_id,),
        ).fetchone()
        if file_row is None:
            return []

        symbol_ids = [
            row["id"]
            for row in self.conn.execute(
                "SELECT id FROM symbols WHERE file_id = ?",
                (file_id,),
            )
        ]
        node_ids = [file_id, *symbol_ids]
        placeholders = ",".join("?" for _ in node_ids)

        # An edge belongs to the file whose parse creates it, and only that file's edges are
        # rebuilt when it is written again. Most relations are created by their source's file;
        # `tested_by` and `decorates` are created by their target's (the test, the decorated
        # function). Deleting those by source lost every one whose target file was not
        # re-parsed.
        reverse = ",".join("?" for _ in _TARGET_OWNED_RELATIONS)
        self.conn.execute(
            f"DELETE FROM edges WHERE source IN ({placeholders}) AND relation NOT IN ({reverse})",
            [*node_ids, *_TARGET_OWNED_RELATIONS],
        )
        self.conn.execute(
            f"DELETE FROM edges WHERE target IN ({placeholders}) AND relation IN ({reverse})",
            [*node_ids, *_TARGET_OWNED_RELATIONS],
        )
        if remove_incoming:
            self.conn.execute(
                f"DELETE FROM edges WHERE target IN ({placeholders})",
                node_ids,
            )
        self.conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
        self.conn.execute(
            f"DELETE FROM lexical_documents WHERE node_id IN ({placeholders})",
            node_ids,
        )
        self.conn.execute(
            f"DELETE FROM summaries WHERE node_id IN ({placeholders})",
            node_ids,
        )
        self._commit()
        return symbol_ids

    def cleanup_removed_symbol_edges(self, symbol_ids: Sequence[str]) -> None:
        unique = sorted(set(symbol_ids))
        for offset in range(0, len(unique), 400):
            batch = unique[offset : offset + 400]
            placeholders = ",".join("?" for _ in batch)
            self.conn.execute(
                f"""
                DELETE FROM edges
                WHERE target IN ({placeholders})
                  AND NOT EXISTS (
                      SELECT 1 FROM symbols WHERE symbols.id = edges.target
                  )
                """,
                tuple(batch),
            )
            # Target-owned edges outlive a refresh of their source's file, so one whose source
            # symbol was removed is dropped here.
            self.conn.execute(
                f"""
                DELETE FROM edges
                WHERE source IN ({placeholders})
                  AND NOT EXISTS (
                      SELECT 1 FROM symbols WHERE symbols.id = edges.source
                  )
                """,
                tuple(batch),
            )
        self._commit()

    def verify_lease(self, repo_root: str, owner: str) -> bool:
        row = self.conn.execute(
            "SELECT owner, expires_at FROM refresh_leases WHERE repo_root = ?",
            (repo_root,),
        ).fetchone()
        return row is not None and row["owner"] == owner and float(row["expires_at"]) > time.time()

    def lease_owner(self, repo_root: str) -> str | None:
        row = self.conn.execute(
            "SELECT owner FROM refresh_leases WHERE repo_root = ?",
            (repo_root,),
        ).fetchone()
        return None if row is None else str(row["owner"])

    def validate_integrity(self) -> None:
        foreign_key_errors = self.conn.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_errors:
            raise RuntimeError(f"Foreign-key validation failed: {foreign_key_errors!r}")
        integrity = self.conn.execute("PRAGMA integrity_check").fetchone()
        if integrity is None or integrity[0] != "ok":
            result = integrity[0] if integrity else "no result"
            raise RuntimeError(f"SQLite integrity validation failed: {result}")

    def optimize(self) -> None:
        self.conn.execute("PRAGMA optimize")


def _shared_dir_suffix(test_dirs: tuple[str, ...], module_path: str) -> int:
    """Count trailing directory names shared by a test and a module path."""

    module_dirs = PurePosixPath(module_path).parts[:-1]
    count = 0
    for test_part, module_part in zip(reversed(test_dirs), reversed(module_dirs), strict=False):
        if test_part != module_part:
            break
        count += 1
    return count
