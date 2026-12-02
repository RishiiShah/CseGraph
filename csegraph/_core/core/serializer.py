from __future__ import annotations

from dataclasses import fields, is_dataclass
from enum import Enum
from typing import Any, Dict

from csegraph._core.text.compression import terse_prose


def to_dict(value: Any) -> Any:
    from csegraph._core.core.models import (
        ContextResponse,
        GraphEdgeView,
        GraphNodeView,
        GraphResult,
        MinimalResult,
        NextToolSuggestion,
        PathEdge,
        PathResult,
        PathStep,
        RefreshResult,
    )

    if isinstance(value, RefreshResult):
        refresh_payload = {
            item.name: to_dict(getattr(value, item.name))
            for item in fields(value)
            if item.name != "token_budget"
        }
        if value.token_budget is not None:
            _fit_refresh_payload(refresh_payload, value.token_budget)
        return refresh_payload
    if isinstance(value, ContextResponse):
        payload: Dict[str, Any] = {
            "schema_version": value.schema_version,
            "status": to_dict(value.status),
            "slices": [
                {
                    "path": item.path,
                    "lines": to_dict(item.lines),
                    "symbol": item.symbol,
                    "role": item.role,
                    "code": item.code,
                }
                for item in value.slices
            ],
        }
        for key in ("next", "diagnostics"):
            item = getattr(value, key)
            if item is not None:
                payload[key] = to_dict(item)
        if isinstance(payload.get("next"), dict) and payload["next"].get("reason"):
            payload["next"]["reason"] = terse_prose(payload["next"]["reason"])
        for key in ("candidates", "missing"):
            item = getattr(value, key)
            if item:
                payload[key] = to_dict(item)
        if value.warnings:
            payload["warnings"] = [terse_prose(warning) for warning in value.warnings]
        return payload
    if isinstance(value, GraphResult):
        payload = {
            "schema_version": "csegraph-graph-v2",
            "target": value.target,
            "nodes": to_dict(value.nodes),
        }
        if value.edges:
            payload["edges"] = to_dict(value.edges)
        if value.depth != 1:
            payload["depth"] = value.depth
        if value.summary:
            payload["summary"] = terse_prose(value.summary)
        if value.total_nodes:
            payload["total_nodes"] = value.total_nodes
        if value.total_edges:
            payload["total_edges"] = value.total_edges
        if value.truncated:
            payload["truncated"] = True
        return payload
    if isinstance(value, PathResult):
        payload = {
            "schema_version": "csegraph-path-v2",
            "source": value.source,
            "target": value.target,
            "found": value.found,
        }
        if value.found:
            payload["length"] = value.length
            payload["nodes"] = to_dict(value.nodes)
        if value.edges:
            payload["edges"] = to_dict(value.edges)
        if value.summary:
            payload["summary"] = value.summary
        return payload
    if isinstance(value, GraphNodeView):
        payload = {
            "id": value.id,
            "kind": value.kind,
            "name": value.name,
            "path": value.path,
        }
        if value.line_range is not None:
            payload["line_range"] = to_dict(value.line_range)
        return payload
    if isinstance(value, GraphEdgeView):
        payload = {
            "source": value.source,
            "target": value.target,
            "relation": value.relation,
        }
        if value.confidence != 1.0:
            payload["confidence"] = value.confidence
        if value.confidence_tier != "EXTRACTED":
            payload["confidence_tier"] = value.confidence_tier
        return payload
    if isinstance(value, PathStep):
        payload = {
            "node_id": value.node_id,
            "kind": value.kind,
            "name": value.name,
            "path": value.path,
        }
        if value.line_range is not None:
            payload["line_range"] = to_dict(value.line_range)
        return payload
    if isinstance(value, PathEdge):
        return {
            "source": value.source,
            "target": value.target,
            "relation": value.relation,
        }
    if isinstance(value, NextToolSuggestion):
        payload = {"tool": value.tool}
        if value.args:
            payload["arguments"] = to_dict(value.args)
        if value.reason:
            payload["reason"] = terse_prose(value.reason)
        return payload
    if isinstance(value, MinimalResult):
        payload = {
            "summary": terse_prose(value.summary),
            "entities": to_dict(value.key_entities[:3]),
        }
        if value.next_tool_suggestions:
            payload["next"] = to_dict(value.next_tool_suggestions[0])
        return payload
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {field.name: to_dict(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, (list, tuple)):
        return [to_dict(item) for item in value]
    if isinstance(value, dict):
        return {key: to_dict(item) for key, item in value.items()}
    return value


def _trim_collection_fields(
    payload: Dict[str, Any],
    omitted: Dict[str, int],
    keys: tuple[str, ...],
    fits: Any,
) -> None:
    for key in keys:
        items = payload.get(key)
        if not items:
            continue
        total = len(items)
        while items and not fits():
            items = (
                dict(list(items.items())[: len(items) // 2])
                if isinstance(items, dict)
                else items[: len(items) // 2]
            )
            omitted[key] = total - len(items)
            if items:
                payload[key] = items
            else:
                payload.pop(key, None)


def _fit_refresh_payload(payload: Dict[str, Any], budget: int) -> None:
    from csegraph._core.retrieval.token_budget import (
        DEFAULT_ENCODING,
        count_payload_tokens,
        validate_token_budget,
    )

    validate_token_budget(budget)

    def fits() -> bool:
        return count_payload_tokens(payload, DEFAULT_ENCODING) <= budget

    if fits():
        return
    payload.pop("timings_ms", None)
    for key in list(payload):
        if payload[key] is None or payload[key] == [] or payload[key] == {}:
            del payload[key]
    omitted: Dict[str, int] = {}
    payload["omitted"] = omitted
    # Trim verbose metadata before advisory context, and keep compact impacted/changed path lists
    # ahead of extra context slices so callers can see affected files.
    _trim_collection_fields(
        payload,
        omitted,
        ("unchanged_files", "changed_symbols", "parse_errors", "warnings"),
        fits,
    )
    file_context = payload.get("file_context")
    if isinstance(file_context, dict) and not fits():
        # File context is advisory: drop its tail before touching counters.
        dropped = {"files": 0, "references": 0}
        while not fits():
            if file_context.get("files"):
                file_context["files"].pop()
                dropped["files"] += 1
            elif file_context.get("references"):
                file_context["references"].pop()
                dropped["references"] += 1
            else:
                break
            file_context["status"] = "partial"
            for key, count in dropped.items():
                if count:
                    omitted[f"file_context.{key}"] = count
            files = file_context.get("files", [])
            references = file_context.get("references", [])
            file_context["forms"] = {
                "code": sum(item["form"] == "code" for item in files),
                "outline": sum(item["form"] == "outline" for item in files),
                "reference": len(references),
            }
            file_context["tokens"] = count_payload_tokens(
                {"files": files, "references": references}, DEFAULT_ENCODING
            )
        if not fits():
            # Envelope alone does not fit: drop the advisory block entirely.
            payload.pop("file_context", None)
            omitted.pop("file_context.files", None)
            omitted.pop("file_context.references", None)
            omitted["file_context"] = 1
    context = payload.get("context")
    if isinstance(context, dict) and not fits():
        for key in ("diagnostics", "warnings", "missing", "candidates", "next"):
            item = context.pop(key, None)
            if item:
                omitted[f"context.{key}"] = len(item) if isinstance(item, (list, dict)) else 1
        while len(context.get("slices") or []) > 1 and not fits():
            context["slices"].pop()
            omitted["context.slices"] = omitted.get("context.slices", 0) + 1
    _trim_collection_fields(
        payload,
        omitted,
        ("impacted_files", "changed_files", "deleted_files"),
        fits,
    )
    if isinstance(context, dict) and context.get("slices") and not fits():
        while context.get("slices") and not fits():
            context["slices"].pop()
            omitted["context.slices"] = omitted.get("context.slices", 0) + 1
            if not context["slices"]:
                context["status"] = "insufficient"
                context["missing"] = [{"kind": "response_budget"}]
    assert fits(), "refresh counters and omission markers exceed token budget"
