"""Task-selected context grouped by file (csegraph-context-v6).

Symbol targets retain their selected source spans and roles. Explicit file
targets use whole-file impact coverage. Refresh also retains whole-file packing.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from csegraph._core.core.models import ContextRequest
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.retrieval.adaptive_discovery import _discover_candidates
from csegraph._core.retrieval.adaptive_ranking import (
    _is_resolved,
    _matches_target,
    _target_confidence,
)
from csegraph._core.retrieval.file_graph import (
    FILE_CHAR_CEILING,
    FILE_CONTEXT_SCHEMA,
    file_impact,
    pack_files,
)
from csegraph._core.retrieval.freshness import FreshnessCoordinator
from csegraph._core.retrieval.symbol_files import selected_symbol_files
from csegraph._core.retrieval.token_budget import (
    DEFAULT_ENCODING,
    count_payload_tokens,
    validate_token_budget,
)
from csegraph._core.text.source_reader import read_source_lines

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
            if request.target:
                file = index.conn.execute(
                    "SELECT id, path FROM files WHERE path = ? OR id = ?",
                    (request.target.replace("\\", "/"), request.target),
                ).fetchone()
                if file is not None:
                    ranked = [{**dict(file), "name": Path(file["path"]).name, "kind": "file"}]
                    exact = True
            confidence, margin = _target_confidence(ranked, exact=exact)
            resolved = _is_resolved(
                ranked, request.target, exact=exact, confidence=confidence, margin=margin
            )
            if not ranked:
                return self._envelope(
                    request,
                    status="needs_target",
                    budget=budget,
                    started=started,
                )

            if not resolved:
                # Never guess: packing the top candidate spends the budget on code that
                # is often unrelated. Return the alternatives so the agent can re-target.
                matches = _same_name_matches(ranked, request.target)
                listed = (matches or ranked)[:_CANDIDATE_PREVIEW]
                candidates: list[dict[str, Any]] = [
                    {"id": str(row["id"]), "path": str(row["path"])} for row in listed
                ]
                reason = "If candidates are not enough, retry with one candidate ID as target."
                target_missing = bool(request.target) and not _matches_target(ranked[0])
                if target_missing:
                    reason = (
                        "No symbol or file matches the target. Candidates match the task text "
                        "only. Retry with one candidate ID or a name that exists in the code."
                    )
                if matches:
                    for candidate, row in zip(candidates, listed, strict=True):
                        candidate["lines"] = _lines(row)
                if len(matches) > len(listed):
                    reason = (
                        f"Only {len(listed)} matching definitions are listed; more exist. "
                        "Retry with one candidate ID or a qualified name as target."
                    )
                elif matches and request.source_mode != "never":
                    # Code for every definition or for none: a subset would favour one.
                    bodies = [_target_body(repo_root, row, budget) for row in listed]
                    if all(bodies):
                        for candidate, body in zip(candidates, bodies, strict=True):
                            candidate["code"] = body
                return self._envelope(
                    request,
                    status="needs_target" if target_missing else "ambiguous",
                    candidates=candidates,
                    budget=budget,
                    started=started,
                    next_action={
                        "tool": "csegraph_context",
                        "arguments": {"contract": "file"},
                        "reason": reason,
                    },
                )

            seed = ranked[0]
            file_id = _file_id_for(index, str(seed["id"]))
            target_code = (
                _target_body(repo_root, seed, budget) if request.source_mode != "never" else None
            )
            reserved = (
                count_payload_tokens({"target": target_code}, DEFAULT_ENCODING)
                if target_code
                else 0
            )
            if str(seed["id"]).startswith("symbol::"):
                packed = selected_symbol_files(self.db_path, repo_root, seed, request)
                if request.source_mode != "never" and target_code is None:
                    packed["status"] = "partial"
                    packed["missing"].append({"kind": "target_source", "path": seed["path"]})
            else:
                depth = 1 if _ONE_HOP.search(request.task) else 2
                hits = file_impact(index, [file_id], depth=depth)
                packed = pack_files(
                    repo_root,
                    hits,
                    token_budget=max(0, budget - reserved),
                    index=index,
                    include_code=request.source_mode != "never",
                )
            return self._envelope(
                request,
                status=packed["status"],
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
                next_action=packed.get("next"),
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
        payload = {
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
        }
        if request.diagnostic:
            payload["timings_ms"] = {"total": round((time.perf_counter() - started) * 1000.0, 2)}
        if body.get("missing"):
            payload["missing"] = body["missing"]
        _fit_envelope(payload, budget)
        return payload


def _fit_envelope(payload: dict[str, Any], budget: int) -> None:
    omitted_count = sum(item.get("count", 1) for item in payload["omitted"])
    omission_units = {item.get("unit", "files") for item in payload["omitted"]}
    metadata_omitted: list[str] = []
    while True:
        payload["forms"] = {
            "code": sum(item["form"] == "code" for item in payload["files"]),
            "outline": sum(item["form"] == "outline" for item in payload["files"]),
            "reference": len(payload["references"]),
        }
        if omitted_count:
            payload["omitted"] = [
                {
                    "count": omitted_count,
                    "reason": "context_limit",
                    "unit": "symbols" if omission_units == {"symbols"} else "files",
                }
            ]
        if metadata_omitted:
            payload["metadata_omitted"] = metadata_omitted
        for _ in range(8):
            tokens = count_payload_tokens(payload, DEFAULT_ENCODING)
            if payload["tokens"] == tokens:
                break
            payload["tokens"] = tokens
        if count_payload_tokens(payload, DEFAULT_ENCODING) <= budget:
            return
        if payload["omitted"] and not omitted_count:
            omitted_count = len(payload["omitted"])
        elif any("code" in item for item in payload["candidates"]):
            for item in payload["candidates"]:
                item.pop("code", None)
            metadata_omitted.append("candidates.code")
        elif payload["candidates"]:
            payload["candidates"] = []
            metadata_omitted.append("candidates")
        elif payload["warnings"]:
            payload["warnings"] = []
            metadata_omitted.append("warnings")
        elif payload["task"] is not None:
            payload["task"] = None
            metadata_omitted.append("task")
        elif payload["references"]:
            payload["references"].pop()
            omitted_count += 1
        elif coded := [item for item in payload["files"] if item.get("code")]:
            # Degrade to outline before dropping: a caller's name and lines cost a
            # few tokens; dropping the file hides that the relationship exists.
            coded[-1].pop("code")
            coded[-1].pop("ranges", None)
            coded[-1]["form"] = "outline"
            if "files.code" not in metadata_omitted:
                metadata_omitted.append("files.code")
            if payload["status"] == "ready":
                payload["status"] = "partial"
        elif payload["files"]:
            removed = payload["files"].pop()
            target = payload["target"] or {}
            redundant_target = (
                removed.get("scope") == "symbols"
                and removed["path"] == target.get("path")
                and not removed.get("code")
                and all(item["name"] == target.get("name") for item in removed.get("outline", []))
            )
            if not redundant_target:
                omitted_count += 1
        elif payload["target"] is not None and payload["target"].get("code") is not None:
            payload["target"]["code"] = None
            metadata_omitted.append("target.code")
            if payload["status"] == "ready":
                payload["status"] = "partial"
        elif payload["target"] is not None:
            payload["target"] = None
            metadata_omitted.append("target")
        elif payload["next"] is not None:
            payload["next"] = None
            metadata_omitted.append("next")
        elif payload.get("missing") and any(
            set(item) - {"kind", "omitted"} for item in payload["missing"]
        ):
            payload["missing"] = [
                {key: value for key, value in item.items() if key in {"kind", "omitted"}}
                for item in payload["missing"]
            ]
        else:
            status = payload["status"]
            more = payload["more"]["count"]
            missing = bool(payload.get("missing"))
            payload.clear()
            payload.update(
                {
                    "schema_version": FILE_CONTEXT_SCHEMA,
                    "status": status,
                    "token_budget": budget,
                    "tokens": 0,
                    "files": [],
                    "references": [],
                    "forms": {"code": 0, "outline": 0, "reference": 0},
                    "more": {"count": more},
                    "omitted": [{"count": omitted_count, "reason": "token_budget"}]
                    if omitted_count
                    else [],
                    "metadata_omitted": ["other"],
                }
            )
            if missing:
                payload["missing"] = [{"kind": "context_limit"}]
            for _ in range(8):
                tokens = count_payload_tokens(payload, DEFAULT_ENCODING)
                if payload["tokens"] == tokens:
                    return
                payload["tokens"] = tokens
            return
        if omitted_count and payload["status"] == "ready":
            payload["status"] = "partial"


def _same_name_matches(ranked: list[dict[str, Any]], target: str | None) -> list[dict[str, Any]]:
    """Definitions the explicit target names, without the task's full-text matches."""

    if not target:
        return []
    name = target.strip().rsplit(".", 1)[-1].casefold()
    return [
        row
        for row in ranked
        if "explicit target candidate" in row["_rank_reasons"]
        and str(row["name"]).rsplit(".", 1)[-1].casefold() == name
    ]


def _target_body(repo_root: str, seed: dict[str, Any], budget: int) -> str | None:
    """The target's own source. Reserved before any file, capped at 90% of budget."""

    lines = _lines(seed)
    if lines is None:
        return None
    try:
        code = read_source_lines(
            repo_root, str(seed["path"]), lines[0], lines[1], max_chars=FILE_CHAR_CEILING
        )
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
