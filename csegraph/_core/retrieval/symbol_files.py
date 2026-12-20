"""Project task-selected symbols into file entries without widening their scope."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from csegraph._core.core.models import ContextRequest, ContextStatus
from csegraph._core.retrieval.adaptive import ContextService
from csegraph._core.retrieval.token_budget import MAX_TOKEN_BUDGET
from csegraph._core.text.source_reader import read_source_lines


def selected_symbol_files(
    db_path: str, repo_root: str, seed: dict[str, Any], request: ContextRequest
) -> dict[str, Any]:
    # Selection is shared with v5. The outer file envelope applies the user's
    # budget; this bounded internal budget avoids a second, smaller slice cap.
    selected = ContextService(db_path).retrieve(
        replace(
            request,
            target=str(seed["id"]),
            contract="symbol",
            token_budget=MAX_TOKEN_BUDGET,
            source_mode="never" if request.source_mode == "never" else "always",
            diagnostic=True,
        )
    )
    distances = {str(seed["id"]): 0}
    relations: dict[str, set[str]] = {}
    for edge in (selected.diagnostics or {}).get("relationships", []):
        other = edge["target"] if edge["source"] == edge["via"] else edge["source"]
        distances[other] = min(distances.get(other, 3), int(edge["distance"]))
        relations.setdefault(other, set()).add(edge["relation"])
    groups: dict[str, dict[str, Any]] = {}
    target_span = (
        (int(seed["start_line"]), int(seed["end_line"]))
        if seed.get("start_line") is not None and seed.get("end_line") is not None
        else None
    )
    for item in selected.slices:
        file = groups.setdefault(
            item.path,
            {
                "path": item.path,
                "scope": "symbols",
                "form": "outline",
                "role": "changed"
                if item.path == seed["path"]
                else ("dependent" if item.role in {"caller", "test"} else item.role),
                "distance": distances.get(str(item.id), 1),
                "relations": [],
                "outline": [],
            },
        )
        file["distance"] = min(file["distance"], distances.get(str(item.id), 1))
        if item.id != seed["id"]:
            file["relations"] = sorted(set(file["relations"]) | relations.get(str(item.id), set()))
        file["outline"].append({"name": item.symbol, "lines": item.lines, "role": item.role})
        # Target source lives once in target.code, not again in files[].code.
        if item.code and item.id != seed["id"] and item.lines:
            lines = list(range(item.lines[0], item.lines[1] + 1))
            if item.path == seed["path"] and target_span is not None:
                lines = [line for line in lines if not target_span[0] <= line <= target_span[1]]
            file.setdefault("_source_lines", set()).update(lines)
    for file in groups.values():
        lines = sorted(file.pop("_source_lines", set()))
        ranges: list[list[int]] = []
        for line in lines:
            if ranges and line == ranges[-1][1] + 1:
                ranges[-1][1] = line
            else:
                ranges.append([line, line])
        if ranges:
            try:
                fragments = [
                    read_source_lines(repo_root, file["path"], start, end) for start, end in ranges
                ]
            except OverflowError:
                fragments = []
            if fragments and all(fragment is not None for fragment in fragments):
                file.update(
                    form="code",
                    ranges=ranges,
                    code="\n".join((fragment or "").rstrip("\r\n") for fragment in fragments),
                )
            else:
                selected.missing.append({"kind": "source_unavailable", "path": file["path"]})
    return {
        "status": "ready"
        if selected.status == ContextStatus.READY and not selected.missing
        else "partial",
        "files": list(groups.values()),
        "references": [],
        "omitted": [],
        "missing": selected.missing,
        "more": {"count": 0, "by_distance": {}},
        "next": selected.next,
    }
