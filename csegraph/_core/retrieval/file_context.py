"""File-mode context: whole-file coverage under a token budget (csegraph-context-v6).

Resolves the task or target to one file, walks file edges, and packs candidates
by coverage first, then depth. Symbol-mode (csegraph-context-v5) stays available
through ``ContextService`` for callers that still parse it.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from csegraph._core.core.models import ContextRequest
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.retrieval.adaptive_constants import (
    TARGET_CONFIDENCE_THRESHOLD,
    TARGET_MARGIN_THRESHOLD,
)
from csegraph._core.retrieval.adaptive_discovery import _discover_candidates
from csegraph._core.retrieval.adaptive_ranking import _target_confidence
from csegraph._core.retrieval.file_graph import (
    DEFAULT_MAX_REFERENCES,
    file_impact,
    pack_files,
)
from csegraph._core.retrieval.freshness import FreshnessCoordinator
from csegraph._core.retrieval.token_budget import (
    DEFAULT_ENCODING,
    count_payload_tokens,
    validate_token_budget,
)
from csegraph._core.text.source_reader import read_source_lines

FILE_CONTEXT_SCHEMA = "csegraph-context-v6"
DEFAULT_FILE_BUDGET = 2000
_ONE_HOP = re.compile(r"\b(?:one[- ]hop|1[- ]hop|immediate)\b", re.I)
_CANDIDATE_PREVIEW = 5


class FileContextService:
    def __init__(self, db_path: str | Path):
        self.db_path = str(Path(db_path))

    def retrieve(self, request: ContextRequest) -> dict[str, Any]:
        started = time.perf_counter()
        if not request.task or not request.task.strip():
            raise ValueError("task must be a non-empty string")
        budget = DEFAULT_FILE_BUDGET if request.token_budget is None else request.token_budget
        validate_token_budget(budget)

        freshness = FreshnessCoordinator(self.db_path).ensure_current(request.repo)
        if freshness.status is not None:
            return self._envelope(
                request,
                status=(
                    "index_required" if freshness.status == "index_required" else "refresh_required"
                ),
                budget=budget,
                started=started,
                warnings=list(freshness.warnings),
                next_action=freshness.next,
            )

        index = ProjectIndex(self.db_path)
        try:
            index.initialize_schema()
            metadata = index.metadata()
            repo_root = str(Path(metadata["root_dir"]).resolve())
            ranked, exact = _discover_candidates(
                index, request.task, request.target, candidate_limit=12
            )
            confidence, margin = _target_confidence(ranked, exact=exact)
            resolved = bool(
                ranked
                and (
                    exact
                    or (
                        confidence >= TARGET_CONFIDENCE_THRESHOLD
                        and margin >= TARGET_MARGIN_THRESHOLD
                    )
                )
            )
            candidates = [
                {"id": str(row["id"]), "path": str(row["path"])}
                for row in ranked[:_CANDIDATE_PREVIEW]
            ]
            if not ranked:
                return self._envelope(
                    request,
                    status="needs_target",
                    budget=budget,
                    started=started,
                )

            # Ambiguous: still pack the top candidate so the agent gets files now,
            # and list the alternatives so it can re-target.
            seed = ranked[0]
            file_id = _file_id_for(index, str(seed["id"]))
            target_code = _target_body(repo_root, seed, budget)
            reserved = (
                count_payload_tokens({"target": target_code}, DEFAULT_ENCODING)
                if target_code
                else 0
            )
            depth = 1 if _ONE_HOP.search(request.task) else 2
            hits = file_impact(index, [file_id], depth=depth)
            packed = pack_files(
                repo_root,
                hits,
                token_budget=max(0, budget - reserved),
                index=index,
                max_references=DEFAULT_MAX_REFERENCES,
            )
            packed["tokens"] += reserved
            status = packed["status"] if resolved else "ambiguous"
            return self._envelope(
                request,
                status=status,
                candidates=[] if resolved else candidates,
                budget=budget,
                started=started,
                target={
                    "id": str(seed["id"]),
                    "name": str(seed.get("name") or ""),
                    "path": str(seed["path"]),
                    "lines": _lines(seed),
                    "code": target_code,
                },
                packed=packed,
            )
        finally:
            index.close()

    def _envelope(
        self,
        request: ContextRequest,
        *,
        status: str,
        budget: int,
        started: float,
        target: dict[str, Any] | None = None,
        packed: dict[str, Any] | None = None,
        candidates: list[dict[str, Any]] | None = None,
        warnings: list[str] | None = None,
        next_action: Any = None,
    ) -> dict[str, Any]:
        body = packed or {}
        return {
            "schema_version": FILE_CONTEXT_SCHEMA,
            "status": status,
            "task": request.task,
            "token_budget": budget,
            "tokens": body.get("tokens", 0),
            "target": target,
            "forms": body.get("forms", {"code": 0, "outline": 0, "reference": 0}),
            "files": body.get("files", []),
            "references": body.get("references", []),
            "more": body.get("more", {"count": 0, "by_distance": {}}),
            "omitted": body.get("omitted", []),
            "candidates": candidates or [],
            "warnings": warnings or [],
            "next": next_action,
            "timings_ms": {"total": round((time.perf_counter() - started) * 1000.0, 2)},
        }


def _target_body(repo_root: str, seed: dict[str, Any], budget: int) -> str | None:
    """The target's own source. Reserved before any file, capped at 90% of budget."""

    lines = _lines(seed)
    if lines is None:
        return None
    try:
        code = read_source_lines(repo_root, str(seed["path"]), lines[0], lines[1])
    except (OverflowError, ValueError):
        return None
    if not code:
        return None
    if count_payload_tokens(code, DEFAULT_ENCODING) > int(budget * 0.9):
        return None
    return code


def _file_id_for(index: ProjectIndex, node_id: str) -> str:
    if node_id.startswith("file::"):
        return node_id
    row = index.conn.execute("SELECT file_id FROM symbols WHERE id = ?", (node_id,)).fetchone()
    if row is None:
        raise ValueError(f"target has no file: {node_id}")
    return str(row["file_id"])


def _lines(row: dict[str, Any]) -> list[int] | None:
    start = row.get("start_line")
    end = row.get("end_line")
    if start is None or end is None:
        return None
    return [int(start), int(end)]


__all__ = ["DEFAULT_FILE_BUDGET", "FILE_CONTEXT_SCHEMA", "FileContextService"]
