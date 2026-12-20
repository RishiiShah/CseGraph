from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from csegraph._core.mcp_install.content import (
    HOOK_CONFIGS,
    RUNTIME_GITIGNORE_ENTRIES,
    hook_platforms,
    instruction_filenames,
)
from csegraph._core.mcp_install.targets import PROJECT_JSON_TARGETS


def replace_toml_table(existing: str, name: str, replacement: str) -> str:
    """Replace one top-level TOML table (and its subtables) without requiring a TOML writer."""

    lines = existing.splitlines(keepends=True)
    header = f"[{name}]"
    subtable_prefix = f"[{name}."
    start: int | None = None
    end = len(lines)
    bracket_depth = 0
    for index, line in enumerate(lines):
        code = line.split("#", 1)[0].strip()
        if start is None:
            if code == header:
                start = index
            continue
        if bracket_depth == 0 and code.startswith("[") and code.endswith("]"):
            if code.startswith(subtable_prefix):
                continue
            end = index
            break
        bracket_depth = max(0, bracket_depth + code.count("[") - code.count("]"))

    if start is not None:
        del lines[start:end]

    prefix = "".join(lines).rstrip()
    if prefix:
        prefix += "\n\n"
    return prefix + replacement.rstrip() + "\n"


def read_json_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Cannot parse {path}: {exc}. Remove comments and trailing commas, then retry."
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"MCP config must be a JSON object: {path}")
    return data


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def merge_hooks(data: dict[str, Any], hook_data: dict[str, Any]) -> None:
    incoming_hooks = hook_data.get("hooks")
    if not isinstance(incoming_hooks, dict):
        data.update(hook_data)
        return

    existing_hooks = data.setdefault("hooks", {})
    if not isinstance(existing_hooks, dict):
        data["hooks"] = existing_hooks = {}

    for event_name, incoming_groups in incoming_hooks.items():
        if not isinstance(incoming_groups, list):
            existing_hooks[event_name] = incoming_groups
            continue
        existing_groups = existing_hooks.setdefault(event_name, [])
        if not isinstance(existing_groups, list):
            existing_hooks[event_name] = existing_groups = []
        for incoming_group in incoming_groups:
            _upsert_hook_group(existing_groups, incoming_group)


def _upsert_hook_group(existing_groups: list[Any], incoming_group: Any) -> None:
    incoming_key = _hook_group_key(incoming_group)
    for idx, existing_group in enumerate(existing_groups):
        if _hook_group_key(existing_group) == incoming_key:
            existing_groups[idx] = incoming_group
            return
    existing_groups.append(incoming_group)


def _hook_group_key(group: Any) -> tuple[Any, ...]:
    if not isinstance(group, dict):
        return (id(group),)
    raw_hooks = group.get("hooks")
    hooks = raw_hooks if isinstance(raw_hooks, list) else []
    handler_keys = tuple(_hook_handler_key(handler) for handler in hooks)
    return (group.get("matcher"), handler_keys)


def _hook_handler_key(handler: Any) -> Any:
    if not isinstance(handler, dict):
        return id(handler)
    return handler.get("statusMessage") or handler.get("command")


def gitignore_entries(
    platform: str,
    *,
    instructions: bool | None,
    hooks: bool | None,
) -> tuple[str, ...]:
    entries: list[str] = list(RUNTIME_GITIGNORE_ENTRIES)
    entries.extend(_platform_config_entries(platform))

    if instructions is not False:
        instruction_platform = "auto" if instructions is True else platform
        entries.extend(instruction_filenames(instruction_platform))

    if hooks is not False:
        hook_platform = "auto" if hooks is True else platform
        entries.extend(
            HOOK_CONFIGS[name]["path"].as_posix() for name in hook_platforms(hook_platform)
        )

    return tuple(dict.fromkeys(entries))


def _platform_config_entries(platform: str) -> tuple[str, ...]:
    if platform == "auto":
        entries = [".codex/config.toml"]
        entries.extend(
            target.path.as_posix()
            for target in PROJECT_JSON_TARGETS.values()
            if target.scope == "project"
        )
        return tuple(entries)
    if platform == "codex":
        return (".codex/config.toml",)
    if platform == "vscode":
        return (
            ".vscode/settings.json",
            ".vscode/tasks.json",
            ".vscode/extensions.json",
        )
    if platform in PROJECT_JSON_TARGETS:
        target = PROJECT_JSON_TARGETS[platform]
        if target.scope == "global":
            return ()
        return (target.path.as_posix(),)
    return ()


def gitignore_covers(entry: str, text: str) -> bool:
    entry = entry.strip().lstrip("/")
    entry_as_dir = entry.rstrip("/")
    for raw_line in text.splitlines():
        pattern = raw_line.strip()
        if not pattern or pattern.startswith("#") or pattern.startswith("!"):
            continue
        pattern = pattern.lstrip("/")
        pattern_as_dir = pattern.rstrip("/")
        if pattern == entry or pattern_as_dir == entry_as_dir:
            return True
        if entry.startswith(pattern_as_dir + "/"):
            return True
    return False
