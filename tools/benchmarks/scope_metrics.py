"""Task-relative evidence metrics shared by symbol and file context checks."""

from __future__ import annotations

import ast
import re
from typing import Any


def expected_scope(spec: dict[str, Any], query: str) -> list[dict[str, Any]]:
    result = []
    for name, role, path in spec["expected"][query]:
        source = spec["sources"][path]
        if f"{path}::{name}" in spec.get("ranges", {}):
            lines = spec["ranges"][f"{path}::{name}"]
        elif path.endswith(".py"):
            node = next(
                node
                for node in ast.walk(ast.parse(source))
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
            )
            lines = [node.lineno, node.end_lineno]
        else:
            text = source.splitlines()
            start = next(i for i, line in enumerate(text) if re.search(rf"function {name}\(", line))
            end = next(i for i in range(start + 1, len(text)) if text[i].strip() == "}")
            lines = [start + 1, end + 1]
        result.append({"symbol": name, "role": role, "path": path, "lines": lines})
    return result


def context_entities(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if "slices" in payload:
        return payload["slices"]
    entries = []
    target = payload.get("target") or {}
    if target.get("name") and target.get("lines"):
        entries.append({**target, "symbol": target["name"], "role": "target"})
    for file in payload.get("files", []):
        for item in file.get("outline", []):
            entries.append(
                {
                    **item,
                    "symbol": item["name"],
                    "path": file["path"],
                    "role": item.get("role", file.get("role")),
                }
            )
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for entry in entries:
        key = (entry["path"], entry["symbol"], tuple(entry.get("lines") or []))
        unique.setdefault(key, entry)
    return list(unique.values())


def _span(path: str, lines: list[int] | None) -> set[tuple[str, int]]:
    return {(path, line) for line in range(lines[0], lines[1] + 1)} if lines else set()


def evaluate_scope(payload: dict[str, Any], expected: list[dict[str, Any]]) -> dict[str, Any]:
    actual = context_entities(payload)
    wanted = {(e["path"], e["symbol"], e["role"]) for e in expected}
    found = {(e["path"], e["symbol"], e["role"]) for e in actual}
    permitted = set().union(*(_span(e["path"], e["lines"]) for e in expected))
    source_spans = []
    if "slices" in payload:
        source_spans = [
            _span(e["path"], [e["lines"][0], e["lines"][0] + len(e["code"].splitlines()) - 1])
            for e in actual
            if e.get("code") and e.get("lines")
        ]
    else:
        target = payload.get("target") or {}
        if target.get("code"):
            source_spans.append(_span(target["path"], target.get("lines")))
        for file in payload.get("files", []):
            if file.get("code"):
                ranges = file.get("ranges") or [[1, len(file["code"].splitlines())]]
                source_spans.extend(_span(file["path"], lines) for lines in ranges)
    supplied = set().union(*source_spans) if source_spans else set()
    missing = wanted - found
    extra = found - wanted
    source_precision = len(supplied & permitted) / len(supplied) if supplied else 1.0
    omitted = bool(
        payload.get("missing") or payload.get("omitted") or (payload.get("more") or {}).get("count")
    )
    reported = not missing or (payload.get("status") in {"partial", "insufficient"} and omitted)
    duplicates = sum(len(span) for span in source_spans) - len(supplied)
    return {
        "evidence_recall": len(wanted & found) / len(wanted),
        "entity_precision": len(wanted & found) / len(found) if found else 0.0,
        "source_span_precision": source_precision,
        "source_evidence_recall": sum(_span(e["path"], e["lines"]) <= supplied for e in expected)
        / len(expected),
        "unnecessary_source_lines": len(supplied - permitted),
        "duplicate_source_lines": duplicates,
        "missing": sorted(missing),
        "extra": sorted(extra),
        "omissions_reported": reported,
        "complete": not missing
        and not extra
        and source_precision == 1.0
        and not duplicates
        and payload.get("status") == "ready",
    }
