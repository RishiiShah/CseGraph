from __future__ import annotations

import json
from typing import Any, Sequence

from .adaptive_constants import _IMPACT_RELATIONS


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
        return "test" if source == target_id else "dependency"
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
