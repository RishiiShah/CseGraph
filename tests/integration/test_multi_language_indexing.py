from __future__ import annotations

import sqlite3
from pathlib import Path

from csegraph import ContextRequest, ContextService, IndexService, RefreshService


def test_indexes_all_new_languages_and_resolves_c_includes_and_calls(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "include").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    (repo / "include" / "math.h").write_text(
        "int compute_sum(int a, int b);\n",
        encoding="utf-8",
    )
    (repo / "src" / "math.c").write_text(
        '#include "math.h"\nint compute_sum(int a, int b) { return a + b; }\n',
        encoding="utf-8",
    )
    (repo / "src" / "main.cpp").write_text(
        '#include "math.h"\nint run_math() { return compute_sum(1, 2); }\n',
        encoding="utf-8",
    )
    (repo / "src" / "Program.cs").write_text(
        "class Program { static void Main() { Helper(); } static void Helper() {} }\n",
        encoding="utf-8",
    )
    (repo / "lib" / "helper.rb").parent.mkdir(parents=True, exist_ok=True)
    (repo / "lib" / "helper.rb").write_text(
        "def rb_help\n  1\nend\n",
        encoding="utf-8",
    )
    (repo / "lib" / "app.rb").write_text(
        'require_relative "./helper"\ndef rb_main\n  rb_help()\nend\n',
        encoding="utf-8",
    )
    (repo / "src" / "index.php").write_text(
        "<?php\nfunction php_help() {}\nfunction php_main() { php_help(); }\n",
        encoding="utf-8",
    )
    (repo / "src" / "app").mkdir(parents=True)
    (repo / "src" / "app" / "BaseService.kt").write_text(
        "open class BaseService\n",
        encoding="utf-8",
    )
    (repo / "src" / "App.kt").write_text(
        "import app.BaseService\nfun ktHelp() {}\nfun ktMain() { ktHelp() }\n",
        encoding="utf-8",
    )
    (repo / "src" / "App.swift").write_text(
        "func swiftHelp() {}\nfunc swiftMain() { swiftHelp() }\n",
        encoding="utf-8",
    )

    db = repo / ".csegraph" / "index.db"
    IndexService(db).index(repo)

    with sqlite3.connect(db) as conn:
        langs = dict(conn.execute("SELECT path, language FROM files").fetchall())
        assert langs == {
            "include/math.h": "c",
            "src/math.c": "c",
            "src/main.cpp": "cpp",
            "src/Program.cs": "csharp",
            "lib/helper.rb": "ruby",
            "lib/app.rb": "ruby",
            "src/index.php": "php",
            "src/app/BaseService.kt": "kotlin",
            "src/App.kt": "kotlin",
            "src/App.swift": "swift",
        }
        c_include = conn.execute(
            "SELECT resolved_file_id FROM imports WHERE file_id = ? AND import_name = ?",
            ("file::src/math.c", "math.h"),
        ).fetchone()
        assert c_include == ("file::include/math.h",)

        rb_require = conn.execute(
            "SELECT resolved_file_id FROM imports WHERE file_id = ? AND import_name = ?",
            ("file::lib/app.rb", "./helper"),
        ).fetchone()
        assert rb_require == ("file::lib/helper.rb",)

        kt_import = conn.execute(
            "SELECT resolved_file_id FROM imports WHERE file_id = ? AND import_name = ?",
            ("file::src/App.kt", "app.BaseService"),
        ).fetchone()
        assert kt_import == ("file::src/app/BaseService.kt",)

        edges = conn.execute(
            """
            SELECT src.name, dst.name
            FROM edges e
            JOIN entities src ON src.id = e.source
            JOIN entities dst ON dst.id = e.target
            WHERE e.relation = 'calls'
            """
        ).fetchall()
        edge_set = {(s, d) for s, d in edges}
        assert ("run_math", "compute_sum") in edge_set
        assert ("Program.Main", "Program.Helper") in edge_set
        assert ("rb_main", "rb_help") in edge_set
        assert ("php_main", "php_help") in edge_set
        assert ("ktMain", "ktHelp") in edge_set
        assert ("swiftMain", "swiftHelp") in edge_set


def test_refresh_matches_index_for_all_new_languages(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    files = {
        "a.c": "int c_fn() { return 1; }\n",
        "b.cpp": "int cpp_fn() { return 2; }\n",
        "C.cs": "class C { void Run() {} }\n",
        "d.rb": "def rb_fn; 1; end\n",
        "e.php": "<?php\nfunction php_fn() {}\n",
        "F.kt": "fun ktFn() {}\n",
        "G.swift": "func swiftFn() {}\n",
    }
    for name, content in files.items():
        (repo / name).write_text(content, encoding="utf-8")

    db_refresh = repo / ".csegraph" / "refresh.db"
    svc = IndexService(db_refresh)
    svc.index(repo)

    (repo / "a.c").write_text(
        "int c_fn() { return 1; }\nint c_fn2() { return c_fn(); }\n", encoding="utf-8"
    )
    (repo / "d.rb").write_text("def rb_fn; 1; end\ndef rb_fn2; rb_fn(); end\n", encoding="utf-8")
    RefreshService(db_refresh).refresh()

    db_fresh = tmp_path / "fresh.db"
    IndexService(db_fresh).index(repo)

    def snapshot(db_path: Path):
        with sqlite3.connect(db_path) as conn:
            syms = conn.execute("SELECT id, name, kind FROM symbols ORDER BY id").fetchall()
            edges = conn.execute(
                "SELECT source, target, relation FROM edges ORDER BY source, target, relation"
            ).fetchall()
        return syms, edges

    assert snapshot(db_refresh) == snapshot(db_fresh)


def test_inherits_context_retrieval_and_stdlib_guard_for_new_languages(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Base.cs").write_text(
        'public class BaseService {\n    public string ToString() { return "base"; }\n}\n',
        encoding="utf-8",
    )
    (repo / "Child.cs").write_text(
        "public class ChildService : BaseService {\n"
        "    public void Execute(object other) {\n"
        "        other.ToString();\n"
        "        Work();\n"
        "    }\n"
        "    public void Work() {}\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "models.rb").write_text(
        "class BaseModel\nend\nclass UserModel < BaseModel\nend\n",
        encoding="utf-8",
    )
    db = repo / ".csegraph" / "index.db"
    IndexService(db).index(repo)

    with sqlite3.connect(db) as conn:
        inherits = {
            (s, t)
            for s, t in conn.execute(
                """
                SELECT src.name, dst.name
                FROM edges e
                JOIN entities src ON src.id = e.source
                JOIN entities dst ON dst.id = e.target
                WHERE e.relation = 'inherits'
                """
            ).fetchall()
        }
        assert ("ChildService", "BaseService") in inherits
        assert ("UserModel", "BaseModel") in inherits

        calls = {
            (s, t)
            for s, t in conn.execute(
                """
                SELECT src.name, dst.name
                FROM edges e
                JOIN entities src ON src.id = e.source
                JOIN entities dst ON dst.id = e.target
                WHERE e.relation = 'calls'
                """
            ).fetchall()
        }
        assert ("ChildService.Execute", "ChildService.Work") in calls
        assert ("ChildService.Execute", "BaseService.ToString") not in calls

    ctx = ContextService(db).retrieve(
        ContextRequest(task="Work", target="ChildService.Execute", token_budget=600)
    )
    assert ctx.status == "ready"
    assert any(s.symbol == "ChildService.Execute" for s in ctx.slices)
