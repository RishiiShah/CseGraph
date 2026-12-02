use std::fs;
use std::process::Command;

struct Cleanup(std::path::PathBuf);
impl Drop for Cleanup {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn standalone_cli_indexes_and_reads_a_git_repository() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-cli-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    assert!(Command::new("git")
        .arg("init")
        .arg("-q")
        .arg(&dir)
        .status()
        .unwrap()
        .success());
    fs::write(dir.join("example.py"), "def hello():\n    return 42\n").unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let index = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args(["index", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        index.status.success(),
        "{}",
        String::from_utf8_lossy(&index.stderr)
    );
    let context = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args(["context", "hello", "--repo", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        context.status.success(),
        "{}",
        String::from_utf8_lossy(&context.stderr)
    );
    assert!(String::from_utf8(context.stdout)
        .unwrap()
        .contains("return 42"));
    fs::write(dir.join("example.py"), "def hello():\n    return 43\n").unwrap();
    let refresh = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args(["refresh", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        refresh.status.success(),
        "{}",
        String::from_utf8_lossy(&refresh.stderr)
    );
    let context = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args(["context", "hello", "--repo", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(String::from_utf8(context.stdout)
        .unwrap()
        .contains("return 43"));
    let json_context = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args([
            "context",
            "Explain hello",
            "--repo",
            dir.to_str().unwrap(),
            "--target",
            "hello",
            "--token-budget",
            "256",
            "--source-mode",
            "never",
            "--contract",
            "file",
        ])
        .output()
        .unwrap();
    assert!(
        json_context.status.success(),
        "{}",
        String::from_utf8_lossy(&json_context.stderr)
    );
    let payload: serde_json::Value = serde_json::from_slice(&json_context.stdout).unwrap();
    assert_eq!(payload["schema_version"], "csegraph-context-v6");
    assert_eq!(payload["token_budget"], 256);
    assert!(!payload.to_string().contains("return 43"));
    let status = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args(["status", dir.to_str().unwrap(), "--json"])
        .output()
        .unwrap();
    assert!(
        status.status.success(),
        "{}",
        String::from_utf8_lossy(&status.stderr)
    );
    let payload: serde_json::Value = serde_json::from_slice(&status.stdout).unwrap();
    assert_eq!(payload["files_indexed"], 1);
    assert_eq!(payload["fresh"], true);
    let index = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args(["index", dir.to_str().unwrap(), "--json"])
        .output()
        .unwrap();
    assert!(
        index.status.success(),
        "{}",
        String::from_utf8_lossy(&index.stderr)
    );
    assert_eq!(
        serde_json::from_slice::<serde_json::Value>(&index.stdout).unwrap()["files_indexed"],
        1
    );
    fs::write(dir.join("helper.py"), "def helper(): pass\n").unwrap();
    fs::write(
        dir.join("example.py"),
        "from helper import helper\ndef hello():\n    return 43\n",
    )
    .unwrap();
    let refresh = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args(["refresh", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(refresh.status.success());
    let graph = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args(["graph", "example.py", "--repo", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        graph.status.success(),
        "{}",
        String::from_utf8_lossy(&graph.stderr)
    );
    assert!(String::from_utf8(graph.stdout)
        .unwrap()
        .contains("helper.py"));
    let path = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args([
            "path",
            "example.py",
            "helper.py",
            "--repo",
            dir.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(
        path.status.success(),
        "{}",
        String::from_utf8_lossy(&path.stderr)
    );
    assert!(String::from_utf8(path.stdout)
        .unwrap()
        .contains("helper.py"));
    let cases: &[&[&str]] = &[
        &["index", "--json", dir.to_str().unwrap()],
        &["status", dir.to_str().unwrap()],
        &["status", "--json", dir.to_str().unwrap()],
        &["graph", "--repo", dir.to_str().unwrap(), "example.py"],
        &[
            "path",
            "--repo",
            dir.to_str().unwrap(),
            "example.py",
            "helper.py",
        ],
        &[
            "context",
            "--repo",
            dir.to_str().unwrap(),
            "--target",
            "hello",
            "Explain hello",
        ],
    ];
    for args in cases {
        let result = Command::new(binary)
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .args(*args)
            .output()
            .unwrap();
        assert!(
            result.status.success(),
            "{args:?}: {}",
            String::from_utf8_lossy(&result.stderr)
        );
    }
    fs::write(
        dir.join("example.py"),
        "def helper_local():\n    pass\ndef entry():\n    return helper_local()\n",
    )
    .unwrap();
    let refreshed = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args(["refresh", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(refreshed.status.success());
    let result = Command::new(binary)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .args([
            "path",
            "entry",
            "helper_local",
            "--repo",
            dir.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let path: serde_json::Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(path["nodes"][0]["name"], "entry");
    assert_eq!(path["nodes"][1]["name"], "helper_local");
    for args in [
        vec!["status", "--unknown", dir.to_str().unwrap()],
        vec!["status", "--repo"],
        vec!["index", "--json=bad", dir.to_str().unwrap()],
    ] {
        let result = Command::new(binary)
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .args(args)
            .output()
            .unwrap();
        assert!(!result.status.success());
    }
}

#[test]
fn standalone_cli_indexes_non_git_directory_without_git_or_python() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-plain-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(dir.join("example.py"), "def hello(): pass\n").unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .env_clear()
        .env("PATH", "")
        .args(["index", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
}

#[test]
fn index_reports_syntax_errors_without_failing() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-broken-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(dir.join("good.py"), "def good(): pass\n").unwrap();
    fs::write(dir.join("bad.py"), "def broken(:\n").unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let result = Command::new(binary)
        .env_clear()
        .env("PATH", "")
        .args(["index", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(result.status.success());
    assert!(String::from_utf8(result.stdout)
        .unwrap()
        .contains("1 parse error"));
    let result = Command::new(binary)
        .env_clear()
        .env("PATH", "")
        .args(["status", dir.to_str().unwrap(), "--json"])
        .output()
        .unwrap();
    assert_eq!(
        serde_json::from_slice::<serde_json::Value>(&result.stdout).unwrap()["parse_errors"],
        1
    );
}

#[test]
fn help_and_verbose_work_for_native_commands() {
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    for command in [
        "index", "refresh", "status", "context", "graph", "path", "serve",
    ] {
        let result = Command::new(binary)
            .args([command, "--help"])
            .output()
            .unwrap();
        assert!(
            result.status.success(),
            "{command}: {}",
            String::from_utf8_lossy(&result.stderr)
        );
        assert!(
            String::from_utf8_lossy(&result.stdout).contains(&format!("usage: csegraph {command}"))
        );
    }
    let result = Command::new(binary)
        .args(["-v", "--version"])
        .output()
        .unwrap();
    assert!(result.status.success());
}

#[test]
fn index_and_status_have_human_readable_summaries() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-summary-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(dir.join("example.py"), "def hello(): pass\n").unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let index = Command::new(binary)
        .args(["index", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(index.status.success());
    let text = String::from_utf8(index.stdout).unwrap();
    assert!(text.contains("Index: 1 files, 1 symbols"), "{text}");
    let status = Command::new(binary)
        .args(["status", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(status.status.success());
    let text = String::from_utf8(status.stdout).unwrap();
    assert!(text.contains("Status: 1 files"), "{text}");
    assert!(text.contains("Schema:"));
}

#[test]
fn context_can_render_markdown() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-markdown-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(dir.join("example.py"), "def hello():\n    return 42\n").unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .args([
            "context",
            "hello",
            "--repo",
            dir.to_str().unwrap(),
            "--format",
            "markdown",
        ])
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let output = String::from_utf8(result.stdout).unwrap();
    assert!(output.contains("# csegraph context"));
    assert!(output.contains("example.py"));
    assert!(output.contains("return 42"));
    assert!(output.contains("Graph complete: false"));
}

#[test]
fn symbol_context_returns_target_slice_not_whole_file() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-slice-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(
        dir.join("example.py"),
        "def hello():\n    return 42\n\n\ndef other():\n    return 7\n",
    )
    .unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .args(["context", "hello", "--repo", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(result.status.success());
    let output = String::from_utf8(result.stdout).unwrap();
    let value: serde_json::Value = serde_json::from_str(&output).unwrap();
    assert!(value["slices"][0]["code"]
        .as_str()
        .unwrap()
        .contains("return 42"));
    assert!(!output.contains("def other"));
    assert!(value.get("files").is_none());
}

#[test]
fn task_identifier_prefers_exact_case_match() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-case-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(dir.join("upper.py"), "class Version:\n    pass\n").unwrap();
    fs::write(dir.join("lower.py"), "def version():\n    return 1\n").unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .args(["context", "Version", "--repo", dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(result.status.success());
    let value: serde_json::Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_ne!(value["status"], "ambiguous");
    assert_eq!(value["target"]["path"], "upper.py");
}

#[test]
fn overload_stubs_do_not_make_symbol_ambiguous() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-overload-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(
        dir.join("typed.py"),
        "from typing import overload\n\n@overload\ndef conv(value: None) -> None: ...\n@overload\ndef conv(value: int) -> int: ...\ndef conv(value):\n    return value\n",
    )
    .unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .args([
            "context",
            "conv",
            "--repo",
            dir.to_str().unwrap(),
            "--target",
            "conv",
            "--contract",
            "symbol",
        ])
        .output()
        .unwrap();
    assert!(result.status.success());
    let value: serde_json::Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_ne!(value["status"], "ambiguous");
    assert_eq!(value["target"]["lines"], serde_json::json!([7, 8]));
}

#[test]
fn install_and_doctor_preserve_existing_mcp_config() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-setup-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(
        dir.join(".mcp.json"),
        r#"{"mcpServers":{"other":{"command":"other"}},"setting":42}"#,
    )
    .unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let run = |args: &[&str]| Command::new(binary).args(args).output().unwrap();
    let path = dir.to_str().unwrap();
    let dry = run(&[
        "install",
        path,
        "--platform",
        "claude-code",
        "--dry-run",
        "--no-verify",
        "--json",
    ]);
    assert!(
        dry.status.success(),
        "{}",
        String::from_utf8_lossy(&dry.stderr)
    );
    assert!(!fs::read_to_string(dir.join(".mcp.json"))
        .unwrap()
        .contains("csegraph"));
    let install = run(&[
        "install",
        path,
        "--platform",
        "claude-code",
        "--no-verify",
        "--json",
    ]);
    assert!(
        install.status.success(),
        "{}",
        String::from_utf8_lossy(&install.stderr)
    );
    let config: serde_json::Value =
        serde_json::from_slice(&fs::read(dir.join(".mcp.json")).unwrap()).unwrap();
    assert_eq!(config["setting"], 42);
    assert_eq!(config["mcpServers"]["other"]["command"], "other");
    assert_eq!(
        config["mcpServers"]["csegraph"]["args"],
        serde_json::json!(["serve", "--repo", fs::canonicalize(&dir).unwrap()])
    );
    let doctor = run(&[
        "doctor",
        path,
        "--platform",
        "claude-code",
        "--no-verify",
        "--json",
    ]);
    assert!(
        doctor.status.success(),
        "{}",
        String::from_utf8_lossy(&doctor.stderr)
    );
    let result: serde_json::Value = serde_json::from_slice(&doctor.stdout).unwrap();
    assert_eq!(result["config_present"], true);
    assert_eq!(result["protocol_verified"], false);
    fs::write(dir.join(".mcp.json"), "{broken").unwrap();
    let install = run(&["install", path, "--platform", "claude-code", "--no-verify"]);
    assert!(!install.status.success());
    assert_eq!(
        fs::read_to_string(dir.join(".mcp.json")).unwrap(),
        "{broken"
    );
}

#[cfg(unix)]
#[test]
fn install_refuses_symlinked_client_config() {
    use std::os::unix::fs::symlink;
    let dir = std::env::temp_dir().join(format!(
        "csegraph-native-symlink-setup-{}",
        std::process::id()
    ));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(dir.join("original.json"), "{}\n").unwrap();
    symlink(dir.join("original.json"), dir.join(".mcp.json")).unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .args([
            "install",
            dir.to_str().unwrap(),
            "--platform",
            "claude-code",
            "--no-verify",
        ])
        .output()
        .unwrap();
    assert!(!output.status.success());
    assert_eq!(
        fs::read_to_string(dir.join("original.json")).unwrap(),
        "{}\n"
    );
}

#[test]
fn codex_install_preserves_toml_and_rejects_invalid_config() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-codex-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::create_dir(dir.join(".codex")).unwrap();
    let config = dir.join(".codex/config.toml");
    let original = "model = \"example\" # keep\n\n[mcp_servers.other]\ncommand = \"other\"\n\n[mcp_servers.csegraph]\ncommand = \"old\"\nargs = []\n";
    fs::write(&config, original).unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let run = |args: &[&str]| Command::new(binary).args(args).output().unwrap();
    let path = dir.to_str().unwrap();
    let dry = run(&[
        "install",
        path,
        "--platform",
        "codex",
        "--dry-run",
        "--no-verify",
    ]);
    assert!(
        dry.status.success(),
        "{}",
        String::from_utf8_lossy(&dry.stderr)
    );
    assert_eq!(fs::read_to_string(&config).unwrap(), original);
    let install = run(&["install", path, "--platform", "codex", "--no-verify"]);
    assert!(
        install.status.success(),
        "{}",
        String::from_utf8_lossy(&install.stderr)
    );
    let text = fs::read_to_string(&config).unwrap();
    assert!(text.contains("model = \"example\" # keep"));
    assert!(text.contains("[mcp_servers.other]\ncommand = \"other\""));
    assert!(!text.contains("command = \"old\""));
    let doctor = run(&[
        "doctor",
        path,
        "--platform",
        "codex",
        "--no-verify",
        "--json",
    ]);
    assert!(
        doctor.status.success(),
        "{}",
        String::from_utf8_lossy(&doctor.stderr)
    );
    let result: serde_json::Value = serde_json::from_slice(&doctor.stdout).unwrap();
    assert_eq!(result["config_present"], true);
    assert_eq!(result["contract_valid"], true);
    assert_eq!(result["protocol_verified"], false);
    fs::write(&config, "not = [valid\n").unwrap();
    let install = run(&["install", path, "--platform", "codex", "--no-verify"]);
    assert!(!install.status.success());
    assert_eq!(fs::read_to_string(&config).unwrap(), "not = [valid\n");
}

#[cfg(unix)]
#[test]
fn doctor_verifies_native_mcp_handshake() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-verify-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let path = dir.to_str().unwrap();
    let install = Command::new(binary)
        .args(["install", path, "--platform", "claude-code", "--json"])
        .output()
        .unwrap();
    assert!(
        install.status.success(),
        "{}",
        String::from_utf8_lossy(&install.stderr)
    );
    let result: serde_json::Value = serde_json::from_slice(&install.stdout).unwrap();
    assert_eq!(result["verification"]["state"], "protocol_verified");
    let doctor = Command::new(binary)
        .args(["doctor", path, "--platform", "claude-code", "--json"])
        .output()
        .unwrap();
    assert!(
        doctor.status.success(),
        "{}",
        String::from_utf8_lossy(&doctor.stderr)
    );
    let result: serde_json::Value = serde_json::from_slice(&doctor.stdout).unwrap();
    assert_eq!(result["protocol_verified"], true);
    assert_eq!(result["verification"]["state"], "protocol_verified");
}

#[cfg(unix)]
#[test]
fn doctor_reports_invalid_or_timed_out_mcp_server() {
    use std::os::unix::fs::PermissionsExt;
    let dir =
        std::env::temp_dir().join(format!("csegraph-native-verify-bad-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    let server = dir.join("fake-server");
    let path = dir.to_str().unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    for (script, state) in [
        ("#!/bin/sh\necho invalid\necho invalid\n", "protocol_error"),
        ("#!/bin/sh\nexec sleep 30\n", "timeout"),
    ] {
        fs::write(&server, script).unwrap();
        fs::set_permissions(&server, fs::Permissions::from_mode(0o755)).unwrap();
        fs::write(dir.join(".mcp.json"), serde_json::json!({"mcpServers":{"csegraph":{"command":server, "args":["serve", "--repo", fs::canonicalize(&dir).unwrap()]}}}).to_string()).unwrap();
        let started = std::time::Instant::now();
        let doctor = Command::new(binary)
            .args(["doctor", path, "--platform", "claude-code", "--json"])
            .output()
            .unwrap();
        assert!(doctor.status.success());
        assert!(started.elapsed() < std::time::Duration::from_secs(5));
        let result: serde_json::Value = serde_json::from_slice(&doctor.stdout).unwrap();
        assert_eq!(result["protocol_verified"], false);
        assert_eq!(result["verification"]["state"], state);
    }
}

#[cfg(unix)]
#[test]
fn timed_out_doctor_terminates_server_descendants() {
    use std::os::unix::fs::PermissionsExt;
    let dir = std::env::temp_dir().join(format!(
        "csegraph-native-verify-tree-{}",
        std::process::id()
    ));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    let server = dir.join("fake-server");
    let sentinel = dir.join("leaked");
    fs::write(
        &server,
        format!(
            "#!/bin/sh\n(sleep 3; echo leaked > '{}') &\nwait\n",
            sentinel.display()
        ),
    )
    .unwrap();
    fs::set_permissions(&server, fs::Permissions::from_mode(0o755)).unwrap();
    fs::write(dir.join(".mcp.json"), serde_json::json!({"mcpServers":{"csegraph":{"command":server, "args":["serve", "--repo", fs::canonicalize(&dir).unwrap()]}}}).to_string()).unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_csegraph-native"))
        .args([
            "doctor",
            dir.to_str().unwrap(),
            "--platform",
            "claude-code",
            "--json",
        ])
        .output()
        .unwrap();
    assert!(result.status.success());
    let value: serde_json::Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(value["verification"]["state"], "timeout");
    std::thread::sleep(std::time::Duration::from_millis(1500));
    assert!(!sentinel.exists(), "server descendant survived timeout");
}

#[test]
fn graph_and_path_share_symbol_queries_and_filters() {
    let dir =
        std::env::temp_dir().join(format!("csegraph-native-cli-graph-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(
        dir.join("example.py"),
        "def helper():\n    pass\ndef entry():\n    helper()\n",
    )
    .unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let repo = dir.to_str().unwrap();
    let graph = Command::new(binary)
        .args([
            "graph",
            "entry",
            "--repo",
            repo,
            "--depth",
            "2",
            "--relations",
            "calls",
            "--confidence-tiers",
            "EXTRACTED",
            "--json",
        ])
        .output()
        .unwrap();
    assert!(
        graph.status.success(),
        "{}",
        String::from_utf8_lossy(&graph.stderr)
    );
    let graph: serde_json::Value = serde_json::from_slice(&graph.stdout).unwrap();
    assert_eq!(graph["schema_version"], "csegraph-graph-v2");
    assert_eq!(graph["depth"], 2);
    assert_eq!(graph["total_edges"], 1);
    assert_eq!(graph["edges"][0]["relation"], "calls");
    let path = Command::new(binary)
        .args([
            "path",
            "entry",
            "helper",
            "--repo",
            repo,
            "--relations",
            "inherits",
            "--json",
        ])
        .output()
        .unwrap();
    assert!(
        path.status.success(),
        "{}",
        String::from_utf8_lossy(&path.stderr)
    );
    let path: serde_json::Value = serde_json::from_slice(&path.stdout).unwrap();
    assert_eq!(path["schema_version"], "csegraph-path-v2");
    assert_eq!(path["found"], false);
    for depth in ["0", "4", "not-a-number"] {
        let output = Command::new(binary)
            .args(["graph", "entry", "--repo", repo, "--depth", depth])
            .output()
            .unwrap();
        assert!(!output.status.success());
    }
    let output = Command::new(binary)
        .args([
            "graph",
            "entry",
            "--repo",
            repo,
            "--confidence-tiers",
            "UNKNOWN",
        ])
        .output()
        .unwrap();
    assert!(!output.status.success());
}

#[test]
fn lifecycle_json_reports_index_and_refresh_details() {
    let dir =
        std::env::temp_dir().join(format!("csegraph-native-lifecycle-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::write(dir.join("example.py"), "def hello():\n    return 42\n").unwrap();
    fs::write(dir.join("broken.ts"), "function broken( {\n").unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let repo = dir.to_str().unwrap();
    let run = |args: &[&str]| Command::new(binary).args(args).output().unwrap();
    let indexed = run(&["index", repo, "--json"]);
    assert!(
        indexed.status.success(),
        "{}",
        String::from_utf8_lossy(&indexed.stderr)
    );
    let value: serde_json::Value = serde_json::from_slice(&indexed.stdout).unwrap();
    assert_eq!(value["files_indexed"], 2);
    assert!(value["changed_files"]
        .as_array()
        .unwrap()
        .contains(&serde_json::json!("example.py")));
    assert!(value["parse_errors"]["broken.ts"].is_string());
    assert!(value["cache_hits"].is_null());
    let status = run(&["status", repo, "--json"]);
    let value: serde_json::Value = serde_json::from_slice(&status.stdout).unwrap();
    assert_eq!(value["total_files"], 2);
    assert_eq!(value["total_nodes"], 3);
    assert_eq!(value["parse_error_count"], 1);
    assert_eq!(
        value["languages"],
        serde_json::json!(["python", "typescript"])
    );
    assert_eq!(value["schema_name"], "csegraph-native-index");
    fs::write(dir.join("example.py"), "def hello():\n    return 43\n").unwrap();
    let refresh = run(&[
        "refresh",
        "--task",
        "Edit hello",
        "--token-budget",
        "1600",
        repo,
        "--json",
    ]);
    assert!(
        refresh.status.success(),
        "{}",
        String::from_utf8_lossy(&refresh.stderr)
    );
    let value: serde_json::Value = serde_json::from_slice(&refresh.stdout).unwrap();
    assert_eq!(value["changed_files"], serde_json::json!(["example.py"]));
    assert_eq!(value["file_context"]["target"]["path"], "example.py");
    assert!(value["cache_hits"].is_null());
    fs::write(dir.join("example.py"), "def hello():\n    return 44\n").unwrap();
    let invalid = run(&["refresh", "--token-budget", "255", repo, "--json"]);
    assert!(!invalid.status.success());
    let status = run(&["status", repo, "--json"]);
    let value: serde_json::Value = serde_json::from_slice(&status.stdout).unwrap();
    assert_eq!(value["fresh"], false);
}

#[test]
fn auto_setup_preflights_and_preserves_existing_clients() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-auto-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::create_dir(dir.join(".cursor")).unwrap();
    fs::write(dir.join(".cursor/mcp.json"), "{invalid").unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let repo = dir.to_str().unwrap();
    let run = |args: &[&str]| Command::new(binary).args(args).output().unwrap();
    let result = run(&["install", repo, "--no-verify", "--json"]);
    assert!(!result.status.success());
    assert!(!dir.join(".codex/config.toml").exists());
    assert!(!dir.join(".mcp.json").exists());
    fs::write(
        dir.join(".cursor/mcp.json"),
        r#"{"mcpServers":{"other":{"command":"other"}}}"#,
    )
    .unwrap();
    let result = run(&["install", repo, "--dry-run", "--no-verify", "--json"]);
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert!(!dir.join(".codex/config.toml").exists());
    let result = run(&["install", repo, "--no-verify", "--json"]);
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let value: serde_json::Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(value["installed"].as_array().unwrap().len(), 7);
    let cursor: serde_json::Value =
        serde_json::from_slice(&fs::read(dir.join(".cursor/mcp.json")).unwrap()).unwrap();
    assert_eq!(cursor["mcpServers"]["other"]["command"], "other");
    let result = run(&["doctor", repo, "--no-verify", "--json"]);
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let value: serde_json::Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(value["configured_count"], 7);
    assert_eq!(value["platforms"].as_array().unwrap().len(), 8);
}

#[test]
fn vscode_setup_preserves_settings_and_tasks() {
    let dir = std::env::temp_dir().join(format!("csegraph-native-vscode-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let _cleanup = Cleanup(dir.clone());
    fs::create_dir(dir.join(".vscode")).unwrap();
    fs::write(dir.join(".vscode/settings.json"), r#"{"editor.tabSize":4}"#).unwrap();
    fs::write(
        dir.join(".vscode/tasks.json"),
        r#"{"version":"2.0.0","tasks":[{"label":"existing"}]}"#,
    )
    .unwrap();
    let binary = env!("CARGO_BIN_EXE_csegraph-native");
    let repo = dir.to_str().unwrap();
    let run = |args: &[&str]| Command::new(binary).args(args).output().unwrap();
    for _ in 0..2 {
        let result = run(&[
            "install",
            repo,
            "--platform",
            "vscode",
            "--no-verify",
            "--json",
        ]);
        assert!(
            result.status.success(),
            "{}",
            String::from_utf8_lossy(&result.stderr)
        );
    }
    let settings: serde_json::Value =
        serde_json::from_slice(&fs::read(dir.join(".vscode/settings.json")).unwrap()).unwrap();
    assert_eq!(settings["editor.tabSize"], 4);
    assert!(settings["csegraph.command"].is_string());
    let tasks: serde_json::Value =
        serde_json::from_slice(&fs::read(dir.join(".vscode/tasks.json")).unwrap()).unwrap();
    assert_eq!(tasks["tasks"].as_array().unwrap().len(), 4);
    let doctor = run(&[
        "doctor",
        repo,
        "--platform",
        "vscode",
        "--no-verify",
        "--json",
    ]);
    let value: serde_json::Value = serde_json::from_slice(&doctor.stdout).unwrap();
    assert_eq!(value["config_present"], true);
}
