from __future__ import annotations

import sqlite3
from pathlib import Path

from csegraph._core.index.services import IndexService, RefreshService


def _edges(db: Path, relation: str) -> set[tuple[str, str]]:
    with sqlite3.connect(db) as conn:
        return set(conn.execute("SELECT source, target FROM edges WHERE relation = ?", (relation,)))


def _index(repo: Path) -> Path:
    db = repo / ".csegraph" / "index.db"
    IndexService(db).index(repo)
    return db


def test_repeated_imports_from_one_module_keep_every_binding(tmp_path: Path):
    (tmp_path / "utils.py").write_text("def a():\n    return 1\n\ndef b():\n    return 2\n")
    (tmp_path / "main.py").write_text(
        "from utils import a\nfrom utils import b\n\ndef run():\n    return a() + b()\n"
    )
    calls = _edges(_index(tmp_path), "calls")
    assert ("symbol::main.py::function::run", "symbol::utils.py::function::a") in calls
    assert ("symbol::main.py::function::run", "symbol::utils.py::function::b") in calls


def test_module_qualified_call_resolves_in_imported_module(tmp_path: Path):
    (tmp_path / "utils.py").write_text("def helper():\n    return 1\n")
    (tmp_path / "other.py").write_text("def helper():\n    return 2\n")
    (tmp_path / "main.py").write_text(
        "import utils as tools\n\ndef run():\n    return tools.helper()\n"
    )
    calls = _edges(_index(tmp_path), "calls")
    assert ("symbol::main.py::function::run", "symbol::utils.py::function::helper") in calls
    assert ("symbol::main.py::function::run", "symbol::other.py::function::helper") not in calls


def test_relative_import_in_package_init_resolves_inside_the_package(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "core.py").write_text("def core_fn():\n    return 1\n")
    (pkg / "__init__.py").write_text("from .core import core_fn\n")
    assert ("file::pkg/__init__.py", "file::pkg/core.py") in _edges(_index(tmp_path), "imports")


def test_typescript_index_file_resolves_sibling_import(tmp_path: Path):
    utils = tmp_path / "src" / "utils"
    utils.mkdir(parents=True)
    (utils / "helper.ts").write_text("export function h() { return 1; }\n")
    (utils / "index.ts").write_text('import { h } from "./helper";\nexport const x = h();\n')
    assert ("file::src/utils/index.ts", "file::src/utils/helper.ts") in _edges(
        _index(tmp_path), "imports"
    )


def test_refresh_links_importers_of_a_newly_added_module(tmp_path: Path):
    (tmp_path / "main.py").write_text(
        "from newmod import helper\n\ndef go():\n    return helper()\n"
    )
    db = _index(tmp_path)
    assert _edges(db, "imports") == set()

    new = tmp_path / "newmod.py"
    new.write_text("def helper():\n    return 1\n")
    RefreshService(db).refresh(changed_paths=[new])

    assert ("file::main.py", "file::newmod.py") in _edges(db, "imports")
    assert ("symbol::main.py::function::go", "symbol::newmod.py::function::helper") in _edges(
        db, "calls"
    )


def test_function_local_and_guarded_imports_resolve_calls(tmp_path: Path):
    (tmp_path / "utils.py").write_text("def helper():\n    return 1\n")
    (tmp_path / "other.py").write_text("def helper():\n    return 2\n\ndef tool():\n    return 3\n")
    (tmp_path / "main.py").write_text(
        "try:\n    from other import tool\nexcept ImportError:\n    tool = None\n\n"
        "def run():\n    from utils import helper\n\n    return helper()\n\n"
        "def go():\n    return tool()\n"
    )
    db = _index(tmp_path)
    calls = _edges(db, "calls")
    assert ("symbol::main.py::function::run", "symbol::utils.py::function::helper") in calls
    assert ("symbol::main.py::function::run", "symbol::other.py::function::helper") not in calls
    assert ("symbol::main.py::function::go", "symbol::other.py::function::tool") in calls
    assert ("file::main.py", "file::utils.py") in _edges(db, "imports")
