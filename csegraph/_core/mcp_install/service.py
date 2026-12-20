from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from csegraph._core.core.models import McpInstallResult, McpInstallTarget
from csegraph._core.core.serializer import to_dict
from csegraph._core.mcp_install.content import (
    HOOK_CONFIGS,
    INSTRUCTION_BODY,
    hook_platforms,
    install_next_steps,
    instruction_filenames,
    vscode_tasks,
)
from csegraph._core.mcp_install.files import (
    gitignore_covers,
    gitignore_entries,
    merge_hooks,
    read_json_object,
    replace_toml_table,
    write_json,
)
from csegraph._core.mcp_install.targets import (
    PLATFORMS,
    PROJECT_JSON_TARGETS,
    Platform,
)
from csegraph._core.mcp_resolve import build_mcp_server_entry
from csegraph._core.mcp_verify import verify_mcp_entry
from csegraph._core.repo_state import git_tracked_paths

_AUTO_JSON_PLATFORMS = (
    "claude-code",
    "cursor",
    "gemini-cli",
    "kiro",
    "antigravity-cli",
    "copilot",
)
_EXTENSION_ID = "rishiishah.csegraph-vscode"


class McpInstallService:
    def __init__(
        self,
        repo: str | Path,
        *,
        command: str = "csegraph",
        home: str | Path | None = None,
    ) -> None:
        self.repo = Path(repo).resolve()
        self.command = command
        self.home = Path(home).resolve() if home is not None else Path.home()

    def install(
        self,
        *,
        platform: Platform = "auto",
        dry_run: bool = False,
        instructions: bool | None = None,
        hooks: bool | None = None,
        gitignore: bool | None = None,
        verify: bool = False,
    ) -> McpInstallResult:
        if platform not in PLATFORMS:
            raise ValueError(f"Unsupported MCP install platform: {platform}")
        server_entry = self._server_entry(platform=None if platform == "auto" else platform)

        result = McpInstallResult(
            command="install",
            repo_root=str(self.repo),
            server_name="csegraph",
            server_command=str(server_entry["command"]),
            server_args=list(server_entry["args"]),
            dry_run=dry_run,
            next_steps=install_next_steps(platform, self.repo),
        )

        if platform == "auto":
            self._install_codex(dry_run, result)
            for candidate in _AUTO_JSON_PLATFORMS:
                self._install_project_json(candidate, dry_run, result)
        elif platform == "codex":
            self._install_codex(dry_run, result)
        elif platform == "vscode":
            self._install_vscode(dry_run, result)
        else:
            self._install_project_json(platform, dry_run, result)

        if instructions is not False:
            self._install_instructions(
                dry_run, result, platform="auto" if instructions is True else platform
            )
        if hooks is not False:
            self._install_agent_hooks(
                dry_run, result, platform="auto" if hooks is True else platform
            )
        if gitignore is not False:
            self._install_gitignore(
                dry_run, result, platform=platform, instructions=instructions, hooks=hooks
            )
        if verify:
            result.verification = (
                {"state": "skipped", "reason": "dry_run"}
                if dry_run
                else to_dict(verify_mcp_entry(server_entry))
            )

        return result

    def _record(
        self,
        result: McpInstallResult,
        dry_run: bool,
        platform: str,
        path: Path,
        action: str,
        *,
        scope: str = "project",
    ) -> None:
        result.installed.append(
            McpInstallTarget(
                platform=platform,
                path=str(path),
                scope=scope,  # type: ignore[arg-type]
                action=action,  # type: ignore[arg-type]
                dry_run=dry_run,
            )
        )

    def _update_json(
        self,
        result: McpInstallResult,
        dry_run: bool,
        platform: str,
        path: Path,
        mutate: Callable[[dict[str, Any]], None],
        *,
        scope: str = "project",
    ) -> None:
        action = "updated" if path.exists() else "created"
        if not dry_run:
            data = read_json_object(path)
            mutate(data)
            write_json(path, data)
        self._record(result, dry_run, platform, path, action, scope=scope)

    def _install_project_json(self, platform: str, dry_run: bool, result: McpInstallResult) -> None:
        adapter = PROJECT_JSON_TARGETS[platform]
        root = self.home if adapter.scope == "global" else self.repo

        def mutate(data: dict[str, Any]) -> None:
            data.setdefault(adapter.section, {})["csegraph"] = self._server_entry(
                vscode_style=adapter.vscode_style,
                include_cwd=adapter.include_cwd,
                platform=platform,
            )

        self._update_json(
            result, dry_run, platform, root / adapter.path, mutate, scope=adapter.scope
        )

    def _install_codex(self, dry_run: bool, result: McpInstallResult) -> None:
        path = self.repo / ".codex" / "config.toml"
        action = "updated" if path.exists() else "created"

        if not dry_run:
            entry = self._server_entry(platform="codex")
            existing = path.read_text(encoding="utf-8") if path.exists() else ""
            args = ", ".join(json.dumps(value) for value in entry["args"])
            table = (
                "[mcp_servers.csegraph]\n"
                f"command = {json.dumps(entry['command'])}\n"
                f"args = [{args}]\n"
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                replace_toml_table(existing, "mcp_servers.csegraph", table),
                encoding="utf-8",
            )

        self._record(result, dry_run, "codex", path, action)

    def _install_vscode(self, dry_run: bool, result: McpInstallResult) -> None:
        command = self._server_entry()["command"]
        vscode_dir = self.repo / ".vscode"

        def settings(data: dict[str, Any]) -> None:
            data["csegraph.command"] = command
            data["csegraph.autoRefresh"] = True
            data["csegraph.statusBar"] = True

        def tasks(data: dict[str, Any]) -> None:
            data.setdefault("version", "2.0.0")
            task_list = data.get("tasks")
            if not isinstance(task_list, list):
                task_list = data["tasks"] = []
            labels = {t.get("label") for t in task_list if isinstance(t, dict)}
            task_list.extend(t for t in vscode_tasks(command) if t["label"] not in labels)

        def extensions(data: dict[str, Any]) -> None:
            recs = data.get("recommendations")
            if not isinstance(recs, list):
                recs = data["recommendations"] = []
            if _EXTENSION_ID not in recs:
                recs.append(_EXTENSION_ID)

        for name, mutate in (
            ("settings.json", settings),
            ("tasks.json", tasks),
            ("extensions.json", extensions),
        ):
            self._update_json(result, dry_run, "vscode", vscode_dir / name, mutate)

    def _install_instructions(
        self, dry_run: bool, result: McpInstallResult, *, platform: str
    ) -> None:
        for filename in instruction_filenames(platform):
            path = self.repo / filename
            if path.exists():
                existing = path.read_text(encoding="utf-8")
                if "csegraph" in existing.lower():
                    result.skipped.append(
                        McpInstallTarget(
                            platform="instructions",
                            path=str(path),
                            scope="project",
                            action="skipped",
                            dry_run=dry_run,
                            reason="already contains csegraph guidance",
                        )
                    )
                    continue
                action = "updated"
                new_content = existing.rstrip() + "\n\n" + INSTRUCTION_BODY
            else:
                action = "created"
                new_content = INSTRUCTION_BODY

            if not dry_run:
                path.write_text(new_content, encoding="utf-8")
            self._record(result, dry_run, "instructions", path, action)

    def _install_agent_hooks(
        self, dry_run: bool, result: McpInstallResult, *, platform: str
    ) -> None:
        for platform_name in hook_platforms(platform):
            cfg = HOOK_CONFIGS[platform_name]

            def mutate(data: dict[str, Any], cfg: dict[str, Any] = cfg) -> None:
                merge_hooks(data, cfg["build"](self._server_entry()["command"], self.repo))

            self._update_json(
                result, dry_run, f"hooks:{platform_name}", self.repo / cfg["path"], mutate
            )

    def _install_gitignore(
        self,
        dry_run: bool,
        result: McpInstallResult,
        *,
        platform: str,
        instructions: bool | None,
        hooks: bool | None,
    ) -> None:
        path = self.repo / ".gitignore"
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        entries = gitignore_entries(platform, instructions=instructions, hooks=hooks)
        # Never ignore a file the team already shares (e.g. a committed CLAUDE.md).
        tracked = git_tracked_paths(str(self.repo), entries) or set()
        missing = [
            entry
            for entry in entries
            if entry not in tracked and not gitignore_covers(entry, existing)
        ]

        if not missing:
            result.skipped.append(
                McpInstallTarget(
                    platform="gitignore",
                    path=str(path),
                    scope="project",
                    action="skipped",
                    dry_run=dry_run,
                    reason="already ignores csegraph setup files",
                )
            )
            return

        action = "updated" if path.exists() else "created"
        if not dry_run:
            section = "\n".join(
                ["# CseGraph local setup (regenerate with `csegraph install`)", *missing]
            )
            prefix = existing.rstrip() + "\n\n" if existing.strip() else ""
            path.write_text(prefix + section + "\n", encoding="utf-8")

        self._record(result, dry_run, "gitignore", path, action)

    def _server_entry(
        self,
        *,
        vscode_style: bool = False,
        include_cwd: bool = False,
        platform: str | None = None,
    ) -> dict[str, Any]:
        return build_mcp_server_entry(
            self.repo,
            command=self.command,
            vscode_style=vscode_style,
            include_cwd=include_cwd,
            platform=platform,
        )
