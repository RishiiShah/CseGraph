use serde_json::{json, Value};
use std::fs::{self, OpenOptions};
use std::io::{self, ErrorKind, Write};
use std::path::{Path, PathBuf};

fn invalid(message: &str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, message)
}

fn config(platform: &str) -> io::Result<(&'static str, &'static str)> {
    match platform {
        "claude-code" => Ok((".mcp.json", "mcpServers")),
        "cursor" => Ok((".cursor/mcp.json", "mcpServers")),
        "gemini-cli" => Ok((".gemini/settings.json", "mcpServers")),
        "kiro" => Ok((".kiro/settings/mcp.json", "mcpServers")),
        "antigravity-cli" => Ok((".agents/mcp_config.json", "mcpServers")),
        "copilot" => Ok((".vscode/mcp.json", "servers")),
        "codex" => Ok((".codex/config.toml", "mcp_servers")),
        _ => Err(invalid("specify a supported JSON platform: claude-code, cursor, gemini-cli, kiro, antigravity-cli, copilot")),
    }
}

fn config_path(repo: &Path, relative: &str) -> io::Result<PathBuf> {
    let mut path = repo.to_path_buf();
    for part in Path::new(relative).components() {
        path.push(part);
        match fs::symlink_metadata(&path) {
            Ok(metadata) if metadata.file_type().is_symlink() => {
                return Err(invalid("config path contains a symlink"))
            }
            Ok(_) => (),
            Err(error) if error.kind() == ErrorKind::NotFound => (),
            Err(error) => return Err(error),
        }
    }
    Ok(path)
}

fn read_config(path: &Path) -> io::Result<Value> {
    let text = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(json!({})),
        Err(error) => return Err(error),
    };
    if text.trim().is_empty() {
        return Ok(json!({}));
    }
    let value: Value = serde_json::from_str(&text).map_err(io::Error::other)?;
    if !value.is_object() {
        return Err(invalid("MCP config must be a JSON object"));
    }
    Ok(value)
}

fn resolve_command(repo: &Path, command: Option<&str>) -> io::Result<PathBuf> {
    let Some(command) = command else {
        return std::env::current_exe();
    };
    let path = Path::new(command);
    if path.is_absolute() || command.contains(['/', '\\']) {
        let candidate = if path.is_absolute() {
            path.to_path_buf()
        } else {
            repo.join(path)
        };
        return fs::canonicalize(candidate);
    }
    std::env::split_paths(&std::env::var_os("PATH").unwrap_or_default())
        .map(|dir| dir.join(command))
        .find(|path| path.is_file())
        .ok_or_else(|| io::Error::new(ErrorKind::NotFound, "MCP command not found on PATH"))
        .and_then(fs::canonicalize)
}

fn write_config(path: &Path, contents: &[u8]) -> io::Result<()> {
    let parent = path
        .parent()
        .ok_or_else(|| invalid("invalid config path"))?;
    fs::create_dir_all(parent)?;
    let temp = path.with_extension(format!("csegraph-{}.tmp", std::process::id()));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temp)?;
    let result = (|| {
        if let Ok(metadata) = fs::metadata(path) {
            file.set_permissions(metadata.permissions())?;
        }
        file.write_all(contents)?;
        file.sync_all()?;
        fs::rename(&temp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}

fn read_codex(path: &Path) -> io::Result<toml_edit::DocumentMut> {
    let text = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(error) if error.kind() == ErrorKind::NotFound => String::new(),
        Err(error) => return Err(error),
    };
    text.parse().map_err(io::Error::other)
}

fn codex_entry(document: &toml_edit::DocumentMut) -> Option<Value> {
    let entry = document.get("mcp_servers")?.get("csegraph")?;
    let command = entry.get("command")?.as_str()?;
    let args = entry
        .get("args")?
        .as_array()?
        .iter()
        .map(|arg| arg.as_str().map(str::to_owned))
        .collect::<Option<Vec<_>>>()?;
    Some(json!({"command":command,"args":args}))
}

fn update_codex(
    document: &mut toml_edit::DocumentMut,
    command: &Path,
    repo: &str,
) -> io::Result<()> {
    let servers = document
        .as_table_mut()
        .entry("mcp_servers")
        .or_insert(toml_edit::Item::Table(toml_edit::Table::new()))
        .as_table_like_mut()
        .ok_or_else(|| invalid("mcp_servers must be a TOML table"))?;
    if !servers.contains_key("csegraph") {
        servers.insert("csegraph", toml_edit::Item::Table(toml_edit::Table::new()));
    }
    let entry = servers
        .get_mut("csegraph")
        .and_then(toml_edit::Item::as_table_like_mut)
        .ok_or_else(|| invalid("mcp_servers.csegraph must be a TOML table"))?;
    let command = command
        .to_str()
        .ok_or_else(|| invalid("command path is not UTF-8"))?;
    let args: toml_edit::Array = ["serve", "--repo", repo].into_iter().collect();
    entry.insert("command", toml_edit::value(command));
    entry.insert("args", toml_edit::value(args));
    Ok(())
}

#[cfg(unix)]
fn verify(entry: &Value, repo: &Path) -> Value {
    use std::io::{BufRead, BufReader, Read};
    use std::os::unix::process::CommandExt;
    use std::process::{Command, Stdio};
    use std::sync::mpsc;
    use std::time::Duration;

    let Some(command) = entry.get("command").and_then(Value::as_str) else {
        return json!({"state":"protocol_error", "error":"missing command"});
    };
    let Some(args) = entry
        .get("args")
        .and_then(Value::as_array)
        .and_then(|args| args.iter().map(Value::as_str).collect::<Option<Vec<_>>>())
    else {
        return json!({"state":"protocol_error", "error":"invalid arguments"});
    };
    let mut child = match Command::new(command)
        .args(args)
        .current_dir(repo)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .process_group(0)
        .spawn()
    {
        Ok(child) => child,
        Err(error) => return json!({"state":"launcher_error", "error":error.to_string()}),
    };
    let pid = child.id() as libc::pid_t;
    let mut stdin = child.stdin.take().unwrap();
    let stdout = child.stdout.take().unwrap();
    let (sender, receiver) = mpsc::channel();
    std::thread::spawn(move || {
        let lines = (|| -> io::Result<Vec<String>> {
            stdin.write_all(b"{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{},\"clientInfo\":{\"name\":\"csegraph-doctor\",\"version\":\"1\"}}}\n")?;
            let mut reader = BufReader::new(stdout.take(1024 * 1024));
            let mut first = String::new();
            reader.read_line(&mut first)?;
            stdin.write_all(b"{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}\n{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\",\"params\":{}}\n")?;
            let mut second = String::new();
            reader.read_line(&mut second)?;
            Ok(vec![first, second])
        })();
        let _ = sender.send(lines);
    });
    let result = match receiver.recv_timeout(Duration::from_secs(2)) {
        Err(mpsc::RecvTimeoutError::Timeout) => {
            json!({"state":"timeout", "error":"MCP handshake timed out"})
        }
        Err(_) | Ok(Err(_)) => {
            json!({"state":"protocol_error", "error":"failed to read MCP responses"})
        }
        Ok(Ok(lines)) => {
            let parsed = lines
                .iter()
                .map(|line| serde_json::from_str::<Value>(line))
                .collect::<Result<Vec<_>, _>>();
            match parsed {
                Ok(messages)
                    if messages.len() == 2
                        && messages[0]["jsonrpc"] == "2.0"
                        && messages[0]["id"] == 1
                        && matches!(
                            messages[0]["result"]["protocolVersion"].as_str(),
                            Some("2024-11-05" | "2025-03-26" | "2025-06-18")
                        )
                        && messages[1]["jsonrpc"] == "2.0"
                        && messages[1]["id"] == 2
                        && [
                            "csegraph_index",
                            "csegraph_refresh",
                            "csegraph_minimal",
                            "csegraph_context",
                            "csegraph_graph",
                            "csegraph_path",
                        ]
                        .iter()
                        .all(|expected| {
                            messages[1]["result"]["tools"]
                                .as_array()
                                .is_some_and(|tools| {
                                    tools
                                        .iter()
                                        .any(|tool| tool["name"].as_str() == Some(expected))
                                })
                        }) =>
                {
                    json!({"state":"protocol_verified"})
                }
                _ => {
                    json!({"state":"protocol_error", "error":"invalid MCP handshake or missing tools"})
                }
            }
        }
    };
    // The dedicated process group lets timeout and successful probes clean up descendants.
    unsafe {
        libc::kill(-pid, libc::SIGKILL);
    }
    let _ = child.kill();
    let _ = child.wait();
    result
}

#[cfg(not(unix))]
fn verify(_entry: &Value, _repo: &Path) -> Value {
    // shortcut: Windows process-tree containment is unavailable, add a job object before verification.
    json!({"state":"not_verified", "reason":"process containment unavailable on this platform"})
}

fn vscode(
    command: &str,
    repo: &Path,
    dry_run: bool,
    json_output: bool,
    executable: Option<&str>,
) -> io::Result<String> {
    let paths = [
        ".vscode/settings.json",
        ".vscode/tasks.json",
        ".vscode/extensions.json",
    ]
    .map(|path| config_path(repo, path))
    .into_iter()
    .collect::<io::Result<Vec<_>>>()?;
    if command == "doctor" {
        let present = paths[0].is_file();
        let value = json!({"command":"doctor","platform":"vscode","repo_root":repo,"config_present":present,"protocol_verified":false});
        return if json_output {
            serde_json::to_string_pretty(&value).map_err(io::Error::other)
        } else {
            Ok(format!(
                "VS Code: {}\n",
                if present { "configured" } else { "missing" }
            ))
        };
    }
    let executable = resolve_command(repo, executable)?;
    let mut settings = read_config(&paths[0])?;
    let mut tasks = read_config(&paths[1])?;
    let mut extensions = read_config(&paths[2])?;
    settings["csegraph.command"] = json!(executable);
    settings["csegraph.autoRefresh"] = json!(true);
    settings["csegraph.statusBar"] = json!(true);
    let task_object = tasks.as_object_mut().unwrap();
    task_object.entry("version").or_insert(json!("2.0.0"));
    let task_list = task_object
        .entry("tasks")
        .or_insert(json!([]))
        .as_array_mut()
        .ok_or_else(|| invalid("VS Code tasks must be an array"))?;
    for (label, subcommand) in [
        ("csegraph: Build Index", "index"),
        ("csegraph: Refresh", "refresh"),
        ("csegraph: Status", "status"),
    ] {
        if !task_list.iter().any(|item| item["label"] == label) {
            let mut task = json!({"label":label,"type":"process","command":executable,"args":[subcommand],"problemMatcher":[]});
            if subcommand == "index" {
                task["group"] = json!("build");
            }
            task_list.push(task);
        }
    }
    let recommendations = extensions
        .as_object_mut()
        .unwrap()
        .entry("recommendations")
        .or_insert(json!([]))
        .as_array_mut()
        .ok_or_else(|| invalid("VS Code recommendations must be an array"))?;
    if !recommendations
        .iter()
        .any(|item| item == "rishiishah.csegraph-vscode")
    {
        recommendations.push(json!("rishiishah.csegraph-vscode"));
    }
    let mut installed = Vec::new();
    for (path, value) in paths.iter().zip([settings, tasks, extensions]) {
        let action = if path.exists() { "updated" } else { "created" };
        if !dry_run {
            let mut content = serde_json::to_vec_pretty(&value).map_err(io::Error::other)?;
            content.push(b'\n');
            write_config(path, &content)?;
        }
        installed.push(json!({"platform":"vscode","path":path,"scope":"project","action":action,"dry_run":dry_run}));
    }
    let value = json!({"command":"install","repo_root":repo,"dry_run":dry_run,"installed":installed,"skipped":[]});
    if json_output {
        serde_json::to_string_pretty(&value).map_err(io::Error::other)
    } else {
        Ok("VS Code configured\n".into())
    }
}

pub(crate) fn run(command: &str, args: &[String]) -> io::Result<String> {
    let mut filtered = Vec::new();
    let mut dry_run = false;
    let mut no_verify = false;
    let mut positional_only = false;
    for arg in args {
        if arg == "--" {
            positional_only = true;
        }
        if positional_only {
            filtered.push(arg.clone());
            continue;
        }
        match arg.as_str() {
            "--dry-run" if command == "install" => dry_run = true,
            "--no-verify" => no_verify = true,
            "--no-gitignore" if command == "install" => (),
            _ => filtered.push(arg.clone()),
        }
    }
    let args = super::parse_args(&filtered, &["--repo", "--platform", "--command"], true)?;
    if args.positional.len() > 1 {
        return Err(invalid("at most one repository is allowed"));
    }
    let repo = fs::canonicalize(
        args.options
            .get("--repo")
            .copied()
            .or_else(|| args.positional.first().copied())
            .unwrap_or("."),
    )?;
    if !repo.is_dir() {
        return Err(invalid("repository must be a directory"));
    }
    let platform = args.options.get("--platform").copied().unwrap_or("auto");
    if platform == "auto" {
        let platforms = [
            "codex",
            "claude-code",
            "cursor",
            "gemini-cli",
            "kiro",
            "antigravity-cli",
            "copilot",
        ];
        let execute = |platform: &str, trial: bool| -> io::Result<Value> {
            let mut nested = vec![
                repo.to_string_lossy().into_owned(),
                "--platform".into(),
                platform.into(),
                "--json".into(),
            ];
            if no_verify {
                nested.push("--no-verify".into());
            }
            if trial && command == "install" {
                nested.push("--dry-run".into());
            }
            if let Some(value) = args.options.get("--command") {
                nested.extend(["--command".into(), (*value).into()]);
            }
            serde_json::from_str(&run(command, &nested)?).map_err(io::Error::other)
        };
        if command == "install" {
            for platform in platforms {
                execute(platform, true)?;
            }
            let mut installed = Vec::new();
            for platform in platforms {
                let value = execute(platform, dry_run)?;
                installed.extend(value["installed"].as_array().into_iter().flatten().cloned());
            }
            let value = json!({"command":"install","repo_root":repo,"dry_run":dry_run,"installed":installed,"skipped":[],"next_steps":["Enable the csegraph server in the client and verify its tools."]});
            return if args.json {
                serde_json::to_string_pretty(&value).map_err(io::Error::other)
            } else {
                Ok(format!("MCP install: {} configured\n", installed.len()))
            };
        }
        let mut reports = Vec::new();
        for platform in platforms {
            reports.push(execute(platform, false)?);
        }
        reports.push(execute("vscode", false)?);
        let count = reports
            .iter()
            .filter(|value| value["config_present"] == true)
            .count();
        let value = json!({"command":"doctor","repo_root":repo,"configured_count":count,"platforms":reports});
        return if args.json {
            serde_json::to_string_pretty(&value).map_err(io::Error::other)
        } else {
            Ok(format!("MCP doctor: {count} configured\n"))
        };
    }
    if platform == "vscode" {
        return vscode(
            command,
            &repo,
            dry_run,
            args.json,
            args.options.get("--command").copied(),
        );
    }
    let (relative, section) = config(platform)?;
    let path = config_path(&repo, relative)?;
    let mut codex = if platform == "codex" {
        Some(read_codex(&path)?)
    } else {
        None
    };
    let mut data = if codex.is_some() {
        json!({})
    } else {
        read_config(&path)?
    };
    let existing = codex.as_ref().and_then(codex_entry).or_else(|| {
        data.get(section)
            .and_then(Value::as_object)
            .and_then(|servers| servers.get("csegraph"))
            .cloned()
    });
    let executable = resolve_command(&repo, args.options.get("--command").copied());
    let repo_text = repo
        .to_str()
        .ok_or_else(|| invalid("repository path is not UTF-8"))?;
    if command == "install" {
        let executable = executable?;
        if !executable.is_file() {
            return Err(invalid("MCP command is not a file"));
        }
        let section_value = data
            .as_object_mut()
            .unwrap()
            .entry(section)
            .or_insert_with(|| json!({}));
        let servers = section_value
            .as_object_mut()
            .ok_or_else(|| invalid("MCP servers must be an object"))?;
        let mut entry =
            json!({"type":"stdio", "command":executable, "args":["serve", "--repo", repo_text]});
        if platform == "antigravity-cli" {
            entry["cwd"] = json!(repo_text);
        }
        servers.insert("csegraph".into(), entry.clone());
        let action = if path.exists() { "updated" } else { "created" };
        let content = if let Some(document) = codex.as_mut() {
            update_codex(document, &executable, repo_text)?;
            document.to_string().into_bytes()
        } else {
            let mut content = serde_json::to_vec_pretty(&data).map_err(io::Error::other)?;
            content.push(b'\n');
            content
        };
        if !dry_run {
            write_config(&path, &content)?;
        }
        let verification = if dry_run {
            json!({"state":"not_verified", "reason":"dry_run"})
        } else if no_verify {
            json!({"state":"not_verified", "reason":"disabled"})
        } else {
            verify(&entry, &repo)
        };
        let value = json!({"command":"install", "repo_root":repo, "server_name":"csegraph", "server_command":executable, "server_args":entry["args"], "dry_run":dry_run, "installed":[{"platform":platform,"path":path,"scope":"project","action":action,"dry_run":dry_run}], "skipped":[], "verification":verification, "next_steps":["Enable the csegraph server in the client and verify its tools."]});
        if args.json {
            serde_json::to_string_pretty(&value).map_err(io::Error::other)
        } else {
            Ok("MCP install: 1 configured, 0 skipped\n- Enable the csegraph server in the client and verify its tools.\n".into())
        }
    } else {
        let present = existing.is_some();
        let entry = existing.unwrap_or(Value::Null);
        let valid = entry
            .get("command")
            .and_then(Value::as_str)
            .is_some_and(|value| !value.is_empty())
            && entry
                .get("args")
                .and_then(Value::as_array)
                .is_some_and(|args| {
                    args.len() >= 3
                        && args[0].as_str() == Some("serve")
                        && args[1].as_str() == Some("--repo")
                        && args[2].as_str().is_some_and(|path| {
                            fs::canonicalize(path).ok().as_deref() == Some(repo.as_path())
                        })
                });
        let launcher_present = entry
            .get("command")
            .and_then(Value::as_str)
            .and_then(|value| resolve_command(&repo, Some(value)).ok())
            .is_some_and(|path| path.is_file());
        let verification = if !present {
            json!({"state":"config_missing"})
        } else if !launcher_present {
            json!({"state":"launcher_missing"})
        } else if !valid {
            json!({"state":"contract_invalid"})
        } else if no_verify {
            json!({"state":"not_verified", "reason":"disabled"})
        } else {
            verify(&entry, &repo)
        };
        let verified = verification["state"] == "protocol_verified";
        let state = if !present {
            "config_missing"
        } else if !launcher_present {
            "launcher_missing"
        } else if !valid {
            "contract_invalid"
        } else if verified {
            "protocol_verified"
        } else {
            "configured_unverified"
        };
        let value = json!({"command":"doctor", "repo_root":repo, "platform":platform, "state":state, "config_path":path, "config_present":present, "launcher_present":launcher_present, "contract_valid":valid, "protocol_verified":verified, "server_entry":entry, "verification":verification});
        if args.json {
            serde_json::to_string_pretty(&value).map_err(io::Error::other)
        } else {
            Ok(format!("MCP doctor: {state}\n"))
        }
    }
}
