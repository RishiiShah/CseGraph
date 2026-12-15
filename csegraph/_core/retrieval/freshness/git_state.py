"""Git HEAD, status and checkpoint helpers for freshness detection."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from csegraph._core.index.repository import ProjectIndex


def _git_changed_paths(repo: Path, built_commit: str | None) -> list[Path] | None:
    head_state = _git_head_state_from_files(repo)
    head = head_state[1] if head_state is not None else _run_git(repo, ["rev-parse", "HEAD"])
    if not head:
        return None

    status_args = [
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        "--no-renames",
    ]
    status = _run_git_bytes(repo, status_args)
    if status is None:
        return None
    status_paths = _porcelain_status_paths(repo, status)
    if status_paths is None:
        return None

    changed: set[Path] = set(status_paths)
    if built_commit and not (head.startswith(built_commit) or built_commit.startswith(head)):
        output = _run_git_bytes(
            repo,
            ["diff", "--name-only", "--no-renames", "-z", built_commit, "HEAD", "--"],
        )
        if output is None:
            return None
        for raw in output.split(b"\0"):
            if raw:
                changed.add(repo / raw.decode("utf-8", errors="replace"))
    return sorted(changed)


def _porcelain_status_paths(repo: Path, output: bytes) -> list[Path] | None:
    changed: set[Path] = set()
    for record in output.split(b"\0"):
        if not record:
            continue
        if len(record) < 4 or record[2:3] != b" ":
            return None
        raw = record[3:]
        if not raw:
            return None
        changed.add(repo / raw.decode("utf-8", errors="replace"))
    return sorted(changed)


def _run_git(repo: Path, args: list[str]) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _run_git_bytes(repo: Path, args: list[str]) -> bytes | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=False,
            capture_output=True,
            timeout=2,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _git_head_state(repo: Path) -> tuple[str | None, str | None]:
    state = _git_head_state_from_files(repo)
    if state is not None:
        return state
    current_commit = _run_git(repo, ["rev-parse", "--short=12", "HEAD"])
    current_branch = _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    return current_branch, current_commit


def _git_head_state_from_files(repo: Path) -> tuple[str | None, str | None] | None:
    git_dir = _git_dir(repo)
    if git_dir is None:
        return None
    head_path = git_dir / "HEAD"
    try:
        head = head_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not head:
        return None

    if not head.startswith("ref: "):
        return "HEAD", head[:12]

    ref = head[5:].strip()
    commit = _read_git_ref(git_dir, ref)
    if commit is None:
        return None
    branch = ref.removeprefix("refs/heads/")
    return branch, commit[:12]


def _git_dir(repo: Path) -> Path | None:
    dot_git = repo / ".git"
    if dot_git.is_dir():
        return dot_git
    if not dot_git.is_file():
        return None
    try:
        text = dot_git.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    prefix = "gitdir:"
    if not text.lower().startswith(prefix):
        return None
    raw_path = text[len(prefix) :].strip()
    path = Path(raw_path)
    if not path.is_absolute():
        path = dot_git.parent / path
    return path.resolve()


def _read_git_ref(git_dir: Path, ref: str) -> str | None:
    for base in _git_ref_bases(git_dir):
        ref_path = base / ref
        try:
            commit = ref_path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if commit:
            return commit
    for base in _git_ref_bases(git_dir):
        packed = base / "packed-refs"
        try:
            lines = packed.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        suffix = f" {ref}"
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "^")):
                continue
            if stripped.endswith(suffix):
                return stripped.split(" ", 1)[0]
    return None


def _git_ref_bases(git_dir: Path) -> tuple[Path, ...]:
    common_dir_file = git_dir / "commondir"
    try:
        raw_common_dir = common_dir_file.read_text(encoding="utf-8").strip()
    except OSError:
        return (git_dir,)
    if not raw_common_dir:
        return (git_dir,)
    common_dir = Path(raw_common_dir)
    if not common_dir.is_absolute():
        common_dir = git_dir / common_dir
    common_dir = common_dir.resolve()
    return (git_dir, common_dir) if common_dir != git_dir else (git_dir,)


def _checkpoint_git_state(
    index: ProjectIndex,
    branch: str | None,
    commit: str | None,
) -> None:
    index.conn.executemany(
        """
        INSERT INTO metadata(key, value)
        VALUES(?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (
            ("built_branch", branch or ""),
            ("built_commit", commit or ""),
            ("updated_at", str(time.time())),
        ),
    )
    index.conn.commit()
