"""Receiver and re-exported module calls resolve to unique definitions as INFERRED edges."""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.graph.queries import GraphQueryService
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService


def _index(tmp_path: Path) -> str:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("from .tools import style\n", encoding="utf-8")
    (repo / "pkg" / "tools.py").write_text(
        "def style(text):\n"
        "    return text\n"
        "\n"
        "class Runner:\n"
        "    def isolated_filesystem(self):\n"
        "        return 1\n"
        "\n"
        "    def get(self):\n"
        "        return 2\n"
        "\n"
        "class Other:\n"
        "    def shared(self):\n"
        "        return 3\n"
        "\n"
        "class Another:\n"
        "    def shared(self):\n"
        "        return 4\n",
        encoding="utf-8",
    )
    (repo / "use.py").write_text(
        "import pkg\n"
        "from pkg.tools import Runner\n"
        "\n"
        "def work(data, thing):\n"
        "    runner = Runner()\n"
        "    runner.isolated_filesystem()\n"
        "    data.get('k')\n"
        "    thing.shared()\n"
        "    return pkg.style('x')\n",
        encoding="utf-8",
    )
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    return db_path


def _call_edges(db_path: str) -> dict[str, tuple[float, str]]:
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT target, confidence, confidence_tier FROM edges "
            "WHERE relation = 'calls' AND source = 'symbol::use.py::function::work'"
        ).fetchall()
    finally:
        index.close()
    return {str(row["target"]): (row["confidence"], str(row["confidence_tier"])) for row in rows}


@pytest.fixture()
def call_edges(tmp_path: Path) -> dict[str, tuple[float, str]]:
    return _call_edges(_index(tmp_path))


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("symbol::pkg/tools.py::method::Runner.isolated_filesystem", (0.6, "INFERRED")),
        ("symbol::pkg/tools.py::function::style", (None, "INFERRED")),
        ("symbol::pkg/tools.py::class::Runner", (1.0, "EXTRACTED")),
    ],
    ids=["unique-receiver-method", "re-exported-module-member", "explicit-import"],
)
def test_call_confidence_tier(call_edges, target: str, expected) -> None:
    confidence, tier = call_edges[target]
    assert tier == expected[1]
    if expected[0] is not None:
        assert confidence == pytest.approx(expected[0])


def test_common_and_ambiguous_member_names_are_not_inferred(call_edges) -> None:
    assert "symbol::pkg/tools.py::method::Runner.get" not in call_edges
    assert not any(target.endswith(".shared") for target in call_edges)


def test_graph_resolves_bare_method_name(tmp_path: Path) -> None:
    result = GraphQueryService(_index(tmp_path)).neighborhood("isolated_filesystem")
    assert result.target == "symbol::pkg/tools.py::method::Runner.isolated_filesystem"


def test_graph_bare_method_name_shared_by_two_classes_is_ambiguous(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="ambiguous"):
        GraphQueryService(_index(tmp_path)).neighborhood("shared")


def _mixed_language_edges(tmp_path: Path) -> set[tuple[str, str]]:
    repo = tmp_path / "mixed"
    repo.mkdir()
    (repo / "lib.py").write_text("def format_label_value():\n    return 1\n", encoding="utf-8")
    (repo / "page.js").write_text(
        "format_label_value();\nfunction render() { return format_label_value(); }\n",
        encoding="utf-8",
    )
    (repo / "use.py").write_text(
        "from lib import helper\n\ndef caller(obj):\n    return obj.format_label_value()\n",
        encoding="utf-8",
    )
    db_path = str(tmp_path / "mixed.db")
    IndexService(db_path).index(repo)
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT source, target FROM edges WHERE relation = 'calls'"
        ).fetchall()
    finally:
        index.close()
    return {(str(row["source"]), str(row["target"])) for row in rows}


def test_a_javascript_call_is_never_inferred_to_a_python_definition(tmp_path: Path) -> None:
    edges = _mixed_language_edges(tmp_path)
    target = "symbol::lib.py::function::format_label_value"
    assert ("file::page.js", target) not in edges
    assert ("symbol::page.js::function::render", target) not in edges


def test_a_python_call_is_still_inferred_to_a_python_definition(tmp_path: Path) -> None:
    edges = _mixed_language_edges(tmp_path)
    assert (
        "symbol::use.py::function::caller",
        "symbol::lib.py::function::format_label_value",
    ) in edges


def test_a_javascript_call_is_inferred_to_the_javascript_definition(tmp_path: Path) -> None:
    repo = tmp_path / "both"
    repo.mkdir()
    (repo / "lib.py").write_text("def shared_label_fn():\n    return 1\n", encoding="utf-8")
    (repo / "lib.js").write_text("function shared_label_fn() { return 2; }\n", encoding="utf-8")
    (repo / "page.js").write_text("shared_label_fn();\n", encoding="utf-8")
    db_path = str(tmp_path / "both.db")
    IndexService(db_path).index(repo)
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT source, target FROM edges WHERE relation = 'calls'"
        ).fetchall()
    finally:
        index.close()
    edges = {(str(row["source"]), str(row["target"])) for row in rows}
    assert ("file::page.js", "symbol::lib.js::function::shared_label_fn") in edges
    assert ("file::page.js", "symbol::lib.py::function::shared_label_fn") not in edges
