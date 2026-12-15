from __future__ import annotations

import time
from typing import Any, Sequence

from csegraph._core.core.models import (
    ContextRequest,
    ContextResponse,
    ContextSlice,
    ContextStatus,
    ContextTarget,
)
from csegraph._core.core.serializer import to_dict
from csegraph._core.retrieval.freshness import FreshnessResult
from csegraph._core.retrieval.token_budget import (
    DEFAULT_ENCODING,
    count_payload_tokens,
    response_tokens,
)
from csegraph._core.text.source_reader import read_source_lines

from .adaptive_constants import ADAPTIVE_SCHEMA_VERSION


def _context_target(row: dict[str, Any], confidence: float) -> ContextTarget:
    return ContextTarget(
        id=str(row["id"]),
        name=str(row["name"]),
        kind=str(row["kind"]),
        path=str(row["path"]),
        lines=_line_range(row),
        confidence=round(confidence, 4),
    )


def _line_range(row: dict[str, Any]) -> list[int] | None:
    start = row.get("start_line")
    end = row.get("end_line")
    if start is None or end is None:
        return None
    return [int(start), int(end)]


def _read_symbol_source(repo_root: str, row: dict[str, Any]) -> str | None:
    line_range = _line_range(row)
    if line_range is None:
        return None
    return read_source_lines(
        repo_root,
        str(row["path"]),
        line_range[0],
        line_range[1],
    )


def _response_within_limits(response: ContextResponse, request: ContextRequest) -> bool:
    assert request.token_budget is not None
    return _content_response_tokens(response) <= request.token_budget


def _signature(code: str) -> str:
    """Header lines up to the one that opens the body (`:` or `{`), at most 8."""
    lines = code.splitlines()[:8]
    for end, line in enumerate(lines):
        if line.rstrip().endswith((":", "{")):
            return "\n".join(lines[: end + 1]) + "\n"
    return lines[0] + "\n" if lines else ""


def _required_target_budget(response: ContextResponse, target_slice: ContextSlice) -> int:
    response.slices.append(target_slice)
    try:
        return _content_response_tokens(response)
    finally:
        response.slices.pop()


def _content_response_tokens(response: ContextResponse) -> int:
    """Count context content without optional diagnostic metadata."""

    payload = to_dict(response)
    payload.pop("diagnostics", None)
    return count_payload_tokens(payload, DEFAULT_ENCODING)


def _note_omission(response: ContextResponse, kind: str, count: int) -> None:
    if response.status == ContextStatus.READY:
        response.status = ContextStatus.PARTIAL
    existing = next((item for item in response.missing if item.get("kind") == kind), None)
    if existing is None:
        response.missing.append({"kind": kind, "omitted": count})
    else:
        existing["omitted"] = int(existing.get("omitted", 0)) + count


def _finalize_response(
    response: ContextResponse,
    request: ContextRequest,
    started: float,
) -> None:
    assert request.token_budget is not None
    if response.diagnostics is not None:
        usage = response.diagnostics.get("usage")
        if isinstance(usage, dict):
            usage["latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
            usage["tokens"] = 0
            for _ in range(8):
                tokens = response_tokens(response)
                if usage["tokens"] == tokens:
                    break
                usage["tokens"] = tokens
    while True:
        tokens = response_tokens(response)
        if tokens <= request.token_budget:
            return
        if response.diagnostics is not None:
            response.diagnostics = None
            continue
        if response.warnings:
            response.warnings.pop()
            continue
        if response.candidates:
            response.candidates.pop()
            continue
        if len(response.slices) > 1:
            response.slices.pop()
            _note_omission(response, "response_budget", 1)
            continue
        if response.next is not None:
            response.next = None
            continue
        if response.missing and any(set(item) - {"kind", "omitted"} for item in response.missing):
            response.missing = [
                {key: value for key, value in item.items() if key in {"kind", "omitted"}}
                for item in response.missing
            ]
            continue
        last = response.slices[0] if response.slices else None
        if last is not None and last.role == "target" and last.code != _signature(last.code):
            # Keep the target's identity and signature rather than return nothing.
            last.code = _signature(last.code)
            response.status = ContextStatus.PARTIAL
            response.missing.append({"kind": "target_source", "omitted": "body"})
            continue
        if response.slices:
            response.slices.clear()
            response.status = ContextStatus.INSUFFICIENT
            response.missing = [{"kind": "response_budget"}]
            continue
        return


def _ambiguous_response(
    *,
    request: ContextRequest,
    intent: str,
    candidates: Sequence[dict[str, Any]],
    freshness: FreshnessResult,
    revision: int,
    cache_state: str,
    plan: dict[str, Any],
    started: float,
) -> ContextResponse:
    response = ContextResponse(
        schema_version=ADAPTIVE_SCHEMA_VERSION,
        status=ContextStatus.AMBIGUOUS,
        slices=[],
        candidates=[
            {
                "id": row["id"],
                "name": row["name"],
                "kind": row["kind"],
                "path": row["path"],
                "lines": _line_range(row),
            }
            for row in candidates[:3]
        ],
        next={
            "tool": "csegraph_context",
            "reason": "Retry with one candidate ID as target.",
        },
        warnings=list(freshness.warnings),
    )
    if request.diagnostic:
        response.diagnostics = {
            "target": None,
            "intent": intent,
            "plan": plan.get("plan_mode"),
            "confidence": plan.get("confidence"),
            "score_margin": plan.get("margin"),
            "caps": dict(plan.get("caps") or {}),
            "freshness": {
                "state": freshness.state,
                "revision": revision,
                "refreshed_files": freshness.refreshed_files,
            },
            "usage": {
                "tokens": 0,
                "budget": request.token_budget,
                "encoding": DEFAULT_ENCODING,
                "cache": cache_state,
            },
        }
    _finalize_response(response, request, started)
    return response
