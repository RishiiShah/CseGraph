use std::fs;
use std::process::Command;

struct Cleanup(std::path::PathBuf);
impl Drop for Cleanup {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn decorator_edges_are_available_in_graph_queries() {
    let dir = std::env::temp_dir().join(format!("csegraph-decorator-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(
        dir.join("app.py"),
        "def wrap(fn): return fn\n@wrap\ndef target(): pass\n",
    )
    .unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    assert!(Command::new(binary)
        .args(["index", dir.to_str().unwrap(), "--json"])
        .output()
        .unwrap()
        .status
        .success());
    let output = Command::new(binary)
        .args([
            "graph",
            "wrap",
            "--repo",
            dir.to_str().unwrap(),
            "--relations",
            "decorates",
            "--json",
        ])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let value: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    assert!(value["edges"]
        .as_array()
        .unwrap()
        .iter()
        .any(|edge| edge["relation"] == "decorates"));
}
