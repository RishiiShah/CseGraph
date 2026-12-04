"""Calls made outside any function belong to the file that makes them.

A script's ``if __name__ == "__main__":`` block or a module's top-level statements call
functions, but no function contains the call. They are recorded as ``calls`` edges whose
source is the file. Calls already owned by a function, a class body, or a decorated
function are not recorded a second time.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.core.ids import file_node_id
from csegraph._core.graph.queries import GraphQueryService
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService, RefreshService

LIB = """\
def helper_plain():
    return 1


def helper_main_block():
    return 2


def helper_try():
    return 3


def helper_loop():
    return 4


def helper_in_function():
    return 5


def helper_in_class_body():
    return 6


def helper_decorator(arg):
    def wrap(fn):
        return fn

    return wrap


def helper_nested():
    return 7


def helper_same_file_unused():
    return 8


class Service:
    def unique_member_xyz(self):
        return 9
"""

USE = """\
from lib import (
    Service,
    helper_decorator,
    helper_in_class_body,
    helper_in_function,
    helper_loop,
    helper_main_block,
    helper_nested,
    helper_plain,
    helper_try,
)

helper_plain()


def local_target():
    return 0


local_target()


def uses_function():
    helper_in_function()

    def inner():
        return helper_nested()

    return inner


class Holder:
    attribute = helper_in_class_body()


@helper_decorator("x")
def decorated():
    return 0


instance = Service()
instance.unique_member_xyz()

try:
    helper_try()
except Exception:
    pass

for _ in range(2):
    helper_loop()

if __name__ == "__main__":
    helper_main_block()
    nowhere_defined_anywhere()
"""


def _edges(tmp_path: Path) -> dict[tuple[str, str], tuple[float, str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.py").write_text(LIB, encoding="utf-8")
    (repo / "use.py").write_text(USE, encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    return _read_edges(db_path)


def _read_edges(db_path: str) -> dict[tuple[str, str], tuple[float, str]]:
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT source, target, confidence, confidence_tier FROM edges WHERE relation = 'calls'"
        ).fetchall()
    finally:
        index.close()
    return {
        (str(row["source"]), str(row["target"])): (row["confidence"], str(row["confidence_tier"]))
        for row in rows
    }


def _lib(name: str, kind: str = "function") -> str:
    return f"symbol::lib.py::{kind}::{name}"


USE_FILE = file_node_id("use.py")


@pytest.mark.parametrize(
    "name",
    ["helper_plain", "helper_main_block", "helper_try", "helper_loop"],
)
def test_top_level_calls_belong_to_the_file(tmp_path: Path, name: str) -> None:
    assert (USE_FILE, _lib(name)) in _edges(tmp_path)


def test_call_to_a_function_defined_in_the_same_file_belongs_to_the_file(tmp_path: Path) -> None:
    assert (USE_FILE, "symbol::use.py::function::local_target") in _edges(tmp_path)


def test_calls_inside_functions_are_not_also_recorded_on_the_file(tmp_path: Path) -> None:
    edges = _edges(tmp_path)
    assert (USE_FILE, _lib("helper_in_function")) not in edges
    assert (USE_FILE, _lib("helper_nested")) not in edges
    assert ("symbol::use.py::function::uses_function", _lib("helper_in_function")) in edges


def test_class_body_calls_stay_with_the_class(tmp_path: Path) -> None:
    edges = _edges(tmp_path)
    assert (USE_FILE, _lib("helper_in_class_body")) not in edges
    assert ("symbol::use.py::class::Holder", _lib("helper_in_class_body")) in edges


def test_decorator_calls_are_not_double_counted_on_the_file(tmp_path: Path) -> None:
    edges = _edges(tmp_path)
    assert (USE_FILE, _lib("helper_decorator")) not in edges
    assert ("symbol::use.py::function::decorated", _lib("helper_decorator")) in edges


def test_unresolvable_module_level_call_adds_no_edge(tmp_path: Path) -> None:
    targets = {target for (source, target) in _edges(tmp_path) if source == USE_FILE}
    assert not any("nowhere_defined_anywhere" in target for target in targets)


def test_module_level_receiver_call_to_a_unique_method_is_inferred(tmp_path: Path) -> None:
    edges = _edges(tmp_path)
    key = (USE_FILE, "symbol::lib.py::method::Service.unique_member_xyz")
    assert edges[key] == (pytest.approx(0.6), "INFERRED")


def test_explicit_import_module_level_call_stays_extracted(tmp_path: Path) -> None:
    assert _edges(tmp_path)[(USE_FILE, _lib("helper_plain"))] == (pytest.approx(1.0), "EXTRACTED")


def test_graph_shows_the_calling_file_as_a_caller(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.py").write_text(
        "def only_called_from_a_script():\n    return 1\n", encoding="utf-8"
    )
    (repo / "run.py").write_text(
        "from lib import only_called_from_a_script\n\nif __name__ == '__main__':\n"
        "    only_called_from_a_script()\n",
        encoding="utf-8",
    )
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    result = GraphQueryService(db_path).neighborhood("only_called_from_a_script")
    callers = {edge.source for edge in result.edges if edge.relation == "calls"}
    assert file_node_id("run.py") in callers
    paths = {node.path for node in result.nodes if node.id == file_node_id("run.py")}
    assert paths == {"run.py"}


def test_refresh_drops_a_removed_module_level_call_and_adds_a_new_one(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.py").write_text(LIB, encoding="utf-8")
    (repo / "use.py").write_text(USE, encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    assert (USE_FILE, _lib("helper_plain")) in _read_edges(db_path)
    (repo / "use.py").write_text(
        USE.replace(
            "helper_plain()\n\n\ndef local_target", "helper_nested()\n\n\ndef local_target"
        ),
        encoding="utf-8",
    )
    RefreshService(db_path).refresh(changed_paths=["use.py"], include_context=False)
    edges = _read_edges(db_path)
    assert (USE_FILE, _lib("helper_plain")) not in edges
    assert (USE_FILE, _lib("helper_nested")) in edges


def test_module_level_calls_in_javascript_belong_to_the_file(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.js").write_text(
        "export function runStartup() { return 1; }\nexport function runInside() { return 2; }\n",
        encoding="utf-8",
    )
    (repo / "main.js").write_text(
        "import { runStartup, runInside } from './lib.js';\n"
        "runStartup();\n"
        "function wrapper() { return runInside(); }\n",
        encoding="utf-8",
    )
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    edges = _read_edges(db_path)
    main = file_node_id("main.js")
    assert (main, "symbol::lib.js::function::runStartup") in edges
    assert (main, "symbol::lib.js::function::runInside") not in edges
    assert ("symbol::main.js::function::wrapper", "symbol::lib.js::function::runInside") in edges
