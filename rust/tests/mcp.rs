use std::io::{BufRead, BufReader, Write};
use std::process::{Command, Stdio};

#[test]
fn public_tool_schemas_validate_arguments_and_reject_unimplemented_options() {
    let mut server = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .arg("serve")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = server.stdin.take().unwrap();
    let mut output = BufReader::new(server.stdout.take().unwrap());
    let mut exchange = |request: serde_json::Value| {
        writeln!(input, "{request}").unwrap();
        let mut line = String::new();
        output.read_line(&mut line).unwrap();
        serde_json::from_str::<serde_json::Value>(&line).unwrap()
    };
    let listed = exchange(serde_json::json!({"jsonrpc":"2.0","id":1,"method":"tools/list"}));
    let tools = listed["result"]["tools"].as_array().unwrap();
    let schema =
        |name: &str| &tools.iter().find(|tool| tool["name"] == name).unwrap()["inputSchema"];
    assert_eq!(
        schema("csegraph_refresh")["properties"]["token_budget"]["minimum"],
        256
    );
    assert_eq!(
        schema("csegraph_context")["properties"]["contract"]["enum"],
        serde_json::json!(["file", "symbol"])
    );
    assert_eq!(
        schema("csegraph_graph")["properties"]["depth"]["maximum"],
        3
    );
    assert_eq!(
        schema("csegraph_path")["properties"]["relations"]["type"],
        "array"
    );

    let dir = std::env::temp_dir().join(format!("csegraph-mcp-schema-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    for (name, args) in [
        (
            "csegraph_minimal",
            serde_json::json!({"repo":dir,"task":false}),
        ),
        (
            "csegraph_refresh",
            serde_json::json!({"repo":dir,"token_budget":255}),
        ),
        (
            "csegraph_context",
            serde_json::json!({"repo":dir,"task":"test","task_kind":"unknown"}),
        ),
        (
            "csegraph_graph",
            serde_json::json!({"repo":dir,"node":"a.py","depth":4}),
        ),
        (
            "csegraph_path",
            serde_json::json!({"repo":dir,"source":"a","target":"b","confidence_tiers":["EXTRACTED"]}),
        ),
    ] {
        let response = exchange(
            serde_json::json!({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":name,"arguments":args}}),
        );
        assert_eq!(response["result"]["isError"], true, "{name}: {response}");
    }
    drop(exchange);
    drop(input);
    assert!(server.wait().unwrap().success());
}

#[test]
fn graph_and_path_expose_bounded_filtered_undirected_relationships() {
    let dir = std::env::temp_dir().join(format!("csegraph-mcp-graph-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    std::fs::write(
        dir.join("main.py"),
        "def leaf(): pass\ndef middle(): return leaf()\ndef root(): return middle()\ndef the(): pass\ndef a(): return the()\nclass Service:\n    def helper(self): pass\n    def execute(self): return self.helper()\n",
    )
    .unwrap();
    let mut server = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .arg("serve")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = server.stdin.take().unwrap();
    let mut output = BufReader::new(server.stdout.take().unwrap());
    let mut exchange = |name: &str, arguments: serde_json::Value| {
        writeln!(input, "{}", serde_json::json!({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":arguments}})).unwrap();
        let mut line = String::new();
        output.read_line(&mut line).unwrap();
        let response: serde_json::Value = serde_json::from_str(&line).unwrap();
        assert_ne!(response["result"]["isError"], true, "{response}");
        serde_json::from_str::<serde_json::Value>(
            response["result"]["content"][0]["text"].as_str().unwrap(),
        )
        .unwrap()
    };
    exchange("csegraph_index", serde_json::json!({"repo":dir}));
    let downgrade = || {
        let db = rusqlite::Connection::open(dir.join(".csegraph/native-index.db")).unwrap();
        db.execute_batch("INSERT OR IGNORE INTO symbol_edges(source_path,source_line,target_path,target_line) SELECT a.path,a.start_line,b.path,b.start_line FROM symbols a,symbols b WHERE a.name='leaf' AND b.name='root';").unwrap();
        db.pragma_update(None, "user_version", 8).unwrap();
    };
    downgrade();
    let graph = exchange(
        "csegraph_graph",
        serde_json::json!({"repo":dir,"node":"root","depth":2,"relations":["calls"],"confidence_tiers":["EXTRACTED"]}),
    );
    assert_eq!(graph["schema_version"], "csegraph-graph-v2");
    assert_eq!(graph["nodes"].as_array().unwrap().len(), 3);
    assert_eq!(graph["edges"].as_array().unwrap().len(), 2);
    assert_eq!(graph["graph_complete"], false);
    assert_eq!(graph["edges"][0].as_object().unwrap().len(), 3);
    assert!(graph["edges"][0].get("confidence_tier").is_none());
    downgrade();
    let path = exchange(
        "csegraph_path",
        serde_json::json!({"repo":dir,"source":"leaf","target":"root","relations":["calls"]}),
    );
    assert_eq!(path["schema_version"], "csegraph-path-v2");
    assert_eq!(path["found"], true);
    assert_eq!(path["length"], 2);
    assert_eq!(path["summary"], "leaf → middle → root (2 hops)");
    assert!(path.get("path").is_none());
    let filtered = exchange(
        "csegraph_path",
        serde_json::json!({"repo":dir,"source":"leaf","target":"root","relations":["imports"]}),
    );
    assert_eq!(filtered["found"], false);
    assert_eq!(filtered["summary"], "No path: 'leaf' ↛ 'root'.");
    let stopword = exchange(
        "csegraph_path",
        serde_json::json!({"repo":dir,"source":"a","target":"the"}),
    );
    assert_eq!(stopword["summary"], "a → the (1 hops)");
    let extracted = exchange(
        "csegraph_graph",
        serde_json::json!({"repo":dir,"node":"execute","confidence_tiers":["EXTRACTED"]}),
    );
    assert!(extracted.get("edges").is_none());
    let inferred = exchange(
        "csegraph_graph",
        serde_json::json!({"repo":dir,"node":"execute","confidence_tiers":["INFERRED"]}),
    );
    assert_eq!(inferred["edges"][0]["confidence_tier"], "INFERRED");
    assert_eq!(inferred["edges"][0]["confidence"], serde_json::Value::Null);
    assert!(inferred["nodes"]
        .as_array()
        .unwrap()
        .iter()
        .any(|node| node["name"] == "Service.execute"));
    let inferred = exchange(
        "csegraph_path",
        serde_json::json!({"repo":dir,"source":"leaf","target":"root","confidence_tiers":["INFERRED"]}),
    );
    assert_eq!(inferred["found"], false);
    std::fs::write(
        dir.join("main.py"),
        "def leaf(): pass\ndef middle(): pass\ndef root(): pass\n",
    )
    .unwrap();
    let refreshed = exchange(
        "csegraph_graph",
        serde_json::json!({"repo":dir,"node":"root","relations":["calls"]}),
    );
    assert!(refreshed.get("edges").is_none());
    drop(exchange);
    drop(input);
    assert!(server.wait().unwrap().success());
}

struct Cleanup(std::path::PathBuf);
impl Drop for Cleanup {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[test]
fn refresh_accepts_task_and_whole_response_budget_and_minimal_uses_intent() {
    let dir = std::env::temp_dir().join(format!("csegraph-mcp-refresh-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    std::fs::write(dir.join("main.py"), "def hello():\n    return 1\n").unwrap();
    let mut server = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .arg("serve")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = server.stdin.take().unwrap();
    let mut output = BufReader::new(server.stdout.take().unwrap());
    let mut exchange = |name: &str, arguments: serde_json::Value| {
        writeln!(input, "{}", serde_json::json!({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":arguments}})).unwrap();
        let mut line = String::new();
        output.read_line(&mut line).unwrap();
        let response: serde_json::Value = serde_json::from_str(&line).unwrap();
        assert_ne!(response["result"]["isError"], true, "{response}");
        let text = response["result"]["content"][0]["text"]
            .as_str()
            .unwrap()
            .to_owned();
        let value = serde_json::from_str::<serde_json::Value>(&text).unwrap();
        (value, text)
    };
    exchange("csegraph_index", serde_json::json!({"repo":dir}));
    let (minimal, _) = exchange(
        "csegraph_minimal",
        serde_json::json!({"repo":dir,"task":"Review the changes"}),
    );
    assert_eq!(minimal["next"]["tool"], "csegraph_refresh");
    assert!(minimal["summary"].as_str().unwrap().contains("files"));
    std::fs::write(dir.join("main.py"), "def hello():\n    return 2\n").unwrap();
    let (refresh, text) = exchange(
        "csegraph_refresh",
        serde_json::json!({"repo":dir,"task":"Inspect hello","token_budget":256}),
    );
    assert_eq!(refresh["changed_files"], serde_json::json!(["main.py"]));
    assert_eq!(refresh["graph_complete"], false);
    assert!(
        tiktoken_rs::o200k_base_singleton()
            .encode_ordinary(&text)
            .len()
            <= 256
    );
    std::fs::write(dir.join("main.py"), "def hello():\n    return 3\n").unwrap();
    let (refresh, _) = exchange(
        "csegraph_refresh",
        serde_json::json!({"repo":dir,"task":"Inspect hello","token_budget":2000}),
    );
    assert!(refresh["file_context"].to_string().contains("return 3"));
    std::fs::write(dir.join("main.py"), "def hello():\n    return 4\n").unwrap();
    let long_task = (0..130)
        .map(|i| format!("identifier{i}"))
        .collect::<Vec<_>>()
        .join(" ");
    let (refresh, _) = exchange(
        "csegraph_refresh",
        serde_json::json!({"repo":dir,"task":long_task,"token_budget":2000}),
    );
    assert_eq!(refresh["changed_files"], serde_json::json!(["main.py"]));
    assert!(refresh["warnings"]
        .to_string()
        .contains("task context unavailable"));
    for index in 0..12 {
        std::fs::write(
            dir.join(format!("{}_file_{index}.py", "long_path_".repeat(8))),
            "value = 1\n",
        )
        .unwrap();
    }
    let (refresh, text) = exchange(
        "csegraph_refresh",
        serde_json::json!({"repo":dir,"token_budget":256}),
    );
    assert!(refresh["omitted"].is_object());
    assert!(
        tiktoken_rs::o200k_base_singleton()
            .encode_ordinary(&text)
            .len()
            <= 256
    );
    drop(exchange);
    drop(input);
    assert!(server.wait().unwrap().success());
}

#[test]
fn mcp_initializes_and_advertises_native_tools() {
    let mut server = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .arg("serve")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = server.stdin.take().unwrap();
    let mut output = BufReader::new(server.stdout.take().unwrap());
    writeln!(input, "{{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{{}},\"clientInfo\":{{\"name\":\"test\",\"version\":\"1\"}}}}}}").unwrap();
    let mut line = String::new();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    assert_eq!(response["result"]["protocolVersion"], "2025-06-18");
    writeln!(input, "{{\"jsonrpc\":\"2.0\",\"id\":5,\"method\":\"initialize\",\"params\":{{\"protocolVersion\":\"2024-11-05\",\"capabilities\":{{}},\"clientInfo\":{{\"name\":\"test\",\"version\":\"1\"}}}}}}").unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    assert_eq!(response["result"]["protocolVersion"], "2024-11-05");
    writeln!(
        input,
        "{{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}}"
    )
    .unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    let tools = response["result"]["tools"].as_array().unwrap();
    let mut names: Vec<_> = tools
        .iter()
        .map(|tool| tool["name"].as_str().unwrap())
        .collect();
    names.sort();
    assert_eq!(
        names,
        vec![
            "csegraph_context",
            "csegraph_graph",
            "csegraph_index",
            "csegraph_minimal",
            "csegraph_path",
            "csegraph_refresh"
        ]
    );
    let dir = std::env::temp_dir().join(format!("csegraph-native-mcp-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    assert!(Command::new("git")
        .arg("init")
        .arg("-q")
        .arg(&dir)
        .status()
        .unwrap()
        .success());
    std::fs::write(dir.join("main.py"), "def hello():\n    return 7\n").unwrap();
    let request = serde_json::json!({"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"csegraph_native_index","arguments":{"repo":dir}}});
    writeln!(input, "{request}").unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    assert_ne!(response["result"]["isError"], true);
    let request = serde_json::json!({"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"csegraph_native_context","arguments":{"repo":dir,"symbol":"hello"}}});
    writeln!(input, "{request}").unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    assert!(response["result"]["content"][0]["text"]
        .as_str()
        .unwrap()
        .contains("return 7"));
    let request = serde_json::json!({"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"csegraph_native_context","arguments":{"repo":dir,"symbol":"hello","token_budget":256,"source_mode":"never"}}});
    writeln!(input, "{request}").unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    let result: serde_json::Value =
        serde_json::from_str(response["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(result["token_budget"], 256);
    assert!(!result.to_string().contains("return 7"));
    let request = serde_json::json!({"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"csegraph_native_context","arguments":{"repo":dir,"task":"Explain hello"}}});
    writeln!(input, "{request}").unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    let result: serde_json::Value =
        serde_json::from_str(response["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(result["target"]["name"], "hello");
    std::fs::write(
        dir.join("main.py"),
        "def helper(): pass\ndef entry(): return helper()\n",
    )
    .unwrap();
    let refresh = serde_json::json!({"jsonrpc":"2.0","id":9,"method":"tools/call","params":{"name":"csegraph_refresh","arguments":{"repo":dir}}});
    writeln!(input, "{refresh}").unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let refreshed: serde_json::Value = serde_json::from_str(&line).unwrap();
    assert_ne!(refreshed["result"]["isError"], true);
    let request = serde_json::json!({"jsonrpc":"2.0","id":10,"method":"tools/call","params":{"name":"csegraph_path","arguments":{"repo":dir,"source":"entry","target":"helper"}}});
    writeln!(input, "{request}").unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    let result: serde_json::Value =
        serde_json::from_str(response["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(result["nodes"][0]["name"], "entry");
    assert_eq!(result["nodes"][1]["name"], "helper");
    assert_eq!(result["graph_complete"], false);
    let request = serde_json::json!({"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"csegraph_context","arguments":{"repo":dir,"task":"Explain entry","target":"entry","contract":"file"}}});
    writeln!(input, "{request}").unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    let result: serde_json::Value =
        serde_json::from_str(response["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(result["target"]["name"], "entry");
    assert_eq!(result["schema_version"], "csegraph-context-v6");
    drop(input);
    assert!(server.wait().unwrap().success());
}

#[test]
fn bound_server_uses_selected_repo_and_rejects_another_repo() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-bound-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    std::fs::write(dir.join("main.py"), "def hello(): pass\n").unwrap();
    let mut server = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .args(["serve", "--repo", dir.to_str().unwrap()])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = server.stdin.take().unwrap();
    let mut output = BufReader::new(server.stdout.take().unwrap());
    writeln!(input, "{{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{{\"name\":\"csegraph_index\",\"arguments\":{{}}}}}}").unwrap();
    let mut line = String::new();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    assert_ne!(response["result"]["isError"], true);
    let request = serde_json::json!({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"csegraph_index","arguments":{"repo":dir.parent().unwrap()}}});
    writeln!(input, "{request}").unwrap();
    line.clear();
    output.read_line(&mut line).unwrap();
    let response: serde_json::Value = serde_json::from_str(&line).unwrap();
    assert_eq!(response["result"]["isError"], true);
    drop(input);
    assert!(server.wait().unwrap().success());
}
