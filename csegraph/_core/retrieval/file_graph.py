"""File-level impact traversal and whole-file packing over ``file_edges``.

Symbols answer "which function". Files answer "which code must be re-read".
Traversal runs one statement per level over ``file_edges``. Packing takes
whole files, so a budget miss drops a file with a count instead of returning
``insufficient`` for a single oversized symbol.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.retrieval.token_budget import DEFAULT_ENCODING, count_payload_tokens
from csegraph._core.text.source_reader import read_source_lines

FILE_CONTEXT_DEPTH = 2
FILE_NODE_CEILING = 5_000
DEFAULT_MAX_REFERENCES = 60
FILE_CONTEXT_SCHEMA = "csegraph-context-v6"
FILE_CHAR_CEILING = 2 * 1024 * 1024
_IN_CHUNK = 400
_ROLE_RANK = {"changed": 0, "dependent": 1, "dependency": 2, "related": 3}


@dataclass
class FileHit:
    file_id: str
    path: str
    distance: int
    role: str
    relations: set[str] = field(default_factory=set)
    weight: int = 0
    via: str = ""


def _chunks(values: Sequence[str]) -> Iterable[Sequence[str]]:
    for offset in range(0, len(values), _IN_CHUNK):
        yield values[offset : offset + _IN_CHUNK]


def _marks(count: int) -> str:
    return ",".join("?" for _ in range(count))


def file_impact(
    index: ProjectIndex,
    seed_file_ids: Iterable[str],
    *,
    depth: int = FILE_CONTEXT_DEPTH,
    node_ceiling: int = FILE_NODE_CEILING,
) -> list[FileHit]:
    """Breadth-first over file edges, both directions. One statement per chunk per level.

    ``dependent`` and ``dependency`` require a consistently directed path from a
    seed. Mixed-direction paths are ``related`` context. ``tested_by`` edges count
    as dependent.
    """

    seeds = list(dict.fromkeys(item for item in seed_file_ids if item))
    seen: dict[str, FileHit] = {}
    for chunk in _chunks(seeds):
        for row in index.conn.execute(
            f"SELECT id, path FROM files WHERE id IN ({_marks(len(chunk))})", tuple(chunk)
        ).fetchall():
            seen[str(row["id"])] = FileHit(str(row["id"]), str(row["path"]), 0, "changed")
    frontier = [seed for seed in seeds if seed in seen]
    level = 0
    while frontier and level < max(0, depth) and len(seen) < node_ceiling:
        level += 1
        next_frontier: list[str] = []
        for chunk in _chunks(frontier):
            rows = index.conn.execute(
                f"""
                SELECT node, other, relation, weight, direction, path FROM (
                    SELECT e.source_file_id AS node, e.target_file_id AS other,
                           e.relation AS relation, e.weight AS weight,
                           'out' AS direction, f.path AS path
                    FROM file_edges AS e
                    JOIN files AS f ON f.id = e.target_file_id
                    WHERE e.source_file_id IN ({_marks(len(chunk))})
                    UNION ALL
                    SELECT e.target_file_id, e.source_file_id, e.relation, e.weight,
                           'in', f.path
                    FROM file_edges AS e
                    JOIN files AS f ON f.id = e.source_file_id
                    WHERE e.target_file_id IN ({_marks(len(chunk))})
                )
                ORDER BY weight DESC, other
                """,
                (*chunk, *chunk),
            ).fetchall()
            for row in rows:
                other = str(row["other"])
                relation = str(row["relation"])
                if other in seen:
                    if seen[other].distance == level:
                        seen[other].relations.add(relation)
                    continue
                if len(seen) >= node_ceiling:
                    break
                role = (
                    "dependent"
                    if row["direction"] == "in" or relation == "tested_by"
                    else "dependency"
                )
                parent_role = seen[str(row["node"])].role
                if parent_role not in {"changed", role}:
                    role = "related"
                seen[other] = FileHit(
                    other,
                    str(row["path"]),
                    level,
                    role,
                    {relation},
                    int(row["weight"]),
                    via=str(row["node"]),
                )
                next_frontier.append(other)
        frontier = next_frontier

    return sorted(
        seen.values(),
        key=lambda hit: (hit.distance, _ROLE_RANK.get(hit.role, 3), -hit.weight, hit.path),
    )


_OUTLINE_SIGNATURE_CHARS = 120


def _outlines(index: ProjectIndex, file_ids: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for chunk in _chunks(file_ids):
        rows = index.conn.execute(
            f"""
            SELECT s.file_id AS file_id, s.kind AS kind, s.name AS name,
                   s.signature AS signature, s.start_line AS start_line,
                   s.end_line AS end_line
            FROM symbols AS s
            WHERE s.file_id IN ({_marks(len(chunk))})
            ORDER BY s.file_id, s.start_line, s.id
            """,
            tuple(chunk),
        ).fetchall()
        for row in rows:
            signature = str(row["signature"] or row["name"])
            grouped.setdefault(str(row["file_id"]), []).append(
                {
                    "kind": str(row["kind"]),
                    "name": str(row["name"]),
                    "lines": [int(row["start_line"]), int(row["end_line"])],
                    "signature": signature[:_OUTLINE_SIGNATURE_CHARS],
                }
            )
    return grouped


def _reference_line(hit: FileHit) -> str:
    relations = ",".join(sorted(hit.relations))
    return f"{hit.path} {hit.role} {hit.distance} {relations}".rstrip()


def pack_files(
    repo_root: str | Path,
    hits: Sequence[FileHit],
    *,
    token_budget: int,
    index: ProjectIndex | None = None,
    max_references: int = DEFAULT_MAX_REFERENCES,
    include_code: bool = True,
) -> dict[str, Any]:
    """Coverage first, then depth.

    Pass 1 reserves a one-line ``references`` entry (path, role, distance, relations)
    for every hit in impact order, so coverage holds for any budget that fits the
    list. Pass 2 upgrades changed files to ``files[].code`` (whole file) while budget
    remains. Pass 3 upgrades the rest to ``files[].outline`` (symbol signatures and
    line ranges). Hits that do not fit even as a reference line are omitted.
    """

    # Fan-out cap: hits arrive in impact order, so the tail is the least relevant.
    # Dropped hits are counted, not omitted silently.
    kept = list(hits[:max_references])
    overflow = list(hits[max_references:])
    hits = kept
    outlines = _outlines(index, [hit.file_id for hit in hits]) if index is not None else {}
    # forms[i]: None (omitted), "reference", "outline", or "code"; payloads[i] holds the entry.
    forms: list[str | None] = []
    payloads: list[Any] = []
    running = count_payload_tokens({"files": [], "references": []}, DEFAULT_ENCODING)
    omitted: list[dict[str, Any]] = []
    for hit in hits:
        line = _reference_line(hit)
        cost = count_payload_tokens(line, DEFAULT_ENCODING)
        if running + cost <= token_budget:
            running += cost
            forms.append("reference")
            payloads.append(line)
        else:
            omitted.append({"path": hit.path, "reason": "token_budget"})
            forms.append(None)
            payloads.append(None)

    def upgrade(index_: int, form: str, entry: dict[str, Any]) -> None:
        nonlocal running
        current_cost = count_payload_tokens(payloads[index_], DEFAULT_ENCODING)
        new_cost = count_payload_tokens(entry, DEFAULT_ENCODING)
        delta = new_cost - current_cost
        if running + delta > token_budget:
            return
        running += delta
        forms[index_] = form
        payloads[index_] = entry

    code_cache: dict[str, str | None] = {}
    for index_, hit in enumerate(hits):
        if not include_code or forms[index_] is None or hit.distance != 0:
            continue
        if hit.path not in code_cache:
            try:
                code_cache[hit.path] = read_source_lines(
                    str(repo_root), hit.path, 1, 10**9, max_chars=FILE_CHAR_CEILING
                )
            except OverflowError:
                code_cache[hit.path] = None
        if code_cache[hit.path] is not None:
            upgrade(index_, "code", _file_entry(hit, "code", code=code_cache[hit.path]))

    for index_, hit in enumerate(hits):
        if forms[index_] != "reference" or not outlines.get(hit.file_id):
            continue
        upgrade(index_, "outline", _file_entry(hit, "outline", outline=outlines[hit.file_id]))

    files = [payloads[i] for i in range(len(hits)) if forms[i] in ("code", "outline")]
    references = [payloads[i] for i in range(len(hits)) if forms[i] == "reference"]
    # Running sum undercounts JSON framing; trim tail until the exact total fits.
    while (files or references) and count_payload_tokens(
        {"files": files, "references": references}, DEFAULT_ENCODING
    ) > token_budget:
        if references:
            index_ = next(i for i in range(len(forms) - 1, -1, -1) if forms[i] == "reference")
            references.pop()
        else:
            index_ = next(
                i for i in range(len(forms) - 1, -1, -1) if forms[i] in ("code", "outline")
            )
            files.pop()
        forms[index_] = None
        omitted.append({"path": hits[index_].path, "reason": "token_budget"})

    by_distance: dict[str, int] = {}
    for hit in overflow:
        by_distance[str(hit.distance)] = by_distance.get(str(hit.distance), 0) + 1
    return {
        "status": "ready" if not omitted and not overflow else "partial",
        "token_budget": token_budget,
        "tokens": count_payload_tokens(
            {"files": files, "references": references}, DEFAULT_ENCODING
        ),
        "more": {"count": len(overflow), "by_distance": by_distance},
        "forms": {
            "code": sum(1 for f in forms if f == "code"),
            "outline": sum(1 for f in forms if f == "outline"),
            "reference": sum(1 for f in forms if f == "reference"),
        },
        "files": files,
        "references": references,
        "omitted": omitted,
    }


def _file_entry(hit: FileHit, form: str, **extra: Any) -> dict[str, Any]:
    return {
        "path": hit.path,
        "role": hit.role,
        "distance": hit.distance,
        "relations": sorted(hit.relations),
        "form": form,
        **extra,
    }


__all__ = ["FileHit", "file_impact", "pack_files"]
