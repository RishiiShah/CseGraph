use csegraph_native::{build_index, context, file_context, task_context};
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(0);

struct Repo(PathBuf);
impl Repo {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "csegraph-native-context-{}-{}",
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
fn response_includes_target_and_related_files_within_full_token_budget() {
    let repo = Repo::new();
    fs::write(repo.0.join("helper.py"), "def greet():\n    return 42\n").unwrap();
    fs::write(repo.0.join("consumer.py"), "from helper import greet\n").unwrap();
    build_index(&repo.0).unwrap();
    let value = context(&repo.0, "Edit greet", "greet", 800, true).unwrap();
    assert_eq!(value["target"]["path"], "helper.py");
    assert!(value.to_string().contains("consumer.py"));
    let serialized = serde_json::to_string_pretty(&value).unwrap();
    let count = tiktoken_rs::o200k_base_singleton()
        .encode_ordinary(&serialized)
        .len();
    assert_eq!(value["tokens"], count);
    assert!(count <= 800);
}

#[test]
fn file_contract_includes_code_outlines_and_references_under_budget() {
    let repo = Repo::new();
    fs::write(repo.0.join("helper.py"), "def greet():\n    return 42\n").unwrap();
    fs::write(
        repo.0.join("consumer.py"),
        "from helper import greet\ndef run(): return greet()\n",
    )
    .unwrap();
    let value = file_context(&repo.0, "Edit greet", Some("greet"), 2000, true).unwrap();
    assert_eq!(value["schema_version"], "csegraph-context-v6");
    assert_eq!(value["target"]["path"], "helper.py");
    assert!(value["target"]["code"]
        .as_str()
        .unwrap()
        .contains("return 42"));
    assert!(value["files"]
        .as_array()
        .unwrap()
        .iter()
        .any(|item| item["path"] == "consumer.py"));
    assert_eq!(value["graph_complete"], false);
    let serialized = serde_json::to_string_pretty(&value).unwrap();
    assert_eq!(
        value["tokens"],
        tiktoken_rs::o200k_base_singleton()
            .encode_ordinary(&serialized)
            .len()
    );
    let no_source = file_context(&repo.0, "Edit greet", Some("greet"), 800, false).unwrap();
    assert!(no_source["target"]["code"].is_null());
    assert!(no_source["files"]
        .as_array()
        .unwrap()
        .iter()
        .all(|item| item["form"] != "code"));
}

#[test]
fn file_contract_reports_tested_by_and_aggregates_parallel_relations() {
    let repo = Repo::new();
    fs::create_dir(repo.0.join("tests")).unwrap();
    fs::write(repo.0.join("app.py"), "def greet():\n    return 42\n").unwrap();
    fs::write(
        repo.0.join("tests/test_app.py"),
        "from app import greet\ndef test_greet():\n    return greet()\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    let result = file_context(&repo.0, "Inspect greet", Some("greet"), 3000, true).unwrap();
    let test = result["files"]
        .as_array()
        .unwrap()
        .iter()
        .find(|item| item["path"] == "tests/test_app.py")
        .unwrap();
    assert_eq!(test["role"], "dependent");
    assert_eq!(test["distance"], 1);
    assert_eq!(
        test["relations"],
        serde_json::json!(["imports", "tested_by"])
    );
    assert!(
        tiktoken_rs::o200k_base_singleton()
            .encode_ordinary(&serde_json::to_string_pretty(&result).unwrap())
            .len()
            <= 3000
    );
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    db.execute("DELETE FROM file_edges", []).unwrap();
    let isolated = file_context(&repo.0, "Inspect greet", Some("greet"), 3000, true).unwrap();
    let test = isolated["files"]
        .as_array()
        .unwrap()
        .iter()
        .find(|item| item["path"] == "tests/test_app.py")
        .unwrap();
    assert_eq!(test["role"], "dependent");
    assert_eq!(test["relations"], serde_json::json!(["tested_by"]));
}

#[test]
fn file_contract_preserves_target_line_endings() {
    let repo = Repo::new();
    fs::write(repo.0.join("main.py"), "def greet():\r\n    return 42\r\n").unwrap();
    let value = file_context(&repo.0, "Edit greet", Some("greet"), 800, true).unwrap();
    assert_eq!(value["target"]["code"], "def greet():\r\n    return 42\r\n");
}

#[test]
fn file_contract_fits_small_budget_and_counts_omitted_files() {
    let repo = Repo::new();
    fs::write(repo.0.join("base.py"), "def helper():\n    return 1\n").unwrap();
    for number in 0..80 {
        fs::write(
            repo.0.join(format!("dependent_{number:03}.py")),
            "from base import helper\n",
        )
        .unwrap();
    }
    let value = file_context(
        &repo.0,
        &format!("Edit helper {}", "extra ".repeat(300)),
        Some("helper"),
        256,
        true,
    )
    .unwrap();
    let count = tiktoken_rs::o200k_base_singleton()
        .encode_ordinary(&serde_json::to_string_pretty(&value).unwrap())
        .len();
    assert_eq!(value["tokens"], count);
    assert!(count <= 256);
    let returned =
        value["files"].as_array().unwrap().len() + value["references"].as_array().unwrap().len();
    let omitted = value["omitted"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v["count"].as_u64().unwrap() as usize)
        .sum::<usize>();
    assert_eq!(
        returned + omitted + value["more"]["count"].as_u64().unwrap() as usize,
        81
    );
}

#[test]
fn file_contract_honors_one_hop_task_limit() {
    let repo = Repo::new();
    fs::write(repo.0.join("base.py"), "def helper(): pass\n").unwrap();
    fs::write(repo.0.join("middle.py"), "from base import helper\n").unwrap();
    fs::write(repo.0.join("top.py"), "import middle\n").unwrap();
    let result = file_context(
        &repo.0,
        "Inspect immediate dependents",
        Some("helper"),
        2000,
        false,
    )
    .unwrap();
    assert!(!result.to_string().contains("top.py"));
    assert!(result.to_string().contains("middle.py"));
}

#[test]
fn file_contract_returns_candidates_for_ambiguous_symbols() {
    let repo = Repo::new();
    fs::write(repo.0.join("a.py"), "def run(): return 1\n").unwrap();
    fs::write(repo.0.join("b.py"), "def run(): return 2\n").unwrap();
    let value = file_context(&repo.0, "Edit run", Some("run"), 800, true).unwrap();
    assert_eq!(value["status"], "ambiguous");
    assert_eq!(value["candidates"].as_array().unwrap().len(), 2);
    assert!(value["target"].is_null());
    assert!(value["files"].as_array().unwrap().is_empty());
    assert_eq!(value["next"]["tool"], "csegraph_context");
    assert_eq!(value["next"]["arguments"]["contract"], "file");
    let inferred = file_context(&repo.0, "Edit run", None, 800, false).unwrap();
    assert_eq!(inferred["status"], "ambiguous");
    assert_eq!(inferred["candidates"].as_array().unwrap().len(), 2);
}

#[test]
fn file_contract_does_not_hide_missing_repository_errors() {
    let repo = Repo::new();
    assert_eq!(
        file_context(&repo.0.join("missing"), "Find anything", None, 800, false)
            .unwrap_err()
            .kind(),
        std::io::ErrorKind::NotFound
    );
}

#[test]
fn file_contract_requests_index_for_large_repository() {
    let repo = Repo::new();
    for number in 0..501 {
        fs::write(repo.0.join(format!("file_{number:03}.py")), "x = 1\n").unwrap();
    }
    let value = file_context(&repo.0, "Find source", None, 800, false).unwrap();
    assert_eq!(value["status"], "index_required");
    assert_eq!(value["next"]["tool"], "csegraph_index");
    assert!(!repo.0.join(".csegraph/native-index.db").exists());
}

#[test]
fn oversized_source_is_omitted_and_no_source_mode_never_leaks_code() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("large.py"),
        format!("def greet():\n    return {:?}\n", "secret".repeat(500)),
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    let value = context(&repo.0, "Inspect greet", "greet", 256, false).unwrap();
    assert!(!value.to_string().contains("secret"));
    let serialized = serde_json::to_string_pretty(&value).unwrap();
    assert!(
        tiktoken_rs::o200k_base_singleton()
            .encode_ordinary(&serialized)
            .len()
            <= 256
    );
    let truncated = context(&repo.0, "Inspect greet", "greet", 256, true).unwrap();
    assert_eq!(truncated["status"], "partial");
    assert!(!truncated.to_string().contains("secret"));
    assert!(
        tiktoken_rs::o200k_base_singleton()
            .encode_ordinary(&serde_json::to_string_pretty(&truncated).unwrap())
            .len()
            <= 256
    );
}

#[test]
fn very_large_file_is_omitted_without_losing_target_metadata() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("large.py"),
        format!("def greet():\n    return {:?}\n", "x".repeat(2_100_000)),
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    let result = context(&repo.0, "Inspect greet", "greet", 800, true).unwrap();
    assert_eq!(result["target"]["path"], "large.py");
    assert_eq!(result["status"], "partial");
    assert!(result["files"].as_array().unwrap().is_empty());
}

#[test]
fn task_context_resolves_one_mentioned_symbol_and_rejects_ambiguity() {
    let repo = Repo::new();
    fs::write(repo.0.join("one.py"), "def greet():\n    pass\n").unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        task_context(&repo.0, "Fix greet", None, 800, false).unwrap()["target"]["name"],
        "greet"
    );
    fs::write(repo.0.join("two.py"), "def greet():\n    pass\n").unwrap();
    csegraph_native::refresh(&repo.0).unwrap();
    assert!(task_context(&repo.0, "Fix greet", None, 800, false).is_err());
}

#[test]
fn context_refreshes_a_changed_file_without_a_separate_command() {
    let repo = Repo::new();
    fs::write(repo.0.join("main.py"), "def greet():\n    return 1\n").unwrap();
    build_index(&repo.0).unwrap();
    fs::write(repo.0.join("main.py"), "def greet():\n    return 2\n").unwrap();
    let result = context(&repo.0, "Fix greet", "greet", 800, true).unwrap();
    assert!(result.to_string().contains("return 2"));
}

#[test]
fn context_builds_missing_index_for_small_repositories() {
    let repo = Repo::new();
    fs::write(repo.0.join("main.py"), "def greet():\n    pass\n").unwrap();
    let result = context(&repo.0, "Fix greet", "greet", 800, true).unwrap();
    assert_eq!(result["target"]["name"], "greet");
}

#[test]
fn qualified_method_target_distinguishes_duplicate_names() {
    let repo = Repo::new();
    fs::write(repo.0.join("models.py"), "class Account:\n    def save(self):\n        return 1\n\nclass Order:\n    def save(self):\n        return 2\n").unwrap();
    build_index(&repo.0).unwrap();
    let result = context(&repo.0, "Fix Account.save", "Account.save", 800, true).unwrap();
    assert_eq!(result["target"]["lines"], serde_json::json!([2, 3]));
}

#[test]
fn qualified_target_rejects_identical_names_in_different_files() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("first.py"),
        "class Account:\n    def save(self): pass\n",
    )
    .unwrap();
    fs::write(
        repo.0.join("second.py"),
        "class Account:\n    def save(self): pass\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    assert_eq!(
        context(&repo.0, "Fix Account.save", "Account.save", 800, false)
            .unwrap_err()
            .kind(),
        std::io::ErrorKind::InvalidInput
    );
}

#[test]
fn target_can_be_a_repository_relative_file_path() {
    let repo = Repo::new();
    fs::write(repo.0.join("config.py"), "value = 1\n").unwrap();
    let result = context(&repo.0, "Inspect config", "config.py", 800, true).unwrap();
    assert_eq!(result["target"]["path"], "config.py");
    assert!(result.to_string().contains("value = 1"));
}

#[test]
fn file_contract_accepts_file_and_symbol_node_ids() {
    let repo = Repo::new();
    fs::write(repo.0.join("main.py"), "def greet():\n    return 1\n").unwrap();
    let file = file_context(&repo.0, "Inspect file", Some("file::main.py"), 800, false).unwrap();
    assert_eq!(file["target"]["id"], "file::main.py");
    let symbol = file_context(
        &repo.0,
        "Inspect greet",
        Some("symbol::main.py::function::greet"),
        800,
        true,
    )
    .unwrap();
    assert_eq!(symbol["target"]["id"], "symbol::main.py::function::greet");
    assert!(symbol["target"]["code"]
        .as_str()
        .unwrap()
        .contains("return 1"));
}

#[test]
fn task_can_identify_a_file_without_symbols() {
    let repo = Repo::new();
    fs::write(repo.0.join("settings.py"), "enabled = True\n").unwrap();
    let result = task_context(&repo.0, "Inspect settings.py", None, 800, false).unwrap();
    assert_eq!(result["target"]["path"], "settings.py");
}

#[test]
fn task_context_finds_symbol_by_relevant_file_terms() {
    let repo = Repo::new();
    fs::write(repo.0.join("cache.py"), "def invalidate():\n    pass\n").unwrap();
    fs::write(repo.0.join("billing.py"), "def charge():\n    pass\n").unwrap();
    build_index(&repo.0).unwrap();
    let result = task_context(&repo.0, "Fix stale cache invalidation", None, 800, false).unwrap();
    assert_eq!(result["target"]["name"], "invalidate");
}

#[test]
fn upgrades_existing_native_index_before_search() {
    let repo = Repo::new();
    fs::write(repo.0.join("cache.py"), "def invalidate():\n    pass\n").unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    db.execute_batch("DROP TABLE symbol_search; PRAGMA user_version = 1;")
        .unwrap();
    drop(db);
    assert_eq!(
        task_context(&repo.0, "Fix cache", None, 800, false).unwrap()["target"]["name"],
        "invalidate"
    );
    assert_eq!(
        csegraph_native::status(&repo.0).unwrap()["schema_version"],
        14
    );
}

#[test]
fn upgrades_existing_symbols_with_kind_and_qualified_names() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("models.py"),
        "class Account:\n    def save(self): pass\n",
    )
    .unwrap();
    build_index(&repo.0).unwrap();
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    db.execute_batch("DROP INDEX symbols_qualified_name; ALTER TABLE symbols DROP COLUMN kind; ALTER TABLE symbols DROP COLUMN qualified_name; PRAGMA user_version=6;").unwrap();
    drop(db);
    let result = context(&repo.0, "Fix Account.save", "Account.save", 800, false).unwrap();
    assert_eq!(result["target"]["lines"], serde_json::json!([2, 2]));
    let db = rusqlite::Connection::open(repo.0.join(".csegraph/native-index.db")).unwrap();
    let kind: String = db
        .query_row(
            "SELECT kind FROM symbols WHERE qualified_name='Account.save'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(kind, "method");
}

#[test]
fn file_contract_returns_candidates_for_multiple_task_symbols() {
    let repo = Repo::new();
    fs::write(repo.0.join("a.py"), "def alpha(): pass\n").unwrap();
    fs::write(repo.0.join("b.py"), "def beta(): pass\n").unwrap();
    let result = file_context(&repo.0, "Compare alpha and beta", None, 2000, false).unwrap();
    assert_eq!(result["status"], "ambiguous");
    assert!(result["target"].is_null());
    assert_eq!(result["candidates"].as_array().unwrap().len(), 2);
}

#[test]
fn file_contract_returns_candidates_for_ambiguous_fts_matches() {
    let repo = Repo::new();
    fs::write(repo.0.join("cache_a.py"), "def first(): pass\n").unwrap();
    fs::write(repo.0.join("cache_b.py"), "def second(): pass\n").unwrap();
    let result = file_context(&repo.0, "Inspect cache", None, 2000, false).unwrap();
    assert_eq!(result["status"], "ambiguous");
    assert!(result["target"].is_null());
    assert_eq!(result["candidates"].as_array().unwrap().len(), 2);
}

#[test]
fn file_contract_degrades_oversized_file_to_outline_and_marks_partial() {
    let repo = Repo::new();
    let big_body = (0..15)
        .map(|i| {
            let body = (0..10)
                .map(|j| format!("    v_{j} = 'payload_{i}_{j}'"))
                .collect::<Vec<_>>()
                .join("\n");
            format!("def fn_{i}():\n{body}\n    return v_0\n")
        })
        .collect::<Vec<_>>()
        .join("\n");
    fs::write(repo.0.join("big.py"), big_body).unwrap();
    build_index(&repo.0).unwrap();
    let outlined = file_context(&repo.0, "Inspect big", Some("big.py"), 2000, true).unwrap();
    assert_eq!(outlined["status"], "partial");
    let files = outlined["files"].as_array().unwrap();
    assert!(!files.is_empty());
    assert_eq!(files[0]["path"], "big.py");
    assert_eq!(files[0]["form"], "outline");
    assert!(!files[0]["outline"].as_array().unwrap().is_empty());

    let ref_only = file_context(&repo.0, "Inspect big", Some("big.py"), 400, true).unwrap();
    assert_eq!(ref_only["status"], "partial");
    assert!(ref_only["files"].as_array().unwrap().is_empty());
    assert!(!ref_only["references"].as_array().unwrap().is_empty());
}
