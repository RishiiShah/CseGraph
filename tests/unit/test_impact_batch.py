from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService
from csegraph._core.retrieval.adaptive_expansion import (
    _expand_impact,
    _unique_reference_candidates,
)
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


@pytest.mark.parametrize(
    ("edges", "expected_role", "distance"),
    [
        ([("target", "middle"), ("middle", "neighbor")], "dependency", 2),
        ([("middle", "target"), ("neighbor", "middle")], "caller", 2),
        ([("target", "middle"), ("neighbor", "middle")], "related", 2),
        ([("middle", "target"), ("middle", "neighbor")], "related", 2),
        (
            [("target", "middle"), ("leaf", "middle"), ("neighbor", "leaf")],
            "related",
            3,
        ),
        (
            [("middle", "target"), ("middle", "leaf"), ("leaf", "neighbor")],
            "related",
            3,
        ),
        (
            [("target", "middle"), ("neighbor", "middle"), ("neighbor", "target")],
            "caller",
            1,
        ),
        (
            [("middle", "target"), ("middle", "neighbor"), ("target", "neighbor")],
            "dependency",
            1,
        ),
    ],
)
def test_impact_roles_follow_path_from_target(tmp_path, edges, expected_role, distance):
    repo = tmp_path / "repo"
    repo.mkdir()
    names = sorted({name for edge in edges for name in edge})
    source = ""
    for name in names:
        calls = [f"    {callee}()\n" for caller, callee in edges if caller == name]
        source += f"def {name}():\n" + ("".join(calls) or "    pass\n") + "\n"
    (repo / "app.py").write_text(source, encoding="utf-8")
    db = tmp_path / "index.db"
    IndexService(db).index(repo)
    index = ProjectIndex(db)
    try:
        seed = dict(
            index.conn.execute(
                "SELECT s.*, f.path FROM symbols s JOIN files f ON f.id = s.file_id "
                "WHERE s.name = 'target'"
            ).fetchone()
        )
        rows, roles, relationships, _limited = _expand_impact(
            index,
            [seed],
            seed["id"],
            "edit",
            candidate_limit=100,
            relationship_limit=100,
            depth=3,
        )
        neighbor = next(row for row in rows if row["name"] == "neighbor")
        assert roles[neighbor["id"]] == expected_role
        assert neighbor["_distance"] == distance
        # Keep the actual edge and intermediate entity available for diagnostics.
        assert any(
            neighbor["id"] in (edge["source"], edge["target"])
            and edge["distance"] == distance
            and edge["via"]
            for edge in relationships
        )
    finally:
        index.close()


def test_literal_registrations_stay_inside_the_symbol_that_holds_them(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "svc.py").write_text(
        "class Service:\n    def status(self):\n        return 1\n\ndef handler():\n    return 2\n"
    )
    (repo / "app.py").write_text(
        "from svc import handler\n\n"
        "def routes():\n    return {'run': handler}\n\n"
        "def envelope(status):\n    return {'status': status}\n\n"
        "def unrelated():\n    return 3\n"
    )
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    index = ProjectIndex(db)
    try:
        nodes = [
            f"symbol::app.py::function::{name}" for name in ("routes", "envelope", "unrelated")
        ]
        edges = ImpactBatch(index).adjacent(nodes, 64)
    finally:
        index.close()

    def registered(node: str) -> set[str]:
        return {e["target"] for e in edges[node] if e["relation"] == "registers"}

    assert registered(nodes[0]) == {"symbol::svc.py::function::handler"}
    # A bare local name never refers to a method, and literals elsewhere in the
    # file are not this symbol's dependencies.
    assert registered(nodes[1]) == set()
    assert registered(nodes[2]) == set()
