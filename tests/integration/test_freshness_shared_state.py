from __future__ import annotations

import concurrent.futures
import multiprocessing
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService
from csegraph._core.languages.base import sha256_text
from csegraph._core.retrieval.freshness import coordinator as freshness_module
from csegraph._core.retrieval.freshness import git_state
from csegraph._core.retrieval.freshness import scan as scan_module
from csegraph._core.retrieval.freshness.coordinator import FreshnessCoordinator
from csegraph._core.retrieval.freshness.scan import (
    _detect_changed_paths,
    _filesystem_changed_paths,
)

LARGE_INDEXED_BYTES = 17 * 1024 * 1024


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _git_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "tests@example.invalid")
    _git(repo, "config", "user.name", "CseGraph Tests")
    (repo / "app.py").write_text("def value():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "initial")
    db = tmp_path / "index.db"
    IndexService(db).index(repo)
    return repo, db


def _query(db: Path, sql: str, *params: Any) -> list[Any]:
    index = ProjectIndex(db)
    try:
        return index.conn.execute(sql, params).fetchall()
    finally:
        index.close()


def _paths(db: Path) -> set[str]:
    return {row["path"] for row in _query(db, "SELECT path FROM files")}


def _app_hash(db: Path) -> str:
    return str(_query(db, "SELECT sha256 FROM files WHERE path = 'app.py'")[0]["sha256"])


def _metadata(db: Path) -> dict[str, Any]:
    index = ProjectIndex(db)
    try:
        return index.metadata()
    finally:
        index.close()


def _revision(db: Path) -> int:
    index = ProjectIndex(db)
    try:
        return index.index_revision()
    finally:
        index.close()


def _inflate_indexed_size(db: Path) -> None:
    index = ProjectIndex(db)
    try:
        index.conn.execute("UPDATE files SET size = ?", (LARGE_INDEXED_BYTES,))
        index.conn.commit()
    finally:
        index.close()


def _fail(*_args, **_kwargs):
    raise AssertionError("forbidden call")


def _forbid(monkeypatch, target: Any, *names: str) -> None:
    for name in names:
        monkeypatch.setattr(target, name, _fail)


def _write_app(repo: Path, value: int) -> None:
    (repo / "app.py").write_text(f"def value():\n    return {value}\n", encoding="utf-8")


def _patch_refresh(monkeypatch, work: Callable[[ProjectIndex], int]) -> None:
    """Replace RefreshService with a fake that runs ``work(index)`` and returns its revision."""

    class FakeRefresh:
        def __init__(self, db_path: str | Path) -> None:
            self.db_path = db_path

        def refresh(self, **_kwargs):
            index = ProjectIndex(self.db_path)
            try:
                revision = work(index)
            finally:
                index.close()
            return SimpleNamespace(
                changed_files=["app.py"],
                deleted_files=[],
                warnings=[],
                revision=revision,
            )

    monkeypatch.setattr(freshness_module, "RefreshService", FakeRefresh)


def _lease_owner(db: Path, root: Path) -> str | None:
    rows = _query(db, "SELECT owner FROM refresh_leases WHERE repo_root = ?", str(root.resolve()))
    return rows[0]["owner"] if rows else None


def test_concurrent_first_use_builds_one_index(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write_app(repo, 1)
    db = repo / ".csegraph" / "index.db"
    real_index = IndexService.index
    calls = 0
    lock = threading.Lock()

    def delayed_index(service, *args, **kwargs):
        nonlocal calls
        with lock:
            calls += 1
        time.sleep(0.1)
        return real_index(service, *args, **kwargs)

    with patch.object(IndexService, "index", delayed_index):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(lambda _: FreshnessCoordinator(db).ensure_current(repo), range(2))
            )

    assert calls == 1
    assert {result.revision for result in results} == {1}
    assert {result.state for result in results} <= {"indexed", "current"}


def test_non_git_freshness_reuses_snapshot_and_detects_file_changes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write_app(repo, 1)
    db = tmp_path / "index.db"
    IndexService(db).index(repo)
    monkeypatch.setattr(scan_module, "TINY_FRESHNESS_FILE_LIMIT", 0)

    assert FreshnessCoordinator(db).ensure_current(repo).state == "current"

    with patch.object(freshness_module.registry, "iter_files", side_effect=AssertionError):
        assert FreshnessCoordinator(db).ensure_current(repo).state == "current"
        _write_app(repo, 2)
        assert FreshnessCoordinator(db).ensure_current(repo).state == "refreshed"


def _lease_process(db_path: str, repo_root: str, barrier, queue) -> None:
    coordinator = FreshnessCoordinator(db_path, lease_seconds=0.4)
    owner = f"process-{os.getpid()}"
    barrier.wait(timeout=5)
    acquired = coordinator._acquire_lease(repo_root, owner)
    queue.put((owner, acquired))
    if acquired:
        # Exit without releasing: this also exercises crash/expiry recovery.
        time.sleep(0.1)


def _refresh_process(db_path: str, repo_root: str, barrier, queue) -> None:
    barrier.wait(timeout=5)
    result = FreshnessCoordinator(
        db_path,
        refresh_timeout=5.0,
        lease_seconds=1.0,
        lease_renew_interval=0.1,
    ).ensure_current(repo_root)
    queue.put((result.state, result.status, result.revision))


def _run_in_processes(target, db: Path, repo: Path, timeout: float) -> list[Any]:
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    queue = context.Queue()
    processes = [
        context.Process(target=target, args=(str(db), str(repo.resolve()), barrier, queue))
        for _ in range(2)
    ]
    for process in processes:
        process.start()
    outcomes = [queue.get(timeout=timeout) for _ in processes]
    for process in processes:
        process.join(timeout=timeout)
        assert process.exitcode == 0
    return outcomes


def test_long_refresh_renews_lease_and_only_one_refresh_runs(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repo, db = _git_repo(tmp_path)
    _write_app(repo, 2)
    calls = 0
    calls_lock = threading.Lock()

    def slow_work(index: ProjectIndex) -> int:
        nonlocal calls
        with calls_lock:
            calls += 1
        time.sleep(0.35)
        return index.bump_index_revision()

    _patch_refresh(monkeypatch, slow_work)

    def coordinator() -> FreshnessCoordinator:
        return FreshnessCoordinator(
            db, refresh_timeout=1.0, lease_seconds=0.12, lease_renew_interval=0.025
        )

    barrier = threading.Barrier(2)
    results: list = []

    def run(coordinator: FreshnessCoordinator) -> None:
        barrier.wait(timeout=2)
        results.append(coordinator.ensure_current(repo))

    threads = [threading.Thread(target=run, args=(coordinator(),)) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=3)

    assert all(not thread.is_alive() for thread in threads)
    assert calls == 1
    assert {result.state for result in results} == {"current", "refreshed"}
    assert {result.revision for result in results} == {2}


def test_sqlite_lease_is_atomic_across_processes_and_recovers_after_owner_exit(
    tmp_path: Path,
) -> None:
    repo, db = _git_repo(tmp_path)
    outcomes = _run_in_processes(_lease_process, db, repo, timeout=5)

    assert sum(1 for _owner, acquired in outcomes if acquired) == 1
    time.sleep(0.45)
    recovery = FreshnessCoordinator(db, lease_seconds=0.4)
    root = str(repo.resolve())
    assert recovery._acquire_lease(root, "recovery-owner")
    recovery._release_lease(root, "recovery-owner")


def test_concurrent_process_refreshes_once_and_share_the_new_revision(tmp_path: Path) -> None:
    repo, db = _git_repo(tmp_path)
    initial_revision = _revision(db)
    _write_app(repo, 7)

    outcomes = _run_in_processes(_refresh_process, db, repo, timeout=15)

    assert {state for state, _status, _revision in outcomes} <= {"current", "refreshed"}
    assert {status for _state, status, _revision in outcomes} == {None}
    assert {revision for _state, _status, revision in outcomes} == {initial_revision + 1}
    assert _revision(db) == initial_revision + 1
    assert _app_hash(db) == sha256_text((repo / "app.py").read_text(encoding="utf-8"))


def test_stale_owner_cannot_release_or_renew_new_owners_lease(tmp_path: Path) -> None:
    repo, db = _git_repo(tmp_path)
    coordinator = FreshnessCoordinator(db, lease_seconds=0.1)
    root = str(repo.resolve())

    assert coordinator._acquire_lease(root, "old-owner")
    time.sleep(0.12)
    assert coordinator._acquire_lease(root, "new-owner")
    coordinator._release_lease(root, "old-owner")

    assert _lease_owner(db, repo) == "new-owner"
    assert not coordinator._renew_lease(root, "old-owner")
    coordinator._release_lease(root, "new-owner")


def test_refresh_that_loses_ownership_cannot_report_current(tmp_path: Path, monkeypatch) -> None:
    repo, db = _git_repo(tmp_path)
    _write_app(repo, 8)

    def steal_lease(index: ProjectIndex) -> int:
        index.conn.execute(
            "UPDATE refresh_leases SET owner = 'replacement-owner', expires_at = ?",
            (time.time() + 5,),
        )
        index.conn.commit()
        return index.bump_index_revision()

    _patch_refresh(monkeypatch, steal_lease)
    result = FreshnessCoordinator(
        db, refresh_timeout=1.0, lease_seconds=0.2, lease_renew_interval=0.03
    ).ensure_current(repo)

    assert result.status == "refresh_required"
    assert result.state == "refresh_failed"
    assert _lease_owner(db, repo) == "replacement-owner"


def test_refresh_that_runs_longer_than_the_lease_can_still_succeed_when_ownership_is_unchanged(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repo, db = _git_repo(tmp_path)
    _write_app(repo, 11)

    def slow_write(index: ProjectIndex) -> int:
        with index.atomic_write():
            time.sleep(0.25)
            return index.bump_index_revision()

    _patch_refresh(monkeypatch, slow_write)
    result = FreshnessCoordinator(
        db, refresh_timeout=1.0, lease_seconds=0.12, lease_renew_interval=0.03
    ).ensure_current(repo)

    assert result.state == "refreshed"
    assert result.status is None
    assert result.revision == 2


def test_refresh_timeout_returns_requirement_until_background_refresh_finishes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repo, db = _git_repo(tmp_path)
    _write_app(repo, 10)
    started = threading.Event()
    release = threading.Event()

    def blocking(index: ProjectIndex) -> int:
        started.set()
        assert release.wait(timeout=2)
        return index.bump_index_revision()

    _patch_refresh(monkeypatch, blocking)
    initial_revision = _revision(db)

    result = FreshnessCoordinator(
        db, refresh_timeout=0.05, lease_seconds=0.3, lease_renew_interval=0.05
    ).ensure_current(repo)
    assert started.is_set()
    assert result.status == "refresh_required"
    assert result.state == "refreshing"
    assert result.revision == initial_revision

    release.set()
    deadline = time.monotonic() + 2
    revision = initial_revision
    lease: list = [object()]
    while time.monotonic() < deadline:
        revision = _revision(db)
        lease = _query(db, "SELECT 1 FROM refresh_leases")
        if revision == initial_revision + 1 and not lease:
            break
        time.sleep(0.02)
    assert revision == initial_revision + 1
    assert not lease


def test_git_freshness_handles_modified_added_renamed_deleted_and_committed_files(
    tmp_path: Path,
) -> None:
    repo, db = _git_repo(tmp_path)
    coordinator = FreshnessCoordinator(db)

    _write_app(repo, 2)
    assert coordinator.ensure_current(repo).state == "refreshed"

    (repo / "extra.py").write_text("EXTRA = True\n", encoding="utf-8")
    assert coordinator.ensure_current(repo).state == "refreshed"

    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "modify and add")
    assert coordinator.ensure_current(repo).state == "current"
    assert _metadata(db)["built_commit"] == _git(repo, "rev-parse", "--short=12", "HEAD")

    _git(repo, "mv", "app.py", "renamed.py")
    assert coordinator.ensure_current(repo).state == "refreshed"
    paths = _paths(db)
    assert "app.py" not in paths
    assert "renamed.py" in paths

    (repo / "extra.py").unlink()
    assert coordinator.ensure_current(repo).state == "refreshed"
    assert "extra.py" not in _paths(db)


def test_git_freshness_queries_only_changed_and_untracked_paths(tmp_path: Path) -> None:
    repo, db = _git_repo(tmp_path)
    _write_app(repo, 99)
    statements: list[str] = []
    index = ProjectIndex(db)
    try:
        index.conn.execute("UPDATE files SET size = ?", (LARGE_INDEXED_BYTES,))
        index.conn.commit()
        index.conn.set_trace_callback(statements.append)
        changed = _detect_changed_paths(index, repo, index.metadata())
    finally:
        index.close()

    assert changed == [repo / "app.py"]
    file_queries = [s for s in statements if "SELECT path, sha256 FROM files" in s]
    assert file_queries
    assert all(" WHERE path IN " in statement for statement in file_queries)


def test_git_freshness_uses_one_status_command_when_head_is_current(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repo, db = _git_repo(tmp_path)
    _inflate_indexed_size(db)
    metadata = _metadata(db)

    calls: list[list[str]] = []
    real_run_git_bytes = git_state._run_git_bytes

    def recording_run_git_bytes(repo_path: Path, args: list[str]) -> bytes | None:
        calls.append(args)
        return real_run_git_bytes(repo_path, args)

    monkeypatch.setattr(git_state, "_run_git_bytes", recording_run_git_bytes)
    _forbid(monkeypatch, git_state, "_run_git")

    index = ProjectIndex(db)
    try:
        changed = _detect_changed_paths(index, repo, metadata)
    finally:
        index.close()

    assert changed == []
    assert calls == [["status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"]]


def test_git_freshness_empty_status_skips_ignore_hash_and_tiny_detection(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repo, db = _git_repo(tmp_path)
    _inflate_indexed_size(db)
    metadata = _metadata(db)
    monkeypatch.setattr(scan_module, "_git_changed_paths", lambda *args, **kwargs: [])
    _forbid(
        monkeypatch,
        scan_module,
        "load_ignore_filter",
        "_stored_file_hashes",
        "_tiny_filesystem_changed_paths",
    )

    index = ProjectIndex(db)
    try:
        assert _detect_changed_paths(index, repo, metadata) == []
    finally:
        index.close()


def _edit_same_size_preserving_mtime(repo: Path, db: Path) -> None:
    source = repo / "app.py"
    stored_mtime = float(_query(db, "SELECT mtime FROM files WHERE path = 'app.py'")[0]["mtime"])
    original = source.read_text(encoding="utf-8")
    source.write_text(original.replace("1", "2"), encoding="utf-8")
    os.utime(source, (stored_mtime, stored_mtime))


@pytest.mark.parametrize(
    ("mutate", "expected_state"),
    [
        pytest.param(lambda repo, db: None, "current", id="unchanged"),
        pytest.param(
            lambda repo, db: _query(
                db, "UPDATE metadata SET value = '1000000' WHERE key = 'symbol_count'"
            ),
            "current",
            id="symbol-count-does-not-gate",
        ),
        pytest.param(_edit_same_size_preserving_mtime, "refreshed", id="same-size-edit"),
        pytest.param(lambda repo, db: _write_app(repo, 100), "refreshed", id="size-change"),
        pytest.param(
            lambda repo, db: (repo / "extra.py").write_text("EXTRA = True\n", encoding="utf-8"),
            "refreshed",
            id="untracked-source",
        ),
    ],
)
def test_tiny_git_freshness_avoids_git_change_detection(
    tmp_path: Path,
    monkeypatch,
    mutate,
    expected_state: str,
) -> None:
    repo, db = _git_repo(tmp_path)
    mutate(repo, db)
    _forbid(monkeypatch, scan_module, "_git_changed_paths")

    result = FreshnessCoordinator(db).ensure_current(repo)

    assert result.state == expected_state
    assert _app_hash(db) == sha256_text((repo / "app.py").read_text(encoding="utf-8"))


def test_tiny_git_freshness_ignores_gitignored_untracked_source(tmp_path: Path) -> None:
    repo, db = _git_repo(tmp_path)
    (repo / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
    (repo / "ignored.py").write_text("IGNORED = True\n", encoding="utf-8")

    assert FreshnessCoordinator(db).ensure_current(repo).state == "current"
    assert "ignored.py" not in _paths(db)


def test_tiny_git_freshness_size_mismatch_skips_hashing(tmp_path: Path, monkeypatch) -> None:
    repo, db = _git_repo(tmp_path)
    _write_app(repo, 100)
    _forbid(monkeypatch, scan_module, "_git_changed_paths", "sha256_text")

    assert FreshnessCoordinator(db).ensure_current(repo).state == "refreshed"


def test_tiny_git_freshness_checkpoints_committed_current_content_without_git_subprocess(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repo, db = _git_repo(tmp_path)
    coordinator = FreshnessCoordinator(db)

    _write_app(repo, 2)
    assert coordinator.ensure_current(repo).state == "refreshed"
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "content already indexed")
    expected_commit = _git(repo, "rev-parse", "--short=12", "HEAD")

    _forbid(monkeypatch, scan_module, "_git_changed_paths")
    _forbid(monkeypatch, git_state, "_run_git")
    monkeypatch.setattr("csegraph._core.index.repository.git_head_state", _fail)

    assert coordinator.ensure_current(repo).state == "current"
    assert _metadata(db)["built_commit"] == expected_commit


def test_git_branch_switch_refreshes_back_to_the_checked_out_content(tmp_path: Path) -> None:
    repo, db = _git_repo(tmp_path)
    coordinator = FreshnessCoordinator(db)
    initial_branch = _git(repo, "branch", "--show-current")

    _git(repo, "checkout", "-qb", "alternate")
    _write_app(repo, 99)
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "alternate value")
    assert coordinator.ensure_current(repo).state == "refreshed"

    _git(repo, "checkout", "-q", initial_branch)
    assert coordinator.ensure_current(repo).state == "refreshed"
    metadata = _metadata(db)
    assert _app_hash(db) == sha256_text((repo / "app.py").read_text(encoding="utf-8"))
    assert metadata["built_branch"] == initial_branch
    assert metadata["built_commit"] == _git(repo, "rev-parse", "--short=12", "HEAD")


def test_failed_refresh_does_not_checkpoint_unindexed_commit(tmp_path: Path) -> None:
    repo, db = _git_repo(tmp_path)
    indexed_commit = _metadata(db)["built_commit"]

    _write_app(repo, 5)
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "unindexed commit")

    with patch(
        "csegraph._core.index.writer._write_parsed_files",
        side_effect=RuntimeError("simulated writer failure"),
    ):
        result = FreshnessCoordinator(db).ensure_current(repo)

    assert result.status == "refresh_required"
    assert _metadata(db)["built_commit"] == indexed_commit
    assert indexed_commit != _git(repo, "rev-parse", "HEAD")


def test_non_git_freshness_hashes_only_suspected_metadata_changes(tmp_path: Path) -> None:
    repo = tmp_path / "plain"
    repo.mkdir()
    source = repo / "plain.py"
    source.write_text("VALUE = 'aa'\n", encoding="utf-8")
    db = tmp_path / "plain.db"
    IndexService(db).index(repo)

    index = ProjectIndex(db)
    try:
        initial_revision = index.index_revision()
        stat = source.stat()
        os.utime(source, (stat.st_atime + 2, stat.st_mtime + 2))
        assert _filesystem_changed_paths(index, repo) == []

        source.write_text("VALUE = 'bb'\n", encoding="utf-8")
        changed_stat = source.stat()
        os.utime(source, (changed_stat.st_atime + 2, changed_stat.st_mtime + 2))
        assert _filesystem_changed_paths(index, repo) == [source]
    finally:
        index.close()

    result = FreshnessCoordinator(db).ensure_current(repo)
    assert result.state == "refreshed"
    assert result.revision == initial_revision + 1
