use serde_json::{json, Value};
use std::env;
use std::io::{self, BufRead, Write};
use std::path::Path;
use std::process::ExitCode;

mod mcp_graph;
mod mcp_lifecycle;
mod setup;

fn main() -> ExitCode {
    let mut args: Vec<String> = env::args().skip(1).collect();
    while args
        .first()
        .is_some_and(|value| value == "-v" || value == "--verbose")
    {
        args.remove(0);
    }
    if let [command, help] = args.as_slice() {
        if matches!(help.as_str(), "--help" | "-h") {
            if let Some(text) = command_help(command) {
                print!("{text}");
                return ExitCode::SUCCESS;
            }
        }
    }
    if args.first().is_some_and(|value| value == "serve") {
        let bound = match args.as_slice() {
            [_] => Ok(None),
            [_, option, repo] if option == "--repo" => std::fs::canonicalize(repo).map(Some),
            _ => Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "usage: csegraph serve [--repo PATH]",
            )),
        };
        return match bound.and_then(|repo| serve(repo.as_deref())) {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => {
                eprintln!("{error}");
                ExitCode::FAILURE
            }
        };
    }
    let result = match args.as_slice() {
        [command, rest @ ..] if matches!(command.as_str(), "index" | "refresh" | "status") => lifecycle_command(command, rest),
        [command, rest @ ..] if matches!(command.as_str(), "graph" | "path") => graph_command(command, rest),
        [command, rest @ ..] if matches!(command.as_str(), "install" | "doctor") => setup::run(command, rest),
        [command] if command == "--help" || command == "-h" => Ok("Native CseGraph: index, refresh, status, context, graph, path, install, doctor, serve\n".into()),
        [command] if command == "--version" || command == "-V" => Ok(format!("csegraph-native {}\n", env!("CARGO_PKG_VERSION"))),
        [command, rest @ ..] if command == "context" => context_command(rest),
        _ => Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "experimental native CLI: index <repo> | refresh <repo> | context <symbol> --repo <repo> | serve",
        )),
    };
    match result {
        Ok(output) => {
            print!("{output}");
            ExitCode::SUCCESS
        }
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}

fn command_help(command: &str) -> Option<String> {
    let usage = match command {
        "index" | "status" => "[REPO] [--repo PATH] [--json]",
        "refresh" => "[REPO] [--repo PATH] [--task TASK] [--token-budget N] [--json]",
        "context" => "TASK [--repo PATH] [--target TARGET] [--token-budget N] [--source-mode auto|always|never] [--contract file|symbol] [--task-kind KIND] [--diagnostic] [--format json|markdown]",
        "graph" => "NODE [--repo PATH] [--depth 1..3] [--relations LIST] [--confidence-tiers LIST] [--json]",
        "path" => "SOURCE TARGET [--repo PATH] [--relations LIST] [--confidence-tiers LIST] [--json]",
        "serve" => "[--repo PATH]",
        "install" => "[REPO] --platform PLATFORM [--command PATH] [--dry-run] [--no-verify] [--json]",
        "doctor" => "[REPO] --platform PLATFORM [--command PATH] [--no-verify] [--json]",
        _ => return None,
    };
    Some(format!("usage: csegraph {command} {usage}\n"))
}

struct CliArgs<'a> {
    positional: Vec<&'a str>,
    options: std::collections::HashMap<&'a str, &'a str>,
    json: bool,
}

fn parse_args<'a>(
    args: &'a [String],
    allowed: &[&str],
    json_allowed: bool,
) -> io::Result<CliArgs<'a>> {
    let mut parsed = CliArgs {
        positional: Vec::new(),
        options: std::collections::HashMap::new(),
        json: false,
    };
    let mut iter = args.iter();
    while let Some(arg) = iter.next() {
        if arg == "--" {
            parsed.positional.extend(iter.map(String::as_str));
            break;
        }
        if arg == "--json" && json_allowed {
            parsed.json = true;
            continue;
        }
        if arg.starts_with('-') {
            let (name, inline) = arg
                .split_once('=')
                .map_or((arg.as_str(), None), |(name, value)| (name, Some(value)));
            if !allowed.contains(&name) {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "unknown option",
                ));
            }
            let value = match inline {
                Some(value) => value,
                None => iter
                    .next()
                    .ok_or_else(|| {
                        io::Error::new(io::ErrorKind::InvalidInput, "option requires a value")
                    })?
                    .as_str(),
            };
            if parsed.options.insert(name, value).is_some() {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "duplicate option",
                ));
            }
        } else {
            parsed.positional.push(arg);
        }
    }
    Ok(parsed)
}

fn lifecycle_command(command: &str, args: &[String]) -> io::Result<String> {
    let allowed: &[&str] = if command == "refresh" {
        &["--repo", "--task", "--token-budget"]
    } else {
        &["--repo"]
    };
    let args = parse_args(args, allowed, true)?;
    if args.positional.len() > 1 {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "at most one repository is allowed",
        ));
    }
    let repo = Path::new(
        args.options
            .get("--repo")
            .copied()
            .or_else(|| args.positional.first().copied())
            .unwrap_or("."),
    );
    if command == "refresh" {
        let budget = args
            .options
            .get("--token-budget")
            .copied()
            .unwrap_or("1600")
            .parse::<usize>()
            .map_err(|_| {
                io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "token budget must be between 256 and 16384",
                )
            })?;
        if !(256..=16384).contains(&budget) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "token budget must be between 256 and 16384",
            ));
        }
        let output = mcp_lifecycle::refresh(repo, args.options.get("--task").copied(), budget)?;
        if args.json {
            return Ok(output);
        }
        let result: Value = serde_json::from_str(&output).map_err(io::Error::other)?;
        let len = |key: &str| result[key].as_array().map_or(0, Vec::len);
        let mut summary = format!(
            "Refresh: {} changed, {} deleted, {} unchanged\n",
            len("changed_files"),
            len("deleted_files"),
            len("unchanged_files")
        );
        if let Some(warnings) = result["warnings"].as_array() {
            for warning in warnings {
                if let Some(warning) = warning.as_str() {
                    summary.push_str(&format!("WARNING: {warning}\n"));
                }
            }
        }
        return Ok(summary);
    }
    if command == "index" {
        csegraph_native::build_index(repo)?;
    }
    if args.json {
        let value = if command == "index" {
            index_result(repo)?
        } else {
            status_report(repo)?
        };
        serde_json::to_string_pretty(&value).map_err(io::Error::other)
    } else if command == "status" {
        let value = csegraph_native::status(repo)?;
        Ok(format!(
            "Status: {} files, {} entities, {} edges\nSchema: {}\nGraph complete: {}\n",
            value["files_indexed"],
            value["symbols_indexed"],
            value["edges_indexed"],
            value["schema_version"],
            value["graph_complete"]
        ))
    } else {
        index_summary(
            repo,
            if command == "index" {
                "Indexed"
            } else {
                "Refreshed"
            },
        )
    }
}

fn native_index(repo: &Path) -> io::Result<rusqlite::Connection> {
    let path = repo.canonicalize()?.join(".csegraph/native-index.db");
    rusqlite::Connection::open_with_flags(path, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(io::Error::other)
}

fn index_result(repo: &Path) -> io::Result<Value> {
    let mut value = status_report(repo)?;
    let connection = native_index(repo)?;
    let mut stmt = connection
        .prepare("SELECT path,error FROM file_errors ORDER BY path")
        .map_err(io::Error::other)?;
    let errors = stmt
        .query_map([], |row| {
            Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
        })
        .map_err(io::Error::other)?
        .collect::<Result<std::collections::BTreeMap<_, _>, _>>()
        .map_err(io::Error::other)?;
    value["parse_errors"] = json!(errors);
    value["changed_files"] = json!(indexed_paths(&connection)?);
    value["unchanged_files"] = json!([]);
    value["deleted_files"] = json!([]);
    value["cache_hits"] = Value::Null;
    value["cache_misses"] = Value::Null;
    value["timings_ms"] = json!({});
    Ok(value)
}

fn indexed_paths(connection: &rusqlite::Connection) -> io::Result<Vec<String>> {
    let mut stmt = connection
        .prepare("SELECT path FROM files ORDER BY path")
        .map_err(io::Error::other)?;
    let rows = stmt
        .query_map([], |row| row.get(0))
        .map_err(io::Error::other)?;
    rows.collect::<Result<Vec<_>, _>>()
        .map_err(io::Error::other)
}

fn status_report(repo: &Path) -> io::Result<Value> {
    let mut status = csegraph_native::status(repo)?;
    let connection = native_index(repo)?;
    let mut languages = std::collections::BTreeSet::new();
    for path in indexed_paths(&connection)? {
        match Path::new(&path)
            .extension()
            .and_then(|value| value.to_str())
        {
            Some("py") => {
                languages.insert("python");
            }
            Some("js" | "jsx" | "mjs" | "cjs") => {
                languages.insert("javascript");
            }
            Some("ts" | "tsx") => {
                languages.insert("typescript");
            }
            _ => (),
        }
    }
    status["total_files"] = status["files_indexed"].clone();
    status["total_nodes"] = json!(
        status["files_indexed"].as_i64().unwrap_or(0)
            + status["symbols_indexed"].as_i64().unwrap_or(0)
    );
    status["total_edges"] = status["edges_indexed"].clone();
    status["parse_error_count"] = status["parse_errors"].clone();
    status["schema_name"] = json!("csegraph-native-index");
    status["languages"] = json!(languages);
    status["warnings"] = json!(["Native graph coverage is incomplete."]);
    Ok(status)
}

fn graph_command(command: &str, args: &[String]) -> io::Result<String> {
    let allowed: &[&str] = if command == "graph" {
        &["--repo", "--depth", "--relations", "--confidence-tiers"]
    } else {
        &["--repo", "--relations", "--confidence-tiers"]
    };
    let args = parse_args(args, allowed, true)?;
    let expected = if command == "graph" { 1 } else { 2 };
    if args.positional.len() != expected {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "wrong number of graph targets",
        ));
    }
    let repo = Path::new(args.options.get("--repo").copied().unwrap_or("."));
    let mut query = serde_json::Map::new();
    for (option, key) in [
        ("--relations", "relations"),
        ("--confidence-tiers", "confidence_tiers"),
    ] {
        if let Some(value) = args.options.get(option) {
            query.insert(
                key.into(),
                json!(value
                    .split(',')
                    .map(str::trim)
                    .filter(|value| !value.is_empty())
                    .collect::<Vec<_>>()),
            );
        }
    }
    let result = if command == "graph" {
        let depth = args
            .options
            .get("--depth")
            .copied()
            .unwrap_or("1")
            .parse::<u64>()
            .map_err(|_| {
                io::Error::new(io::ErrorKind::InvalidInput, "depth must be between 1 and 3")
            })?;
        if !(1..=3).contains(&depth) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "depth must be between 1 and 3",
            ));
        }
        query.insert("node".into(), json!(args.positional[0]));
        query.insert("depth".into(), json!(depth));
        mcp_graph::neighborhood(repo, &query)
    } else {
        query.insert("source".into(), json!(args.positional[0]));
        query.insert("target".into(), json!(args.positional[1]));
        mcp_graph::path(repo, &query)
    }?;
    serde_json::to_string(&result).map_err(io::Error::other)
}

/// Default context contract for CLI and MCP. `symbol` returns only the target slice;
/// `file` returns outlines of every neighbor (about 13x more tokens on the fixture).
const DEFAULT_CONTRACT: &str = "symbol";

fn query_path(repo: &Path, source: &str, target: &str) -> io::Result<Option<Vec<String>>> {
    match csegraph_native::file_path(repo, source, target) {
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            csegraph_native::symbol_path(repo, source, target)
        }
        result => result,
    }
}

fn index_summary(repo: &Path, action: &str) -> io::Result<String> {
    let state = csegraph_native::status(repo)?;
    let errors = state["parse_errors"].as_u64().unwrap_or(0);
    let summary = if action == "Indexed" {
        format!(
            "Index: {} files, {} symbols, {} edges",
            state["files_indexed"], state["symbols_indexed"], state["edges_indexed"]
        )
    } else {
        format!("{action}.")
    };
    Ok(if errors == 0 {
        format!("{summary}\n")
    } else {
        format!("{summary} {errors} parse error(s).\n")
    })
}

fn context_command(args: &[String]) -> io::Result<String> {
    let mut diagnostic = false;
    let mut filtered = Vec::new();
    let mut positional = false;
    for arg in args {
        if arg == "--" {
            positional = true;
        }
        if !positional && arg == "--diagnostic" {
            diagnostic = true;
        } else {
            filtered.push(arg.clone());
        }
    }
    let args = parse_args(
        &filtered,
        &[
            "--repo",
            "--target",
            "--token-budget",
            "--source-mode",
            "--contract",
            "--task-kind",
            "--format",
        ],
        false,
    )?;
    if args.positional.len() != 1 {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "one task is required",
        ));
    }
    let task = args.positional[0];
    let options = args.options;
    let repo = options.get("--repo").copied().unwrap_or(".");
    let target = options.get("--target").copied();
    let contract = options
        .get("--contract")
        .copied()
        .unwrap_or(DEFAULT_CONTRACT);
    if !matches!(contract, "file" | "symbol") {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "invalid contract",
        ));
    }
    let task_kind = options.get("--task-kind").copied().unwrap_or("auto");
    if !matches!(
        task_kind,
        "auto" | "edit" | "understand" | "review" | "test-impact"
    ) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "invalid task kind",
        ));
    }
    let budget = options
        .get("--token-budget")
        .copied()
        .unwrap_or(if contract == "symbol" { "800" } else { "2000" })
        .parse::<usize>()
        .map_err(io::Error::other)?;
    let include = match options.get("--source-mode").copied().unwrap_or("auto") {
        "auto" | "always" => true,
        "never" => false,
        _ => {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "invalid source mode",
            ))
        }
    };
    let format = options.get("--format").copied().unwrap_or("json");
    if !matches!(format, "json" | "markdown") {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "invalid format",
        ));
    }
    let value = if contract == "symbol" {
        csegraph_native::symbol_context(
            Path::new(repo),
            task,
            target,
            budget,
            options.get("--source-mode").copied().unwrap_or("auto"),
            task_kind,
            diagnostic,
        )?
    } else {
        csegraph_native::file_context(Path::new(repo), task, target, budget, include)?
    };
    if format == "markdown" {
        Ok(render_context_markdown(&value))
    } else {
        serde_json::to_string_pretty(&value).map_err(io::Error::other)
    }
}

fn render_context_markdown(value: &Value) -> String {
    let mut output = format!(
        "# csegraph context\n\nStatus: `{}`\n\nTokens (JSON): {} / {}\n\nGraph complete: {}\n\n",
        value["status"].as_str().unwrap_or(""),
        value["tokens"],
        value["token_budget"],
        value["graph_complete"]
    );
    if let Some(slices) = value["slices"].as_array() {
        for slice in slices {
            let code = slice["code"].as_str().unwrap_or("");
            let fence = "~".repeat(
                code.split(|c| c != '~')
                    .map(str::len)
                    .max()
                    .unwrap_or(0)
                    .max(2)
                    + 1,
            );
            output.push_str(&format!(
                "## `{}`\n\n{fence}\n{}\n{fence}\n\n",
                slice["path"].as_str().unwrap_or(""),
                code.trim_end_matches('\n')
            ));
        }
    }
    if let Some(target) = value.get("target") {
        output.push_str(&format!(
            "Target: `{}` in `{}`\n\n",
            target["name"].as_str().unwrap_or(""),
            target["path"].as_str().unwrap_or("")
        ));
        if let Some(code) = target["code"].as_str() {
            let fence = "~".repeat(
                code.split(|c| c != '~')
                    .map(str::len)
                    .max()
                    .unwrap_or(0)
                    .max(2)
                    + 1,
            );
            output.push_str(&format!(
                "{fence}\n{}\n{fence}\n\n",
                code.trim_end_matches('\n')
            ));
        }
    }
    if let Some(files) = value["files"].as_array() {
        for file in files {
            output.push_str(&format!(
                "## `{}`\n\nRole: {}\n\n",
                file["path"].as_str().unwrap_or(""),
                file["role"].as_str().unwrap_or("")
            ));
            if let Some(code) = file["code"].as_str() {
                let fence = "~".repeat(
                    code.split(|c| c != '~')
                        .map(str::len)
                        .max()
                        .unwrap_or(0)
                        .max(2)
                        + 1,
                );
                output.push_str(&format!(
                    "{fence}\n{}\n{fence}\n\n",
                    code.trim_end_matches('\n')
                ));
            }
        }
    }
    if let Some(references) = value["references"]
        .as_array()
        .filter(|items| !items.is_empty())
    {
        output.push_str("## References\n\n");
        for reference in references {
            if let Some(reference) = reference.as_str() {
                output.push_str(&format!("- `{reference}`\n"));
            }
        }
        output.push('\n');
    }
    output
}

fn serve(bound_repo: Option<&Path>) -> io::Result<()> {
    let mut stdout = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        let line = line?;
        let request: Value = match serde_json::from_str(&line) {
            Ok(value) => value,
            Err(_) => {
                writeln!(
                    stdout,
                    "{}",
                    json!({"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}})
                )?;
                stdout.flush()?;
                continue;
            }
        };
        let Some(id) = request.get("id") else {
            continue;
        };
        let response = match request.get("method").and_then(Value::as_str) {
            Some("initialize") => {
                let requested = request
                    .pointer("/params/protocolVersion")
                    .and_then(Value::as_str)
                    .unwrap_or("");
                let version = match requested {
                    "2024-11-05" | "2025-03-26" | "2025-06-18" => requested,
                    _ => "2025-06-18",
                };
                json!({"result":{"protocolVersion":version,"capabilities":{"tools":{}},"serverInfo":{"name":"csegraph-native-experimental","version":env!("CARGO_PKG_VERSION")}}})
            }
            Some("ping") => json!({"result":{}}),
            Some("tools/list") => json!({"result":{"tools":public_tools()}}),
            Some("tools/call") => match call_tool(request.get("params"), bound_repo) {
                Ok(value) => json!({"result":{"content":[{"type":"text","text":value}]}}),
                Err(error) => {
                    let name = request
                        .pointer("/params/name")
                        .and_then(Value::as_str)
                        .unwrap_or("");
                    json!({"result":{"isError":true,"content":[{"type":"text","text":json!({"error":error,"tool":name}).to_string()}]}})
                }
            },
            _ => json!({"error":{"code":-32601,"message":"Method not found"}}),
        };
        let mut message = response.as_object().unwrap().clone();
        message.insert("jsonrpc".into(), json!("2.0"));
        message.insert("id".into(), id.clone());
        writeln!(stdout, "{}", Value::Object(message))?;
        stdout.flush()?;
    }
    Ok(())
}

fn public_tools() -> Vec<Value> {
    let repo = json!({"type":"string","description":"Absolute path to the repository root."});
    let task = json!({"type":"string"});
    let budget = json!({"type":"integer","minimum":256,"maximum":16384});
    let filters = json!({"type":"array","items":{"type":"string"}});
    let tool = |name, description, properties, required| {
        json!({
            "name":name,"description":description,
            "inputSchema":{"type":"object","properties":properties,"required":required,"additionalProperties":false}
        })
    };
    vec![
        tool("csegraph_index", "Build the native index; graph extraction is incomplete.", json!({"repo":repo}), json!(["repo"])),
        tool("csegraph_refresh", "Refresh the native index and return changed files with optional task context; cascading impact remains incomplete.", json!({"repo":repo,"task":task,"token_budget":budget}), json!(["repo"])),
        tool("csegraph_minimal", "Report native index counts and a task-specific next action; entity ranking is unavailable.", json!({"repo":repo,"task":task}), json!(["repo"])),
        tool("csegraph_context", "Experimental native file and symbol context; ranking, diagnostics and graph coverage differ from Python.", json!({"repo":repo,"task":task,"target":{"type":"string"},"task_kind":{"type":"string","enum":["auto","edit","understand","review","test-impact"],"default":"auto"},"contract":{"type":"string","enum":["file","symbol"],"default":DEFAULT_CONTRACT},"token_budget":budget,"source_mode":{"type":"string","enum":["auto","always","never"],"default":"auto"},"diagnostic":{"type":"boolean","default":false}}), json!(["task","repo"])),
        tool("csegraph_graph", "Return a bounded neighborhood of known relationships; graph coverage is incomplete.", json!({"repo":repo,"node":{"type":"string"},"depth":{"type":"integer","minimum":1,"maximum":3,"default":1},"relations":filters,"confidence_tiers":filters}), json!(["node","repo"])),
        tool("csegraph_path", "Find a path through known dependencies; no path does not prove independence.", json!({"repo":repo,"source":{"type":"string"},"target":{"type":"string"},"relations":filters,"confidence_tiers":filters}), json!(["source","target","repo"])),
    ]
}

fn validate_public_tool(name: &str, args: &serde_json::Map<String, Value>) -> Result<bool, String> {
    let Some(tool) = public_tools().into_iter().find(|tool| tool["name"] == name) else {
        return Ok(false);
    };
    let schema = &tool["inputSchema"];
    let properties = schema["properties"].as_object().unwrap();
    for required in schema["required"].as_array().unwrap() {
        let key = required.as_str().unwrap();
        if !args.contains_key(key) {
            return Err(format!("Missing required argument for {name}: {key}"));
        }
    }
    for (key, value) in args {
        let spec = properties
            .get(key)
            .ok_or_else(|| format!("Unknown argument for {name}: {key}"))?;
        let valid = match spec["type"].as_str().unwrap() {
            "string" => value.is_string(),
            "integer" => value.as_i64().is_some(),
            "boolean" => value.is_boolean(),
            "array" => value
                .as_array()
                .is_some_and(|items| items.iter().all(Value::is_string)),
            _ => false,
        };
        if !valid {
            return Err(format!(
                "{name}.{key} must be of type {}",
                spec["type"].as_str().unwrap()
            ));
        }
        if let Some(choices) = spec.get("enum").and_then(Value::as_array) {
            if !choices.contains(value) {
                return Err(format!("invalid value for {name}.{key}"));
            }
        }
        if let Some(number) = value.as_i64() {
            if spec
                .get("minimum")
                .and_then(Value::as_i64)
                .is_some_and(|min| number < min)
                || spec
                    .get("maximum")
                    .and_then(Value::as_i64)
                    .is_some_and(|max| number > max)
            {
                return Err(format!("{name}.{key} outside allowed range"));
            }
        }
    }
    Ok(true)
}

fn call_tool(params: Option<&Value>, bound_repo: Option<&Path>) -> Result<String, String> {
    let params = params.and_then(Value::as_object).ok_or("missing params")?;
    let name = params
        .get("name")
        .and_then(Value::as_str)
        .ok_or("missing tool name")?;
    let mut args = params
        .get("arguments")
        .and_then(Value::as_object)
        .ok_or("missing arguments")?
        .clone();
    if let Some(bound) = bound_repo {
        if let Some(value) = args.get("repo") {
            let repo = value.as_str().ok_or("invalid repo")?;
            if std::fs::canonicalize(repo).map_err(|error| error.to_string())? != bound {
                return Err("server is bound to a different repository".into());
            }
        } else {
            args.insert("repo".into(), json!(bound));
        }
    }
    let is_public = validate_public_tool(name, &args)?;
    let keys: &[&str] = match name {
        "csegraph_native_index"
        | "csegraph_native_refresh"
        | "csegraph_index"
        | "csegraph_refresh"
        | "csegraph_minimal" => &["repo"],
        "csegraph_native_context" => &["repo"],
        "csegraph_context" => &["repo", "task"],
        "csegraph_native_dependencies" => &["repo", "path"],
        "csegraph_graph" => &["repo", "node"],
        "csegraph_native_path" | "csegraph_path" => &["repo", "source", "target"],
        _ => return Err("unknown tool".into()),
    };
    if !is_public
        && (args.keys().any(|key| {
            !keys.contains(&key.as_str())
                && !(matches!(name, "csegraph_native_context" | "csegraph_context")
                    && matches!(
                        key.as_str(),
                        "token_budget" | "source_mode" | "symbol" | "task" | "target"
                    ))
        }) || keys
            .iter()
            .any(|key| args.get(*key).and_then(Value::as_str).is_none()))
    {
        return Err("invalid tool arguments".into());
    }
    let repo = Path::new(args["repo"].as_str().unwrap());
    match name {
        "csegraph_native_index" => csegraph_native::build_index(repo).map(|()| "Indexed".into()),
        "csegraph_native_refresh" => csegraph_native::refresh(repo).map(|()| "Refreshed".into()),
        "csegraph_index" => csegraph_native::build_index(repo)
            .and_then(|()| index_result(repo))
            .map(|value| value.to_string()),
        "csegraph_refresh" => {
            let budget = match args.get("token_budget") {
                Some(value) => value
                    .as_u64()
                    .and_then(|value| usize::try_from(value).ok())
                    .filter(|value| (256..=16384).contains(value))
                    .ok_or("invalid token budget")?,
                None => 1600,
            };
            mcp_lifecycle::refresh(repo, args.get("task").and_then(Value::as_str), budget)
        }
        "csegraph_minimal" => {
            mcp_lifecycle::minimal(repo, args.get("task").and_then(Value::as_str))
        }
        "csegraph_native_context" | "csegraph_context" => {
            let symbol = args
                .get("target")
                .or_else(|| args.get("symbol"))
                .map(|value| value.as_str().ok_or("invalid symbol"))
                .transpose()?;
            let task = args
                .get("task")
                .map(|value| value.as_str().ok_or("invalid task"))
                .transpose()?
                .or(symbol)
                .ok_or("task or symbol required")?;
            let contract = args
                .get("contract")
                .and_then(Value::as_str)
                .unwrap_or(DEFAULT_CONTRACT);
            let budget = match args.get("token_budget") {
                Some(value) => value
                    .as_u64()
                    .and_then(|value| usize::try_from(value).ok())
                    .ok_or("invalid token budget")?,
                None => {
                    if contract == "symbol" {
                        800
                    } else {
                        2000
                    }
                }
            };
            let include = match args.get("source_mode") {
                None => true,
                Some(value) if value.as_str() == Some("never") => false,
                Some(value) if matches!(value.as_str(), Some("auto" | "always")) => true,
                _ => return Err("invalid source mode".into()),
            };
            let result = if name == "csegraph_context" && contract == "symbol" {
                csegraph_native::symbol_context(
                    repo,
                    task,
                    symbol,
                    budget,
                    args.get("source_mode")
                        .and_then(Value::as_str)
                        .unwrap_or("auto"),
                    args.get("task_kind")
                        .and_then(Value::as_str)
                        .unwrap_or("auto"),
                    args.get("diagnostic")
                        .and_then(Value::as_bool)
                        .unwrap_or(false),
                )
            } else if name == "csegraph_context" {
                csegraph_native::file_context(repo, task, symbol, budget, include)
            } else {
                csegraph_native::task_context(repo, task, symbol, budget, include)
            };
            result.and_then(|value| serde_json::to_string_pretty(&value).map_err(io::Error::other))
        }
        "csegraph_native_dependencies" => {
            csegraph_native::file_dependencies(repo, args["path"].as_str().unwrap())
                .map(|paths| json!(paths).to_string())
        }
        "csegraph_graph" => mcp_graph::neighborhood(repo, &args).map(|value| value.to_string()),
        "csegraph_path" => mcp_graph::path(repo, &args).map(|value| value.to_string()),
        "csegraph_native_path" => query_path(
            repo,
            args["source"].as_str().unwrap(),
            args["target"].as_str().unwrap(),
        )
        .map(|path| json!(path).to_string()),
        _ => unreachable!(),
    }
    .map_err(|error| error.to_string())
}
