"""Batched impact adjacency: one set of queries per traversal level, not per node.

The per-node helpers in ``adaptive_expansion`` issued several statements per
frontier node and re-parsed a file for every symbol in it. This module takes a
whole frontier, returns the same edges the per-node path returned, and memoizes
name resolution and file parsing for the lifetime of one batch.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from csegraph._core.index.repository import ProjectIndex

_IN_CHUNK = 400
_REFERENCE_CACHE_LIMIT = 512
# Keyed by (root, path, sha256, language): a content hash makes stale entries unreachable.
_REFERENCE_CACHE: dict[tuple[str, str, str, str], list[tuple[str, str, str, int, bool]]] = {}
_RELATION_RANK_SQL = """
    CASE relation
        WHEN 'calls' THEN 0
        WHEN 'tested_by' THEN 1
        WHEN 'inherits' THEN 2
        WHEN 'imports' THEN 3
        ELSE 4
    END
"""
_PERSISTED_RELATIONS = ("calls", "decorates", "imports", "inherits", "tested_by")
_OCCURRENCE_RELATIONS = ("calls", "decorates", "inherits", "tested_by")
_OCCURRENCE_LIMIT = 48
_BRIDGE_LIMIT = 8


def _chunks(values: Sequence[str]) -> Iterable[Sequence[str]]:
    for offset in range(0, len(values), _IN_CHUNK):
        yield values[offset : offset + _IN_CHUNK]


def _placeholders(count: int) -> str:
    return ",".join("?" for _ in range(count))


class ImpactBatch:
    """Per-traversal cache. Create one per call; do not reuse across index writes."""

    def __init__(self, index: ProjectIndex) -> None:
        self._index = index
        self._root_dir: str | None = None
        self._name_cache: dict[tuple[str, str], list[str]] = {}
        self._dispatch_cache: dict[str, list[tuple[str, str, str, int, bool]]] = {}
        self._symbol_exists: dict[str, bool] = {}
        self._names: _NameIndex | None = None
        self.truncated = False

    # ------------------------------------------------------------------ edges
    def adjacent(
        self, node_ids: Sequence[str], limit: int, *, roles: set[str] | None = None
    ) -> dict[str, list[dict[str, Any]]]:
        """Impact edges touching each node, same rules as the per-node helper."""

        nodes = list(dict.fromkeys(node_ids))
        if not nodes:
            return {}
        persisted = self._persisted(nodes, limit, roles)
        occurrences = (
            self._occurrence_edges(nodes) if roles is None or "dependency" in roles else {}
        )
        dispatch = self._dispatch_edges(nodes) if roles is None or "dependency" in roles else {}
        result: dict[str, list[dict[str, Any]]] = {}
        for node in nodes:
            indirect = [*occurrences.get(node, []), *dispatch.get(node, [])]
            if roles is not None:
                from .adaptive_expansion import _relationship_role

                indirect = [edge for edge in indirect if _relationship_role(edge, node) in roles]
            merged = _dedupe_relationships(
                [
                    *persisted.get(node, []),
                    *indirect,
                ]
            )
            if len(merged) > limit:
                self.truncated = True
            result[node] = merged[:limit]
        return result

    def _persisted(
        self, nodes: Sequence[str], limit: int, roles: set[str] | None = None
    ) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        relations = _placeholders(len(_PERSISTED_RELATIONS))
        predicates = []
        if roles is not None:
            if "dependency" in roles:
                predicates.append(
                    "(source = node AND relation NOT IN ('tested_by','decorates')) OR (target = node AND relation = 'decorates')"
                )
            if "caller" in roles:
                predicates.append(
                    "(target = node AND relation NOT IN ('tested_by','decorates') AND NOT EXISTS (SELECT 1 FROM symbols st WHERE st.id = source AND st.is_test = 1)) OR (source = node AND relation = 'decorates')"
                )
            if "test" in roles:
                predicates.append(
                    "(source = node AND relation = 'tested_by') OR (target = node AND relation = 'calls' AND EXISTS (SELECT 1 FROM symbols st WHERE st.id = source AND st.is_test = 1))"
                )
        predicate = "1" if roles is None else " OR ".join(f"({item})" for item in predicates) or "0"
        for chunk in _chunks(nodes):
            params_nodes = tuple(chunk)
            rows = self._index.conn.execute(
                f"""
                SELECT node, source, target, relation, confidence, confidence_tier, rn FROM (
                    SELECT node, source, target, relation, confidence, confidence_tier,
                           ROW_NUMBER() OVER (
                               PARTITION BY node
                               ORDER BY {_RELATION_RANK_SQL}, source, target
                           ) AS rn
                    FROM (
                        SELECT source AS node, source, target, relation,
                               confidence, confidence_tier
                        FROM edges
                        WHERE source IN ({_placeholders(len(params_nodes))})
                          AND relation IN ({relations})
                        UNION ALL
                        SELECT target AS node, source, target, relation,
                               confidence, confidence_tier
                        FROM edges
                        WHERE target IN ({_placeholders(len(params_nodes))})
                          AND relation IN ({relations})
                    )
                    WHERE ({predicate}) AND source <> target
                )
                WHERE rn <= ?
                """,
                (
                    *params_nodes,
                    *_PERSISTED_RELATIONS,
                    *params_nodes,
                    *_PERSISTED_RELATIONS,
                    limit + 1,
                ),
            ).fetchall()
            for row in rows:
                if row["rn"] > limit:
                    self.truncated = True
                    continue
                grouped.setdefault(str(row["node"]), []).append(
                    {
                        "source": str(row["source"]),
                        "target": str(row["target"]),
                        "relation": str(row["relation"]),
                        "confidence": row["confidence"],
                        "confidence_tier": row["confidence_tier"],
                    }
                )
        for items in grouped.values():
            items.sort(key=lambda e: (_relation_rank(e["relation"]), e["source"], e["target"]))
        return grouped

    def _occurrence_edges(self, nodes: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
        from csegraph._core.retrieval.adaptive_expansion import _json_string_list

        grouped: dict[str, list[dict[str, Any]]] = {}
        relations = _placeholders(len(_OCCURRENCE_RELATIONS))
        pending: list[tuple[str, Any]] = []
        for chunk in _chunks(nodes):
            rows = self._index.conn.execute(
                f"""
                SELECT source AS node, relation, name, source_text, source_file_id,
                       resolution_status, resolution_strategy, candidate_targets, rn
                FROM (
                    SELECT source, relation, name, source_text, source_file_id,
                           resolution_status, resolution_strategy, candidate_targets,
                           ROW_NUMBER() OVER (
                               PARTITION BY source
                               ORDER BY start_line, end_line, name
                           ) AS rn
                    FROM edge_occurrences
                    WHERE source IN ({_placeholders(len(chunk))})
                      AND target IS NULL
                      AND relation IN ({relations})
                )
                WHERE rn <= ?
                ORDER BY source, rn
                """,
                (*chunk, *_OCCURRENCE_RELATIONS, _OCCURRENCE_LIMIT + 1),
            ).fetchall()
            for row in rows:
                if row["rn"] > _OCCURRENCE_LIMIT:
                    self.truncated = True
                    continue
                pending.append((str(row["node"]), row))

        # Resolve every candidate in one pass; reference lookups are memoized.
        candidate_ids: set[str] = set()
        resolved: list[tuple[str, Any, list[str], str]] = []
        for node, row in pending:
            candidates = _json_string_list(row["candidate_targets"])
            strategy = "single_indexed_candidate"
            if not candidates:
                from csegraph._core.retrieval.adaptive_expansion import (
                    _reference_terminal_name,
                )

                candidates = self._unique_candidates(
                    _reference_terminal_name(str(row["name"] or "")),
                    str(row["source_file_id"] or ""),
                )
                strategy = "unique_scoped_symbol_reference"
            if len(candidates) != 1 or candidates[0] == node:
                continue
            candidate_ids.add(candidates[0])
            resolved.append((node, row, candidates, strategy))

        existing = self._existing_symbols(sorted(candidate_ids))
        for node, row, candidates, strategy in resolved:
            if candidates[0] not in existing:
                continue
            grouped.setdefault(node, []).append(
                {
                    "source": candidates[0]
                    if row["relation"] in {"tested_by", "decorates"}
                    else node,
                    "target": node
                    if row["relation"] in {"tested_by", "decorates"}
                    else candidates[0],
                    "relation": str(row["relation"]),
                    "confidence": 0.65,
                    "confidence_tier": "INFERRED",
                    "inferred": True,
                    "resolution_status": str(row["resolution_status"]),
                    "resolution_strategy": (
                        str(row["resolution_strategy"])
                        if strategy == "single_indexed_candidate"
                        else strategy
                    ),
                    "evidence": str(row["source_text"] or row["name"]),
                }
            )
        return grouped

    def _dispatch_edges(self, nodes: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        owners: dict[str, list[str]] = {}
        files: dict[str, Any] = {}
        for chunk in _chunks(nodes):
            rows = self._index.conn.execute(
                f"""
                SELECT s.id AS id, s.file_id AS file_id, f.path AS path,
                       f.language AS language, f.sha256 AS sha256
                FROM symbols AS s
                JOIN files AS f ON f.id = s.file_id
                WHERE s.id IN ({_placeholders(len(chunk))})
                """,
                tuple(chunk),
            ).fetchall()
            for row in rows:
                file_id = str(row["file_id"])
                owners.setdefault(file_id, []).append(str(row["id"]))
                files[file_id] = row
        for file_id, symbol_ids in owners.items():
            references = self._file_references(files[file_id])
            if not references:
                continue
            spans = {
                str(row["id"]): (int(row["start_line"]), int(row["end_line"]))
                for row in self._index.conn.execute(
                    "SELECT id, start_line, end_line FROM symbols WHERE file_id = ?", (file_id,)
                )
            }
            # A literal inside a symbol belongs to that symbol; one at module level
            # (a registry such as HANDLERS = {...}) belongs to every symbol.
            module_level = [
                not any(s <= ref[3] <= e for s, e in spans.values()) for ref in references
            ]
            for node in symbol_ids:
                start, end = spans.get(node, (0, 0))
                for (name, relation, evidence, line, bare), shared in zip(
                    references, module_level, strict=True
                ):
                    if not shared and not start <= line <= end:
                        continue
                    candidates = self._unique_candidates(name, file_id)
                    if len(candidates) != 1 or candidates[0] == node:
                        continue
                    if bare and "::method::" in candidates[0]:
                        continue
                    grouped.setdefault(node, []).append(
                        {
                            "source": node,
                            "target": candidates[0],
                            "relation": relation,
                            "confidence": 0.55,
                            "confidence_tier": "INFERRED",
                            "inferred": True,
                            "resolution_status": "inferred",
                            "resolution_strategy": "unique_literal_symbol",
                            "evidence": evidence,
                        }
                    )
        return grouped

    def _file_references(self, row: Any) -> list[tuple[str, str, str, int, bool]]:
        file_id = str(row["file_id"])
        if file_id in self._dispatch_cache:
            return self._dispatch_cache[file_id]
        from csegraph._core.retrieval.adaptive_expansion import _literal_references_in_file

        if self._root_dir is None:
            self._root_dir = str(self._index.metadata().get("root_dir") or "")
        key = (self._root_dir, str(row["path"]), str(row["sha256"]), str(row["language"]))
        references = _REFERENCE_CACHE.get(key)
        if references is None:
            references = _literal_references_in_file(
                self._root_dir,
                str(row["path"]),
                str(row["language"]),
            )
            if len(_REFERENCE_CACHE) >= _REFERENCE_CACHE_LIMIT:
                _REFERENCE_CACHE.pop(next(iter(_REFERENCE_CACHE)))
            _REFERENCE_CACHE[key] = references
        self._dispatch_cache[file_id] = references
        return references

    # ---------------------------------------------------------------- lookups
    def _unique_candidates(self, name: str, source_file_id: str) -> list[str]:
        key = (name, source_file_id)
        if key not in self._name_cache:
            if self._names is None:
                self._names = _NameIndex(self._index)
            self._name_cache[key] = self._names.unique_candidates(name, source_file_id)
        return self._name_cache[key]

    def _existing_symbols(self, ids: Sequence[str]) -> set[str]:
        missing = [item for item in ids if item not in self._symbol_exists]
        for chunk in _chunks(missing):
            rows = self._index.conn.execute(
                f"SELECT id FROM symbols WHERE id IN ({_placeholders(len(chunk))})",
                tuple(chunk),
            ).fetchall()
            found = {str(row["id"]) for row in rows}
            for item in chunk:
                self._symbol_exists[item] = item in found
        return {item for item in ids if self._symbol_exists.get(item)}

    # --------------------------------------------------------------- bridging
    def bridged(self, node_ids: Sequence[str], limit: int) -> dict[str, list[str]]:
        """Symbols inside each file node; non-file nodes map to themselves."""

        bridge_limit = max(1, min(_BRIDGE_LIMIT, limit))
        file_nodes = [n for n in dict.fromkeys(node_ids) if n.startswith("file::")]
        by_file: dict[str, list[str]] = {}
        for chunk in _chunks(file_nodes):
            rows = self._index.conn.execute(
                f"""
                SELECT file_id, id FROM (
                    SELECT file_id, id,
                           ROW_NUMBER() OVER (
                               PARTITION BY file_id ORDER BY start_line, id
                           ) AS rn
                    FROM symbols
                    WHERE file_id IN ({_placeholders(len(chunk))})
                )
                WHERE rn <= ?
                ORDER BY file_id, rn
                """,
                (*chunk, bridge_limit),
            ).fetchall()
            for row in rows:
                by_file.setdefault(str(row["file_id"]), []).append(str(row["id"]))
        return {
            node: ([node] + by_file.get(node, [])) if node.startswith("file::") else [node]
            for node in node_ids
        }


_ASCII_LOWER = {ord(c): ord(c) + 32 for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}


def _ascii_lower(value: str) -> str:
    """Match SQLite LOWER(), which folds ASCII letters only."""

    return value.translate(_ASCII_LOWER)


class _NameIndex:
    """In-memory mirror of the name-resolution queries in adaptive_discovery.

    Loaded with one statement per table on first use. Mirrors
    ``_unique_reference_candidates`` and its helpers. ``LIKE '%.' || x`` is
    matched as a suffix test, so ``_`` and ``%`` in names are literal here.
    """

    def __init__(self, index: ProjectIndex) -> None:
        self._index = index
        self._loaded = False
        self._by_file: dict[str, list[tuple[int, str, str]]] = {}
        self._exact: dict[str, list[tuple[str, int, str]]] = {}
        self._suffix: dict[str, list[tuple[str, int, str]]] = {}
        self._bindings: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._binding_memo: dict[tuple[str, str, int], frozenset[str]] = {}

    def _load(self) -> None:
        if self._loaded:
            return
        conn = self._index.conn
        for row in conn.execute(
            """
            SELECT s.id AS id, s.file_id AS file_id, s.start_line AS start_line,
                   f.path AS path, s.name AS name
            FROM symbols AS s
            JOIN files AS f ON f.id = s.file_id
            """
        ):
            symbol_id = str(row["id"])
            lname = _ascii_lower(str(row["name"]))
            start = int(row["start_line"])
            path = str(row["path"])
            self._by_file.setdefault(str(row["file_id"]), []).append((start, symbol_id, lname))
            self._exact.setdefault(lname, []).append((path, start, symbol_id))
            pos = lname.find(".")
            while pos != -1:
                self._suffix.setdefault(lname[pos + 1 :], []).append((path, start, symbol_id))
                pos = lname.find(".", pos + 1)
        for entries in self._by_file.values():
            entries.sort(key=lambda item: (item[0], item[1]))
        for rows in (*self._exact.values(), *self._suffix.values()):
            rows.sort()
        for row in conn.execute(
            """
            SELECT file_id, local_name, imported_name, qualified_name,
                   resolved_file_id, resolved_symbol_id, start_line
            FROM import_bindings
            """
        ):
            key = (str(row["file_id"]), _ascii_lower(str(row["local_name"])))
            self._bindings.setdefault(key, []).append(dict(row))
        for bindings in self._bindings.values():
            bindings.sort(key=lambda item: (int(item["start_line"]), str(item["local_name"])))
        self._loaded = True

    def _local_ids(self, file_id: str, name: str) -> list[str]:
        self._load()
        lname = _ascii_lower(name)
        hits = [
            symbol_id
            for _, symbol_id, sname in self._by_file.get(file_id, [])
            if sname == lname or sname.endswith("." + lname)
        ]
        return hits[:3]

    def _exact_ids(self, name: str) -> list[str]:
        self._load()
        lname = _ascii_lower(name)
        merged = sorted(
            {*self._exact.get(lname, []), *self._suffix.get(lname, [])},
        )
        return [symbol_id for _, _, symbol_id in merged[:2]]

    def _binding_targets(
        self,
        binding: dict[str, Any],
        visited: frozenset[tuple[str, str]],
        depth: int,
    ) -> frozenset[str]:
        resolved_symbol = str(binding.get("resolved_symbol_id") or "")
        if resolved_symbol:
            return frozenset({resolved_symbol})
        resolved_file = str(binding.get("resolved_file_id") or "")
        imported_name = str(binding.get("imported_name") or "")
        if not resolved_file or not imported_name or depth >= 4:
            return frozenset()
        visit_key = (resolved_file, _ascii_lower(imported_name))
        if visit_key in visited:
            return frozenset()
        memo_key = (resolved_file, visit_key[1], depth)
        if memo_key in self._binding_memo and not visited:
            return self._binding_memo[memo_key]
        next_visited = visited | {visit_key}
        direct = self._local_ids(resolved_file, imported_name)
        if direct:
            result = frozenset(direct)
        else:
            self._load()
            candidates: set[str] = set()
            for row in self._bindings.get((resolved_file, _ascii_lower(imported_name)), [])[:8]:
                candidates.update(self._binding_targets(row, next_visited, depth + 1))
            result = frozenset(candidates)
        if not visited:
            self._binding_memo[memo_key] = result
        return result

    def unique_candidates(self, name: str, source_file_id: str) -> list[str]:
        """Same contract as adaptive_expansion._unique_reference_candidates."""

        if not name:
            return []
        local = self._local_ids(source_file_id, name)
        if local:
            return local
        self._load()
        bindings = self._bindings.get((source_file_id, _ascii_lower(name)), [])[:8]
        bound: set[str] = set()
        for binding in bindings:
            bound.update(self._binding_targets(binding, frozenset(), 0))
        if bound:
            return sorted(bound)
        return self._exact_ids(name)


def _relation_rank(relation: str) -> int:
    return {"calls": 0, "tested_by": 1, "inherits": 2, "imports": 3}.get(relation, 4)


def _dedupe_relationships(edges: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    from csegraph._core.retrieval.adaptive_expansion import _deduplicate_relationships

    return _deduplicate_relationships(edges)


__all__ = ["ImpactBatch"]
