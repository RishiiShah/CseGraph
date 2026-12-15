from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from csegraph._core.core.ids import file_node_id
from csegraph._core.core.models import RefreshResult
from csegraph._core.ignore import load_ignore_filter
from csegraph._core.index.cache import ExtractionCache
from csegraph._core.index.ingestion import _is_included_rel_path, _parse_one_cached
from csegraph._core.index.refresh_plan import (
    _find_dependent_files,
    _indexed_untracked_from_metadata,
    _read_refresh_impact,
    _stored_file_hashes,
    _unresolved_import_dependents,
)
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.languages.registry import UnsupportedLanguageError, registry
from csegraph._core.languages.types import ParsedFile
from csegraph._core.repo_state import git_untracked_paths
from csegraph._core.retrieval.file_graph import (
    FILE_CONTEXT_SCHEMA,
    file_impact,
    pack_files,
)

_FILE_CONTEXT_MIN_BUDGET = 64


def _explicit_path_changes(
    index: ProjectIndex,
    repo_root: Path,
    changed_paths: Any,
    metadata: Dict[str, Any],
    include_prefixes: Any,
    exclude_patterns: Optional[Sequence[str]],
) -> tuple[Dict[str, Any], Dict[str, str], List[str], Optional[List[str]]]:
    """Compare caller-supplied paths with the index: (current files, stored hashes, deleted, untracked)."""
    candidate_indexed_untracked: Optional[List[str]] = None
    ignore = load_ignore_filter(repo_root, exclude_patterns=exclude_patterns)
    candidates: Dict[Path, str] = {}
    for p in changed_paths:
        try:
            resolved_p = (repo_root / p).resolve()
            if resolved_p.is_relative_to(repo_root):
                candidates[resolved_p] = resolved_p.relative_to(repo_root).as_posix()
        except Exception:
            pass

    stored = _stored_file_hashes(index, candidates.values())

    current_files = {}
    deleted = []
    for path, rel in candidates.items():
        if path.exists() and path.is_file():
            # ``changed_paths`` explicitly includes untracked
            # files. Ordinary Git discovery intentionally limits
            # itself to tracked paths, but applying that rule here
            # would detect an untracked source and then silently
            # refuse to refresh it. Explicit paths still honor
            # include roots and every ignore rule.
            if not _is_included_rel_path(rel, include_prefixes) or ignore.is_ignored(rel):
                if rel in stored:
                    deleted.append(rel)
                continue
            try:
                parser = registry.for_extension(path.suffix)
                current_files[rel] = (parser, path)
            except UnsupportedLanguageError:
                pass
        elif rel in stored and _is_included_rel_path(rel, include_prefixes):
            deleted.append(rel)

    previous_indexed_untracked = _indexed_untracked_from_metadata(metadata)
    new_candidates = set(current_files) - set(stored)
    new_untracked = git_untracked_paths(str(repo_root), new_candidates) if new_candidates else set()
    if previous_indexed_untracked is not None or new_untracked is not None:
        updated_untracked = set(previous_indexed_untracked or ())
        updated_untracked.difference_update(deleted)
        if new_untracked is not None:
            updated_untracked.update(new_untracked & set(current_files))
        candidate_indexed_untracked = sorted(updated_untracked)
    return current_files, stored, deleted, candidate_indexed_untracked


@dataclass
class _DependentExpansion:
    dep_files: List[str]
    dep_parsed: List[ParsedFile]
    deleted: List[str]
    candidate_indexed_untracked: Optional[List[str]]
    cap_hit: bool


def _expand_dependents(
    index: ProjectIndex,
    cache: ExtractionCache,
    repo_root: Path,
    parsed_changed: Sequence[ParsedFile],
    changed: Sequence[str],
    deleted: List[str],
    seed_node_ids: Sequence[str],
    candidate_indexed_untracked: Optional[List[str]],
    dependents_limit: int,
    dependent_depth: int,
) -> _DependentExpansion:
    dep_files, dependents_cap_hit = _cascade_dependent_files(
        index,
        seed_node_ids,
        set(changed) | set(deleted),
        dependents_limit,
        max(1, int(dependent_depth)),
    )
    if dependents_limit > 0:
        module_names = []
        for parsed in parsed_changed:
            try:
                language = registry.for_extension(Path(parsed.rel_path).suffix)
            except UnsupportedLanguageError:
                continue
            module_names.append(language.module_name_from_relpath(parsed.rel_path))
        extra = _unresolved_import_dependents(
            index, module_names, set(changed) | set(deleted) | set(dep_files)
        )
        room = dependents_limit - len(dep_files)
        dependents_cap_hit = dependents_cap_hit or len(extra) > max(room, 0)
        dep_files = [*dep_files, *extra[: max(room, 0)]]

    dep_parsed: List[ParsedFile] = []
    if dep_files:
        # A dependent removed from disk but absent from ``changed_paths``
        # would otherwise keep stale rows that retrieval still serves.
        missing_deps = [rel for rel in dep_files if not (repo_root / rel).is_file()]
        if missing_deps:
            deleted = sorted({*deleted, *missing_deps})
            dep_files = [rel for rel in dep_files if rel not in set(missing_deps)]
            if candidate_indexed_untracked is not None:
                candidate_indexed_untracked = [
                    rel for rel in candidate_indexed_untracked if rel not in deleted
                ]
        with cache.batch_writes():
            for rel_path in dep_files:
                full = repo_root / rel_path
                try:
                    parser = registry.for_extension(full.suffix)
                    parsed = _parse_one_cached(parser, full, repo_root, cache)
                    dep_parsed.append(parsed)
                except (UnsupportedLanguageError, ValueError, OSError):
                    continue
    return _DependentExpansion(
        dep_files, dep_parsed, deleted, candidate_indexed_untracked, dependents_cap_hit
    )


def _cascade_dependent_files(
    index: ProjectIndex,
    seed_node_ids: Sequence[str],
    already_processed: set[str],
    limit: int,
    depth: int,
) -> tuple[List[str], bool]:
    """Walk dependent files to ``depth`` hops so cascades are not truncated."""

    if not seed_node_ids or limit <= 0:
        return [], False
    collected: List[str] = []
    visited = set(already_processed)
    seen_nodes: set[str] = set()
    frontier = [node_id for node_id in dict.fromkeys(seed_node_ids) if node_id]
    cap_hit = False
    for _ in range(max(1, depth)):
        frontier = [node_id for node_id in frontier if node_id not in seen_nodes]
        if not frontier:
            break
        seen_nodes.update(frontier)
        remaining = limit - len(collected)
        if remaining <= 0:
            additional, _ = _find_dependent_files(index, frontier, visited, 1)
            cap_hit = bool(additional)
            break
        files, cap_hit = _find_dependent_files(index, frontier, visited, remaining)
        new_files = [path for path in files if path not in visited]
        if not new_files:
            break
        collected.extend(new_files)
        visited.update(new_files)
        if cap_hit:
            break
        frontier = [
            *(file_node_id(path) for path in new_files),
            *(str(row["symbol_id"]) for row in _read_refresh_impact(index, new_files)),
        ]
    return collected[:limit], cap_hit


def _file_context_for(
    index: ProjectIndex,
    repo_root: Path,
    changed: Sequence[str],
    result: RefreshResult,
    impacted_context: Any,
    budget: int,
) -> Optional[Dict[str, Any]]:
    """File-level context sized to what is left after the counters and v5 context.

    Measured on the payload without file context, so attaching it does not force
    trimming of the v5 slices. Returns None when the leftover is too small.
    """

    from dataclasses import replace

    from csegraph._core.core.serializer import to_dict
    from csegraph._core.retrieval.token_budget import DEFAULT_ENCODING, count_payload_tokens

    base = count_payload_tokens(
        to_dict(replace(result, context=None, file_context=None, token_budget=None)),
        DEFAULT_ENCODING,
    )
    used = (
        count_payload_tokens(to_dict(impacted_context), DEFAULT_ENCODING)
        if impacted_context is not None
        else 0
    )
    remaining = int((budget - base - used) * 0.85)
    if remaining < _FILE_CONTEXT_MIN_BUDGET:
        return None
    hits = file_impact(index, [file_node_id(rel) for rel in changed])
    packed = pack_files(str(repo_root), hits, token_budget=remaining, index=index)
    return {"schema_version": FILE_CONTEXT_SCHEMA, **packed}


def _index_counts(index: ProjectIndex) -> tuple[int, int]:
    files = index.conn.execute("SELECT COUNT(*) AS c FROM files").fetchone()["c"]
    symbols = index.conn.execute("SELECT COUNT(*) AS c FROM symbols").fetchone()["c"]
    return int(files), int(symbols)
