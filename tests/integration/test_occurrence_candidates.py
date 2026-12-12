"""An ambiguous call stores two candidates, not every definition of its name.

Readers use a call's candidates only when there is exactly one; two or more means "ambiguous"
either way. Storing the full list repeated it on every call: on scikit-learn each `.fit()` call
held about 300 ids (25 KB), and the lists were 82% of the index.
"""

from __future__ import annotations

import json
from pathlib import Path

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService


def _candidates(tmp_path: Path, definitions: int) -> list[list[str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    for number in range(definitions):
        (repo / f"model_{number}.py").write_text(
            f"class Model{number}:\n    def fit(self):\n        return {number}\n", encoding="utf-8"
        )
    (repo / "train.py").write_text("def train(model):\n    model.fit()\n", encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT resolution_status, candidate_targets FROM edge_occurrences "
            "WHERE source_file_id = 'file::train.py' AND name = 'fit'"
        ).fetchall()
    finally:
        index.close()
    assert rows and all(row["resolution_status"] == "ambiguous" for row in rows)
    return [json.loads(row["candidate_targets"]) for row in rows]


def test_an_ambiguous_call_keeps_two_of_many_candidates(tmp_path: Path) -> None:
    for candidates in _candidates(tmp_path, definitions=12):
        assert len(candidates) == 2
        assert all(candidate.startswith("symbol::model_") for candidate in candidates)


def test_two_definitions_are_both_kept(tmp_path: Path) -> None:
    for candidates in _candidates(tmp_path, definitions=2):
        assert len(candidates) == 2
