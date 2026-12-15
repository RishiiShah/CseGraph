from __future__ import annotations

from typing import Any, Sequence

from csegraph._core.index.repository import ProjectIndex

from .adaptive_caps import HARD_MAX_CANDIDATES
from .adaptive_discovery import (
    _load_candidate_rows,
)
from .adaptive_ranking import _deduplicate_ranked_rows, _role_rank
from .adaptive_relationships import (
    _level_other_nodes,
    _relationship_role,
)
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
    scope_roles: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str], list[dict[str, Any]], bool]:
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
        traversal_roles = scope_roles
        if scope_roles is not None and "test" in scope_roles and depth > 1:
            traversal_roles = scope_roles | {"caller"}
        adjacency = batch.adjacent(frontier, relationship_limit, roles=traversal_roles)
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
                # Compose roles relative to the original target. A caller of a
                # dependency (or dependency of a caller) is only related to it.
                parent_role = roles.get(node_id, "context")
                if role != "test" and parent_role not in {"target", role}:
                    role = "related"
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
        # Trust the parser's symbol classification, not the containing directory.
        if bool(row.get("is_test")):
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
    return (
        _deduplicate_ranked_rows(expanded)[:candidate_limit],
        roles,
        relationship_rows,
        batch.truncated or len(distances) >= node_ceiling,
    )


def _constructor_context(
    index: ProjectIndex,
    rows: list[dict[str, Any]],
    roles: dict[str, str],
    relationships: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """A call to a class needs its declaration and constructor, not every method."""
    called = {str(edge["target"]) for edge in relationships if edge["relation"] == "calls"}
    present = {str(row["id"]) for row in rows}
    projected = []
    for row in rows:
        node_id = str(row["id"])
        if (
            row.get("kind") != "class"
            or roles.get(node_id) != "dependency"
            or node_id not in called
        ):
            projected.append(row)
            continue
        methods = index.conn.execute(
            "SELECT id, name FROM symbols WHERE parent_id = ?", (node_id,)
        ).fetchall()
        constructors = [
            str(method["id"])
            for method in methods
            if str(method["name"]).rsplit(".", 1)[-1] in {"__init__", "constructor"}
        ]
        if len(constructors) != 1:
            projected.append(row)
            continue
        constructor = _load_candidate_rows(index, constructors).get(constructors[0])
        if constructor is None:
            projected.append(row)
            continue
        projected.append({**row, "end_line": row["start_line"]})
        if constructors[0] not in present:
            constructor.update({key: value for key, value in row.items() if key.startswith("_")})
            constructor["_rank_reasons"] = ["constructor of called class"]
            roles[constructors[0]] = "dependency"
            projected.append(constructor)
            present.add(constructors[0])
    return projected
