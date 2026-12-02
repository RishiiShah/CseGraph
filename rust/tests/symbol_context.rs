use csegraph_native::symbol_context;
use std::{
    fs,
    process::Command,
    sync::atomic::{AtomicU64, Ordering},
};

static NEXT: AtomicU64 = AtomicU64::new(0);
struct Repo(std::path::PathBuf);
impl Repo {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "csegraph-symbol-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&path).unwrap();
        assert!(Command::new("git")
            .args(["init", "-q"])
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
fn lexical_target_and_source_modes() {
    let repo = Repo::new();
    fs::write(repo.0.join("app.py"), "def greet():\n    return 42\n").unwrap();
    let result = symbol_context(
        &repo.0,
        "Explain greet",
        Some("greet"),
        800,
        "auto",
        "auto",
        false,
    )
    .unwrap();
    assert_eq!(result["schema_version"], "csegraph-context-v5");
    assert_eq!(result["status"], "ready");
    assert_eq!(result["slices"][0]["symbol"], "greet");
    assert!(result["slices"][0]["code"]
        .as_str()
        .unwrap()
        .contains("return 42"));
    assert_eq!(result["graph_complete"], false);
    let no_source = symbol_context(
        &repo.0,
        "Explain greet",
        Some("greet"),
        800,
        "never",
        "auto",
        false,
    )
    .unwrap();
    assert_eq!(no_source["slices"][0]["code"], "");
}

#[test]
fn impact_includes_callers_and_respects_budget() {
    let repo = Repo::new();
    fs::write(
        repo.0.join("app.py"),
        "def greet():\n    return 42\n\ndef run():\n    return greet()\n",
    )
    .unwrap();
    let result = symbol_context(
        &repo.0,
        "Trace callers of greet",
        Some("greet"),
        800,
        "always",
        "review",
        false,
    )
    .unwrap();
    assert!(result["slices"]
        .as_array()
        .unwrap()
        .iter()
        .any(|s| s["symbol"] == "run" && s["role"] == "caller"));
    let text = serde_json::to_string_pretty(&result).unwrap();
    assert!(
        tiktoken_rs::o200k_base_singleton()
            .encode_ordinary(&text)
            .len()
            <= 800
    );
}

#[test]
fn oversized_target_reports_required_budget() {
    let repo = Repo::new();
    let source = format!(
        "def big():\n{}",
        (0..500)
            .map(|i| format!("    value_{i} = {i}\n"))
            .collect::<String>()
    );
    fs::write(repo.0.join("app.py"), source).unwrap();
    let result = symbol_context(
        &repo.0,
        "Explain big",
        Some("big"),
        256,
        "auto",
        "auto",
        false,
    )
    .unwrap();
    assert_eq!(result["status"], "insufficient");
    assert_eq!(result["missing"][0]["kind"], "target_source");
    assert!(result["missing"][0]["required_budget"].as_u64().unwrap() > 256);
    assert_eq!(result["next"]["tool"], "csegraph_context");
}
