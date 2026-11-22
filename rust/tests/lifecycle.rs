use std::io::{BufRead, BufReader, Write};
use std::process::{Command, Stdio};

struct Cleanup(std::path::PathBuf);
impl Drop for Cleanup {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[test]
fn mcp_index_reports_index_result_and_parse_errors() {
    let dir =
        std::env::temp_dir().join(format!("csegraph-native-mcp-index-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    std::fs::write(dir.join("good.py"), "def good(): pass\n").unwrap();
    std::fs::write(dir.join("bad.py"), "def bad(:\n").unwrap();
    let mut server = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .arg("serve")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut stdin = server.stdin.take().unwrap();
    let mut stdout = BufReader::new(server.stdout.take().unwrap());
    let request = serde_json::json!({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"csegraph_index","arguments":{"repo":dir}}});
    writeln!(stdin, "{request}").unwrap();
    let mut line = String::new();
    stdout.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    let result: serde_json::Value =
        serde_json::from_str(response["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(result["files_indexed"], 2);
    assert!(result["parse_errors"]["bad.py"].is_string());
    assert!(result["cache_hits"].is_null());
    assert_eq!(result["graph_complete"], false);
    drop(stdin);
    assert!(server.wait().unwrap().success());
}

#[test]
fn cli_and_mcp_offer_symbol_context_contract() {
    let dir =
        std::env::temp_dir().join(format!("csegraph-symbol-interface-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    std::fs::write(dir.join("main.py"), "def hello():\n    return 42\n").unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let output = Command::new(binary)
        .args([
            "context",
            "Edit hello",
            "--repo",
            dir.to_str().unwrap(),
            "--target",
            "hello",
            "--contract",
            "symbol",
            "--task-kind",
            "edit",
            "--diagnostic",
        ])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let result: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["schema_version"], "csegraph-context-v5");
    assert!(result["slices"][0]["code"]
        .as_str()
        .unwrap()
        .contains("return 42"));
    assert!(result["diagnostics"].is_object());
    let mut server = Command::new(binary)
        .arg("serve")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut stdin = server.stdin.take().unwrap();
    let mut stdout = BufReader::new(server.stdout.take().unwrap());
    writeln!(stdin, "{}", serde_json::json!({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"csegraph_context","arguments":{"repo":dir,"task":"Edit hello","target":"hello","contract":"symbol","task_kind":"edit","diagnostic":true}}})).unwrap();
    let mut line = String::new();
    stdout.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    let result: serde_json::Value =
        serde_json::from_str(response["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(result["schema_version"], "csegraph-context-v5");
    drop(stdin);
    assert!(server.wait().unwrap().success());
}
