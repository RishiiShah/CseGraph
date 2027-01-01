"""Render the compact CseGraph 2.0 CLI contracts."""

from __future__ import annotations

import json
from typing import Any

from csegraph._core.text.compression import terse_prose


def render_json(payload: dict[str, Any], *, compact: bool) -> str:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":") if compact else None,
        indent=None if compact else 2,
    )


def render_index_summary(payload: dict[str, Any]) -> str:
    lines = [
        (
            f"Index: {payload.get('files_indexed', 0):,} files, "
            f"{payload.get('symbols_indexed', 0):,} symbols, "
            f"{payload.get('edges_indexed', 0):,} edges"
        )
    ]
    _append_errors_and_warnings(lines, payload)
    return "\n".join(lines) + "\n"


def render_refresh_summary(payload: dict[str, Any]) -> str:
    lines = [
        (
            f"Refresh: {len(payload.get('changed_files') or []):,} changed, "
            f"{len(payload.get('deleted_files') or []):,} deleted, "
            f"{len(payload.get('unchanged_files') or []):,} unchanged"
        )
    ]
    impacted = payload.get("impacted_files") or []
    if impacted:
        count = len(impacted) + (payload.get("omitted") or {}).get("impacted_files", 0)
        lines.append(f"Impact: {count:,} files touched")
    context = payload.get("context") or {}
    slices = context.get("slices") or []
    if slices:
        lines.append(f"Context: {len(slices):,} slices pushed")
    _append_errors_and_warnings(lines, payload)
    return "\n".join(lines) + "\n"


def render_file_context_markdown(payload: dict[str, Any]) -> str:
    """Render csegraph-context-v6 (file mode) as Markdown for an agent prompt."""

    if payload.get("schema_version") != "csegraph-context-v6":
        raise ValueError("Only csegraph-context-v6 can be rendered here")
    target = payload.get("target") or {}
    lines = [
        "# csegraph context",
        "",
        f"Status: `{payload.get('status', '')}`  ",
        f"Tokens: {payload.get('tokens', 0)} / {payload.get('token_budget', 0)}",
        "",
    ]
    if target:
        location = _location(target.get("path"), target.get("lines"))
        lines.extend([f"Target: `{target.get('id', '')}` at `{location}`", ""])
        if target.get("code"):
            lines.extend(["```", str(target["code"]).rstrip("\n"), "```", ""])
    for candidate in payload.get("candidates") or []:
        location = _location(candidate.get("path"), candidate.get("lines"))
        lines.append(f"- Candidate `{candidate.get('id', '')}` in `{location}`")
        if candidate.get("code"):
            lines.extend(["", "```", str(candidate["code"]).rstrip("\n"), "```", ""])
    if payload.get("candidates"):
        lines.append("")
    for item in payload.get("files") or []:
        lines.extend([f"## {item.get('form', '')}: `{item.get('path', '')}`", ""])
        lines.append(f"Role: {item.get('role', '')}, distance {item.get('distance', 0)}")
        if item.get("form") == "code":
            lines.extend(["", "```", item.get("code", "").rstrip("\n"), "```"])
        elif item.get("form") == "outline":
            for entry in item.get("outline") or []:
                start, end = entry.get("lines", [0, 0])
                lines.append(
                    f"- `{entry.get('signature') or entry.get('name', '')}` L{start}-{end}"
                )
        lines.append("")
    references = payload.get("references") or []
    if references:
        lines.extend(["## References", ""])
        lines.extend(f"- `{line}`" for line in references)
        lines.append("")
    more = payload.get("more") or {}
    if more.get("count"):
        by_distance = ", ".join(
            f"distance {key}: {value}" for key, value in sorted(more.get("by_distance", {}).items())
        )
        lines.extend(["## More", "", f"- {more['count']} files not listed ({by_distance})", ""])
    omitted = payload.get("omitted") or []
    if omitted:
        lines.extend(["## Omitted", ""])
        for item in omitted:
            if "count" in item:
                lines.append(f"- {item['count']} files: {item.get('reason', '')}")
            else:
                lines.append(f"- `{item.get('path', '')}`: {item.get('reason', '')}")
        lines.append("")
    next_action = payload.get("next")
    if next_action:
        lines.extend(["## Next", "", f"- Tool: `{next_action.get('tool', '')}`"])
        if next_action.get("arguments"):
            lines.append(f"- Arguments: `{json.dumps(next_action['arguments'], sort_keys=True)}`")
        if next_action.get("reason"):
            lines.append(f"- Reason: {terse_prose(next_action['reason'])}")
        lines.append("")
    if payload.get("metadata_omitted"):
        lines.extend([f"Metadata omitted: {', '.join(payload['metadata_omitted'])}", ""])
    for item in payload.get("missing") or []:
        lines.append(f"Missing: {item.get('kind', '')}, omitted: {item.get('omitted', 'unknown')}")
    return "\n".join(lines).rstrip() + "\n"


def render_context_markdown(payload: dict[str, Any]) -> str:
    if payload.get("schema_version") != "csegraph-context-v5":
        raise ValueError("Only csegraph-context-v5 can be rendered")

    lines = [
        "# csegraph context",
        "",
        f"Status: `{payload.get('status', '')}`",
        "",
    ]
    warnings = payload.get("warnings") or []
    if warnings:
        lines.extend(["## Warnings", ""])
        lines.extend(f"- {terse_prose(warning)}" for warning in warnings)
        lines.append("")

    candidates = payload.get("candidates") or []
    if candidates:
        lines.extend(["## Candidates", ""])
        for candidate in candidates:
            location = _location(candidate.get("path"), candidate.get("lines"))
            lines.append(f"- Candidate `{candidate.get('id', '')}` at `{location}`")
        lines.append("")

    slices = payload.get("slices") or []
    if slices:
        lines.extend(["## Slices", ""])
        for slice_ in slices:
            location = _location(slice_.get("path"), slice_.get("lines"))
            role = slice_.get("role") or "context"
            symbol = slice_.get("symbol") or ""
            lines.extend(
                [
                    f"### `{location}` — `{symbol}` ({role})",
                    "",
                    "```",
                    str(slice_.get("code") or "").rstrip(),
                    "```",
                    "",
                ]
            )

    missing = payload.get("missing") or []
    if missing:
        lines.extend(["## Missing information", ""])
        lines.extend(f"- `{json.dumps(item, sort_keys=True)}`" for item in missing)
        lines.append("")

    next_action = payload.get("next")
    if next_action:
        lines.extend(["## Next", "", f"- Tool: `{next_action.get('tool', '')}`"])
        if next_action.get("arguments"):
            lines.append(f"- Arguments: `{json.dumps(next_action['arguments'], sort_keys=True)}`")
        if next_action.get("reason"):
            lines.append(f"- Reason: {terse_prose(next_action['reason'])}")
        lines.append("")

    if payload.get("diagnostics") is not None:
        lines.extend(
            [
                "## Diagnostics",
                "",
                "```json",
                json.dumps(payload["diagnostics"], indent=2, sort_keys=True),
                "```",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def render_status_summary(payload: dict[str, Any]) -> str:
    languages = ", ".join(payload.get("languages") or []) or "none"
    lines = [
        (
            f"Status: {payload.get('total_files', 0):,} files, "
            f"{payload.get('total_nodes', 0):,} entities, "
            f"{payload.get('total_edges', 0):,} edges"
        ),
        f"Schema: {payload.get('schema_version', '')}",
        f"Languages: {languages}",
    ]
    for warning in payload.get("warnings") or []:
        lines.append(f"WARNING: {terse_prose(warning)}")
    return "\n".join(lines) + "\n"


def render_install_summary(payload: dict[str, Any]) -> str:
    state = payload.get("state")
    if state:
        return f"MCP doctor: {state}\n"
    installed = payload.get("installed") or []
    skipped = payload.get("skipped") or []
    lines = [f"MCP install: {len(installed)} configured, {len(skipped)} skipped"]
    for step in payload.get("next_steps") or []:
        lines.append(f"- {terse_prose(step)}")
    return "\n".join(lines) + "\n"


def _append_errors_and_warnings(lines: list[str], payload: dict[str, Any]) -> None:
    for path, error in sorted((payload.get("parse_errors") or {}).items()):
        lines.append(f"ERROR {path}: {error}")
    for warning in payload.get("warnings") or []:
        lines.append(f"WARNING: {terse_prose(warning)}")


def _location(path: Any, line_range: Any) -> str:
    value = str(path or "")
    if isinstance(line_range, list) and len(line_range) == 2:
        return f"{value}:{line_range[0]}-{line_range[1]}"
    return value
