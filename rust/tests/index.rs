use csegraph_native::{
    build_index, file_dependencies, file_path, get_context, refresh, symbol_path,
};
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(0);

struct Repo(PathBuf);

impl Repo {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "csegraph-native-index-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&path).unwrap();
        assert!(Command::new("git")
            .arg("init")
            .arg("-q")
            .arg(&path)
            .status()
            .unwrap()
            .success());
        Self(path)
    }
}

impl Drop for Repo {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn index_and_context_read_untracked_files_without_python() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("module.py"),
        "def greet(name):\n    return name\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    let result = get_context(&repo.0, "greet").unwrap();
    assert!(result.contains("def greet(name)"));
}

#[test]
fn unreadable_rebuild_preserves_previous_index() {
    let repo = Repo::new();
    fs::write(repo.0.join("module.py"), "def greet():\n    pass\n").unwrap();
    build_index(&repo.0).unwrap();
    fs::write(repo.0.join("module.py"), [0xff]).unwrap();
    assert!(build_index(&repo.0).is_err());
    fs::write(repo.0.join("module.py"), "def greet():\n    pass\n").unwrap();
    assert!(get_context(&repo.0, "greet").unwrap().contains("def greet"));
}

#[test]
fn stale_source_is_not_returned_as_current() {
    let repo = Repo::new();
    fs::write(repo.0.join("module.py"), "def greet():\n    pass\n").unwrap();
    build_index(&repo.0).unwrap();
    fs::write(repo.0.join("module.py"), "def greet():\n    return 2\n").unwrap();
    assert!(get_context(&repo.0, "greet").is_err());
}

#[test]
fn refuses_to_overwrite_an_unrecognized_database() {
    let repo = Repo::new();
    fs::write(repo.0.join("module.py"), "def greet():\n    pass\n").unwrap();
    fs::create_dir(repo.0.join(".csegraph")).unwrap();
    let path = repo.0.join(".csegraph/native-index.db");
    let connection = rusqlite::Connection::open(&path).unwrap();
    connection.execute_batch("CREATE TABLE files (path TEXT, source TEXT); INSERT INTO files VALUES ('keep', 'important');").unwrap();
    drop(connection);
    assert!(build_index(&repo.0).is_err());
    let connection = rusqlite::Connection::open(&path).unwrap();
    let value: String = connection
        .query_row("SELECT source FROM files", [], |row| row.get(0))
        .unwrap();
    assert_eq!(value, "important");
}

#[test]
fn resolves_python_imports_between_files() {
    let repo = Repo::new();
    fs::write(repo.0.join("base.py"), "def greet():\n    pass\n").unwrap();
    fs::write(
        repo.0.join("consumer.py"),
        "from base import greet\n\ndef run():\n    greet()\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        file_dependencies(&repo.0, "consumer.py").unwrap(),
        vec!["base.py"]
    );
    fs::write(repo.0.join("consumer.py"), "def run():\n    pass\n").unwrap();
    assert!(file_dependencies(&repo.0, "consumer.py").is_err());
}

#[test]
fn missing_file_does_not_look_like_no_dependencies() {
    let repo = Repo::new();
    fs::write(repo.0.join("present.py"), "def present(): pass\n").unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        file_dependencies(&repo.0, "missing.py").unwrap_err().kind(),
        std::io::ErrorKind::NotFound
    );
}

#[test]
fn resolves_relative_typescript_imports() {
    let repo = Repo::new();
    fs::write(repo.0.join("helper.ts"), "export function greet() {}\n").unwrap();
    fs::write(
        repo.0.join("app.ts"),
        "import { greet } from './helper';\nexport function run() { greet(); }\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        file_dependencies(&repo.0, "app.ts").unwrap(),
        vec!["helper.ts"]
    );
}

#[test]
fn resolves_python_module_and_relative_imports() {
    let repo = Repo::new();
    fs::create_dir(repo.0.join("pkg")).unwrap();
    fs::write(repo.0.join("pkg/__init__.py"), "").unwrap();
    fs::write(repo.0.join("pkg/helper.py"), "def greet(): pass\n").unwrap();
    fs::write(repo.0.join("pkg/main.py"), "from .helper import greet\n").unwrap();
    fs::write(repo.0.join("app.py"), "import pkg.helper\n").unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        file_dependencies(&repo.0, "pkg/main.py").unwrap(),
        vec!["pkg/helper.py"]
    );
    assert_eq!(
        file_dependencies(&repo.0, "app.py").unwrap(),
        vec!["pkg/helper.py"]
    );
}

#[test]
fn finds_directed_dependency_path() {
    let repo = Repo::new();
    fs::write(repo.0.join("base.py"), "def base():\n    pass\n").unwrap();
    fs::write(repo.0.join("middle.py"), "from base import base\n").unwrap();
    fs::write(repo.0.join("top.py"), "from middle import base\n").unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        file_path(&repo.0, "top.py", "base.py").unwrap(),
        Some(vec![
            "top.py".to_owned(),
            "middle.py".to_owned(),
            "base.py".to_owned()
        ])
    );
    assert_eq!(file_path(&repo.0, "base.py", "top.py").unwrap(), None);
}

#[test]
fn finds_resolved_same_file_calls_and_updates_after_refresh() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.py"),
        "def helper():\n    return 1\n\ndef entry():\n    return helper()\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "entry", "helper").unwrap(),
        Some(vec!["entry".to_owned(), "helper".to_owned()])
    );
    assert_eq!(
        csegraph_native::status(&repo.0).unwrap()["edges_indexed"],
        1
    );
    fs::write(
        repo.0.join("app.py"),
        "def helper():\n    return 1\n\ndef entry():\n    return 2\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "entry", "helper").unwrap(), None);
}

#[test]
fn resolves_same_class_receiver_calls_conservatively() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.py"),
        "class Service:\n    def helper(self): pass\n    def entry(self): return self.helper()\n",
    )
    .unwrap();
    fs::write(
        repo.0.join("app.ts"),
        "class Worker {\n helper() {}\n entry() { this.helper(); }\n}\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let edges: i64 = db.query_row("SELECT COUNT(*) FROM symbol_edges e JOIN symbols s ON s.path=e.source_path AND s.start_line=e.source_line JOIN symbols t ON t.path=e.target_path AND t.start_line=e.target_line WHERE e.origin='INFERRED' AND ((s.qualified_name='Service.entry' AND t.qualified_name='Service.helper') OR (s.qualified_name='Worker.entry' AND t.qualified_name='Worker.helper'))", [], |row| row.get(0)).unwrap();
    assert_eq!(edges, 2);
    drop(db);
    fs::write(repo.0.join("app.py"), "class Service:\n    def helper(self): pass\n    def entry(self):\n        self.helper = other\n        self.helper()\n").unwrap();
    fs::write(
        repo.0.join("app.ts"),
        "class Worker {\n helper() {}\n entry() { this.helper = other; this.helper(); }\n}\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let edges: i64 = db
        .query_row("SELECT COUNT(*) FROM symbol_edges", [], |row| row.get(0))
        .unwrap();
    assert_eq!(edges, 0);
}

#[test]
fn rejects_ambiguous_or_rebound_receiver_methods() {
    let repo = Repo::new();
    fs::write(repo.0.join("app.py"), "class Duplicate:\n    def helper(self): pass\n    def helper(self): pass\n    def entry(self): self.helper()\nclass Rebound:\n    def helper(self): pass\n    def entry(self):\n        self = external\n        self.helper()\nclass Decorated:\n    def helper(self): pass\n    @staticmethod\n    def entry(self): self.helper()\nclass Derived(Base):\n    def helper(self): pass\n    def entry(self): self.helper()\n").unwrap();
    fs::write(repo.0.join("app.ts"), "class Static {\n static helper() {}\n static entry() { this.helper(); }\n}\nclass Dynamic extends Base {\n helper() {}\n entry() { this.helper(); }\n}\n").unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let edges: i64 = db
        .query_row("SELECT COUNT(*) FROM symbol_edges", [], |row| row.get(0))
        .unwrap();
    assert_eq!(edges, 0);
}

#[test]
fn migrates_receiver_edges_from_previous_index_schema() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.py"),
        "class Service:\n    def helper(self): pass\n    def entry(self): self.helper()\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    db.execute_batch("ALTER TABLE symbol_edges DROP COLUMN origin; DELETE FROM symbol_edges; DELETE FROM raw_calls; PRAGMA user_version=10;").unwrap();
    drop(db);
    refresh(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let count: i64 = db
        .query_row(
            "SELECT COUNT(*) FROM symbol_edges WHERE origin='INFERRED'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(count, 1);
}

#[test]
fn records_resolved_calls_from_test_functions_as_tested_by() {
    let repo = Repo::new();
    fs::create_dir(repo.0.join("tests")).unwrap();
    fs::create_dir(repo.0.join("src")).unwrap();
    fs::write(repo.0.join("app.py"), "def helper(): pass\n").unwrap();
    fs::write(repo.0.join("tests/test_app.py"), "from app import helper\ndef test_helper(): helper()\ndef helper_usage(): helper()\nclass Service:\n    def run(self): pass\n    def test_run(self): self.run()\n").unwrap();
    fs::write(
        repo.0.join("src/utility.py"),
        "from app import helper\ndef test_fake(): helper()\n",
    )
    .unwrap();
    fs::write(repo.0.join("feature.ts"), "export function work() {}\n").unwrap();
    fs::write(
        repo.0.join("feature.test.ts"),
        "import { work } from './feature';\nfunction it_works() { work(); }\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let mut query = db.prepare("SELECT a.qualified_name,b.qualified_name,e.origin FROM test_edges e JOIN symbols a ON a.path=e.source_path AND a.start_line=e.source_line JOIN symbols b ON b.path=e.target_path AND b.start_line=e.target_line ORDER BY a.qualified_name").unwrap();
    let edges = query
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
            ))
        })
        .unwrap()
        .collect::<Result<Vec<_>, _>>()
        .unwrap();
    assert_eq!(
        edges,
        vec![
            (
                "Service.run".into(),
                "Service.test_run".into(),
                "INFERRED".into()
            ),
            ("helper".into(), "test_helper".into(), "EXTRACTED".into()),
            ("work".into(), "it_works".into(), "EXTRACTED".into())
        ]
    );
    drop(query);
    drop(db);
    let output = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .args([
            "graph",
            "app.py",
            "--repo",
            repo.0.to_str().unwrap(),
            "--relations",
            "tested_by",
            "--json",
        ])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let graph: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    assert!(graph["edges"]
        .as_array()
        .unwrap()
        .iter()
        .any(|edge| edge["relation"] == "tested_by"
            && edge["source"] == "file::app.py"
            && edge["target"] == "file::tests/test_app.py"));
    fs::write(
        repo.0.join("tests/test_app.py"),
        "from app import helper\ndef test_helper(): pass\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let count: i64 = db
        .query_row(
            "SELECT COUNT(*) FROM test_edges WHERE source_path='app.py'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(count, 0);
}

#[test]
fn finds_same_file_class_inheritance() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("models.py"),
        "class Base: pass\nclass Child(Base): pass\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "Child", "Base").unwrap(),
        Some(vec!["Child".to_owned(), "Base".to_owned()])
    );
}

#[test]
fn resolves_imported_class_inheritance_and_removes_stale_edges() {
    let repo = Repo::new();
    fs::write(repo.0.join("base.py"), "class Base: pass\n").unwrap();
    fs::write(
        repo.0.join("app.py"),
        "from base import Base as Parent\nclass Child(Parent): pass\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "Child", "Base").unwrap(),
        Some(vec!["Child".to_owned(), "Base".to_owned()])
    );
    fs::write(
        repo.0.join("app.py"),
        "from base import Base as Parent\nParent = other\nclass Child(Parent): pass\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "Child", "Base").unwrap(), None);
}

#[test]
fn resolves_typescript_exported_class_inheritance() {
    let repo = Repo::new();
    fs::write(repo.0.join("base.ts"), "export class Base {}\n").unwrap();
    fs::write(
        repo.0.join("app.ts"),
        "import { Base as Parent } from './base';\nclass Child extends Parent {}\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "Child", "Base").unwrap(),
        Some(vec!["Child".to_owned(), "Base".to_owned()])
    );
    fs::write(repo.0.join("base.ts"), "class Base {}\n").unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "Child", "Base").unwrap(), None);
}

#[test]
fn resolves_decorated_python_class_inheritance() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("models.py"),
        "class Base: pass\n@decorator\nclass Child(Base): pass\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "Child", "Base").unwrap(),
        Some(vec!["Child".to_owned(), "Base".to_owned()])
    );
}

#[test]
fn parameter_shadowing_does_not_create_a_false_call_edge() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.py"),
        "def helper():\n    pass\n\ndef entry(helper):\n    return helper()\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "entry", "helper").unwrap(), None);
}

#[test]
fn bare_calls_do_not_resolve_to_class_methods_or_nested_functions() {
    let repo = Repo::new();
    fs::write(repo.0.join("app.py"), "class Service:\n    def helper(self): pass\ndef outer():\n    def nested(): pass\ndef entry():\n    helper()\n    nested()\n").unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "entry", "helper").unwrap(), None);
    assert_eq!(symbol_path(&repo.0, "entry", "nested").unwrap(), None);
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    db.execute_batch("INSERT INTO symbol_edges(source_path,source_line,target_path,target_line) SELECT a.path,a.start_line,b.path,b.start_line FROM symbols a,symbols b WHERE a.name='entry' AND b.name='helper'; PRAGMA user_version=8;").unwrap();
    drop(db);
    assert_eq!(symbol_path(&repo.0, "entry", "helper").unwrap(), None);
}

#[test]
fn resolves_direct_typescript_calls_without_parameter_shadowing() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.ts"),
        "function helper(): number { return 1; }\nfunction entry(): number { return helper(); }\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "entry", "helper").unwrap(),
        Some(vec!["entry".to_owned(), "helper".to_owned()])
    );
    fs::write(repo.0.join("app.ts"), "function helper(): number { return 1; }\nfunction entry(helper: () => number): number { return helper(); }\n").unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "entry", "helper").unwrap(), None);
}

#[test]
fn module_rebinding_does_not_create_a_false_call_edge() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.py"),
        "def helper():\n    pass\nhelper = external\ndef entry():\n    return helper()\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "entry", "helper").unwrap(), None);
}

#[test]
fn resolves_explicit_python_import_aliases_across_files() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("helpers.py"),
        "def format_name(name):\n    return name\n",
    )
    .unwrap();
    fs::write(
        repo.0.join("main.py"),
        "from helpers import format_name as fmt\ndef greet(name):\n    return fmt(name)\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "greet", "format_name").unwrap(),
        Some(vec!["greet".to_owned(), "format_name".to_owned()])
    );
    fs::write(
        repo.0.join("main.py"),
        "from helpers import format_name as fmt\ndef greet(fmt):\n    return fmt()\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "greet", "format_name").unwrap(), None);
}

#[test]
fn resolves_exported_typescript_import_aliases_across_files() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("helpers.ts"),
        "export function formatName(name: string) { return name; }\n",
    )
    .unwrap();
    fs::write(repo.0.join("main.ts"), "import { formatName as fmt } from './helpers';\nfunction greet(name: string) { return fmt(name); }\n").unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "greet", "formatName").unwrap(),
        Some(vec!["greet".to_owned(), "formatName".to_owned()])
    );
    fs::write(
        repo.0.join("helpers.ts"),
        "function formatName(name: string) { return name; }\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "greet", "formatName").unwrap(), None);
    fs::write(
        repo.0.join("helpers.ts"),
        "export function formatName(name: string) { return name; }\n",
    )
    .unwrap();
    fs::write(
        repo.0.join("main.ts"),
        "import type { formatName as fmt } from './helpers';\nfunction greet() { return fmt(); }\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "greet", "formatName").unwrap(), None);
    fs::write(
        repo.0.join("main.ts"),
        "import { formatName as fmt } from './helpers';\nfunction greet() { return fmt(); }\n",
    )
    .unwrap();
    fs::write(
        repo.0.join("helpers.ts"),
        "export function formatName() {}\nformatName = other;\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "greet", "formatName").unwrap(), None);
}

#[test]
fn unresolved_or_shadowed_imports_do_not_create_guess_edges() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.py"),
        "from outside import helper\ndef helper(): pass\ndef entry(): return helper()\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "entry", "helper").unwrap(), None);
    fs::write(
        repo.0.join("app.py"),
        "from outside import *\ndef helper(): pass\ndef entry(): return helper()\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(symbol_path(&repo.0, "entry", "helper").unwrap(), None);
}

#[test]
fn adding_an_imported_module_resolves_unchanged_callers() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.py"),
        "from helpers import helper\ndef entry(): return helper()\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    fs::write(repo.0.join("helpers.py"), "def helper(): pass\n").unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "entry", "helper").unwrap(),
        Some(vec!["entry".to_owned(), "helper".to_owned()])
    );
}

#[test]
fn migrating_old_index_populates_symbol_calls() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.py"),
        "def helper(): pass\ndef entry(): return helper()\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    db.execute_batch("DROP TABLE raw_calls; DROP TABLE symbol_edges; PRAGMA user_version=3;")
        .unwrap();
    drop(db);
    csegraph_native::context(&repo.0, "Find entry", "entry", 800, false).unwrap();
    assert_eq!(
        symbol_path(&repo.0, "entry", "helper").unwrap(),
        Some(vec!["entry".to_owned(), "helper".to_owned()])
    );
}

#[test]
fn refresh_preserves_unchanged_file_rows() {
    let repo = Repo::new();
    fs::write(repo.0.join("keep.py"), "def keep(): pass\n").unwrap();
    fs::write(repo.0.join("change.py"), "def change(): pass\n").unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    db.execute_batch("CREATE TABLE deletion_log (path TEXT); CREATE TRIGGER log_delete AFTER DELETE ON files BEGIN INSERT INTO deletion_log VALUES (old.path); END;").unwrap();
    drop(db);
    fs::write(repo.0.join("change.py"), "def changed(): pass\n").unwrap();
    refresh(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let count: i64 = db
        .query_row(
            "SELECT COUNT(*) FROM deletion_log WHERE path='keep.py'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(count, 0);
    assert!(get_context(&repo.0, "changed").is_ok());
}

#[test]
fn graph_edges_have_incoming_lookup_indexes() {
    let repo = Repo::new();
    fs::write(repo.0.join("app.py"), "def run(): pass\n").unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    for (table, expected) in [
        ("file_edges", "file_edges_target"),
        ("symbol_edges", "symbol_edges_target"),
        ("inherit_edges", "inherit_edges_target"),
    ] {
        let mut statement = db.prepare(&format!("PRAGMA index_list({table})")).unwrap();
        let names = statement
            .query_map([], |row| row.get::<_, String>(1))
            .unwrap()
            .collect::<Result<Vec<_>, _>>()
            .unwrap();
        assert!(names.iter().any(|name| name == expected), "{expected}");
    }
}

#[test]
fn refresh_handles_deleted_files_and_rolls_back_unreadable_changes() {
    let repo = Repo::new();
    fs::write(repo.0.join("a.py"), "def a(): pass\n").unwrap();
    fs::write(repo.0.join("b.py"), "def b(): pass\n").unwrap();
    build_index(&repo.0).unwrap();
    fs::remove_file(repo.0.join("a.py")).unwrap();
    fs::write(repo.0.join("b.py"), [0xff]).unwrap();
    assert!(refresh(&repo.0).is_err());
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let count: i64 = db
        .query_row("SELECT COUNT(*) FROM files WHERE path='a.py'", [], |row| {
            row.get(0)
        })
        .unwrap();
    assert_eq!(count, 1);
    drop(db);
    fs::write(repo.0.join("b.py"), "def b(): pass\n").unwrap();
    refresh(&repo.0).unwrap();
    assert!(get_context(&repo.0, "a").is_err());
    assert!(get_context(&repo.0, "b").is_ok());
}

#[test]
fn syntax_errors_are_counted_without_blocking_other_files() {
    let repo = Repo::new();
    fs::write(repo.0.join("good.py"), "def good():\n    return 1\n").unwrap();
    fs::write(repo.0.join("broken.py"), "def broken(:\n").unwrap();
    assert!(Command::new("git")
        .current_dir(&repo.0)
        .args(["add", "broken.py"])
        .status()
        .unwrap()
        .success());
    build_index(&repo.0).unwrap();
    let state = csegraph_native::status(&repo.0).unwrap();
    assert_eq!(state["files_indexed"], 2);
    assert_eq!(state["parse_errors"], 1);
    assert!(get_context(&repo.0, "good").unwrap().contains("return 1"));
    let context = csegraph_native::context(&repo.0, "Inspect good", "good", 800, false).unwrap();
    assert_eq!(context["status"], "partial");
    assert_eq!(context["parse_errors"], 1);
    fs::write(repo.0.join("good.py"), "def good():\n    return 2\n").unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(csegraph_native::status(&repo.0).unwrap()["parse_errors"], 1);
    assert!(get_context(&repo.0, "good").unwrap().contains("return 2"));
    fs::write(repo.0.join("broken.py"), "def repaired(): pass\n").unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(csegraph_native::status(&repo.0).unwrap()["parse_errors"], 0);
    assert!(get_context(&repo.0, "repaired").is_ok());
    fs::write(repo.0.join("broken.py"), "def broken(:\n").unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(csegraph_native::status(&repo.0).unwrap()["parse_errors"], 1);
    assert!(get_context(&repo.0, "repaired").is_err());
    assert!(get_context(&repo.0, "good").is_ok());
}

#[test]
fn resolves_decorators_and_refreshes_existing_indexes() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("hooks.py"),
        "def decorate(value): return value\n",
    )
    .unwrap();
    fs::write(repo.0.join("app.py"), "from hooks import decorate as wrap\n@wrap\ndef endpoint(): pass\n@wrap()\nclass Model: pass\n").unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let count = || {
        db.query_row("SELECT COUNT(*) FROM decorator_edges WHERE source_path='hooks.py' AND target_path='app.py'", [], |row| row.get::<_, i64>(0)).unwrap()
    };
    assert_eq!(count(), 2);
    db.execute_batch(
        "DELETE FROM raw_decorators; DELETE FROM decorator_edges; PRAGMA user_version=12;",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(count(), 2);
    fs::write(
        repo.0.join("app.py"),
        "from hooks import decorate as wrap\nwrap = other\n@wrap\ndef endpoint(): pass\n",
    )
    .unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(count(), 0);
}

#[test]
fn resolves_local_decorators_without_guessing_ambiguous_names() {
    let repo = Repo::new();
    fs::write(repo.0.join("app.py"), "def wrap(value): return value\n@wrap\ndef endpoint(): pass\nclass Service:\n    @wrap()\n    def method(self): pass\n").unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let count = || {
        db.query_row("SELECT COUNT(*) FROM decorator_edges", [], |row| {
            row.get::<_, i64>(0)
        })
        .unwrap()
    };
    assert_eq!(count(), 2);
    fs::write(repo.0.join("app.py"), "def wrap(value): return value\ndef wrap(value): return value\n@wrap\ndef endpoint(): pass\n").unwrap();
    refresh(&repo.0).unwrap();
    assert_eq!(count(), 0);
}

#[test]
fn refresh_with_new_parse_error_reports_it_and_keeps_other_files() {
    let repo = Repo::new();
    fs::write(repo.0.join("stable.py"), "def stable_fn():\n    return 1\n").unwrap();
    fs::write(repo.0.join("broken.py"), "def broken_fn():\n    pass\n").unwrap();
    build_index(&repo.0).unwrap();
    fs::write(repo.0.join("broken.py"), "def broken_fn(:\n").unwrap();
    csegraph_native::refresh(&repo.0).unwrap();
    let status = csegraph_native::status(&repo.0).unwrap();
    assert_eq!(status["parse_errors"], 1);
    assert!(get_context(&repo.0, "stable_fn")
        .unwrap()
        .contains("return 1"));
}
