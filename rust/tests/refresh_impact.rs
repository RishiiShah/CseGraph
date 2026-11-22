use std::fs;
use std::process::Command;

struct Cleanup(std::path::PathBuf);
impl Drop for Cleanup {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn refresh_reports_transitive_dependents_of_deleted_and_changed_files() {
    let dir = std::env::temp_dir().join(format!("csegraph-refresh-impact-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(dir.join("base.py"), "def helper(): return 1\n").unwrap();
    fs::write(
        dir.join("middle.py"),
        "from base import helper\ndef run(): return helper()\n",
    )
    .unwrap();
    fs::write(dir.join("top.py"), "import middle\n").unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    assert!(Command::new(binary)
        .args(["index", dir.to_str().unwrap(), "--json"])
        .output()
        .unwrap()
        .status
        .success());
    fs::remove_file(dir.join("base.py")).unwrap();
    let output = Command::new(binary)
        .args([
            "refresh",
            dir.to_str().unwrap(),
            "--json",
            "--token-budget",
            "4000",
        ])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let value: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(value["deleted_files"], serde_json::json!(["base.py"]));
    assert_eq!(
        value["impacted_files"],
        serde_json::json!(["base.py", "middle.py", "top.py"])
    );
    assert_eq!(value["dependents_expanded"], 2);
}

#[test]
fn refresh_without_task_attaches_changed_file_context() {
    let dir = std::env::temp_dir().join(format!("csegraph-refresh-context-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(dir.join("base.py"), "def helper(): return 1\n").unwrap();
    fs::write(dir.join("middle.py"), "from base import helper\n").unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    assert!(Command::new(binary)
        .args(["index", dir.to_str().unwrap(), "--json"])
        .output()
        .unwrap()
        .status
        .success());
    fs::write(dir.join("base.py"), "def helper(): return 2\n").unwrap();
    let output = Command::new(binary)
        .args([
            "refresh",
            dir.to_str().unwrap(),
            "--json",
            "--token-budget",
            "4000",
        ])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let value: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(value["file_context"]["target"]["path"], "base.py");
    assert!(value["file_context"].to_string().contains("middle.py"));
}
