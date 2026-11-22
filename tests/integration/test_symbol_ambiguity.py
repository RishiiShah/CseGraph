"""Symbol-name lookup must not silently pick one of several matches."""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.graph.queries import GraphQueryService
from csegraph._core.index.services import IndexService


def _index_duplicate_names(tmp_path: Path) -> str:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "alpha.py").write_text("def handle(x: int) -> int:\n    return x\n", encoding="utf-8")
    (repo / "beta.py").write_text(
        "def handle(y: int) -> int:\n    return y + 1\n", encoding="utf-8"
    )
    (repo / "gamma.py").write_text("def unique_name() -> int:\n    return 3\n", encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    return db_path


def test_duplicate_symbol_name_is_ambiguous(tmp_path: Path) -> None:
    db_path = _index_duplicate_names(tmp_path)

    with pytest.raises(ValueError, match="ambiguous"):
        GraphQueryService(db_path).neighborhood("handle")


def test_duplicate_symbol_error_lists_candidates(tmp_path: Path) -> None:
    db_path = _index_duplicate_names(tmp_path)

    with pytest.raises(ValueError, match=r"alpha\.py:1.*beta\.py:1"):
        GraphQueryService(db_path).neighborhood("handle")


def test_unique_symbol_name_still_resolves(tmp_path: Path) -> None:
    db_path = _index_duplicate_names(tmp_path)

    result = GraphQueryService(db_path).neighborhood("unique_name")
    assert "unique_name" in str(result.target)
