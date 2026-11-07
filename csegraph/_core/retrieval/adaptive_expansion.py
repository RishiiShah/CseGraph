from __future__ import annotations

import ast
import json
import re
import textwrap
import time
from typing import Any, Sequence

from csegraph._core.core.models import (
    ContextRequest,
    ContextResponse,
    ContextSlice,
    ContextStatus,
    ContextTarget,
)
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.retrieval.freshness import FreshnessResult
from csegraph._core.retrieval.token_budget import (
    DEFAULT_ENCODING,
    count_payload_tokens,
    response_tokens,
)
from csegraph._core.text.source_reader import read_source_lines

from .adaptive_caps import HARD_MAX_CANDIDATES
from .adaptive_constants import (
    _IMPACT_RELATIONS,
    ADAPTIVE_SCHEMA_VERSION,
)
from .adaptive_discovery import (
    _binding_target_ids,
    _load_candidate_rows,
    _symbol_ids_in_file,
)
from .adaptive_ranking import _deduplicate_ranked_rows, _role_rank
from .impact_batch import ImpactBatch


def _expand_impact(
    index: ProjectIndex,
    ranked: list[dict[str, Any]],
    target_id: str,
    intent: str,
    *,
    candidate_limit: int,
    relationship_limit: int,
    depth: int = 1,
) -> tuple[list[dict[str, Any]], dict[str, str], list[dict[str, Any]]]:
    """Expand impact both directions, then continue through cascade hops."""

    depth = max(1, min(int(depth), 3))
    roles: dict[str, str] = {target_id: "target"}
    distances: dict[str, int] = {target_id: 0}
    order: list[str] = []
    relationship_rows: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()
    inferred_node_ids: set[str] = set()
    frontier: list[str] = [target_id]
    node_ceiling = max(candidate_limit, relationship_limit)

    batch = ImpactBatch(index)
    for level in range(1, depth + 1):
        next_frontier: list[str] = []
        adjacency = batch.adjacent(frontier, relationship_limit)
        bridged_map = batch.bridged(
            _level_other_nodes(adjacency, frontier),
            node_ceiling,
        )
        for node_id in frontier:
            edges = adjacency.get(node_id, [])
            for edge in edges:
                if edge.get("inferred"):
                    inferred_node_ids.update(
                        {str(edge.get("source") or ""), str(edge.get("target") or "")}
                    )
                outgoing = str(edge["source"]) == node_id
                other = str(edge["target"] if outgoing else edge["source"])
                if not other or other == node_id:
                    continue
                edge_key = (
                    str(edge["source"]),
                    str(edge["target"]),
                    str(edge["relation"]),
                )
                if edge_key not in seen_edges:
                    seen_edges.add(edge_key)
                    relationship_rows.append({**edge, "distance": level, "via": node_id})
                role = _relationship_role(edge, node_id)
                for candidate in bridged_map.get(other, [other]):
                    distance = level
                    if candidate == target_id:
                        continue
                    if distance > distances.get(candidate, distance):
                        continue
                    if candidate not in distances or distance < distances[candidate]:
                        distances[candidate] = distance
                        next_frontier.append(candidate)
                        order.append(candidate)
                    current = roles.get(candidate)
                    if (
                        role == "test"
                        or current is None
                        or _role_rank(role, intent) < _role_rank(current, intent)
                    ):
                        roles[candidate] = role
                if len(distances) >= node_ceiling or len(seen_edges) >= relationship_limit:
                    break
            if len(distances) >= node_ceiling or len(seen_edges) >= relationship_limit:
                break
        frontier = list(dict.fromkeys(next_frontier))
        if not frontier or len(distances) >= node_ceiling or len(seen_edges) >= relationship_limit:
            break

    neighbor_ids = list(dict.fromkeys(order))
    neighbor_ids.sort(
        key=lambda node_id: (
            distances.get(node_id, depth + 1),
            _role_rank(roles.get(node_id, "context"), intent),
        )
    )
    loaded = _load_candidate_rows(index, neighbor_ids)
    for node_id, row in loaded.items():
        if node_id == target_id:
            continue
        path = str(row.get("path") or "")
        if bool(row.get("is_test")) or path.startswith("tests/") or "/tests/" in path:
            roles[node_id] = "test"
    existing = {str(row["id"]): row for row in ranked}
    base_score = float(ranked[0].get("_score", 0.0)) if ranked else 1.0
    emitted_position = 0
    for node_id in neighbor_ids:
        candidate_row = loaded.get(node_id)
        if candidate_row is None:
            continue
        distance = distances.get(node_id, depth + 1)
        role = roles.get(node_id, "context")
        bonus = {"test": 8.0, "dependency": 7.0, "caller": 6.0}.get(role, 4.0)
        if intent == "debug" and role == "test":
            bonus += 4.0
        bonus -= max(0, distance - 1) * 2.5
        merged = dict(existing.get(node_id, {}))
        merged.update(candidate_row)
        candidate_row["_score"] = base_score - 10.0 + bonus - emitted_position * 0.01
        candidate_row["_rank_position"] = len(ranked) + emitted_position
        candidate_row["_distance"] = distance
        reasons = [
            f"{'one-hop' if distance == 1 else 'cascade'} {role}",
        ]
        if node_id in inferred_node_ids:
            reasons.append("single-candidate indirect reference")
        candidate_row["_rank_reasons"] = reasons
        merged["_score"] = candidate_row["_score"]
        merged["_rank_position"] = candidate_row["_rank_position"]
        merged["_distance"] = candidate_row["_distance"]
        merged["_rank_reasons"] = candidate_row["_rank_reasons"]
        merged["_scope_rank"] = 0
        merged["_graph_rank"] = 0
        merged["_penalty_rank"] = 0
        existing[node_id] = merged
        emitted_position += 1
    expanded = sorted(
        existing.values(),
        key=lambda row: (
            0 if str(row["id"]) == target_id else 1,
            _role_rank(roles.get(str(row["id"]), "context"), intent),
            int(row.get("_distance", 0)),
            int(row.get("_rank_position", HARD_MAX_CANDIDATES)),
            -float(row.get("_score", 0.0)),
            str(row["path"]),
        ),
    )
    return _deduplicate_ranked_rows(expanded)[:candidate_limit], roles, relationship_rows


def _level_other_nodes(
    adjacency: dict[str, list[dict[str, Any]]],
    frontier: Sequence[str],
) -> list[str]:
    """Far endpoint of every edge leaving the frontier, in first-seen order."""

    others: list[str] = []
    for node_id in frontier:
        for edge in adjacency.get(node_id, []):
            outgoing = str(edge["source"]) == node_id
            other = str(edge["target"] if outgoing else edge["source"])
            if other and other != node_id:
                others.append(other)
    return list(dict.fromkeys(others))


def _adjacent_impact_edges(
    index: ProjectIndex,
    node_id: str,
    limit: int,
) -> list[dict[str, Any]]:
    """Single-node adapter over the batched adjacency. Prefer ImpactBatch in loops."""

    from .impact_batch import ImpactBatch

    return ImpactBatch(index).adjacent([node_id], limit)[node_id]


def _bridged_impact_nodes(
    index: ProjectIndex,
    node_id: str,
    distance: int,
    limit: int,
) -> list[tuple[str, int]]:
    """Single-node adapter over the batched bridging. Prefer ImpactBatch in loops."""

    from .impact_batch import ImpactBatch

    ids = ImpactBatch(index).bridged([node_id], limit)[node_id]
    return [(item, distance) for item in ids]


def _literal_references_in_file(
    root_dir: str,
    rel_path: str,
    language: str,
) -> list[tuple[str, str, str]]:
    """Literal dispatch and registration references in one file, parsed once."""

    try:
        source = (
            read_source_lines(root_dir, rel_path, 1, 10_000, max_chars=262_144)
            if root_dir
            else None
        )
    except OverflowError:
        return []
    if not source:
        return []

    references: list[tuple[str, str, str]] = []
    if language.lower() == "python":
        try:
            tree = ast.parse(textwrap.dedent(source))
        except (SyntaxError, ValueError):
            return []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Call):
                call = node.func
                if (
                    isinstance(call.func, ast.Name)
                    and call.func.id == "getattr"
                    and len(call.args) >= 2
                    and isinstance(call.args[1], ast.Constant)
                    and isinstance(call.args[1].value, str)
                ):
                    references.append(
                        (
                            call.args[1].value,
                            "dispatches",
                            f'getattr(..., "{call.args[1].value}")',
                        )
                    )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Subscript):
                literal_key = _literal_string(node.func.slice)
                if literal_key:
                    references.append((literal_key, "dispatches", f'...["{literal_key}"](...)'))
            if isinstance(node, ast.Dict):
                for dict_key, dict_value in zip(node.keys, node.values, strict=True):
                    if not (isinstance(dict_key, ast.Constant) and isinstance(dict_key.value, str)):
                        continue
                    symbol_name = _ast_symbol_name(dict_value)
                    if symbol_name:
                        references.append((symbol_name, "registers", dict_key.value))
    else:
        for body in re.findall(
            r"(?:const|let|var)\s+\w+\s*=\s*\{(.*?)\}\s*;",
            source,
            flags=re.DOTALL,
        ):
            for key, symbol_name in re.findall(
                r"([A-Za-z_$][\w$]*)\s*:\s*([A-Za-z_$][\w$]*)",
                body,
            ):
                references.append((symbol_name, "registers", key))
    return references


def _ast_symbol_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _literal_string(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _reference_terminal_name(name: str) -> str:
    return name.rsplit(".", 1)[-1].strip()


def _unique_reference_candidates(
    index: ProjectIndex,
    name: str,
    source_file_id: str,
) -> list[str]:
    """Resolve a weak dynamic reference only when one canonical target remains."""

    if not name:
        return []
    local = _symbol_ids_in_file(index, source_file_id, name)
    if local:
        return local if len(local) > 1 else [local[0]]

    binding_rows = index.conn.execute(
        """
        SELECT file_id, local_name, imported_name, qualified_name,
               resolved_file_id, resolved_symbol_id
        FROM import_bindings
        WHERE file_id = ? AND LOWER(local_name) = LOWER(?)
        ORDER BY start_line, local_name
        LIMIT 8
        """,
        (source_file_id, name),
    ).fetchall()
    bound: set[str] = set()
    for binding in binding_rows:
        bound.update(_binding_target_ids(index, dict(binding), visited=set(), depth=0))
    if bound:
        return sorted(bound)
    return _exact_symbol_name_candidates(index, name)


def _exact_symbol_name_candidates(index: ProjectIndex, name: str) -> list[str]:
    rows = index.conn.execute(
        """
        SELECT s.id
        FROM symbols AS s
        JOIN files AS f ON f.id = s.file_id
        WHERE LOWER(s.name) = LOWER(?)
           OR LOWER(s.name) LIKE '%.' || LOWER(?)
        ORDER BY f.path, s.start_line
        LIMIT 2
        """,
        (name, name),
    ).fetchall()
    return [str(row["id"]) for row in rows]


def _json_string_list(value: Any) -> list[str]:
    if not isinstance(value, str):
        return []
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list) or any(not isinstance(item, str) for item in parsed):
        return []
    return list(dict.fromkeys(parsed))


def _relationship_role(edge: dict[str, Any], target_id: str) -> str:
    relation = str(edge.get("relation") or "")
    source = str(edge.get("source") or "")
    target = str(edge.get("target") or "")
    if relation == "tested_by":
        return "test"
    if relation in {"calls", "dispatches", "registers", "inherits"}:
        return "dependency" if source == target_id else "caller"
    if relation == "decorates":
        return "dependency" if target == target_id else "caller"
    return "dependency" if source == target_id else "caller"


def _deduplicate_relationships(
    edges: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for edge in edges:
        relation = str(edge.get("relation") or "")
        if relation not in _IMPACT_RELATIONS:
            continue
        key = (
            str(edge.get("source") or ""),
            str(edge.get("target") or ""),
            relation,
        )
        if not all(key) or key in seen:
            continue
        seen.add(key)
        result.append(edge)
    return result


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
    return _content_response_tokens(response) <= request.token_budget


def _required_target_budget(
    response: ContextResponse,
    target_slice: ContextSlice,
    request: ContextRequest,
) -> int:
    response.slices.append(target_slice)
    try:
        return _content_response_tokens(response)
    finally:
        response.slices.pop()


def _response_payload_without_self_count(response: ContextResponse) -> dict[str, Any]:
    from csegraph._core.core.serializer import to_dict

    return to_dict(response)


def _content_response_tokens(response: ContextResponse) -> int:
    """Count context content without optional diagnostic metadata."""

    payload = _response_payload_without_self_count(response)
    payload.pop("diagnostics", None)
    return count_payload_tokens(payload, DEFAULT_ENCODING)


def _finalize_response(
    response: ContextResponse,
    request: ContextRequest,
    started: float,
) -> None:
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
        if len(response.slices) > 1:
            response.slices.pop()
            continue
        if response.next is not None:
            response.next = None
            continue
        if response.missing and any(len(item) > 1 for item in response.missing):
            response.missing = [
                {"kind": str(item.get("kind") or "response_budget")} for item in response.missing
            ]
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
