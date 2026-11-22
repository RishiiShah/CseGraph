use rusqlite::{Connection, OpenFlags};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::io;
use std::path::Path;

fn open(repo: &Path) -> io::Result<Connection> {
    let db = repo.canonicalize()?.join(".csegraph/native-index.db");
    if db.is_symlink() || !db.is_file() {
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            "native index missing or invalid",
        ));
    }
    Connection::open_with_flags(db, OpenFlags::SQLITE_OPEN_READ_ONLY).map_err(io::Error::other)
}

fn sources(repo: &Path) -> io::Result<BTreeMap<String, String>> {
    let db = open(repo)?;
    let mut query = db
        .prepare("SELECT path,source FROM files ORDER BY path")
        .map_err(io::Error::other)?;
    let rows = query
        .query_map([], |row| Ok((row.get(0)?, row.get(1)?)))
        .map_err(io::Error::other)?;
    rows.collect::<Result<_, _>>().map_err(io::Error::other)
}

fn tokens(value: &Value) -> io::Result<usize> {
    let text = serde_json::to_string_pretty(value).map_err(io::Error::other)?;
    Ok(tiktoken_rs::o200k_base_singleton()
        .encode_ordinary(&text)
        .len())
}

fn dependents(repo: &Path) -> io::Result<BTreeMap<String, BTreeSet<String>>> {
    let db = open(repo)?;
    let mut statements = vec!["SELECT target,source FROM file_edges"];
    for (table, sql) in [
        (
            "symbol_edges",
            "SELECT target_path,source_path FROM symbol_edges",
        ),
        (
            "inherit_edges",
            "SELECT target_path,source_path FROM inherit_edges",
        ),
        (
            "test_edges",
            "SELECT source_path,target_path FROM test_edges",
        ),
        (
            "decorator_edges",
            "SELECT source_path,target_path FROM decorator_edges",
        ),
    ] {
        let exists: bool = db
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name=?1)",
                [table],
                |row| row.get(0),
            )
            .map_err(io::Error::other)?;
        if exists {
            statements.push(sql);
        }
    }
    let sql = statements.join(" UNION ");
    let mut query = db.prepare(&sql).map_err(io::Error::other)?;
    let mut edges = BTreeMap::<String, BTreeSet<String>>::new();
    for row in query
        .query_map([], |row| {
            Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
        })
        .map_err(io::Error::other)?
    {
        let (source, dependent) = row.map_err(io::Error::other)?;
        if source != dependent {
            edges.entry(source).or_default().insert(dependent);
        }
    }
    Ok(edges)
}

pub fn refresh(repo: &Path, task: Option<&str>, budget: usize) -> io::Result<String> {
    // Capture both published index snapshots; native refresh currently does not return a change set.
    csegraph_native::status(repo)?;
    let before = sources(repo)?;
    let mut edges_before = dependents(repo)?;
    csegraph_native::refresh(repo)?;
    let after = sources(repo)?;
    for (path, neighbors) in dependents(repo)? {
        edges_before.entry(path).or_default().extend(neighbors);
    }
    let changed: Vec<_> = after
        .iter()
        .filter(|(path, source)| before.get(*path) != Some(*source))
        .map(|(path, _)| path.clone())
        .collect();
    let deleted: Vec<_> = before
        .keys()
        .filter(|path| !after.contains_key(*path))
        .cloned()
        .collect();
    let unchanged: Vec<_> = after
        .iter()
        .filter(|(path, source)| before.get(*path) == Some(*source))
        .map(|(path, _)| path.clone())
        .collect();
    let db = open(repo)?;
    let mut symbols = 0_i64;
    let mut edges = 0_i64;
    let mut errors = BTreeMap::<String, String>::new();
    for path in &changed {
        symbols += db
            .query_row("SELECT COUNT(*) FROM symbols WHERE path=?1", [path], |r| {
                r.get::<_, i64>(0)
            })
            .map_err(io::Error::other)?;
        edges += db.query_row("SELECT (SELECT COUNT(*) FROM file_edges WHERE source=?1) + (SELECT COUNT(*) FROM symbol_edges WHERE source_path=?1) + (SELECT COUNT(*) FROM inherit_edges WHERE source_path=?1)", [path], |r| r.get::<_,i64>(0)).map_err(io::Error::other)?;
        let mut query = db
            .prepare("SELECT error FROM file_errors WHERE path=?1")
            .map_err(io::Error::other)?;
        let mut rows = query.query([path]).map_err(io::Error::other)?;
        if let Some(row) = rows.next().map_err(io::Error::other)? {
            errors.insert(path.clone(), row.get(0).map_err(io::Error::other)?);
        }
    }
    let mut impacted = changed
        .iter()
        .chain(deleted.iter())
        .cloned()
        .collect::<BTreeSet<_>>();
    let mut frontier = impacted.clone();
    let mut dependent_count = 0;
    let mut cap_hit = false;
    for _ in 0..2 {
        let mut next = BTreeSet::new();
        for path in &frontier {
            for dependent in edges_before.get(path).into_iter().flatten() {
                if impacted.contains(dependent) || !after.contains_key(dependent) {
                    continue;
                }
                if dependent_count >= 50 {
                    cap_hit = true;
                    break;
                }
                impacted.insert(dependent.clone());
                next.insert(dependent.clone());
                dependent_count += 1;
            }
        }
        frontier = next;
    }
    let mut warnings = vec!["Native dependent impact uses known graph edges; graph coverage and cache counts are incomplete.".to_owned()];
    let file_context = if let Some(task) = task.filter(|task| !task.trim().is_empty()) {
        match csegraph_native::file_context(repo, task, None, budget, true) {
            Ok(value)
                if value["target"]["path"]
                    .as_str()
                    .is_some_and(|path| changed.iter().any(|item| item == path)) =>
            {
                Some(value)
            }
            Ok(_) => {
                warnings.push(
                    "Task did not select a changed file; no task context was attached.".into(),
                );
                None
            }
            Err(error) => {
                warnings.push(format!(
                    "Refresh succeeded; task context unavailable: {error}"
                ));
                None
            }
        }
    } else if let Some(path) = changed.first() {
        match csegraph_native::file_context(repo, "Inspect changed files", Some(path), budget, true)
        {
            Ok(value) => Some(value),
            Err(error) => {
                warnings.push(format!(
                    "Refresh succeeded; changed-file context unavailable: {error}"
                ));
                None
            }
        }
    } else {
        None
    };
    let mut result = json!({"files_indexed":changed.len(),"symbols_indexed":symbols,"edges_indexed":edges,"cache_hits":null,"cache_misses":null,"unchanged_files":unchanged,"changed_files":changed,"deleted_files":deleted,"changed_symbols":[],"parse_errors":errors,"warnings":warnings,"dependents_expanded":dependent_count,"dependents_cap_hit":cap_hit,"impacted_files":impacted,"context":null,"file_context":file_context,"timings_ms":{},"graph_complete":false});
    if tokens(&result)? > budget {
        result.as_object_mut().unwrap().remove("timings_ms");
        if !result["file_context"].is_null() {
            result["file_context"] = Value::Null;
            result["omitted"] = json!({"file_context":1});
        }
    }
    for key in [
        "unchanged_files",
        "impacted_files",
        "changed_files",
        "deleted_files",
    ] {
        while tokens(&result)? > budget && !result[key].as_array().unwrap().is_empty() {
            let items = result[key].as_array_mut().unwrap();
            let new_len = items.len() / 2;
            let removed = items.len() - new_len;
            items.truncate(new_len);
            if result.get("omitted").is_none() {
                result["omitted"] = json!({});
            }
            let previous = result["omitted"][key].as_u64().unwrap_or(0);
            result["omitted"][key] = json!(previous + removed as u64);
        }
    }
    if tokens(&result)? > budget && !result["parse_errors"].as_object().unwrap().is_empty() {
        let count = result["parse_errors"].as_object().unwrap().len();
        result["parse_errors"] = json!({});
        if result.get("omitted").is_none() {
            result["omitted"] = json!({});
        }
        result["omitted"]["parse_errors"] = json!(count);
    }
    while tokens(&result)? > budget && result["warnings"].as_array().unwrap().len() > 1 {
        result["warnings"].as_array_mut().unwrap().pop();
        if result.get("omitted").is_none() {
            result["omitted"] = json!({});
        }
        let count = result["omitted"]["warnings"].as_u64().unwrap_or(0);
        result["omitted"]["warnings"] = json!(count + 1);
    }
    if tokens(&result)? > budget {
        return Err(io::Error::other("refresh metadata exceeds token budget"));
    }
    serde_json::to_string_pretty(&result).map_err(io::Error::other)
}

pub fn minimal(repo: &Path, task: Option<&str>) -> io::Result<String> {
    csegraph_native::ensure_current(repo)?;
    let status = csegraph_native::status(repo)?;
    let words: Vec<_> = task
        .unwrap_or("")
        .split(|c: char| !c.is_alphanumeric())
        .filter(|word| !word.is_empty())
        .map(str::to_lowercase)
        .collect();
    let has = |terms: &[&str]| words.iter().any(|word| terms.contains(&word.as_str()));
    let (tool, reason) = if has(&["review", "pr", "merge", "diff", "changes", "changeset"]) {
        ("csegraph_refresh", "Refresh the index before reviewing.")
    } else if has(&[
        "debug",
        "bug",
        "error",
        "fix",
        "broken",
        "failing",
        "crash",
        "regression",
    ]) {
        ("csegraph_context", "Retrieve task-specific context.")
    } else if has(&[
        "refactor", "rename", "extract", "cleanup", "dead", "unused", "remove",
    ]) {
        ("csegraph_graph", "Inspect target dependencies and callers.")
    } else {
        ("csegraph_context", "Start with task-specific context.")
    };
    let mut next = json!({"tool":tool,"reason":reason});
    if tool == "csegraph_context" {
        next["arguments"] = json!({"task":task.unwrap_or("")});
    }
    let value = json!({"summary":format!("{} files, {} symbols, {} known edges.",status["files_indexed"],status["symbols_indexed"],status["edges_indexed"]),"entities":[],"next":next,"graph_complete":false,"warnings":["Key-entity ranking is not yet available in the native port."]});
    serde_json::to_string_pretty(&value).map_err(io::Error::other)
}
