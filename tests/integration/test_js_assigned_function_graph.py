"""Assignment-style JavaScript functions are findable and callable through the graph."""

from __future__ import annotations

from pathlib import Path

from csegraph._core.core.ids import file_node_id
from csegraph._core.graph.queries import GraphQueryService
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService


def _index(tmp_path: Path) -> str:
    repo = tmp_path / "repo"
    (repo / "lib").mkdir(parents=True)
    (repo / "lib" / "request.js").write_text(
        "var req = module.exports = {};\n"
        "req.acceptsCharsetsList = function acceptsCharsetsList() {\n"
        "  return normalizeCharsets();\n"
        "};\n"
        "function normalizeCharsets() { return []; }\n",
        encoding="utf-8",
    )
    (repo / "lib" / "app.js").write_text(
        "var req = require('./request');\n"
        "function handle(r) { return r.acceptsCharsetsList(); }\n"
        "module.exports = handle;\n",
        encoding="utf-8",
    )
    (repo / "lib" / "start.js").write_text(
        "var req = require('./request');\nreq.acceptsCharsetsList();\n", encoding="utf-8"
    )
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    return db_path


def test_assigned_function_is_found_by_its_bare_name(tmp_path: Path) -> None:
    result = GraphQueryService(_index(tmp_path)).neighborhood("acceptsCharsetsList")
    target = next(node for node in result.nodes if node.id == result.target)
    assert (target.path, target.name) == (
        "lib/request.js",
        "req.acceptsCharsetsList",
    )


def test_calls_to_an_assigned_function_are_attributed(tmp_path: Path) -> None:
    result = GraphQueryService(_index(tmp_path)).neighborhood("acceptsCharsetsList")
    callers = {edge.source for edge in result.edges if edge.relation == "calls"}
    assert "symbol::lib/app.js::function::handle" in callers
    assert file_node_id("lib/start.js") in callers


def test_calls_inside_an_assigned_function_belong_to_it(tmp_path: Path) -> None:
    db_path = _index(tmp_path)
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT source, target FROM edges WHERE relation = 'calls'"
        ).fetchall()
    finally:
        index.close()
    edges = {(str(row["source"]), str(row["target"])) for row in rows}
    assert (
        "symbol::lib/request.js::function::req.acceptsCharsetsList",
        "symbol::lib/request.js::function::normalizeCharsets",
    ) in edges
    assert (
        file_node_id("lib/request.js"),
        "symbol::lib/request.js::function::normalizeCharsets",
    ) not in edges
