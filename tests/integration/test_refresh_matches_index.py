"""After any edit, `refresh` leaves the same index a fresh `index` of the same files builds.

`tested_by` and `decorates` edges are created while writing the test's or the decorated
function's file, not the file of the function they start from. Refresh deleted them through the
source's file, so refreshing `app.py` lost every `tested_by` edge from it to tests that were not
re-parsed: 32 of 80 sampled refreshes on ten repositories lost edges
(`tools/benchmarks/refresh_consistency.py`).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from csegraph._core.index.services import IndexService, RefreshService

BASE = {
    "pkg/app.py": (
        "from pkg.deco import route\n\n"
        "def helper():\n    return 1\n\n"
        "def other():\n    return 2\n\n"
        "@route\ndef view():\n    return helper()\n"
    ),
    "pkg/deco.py": "def route(fn):\n    return fn\n\ndef unused():\n    return 0\n",
    "tests/test_app.py": (
        "from pkg.app import helper, other\n\n"
        "def test_helper():\n    assert helper() == 1\n\n"
        "def test_other():\n    assert other() == 2\n"
    ),
}


def _write(repo: Path, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        path = repo / rel
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _edges(db: Path) -> set[tuple[str, str, str]]:
    conn = sqlite3.connect(db)
    try:
        return set(conn.execute("SELECT source, target, relation FROM edges"))
    finally:
        conn.close()


EDITS = {
    "append to the tested file": {
        "pkg/app.py": BASE["pkg/app.py"] + "\ndef extra():\n    return helper()\n"
    },
    "remove a tested function": {
        "pkg/app.py": BASE["pkg/app.py"].replace("def other():\n    return 2\n\n", "")
    },
    "edit the decorator's file": {"pkg/deco.py": "def route(fn):\n    return fn\n"},
    "remove the decorator": {
        "pkg/deco.py": "def unused():\n    return 0\n",
        "pkg/app.py": BASE["pkg/app.py"].replace("@route\n", ""),
    },
    "delete the test file": {"tests/test_app.py": None},
    "delete the tested file": {"pkg/app.py": None},
}


@pytest.mark.parametrize("dependents_limit", [50, 0])
@pytest.mark.parametrize("edit", sorted(EDITS))
def test_refresh_equals_a_fresh_index(tmp_path: Path, edit: str, dependents_limit: int) -> None:
    """With `dependents_limit=0` the test file is not re-parsed, as in a repository where the
    edit reaches more dependents than the limit (flask: 51 against 50)."""
    repo = tmp_path / "repo"
    _write(repo, dict(BASE))
    db = tmp_path / "refreshed.db"
    IndexService(str(db)).index(repo)
    assert any(relation == "tested_by" for *_, relation in _edges(db))
    assert any(relation == "decorates" for *_, relation in _edges(db))

    changes = EDITS[edit]
    _write(repo, changes)
    RefreshService(str(db)).refresh(
        changed_paths=[repo / rel for rel in changes], dependents_limit=dependents_limit
    )

    fresh = tmp_path / "fresh.db"
    IndexService(str(fresh)).index(repo)
    assert _edges(db) == _edges(fresh)
