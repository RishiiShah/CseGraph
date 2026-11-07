from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService
from csegraph._core.retrieval.adaptive_expansion import _unique_reference_candidates
from csegraph._core.retrieval.impact_batch import ImpactBatch, _NameIndex


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("from .core import Engine as Motor\n")
    (repo / "pkg" / "core.py").write_text(
        "class Engine:\n"
        "    def start(self):\n"
        "        return helper()\n"
        "\n"
        "def helper():\n"
        "    return 1\n"
        "\n"
        "def Helper_Case():\n"
        "    return 2\n"
    )
    (repo / "pkg" / "dispatch.py").write_text(
        "from pkg.core import Engine, helper\n"
        "\n"
        "def run(name):\n"
        "    handlers = {'start': Engine, 'help': helper}\n"
        "    return getattr(Engine(), 'start')() if name else handlers[name]()\n"
        "\n"
        "def local_only():\n"
        "    return helper_case_missing()\n"
    )
    (repo / "app.py").write_text(
        "from pkg import Motor\n"
        "from pkg.core import helper_case as HC\n"
        "\n"
        "def main():\n"
        "    return Motor(), HC(), helper()\n"
    )
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    return repo, db


def _all_lookups(index: ProjectIndex) -> list[tuple[str, str]]:
    names = {
        str(row[0])
        for row in index.conn.execute(
            "SELECT name FROM symbols UNION SELECT local_name FROM import_bindings"
        ).fetchall()
    }
    names.update({"Motor", "HC", "helper", "HELPER", "helper_case", "Engine.start", "nope", ""})
    files = [
        str(row[0]) for row in index.conn.execute("SELECT id FROM files ORDER BY path").fetchall()
    ]
    return [(name, file_id) for name in sorted(names) for file_id in files]


def test_name_index_matches_sql_resolution_for_every_name_and_file(project):
    _, db = project
    index = ProjectIndex(db)
    try:
        names = _NameIndex(index)
        lookups = _all_lookups(index)
        assert lookups
        mismatches = [
            (name, file_id)
            for name, file_id in lookups
            if names.unique_candidates(name, file_id)
            != _unique_reference_candidates(index, name, file_id)
        ]
        assert mismatches == []
        resolved = [name for name, file_id in lookups if names.unique_candidates(name, file_id)]
        # Covers local symbols, dotted suffixes, and alias bindings through imports.
        assert {"helper", "Engine", "HC"} <= set(resolved)
    finally:
        index.close()


def test_batch_adjacency_is_per_node_consistent(project):
    _, db = project
    index = ProjectIndex(db)
    try:
        batch = ImpactBatch(index)
        node_ids = [str(row[0]) for row in index.conn.execute("SELECT id FROM symbols ORDER BY id")]
        together = batch.adjacent(node_ids, 400)
        for node_id in node_ids:
            alone = ImpactBatch(index).adjacent([node_id], 400)[node_id]
            assert together[node_id] == alone
    finally:
        index.close()


def test_batch_bridges_file_nodes_to_symbols_with_limit(project):
    _, db = project
    index = ProjectIndex(db)
    try:
        file_id = str(
            index.conn.execute("SELECT id FROM files WHERE path = 'pkg/core.py'").fetchone()[0]
        )
        bridged = ImpactBatch(index).bridged([file_id, "symbol::missing"], 2)
        assert bridged[file_id][0] == file_id
        assert len(bridged[file_id]) == 3
        assert bridged["symbol::missing"] == ["symbol::missing"]
    finally:
        index.close()
