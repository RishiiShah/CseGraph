use crate::{build_index, db_path, discover, extract_symbols, refresh, validate_snapshot};
use rusqlite::{Connection, OpenFlags, OptionalExtension};
use serde_json::{json, Value};
use std::collections::{HashMap, VecDeque};
use std::io::{self, ErrorKind};

/// Dependency references kept in a file context. Extra nodes count as omitted.
const REFERENCE_CAP: usize = 20;
/// Traversal stops after this many distinct files; bounds work on hub modules.
const TRAVERSAL_CAP: usize = 200;
/// Outline entries kept per file; the rest are counted as outline_omitted.
const OUTLINE_CAP: usize = 40;
use std::path::Path;

/// Resolve a unique symbol explicitly mentioned in the task when no target is supplied.
pub fn task_context(
    repo: &Path,
    task: &str,
    target: Option<&str>,
    budget: usize,
    include_source: bool,
) -> io::Result<Value> {
    if let Some(target) = target {
        return context(repo, task, target, budget, include_source);
    }
    if !(256..=16384).contains(&budget) || task.trim().is_empty() {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "task required; budget must be between 256 and 16384",
        ));
    }
    let connection = open_current(repo)?;
    task_context_on(&connection, task, budget, include_source)
}

fn task_context_on(
    connection: &Connection,
    task: &str,
    budget: usize,
    include_source: bool,
) -> io::Result<Value> {
    let mut file_matches = std::collections::BTreeSet::new();
    let mut file_query = connection
        .prepare("SELECT path FROM files WHERE path = ?1")
        .map_err(io::Error::other)?;
    for word in task.split_whitespace().take(129) {
        let path = word
            .trim_matches(|ch: char| matches!(ch, '\'' | '"' | '`' | '(' | ')' | ',' | ':' | ';'));
        if let Some(path) = file_query
            .query_row([path], |row| row.get::<_, String>(0))
            .optional()
            .map_err(io::Error::other)?
        {
            file_matches.insert(path);
        }
    }
    if file_matches.len() == 1 {
        return context_current(
            connection,
            task,
            file_matches.first().unwrap(),
            budget,
            include_source,
        );
    }
    if file_matches.len() > 1 {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "ambiguous task; specify target",
        ));
    }
    let identifiers: std::collections::BTreeSet<&str> = task
        .split(|ch: char| !ch.is_ascii_alphanumeric() && ch != '_')
        .filter(|part| !part.is_empty())
        .collect();
    if identifiers.len() > 128 {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "task has too many identifiers",
        ));
    }
    let mut exact = connection
        .prepare("SELECT name, path FROM symbols WHERE name = ?1 ORDER BY path, start_line LIMIT 2")
        .map_err(io::Error::other)?;
    let mut folded = connection.prepare("SELECT name, path FROM symbols WHERE name = ?1 COLLATE NOCASE ORDER BY path, start_line LIMIT 2").map_err(io::Error::other)?;
    let mut matches = Vec::new();
    for identifier in &identifiers {
        // Exact-case matches win; case-folded matches count only when no exact match exists.
        let mut found = exact
            .query_map([*identifier], |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
            })
            .map_err(io::Error::other)?
            .collect::<Result<Vec<_>, _>>()
            .map_err(io::Error::other)?;
        if found.is_empty() {
            found = folded
                .query_map([*identifier], |row| {
                    Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
                })
                .map_err(io::Error::other)?
                .collect::<Result<Vec<_>, _>>()
                .map_err(io::Error::other)?;
        }
        for row in found {
            matches.push(row);
            if matches.len() > 1 {
                return Err(io::Error::new(
                    ErrorKind::InvalidInput,
                    "ambiguous task; specify target",
                ));
            }
        }
    }
    if let Some((name, _)) = matches.first() {
        return context_current(connection, task, name, budget, include_source);
    }
    let query = identifiers
        .iter()
        .filter(|part| {
            part.len() >= 3
                && !matches!(
                    part.to_ascii_lowercase().as_str(),
                    "the"
                        | "and"
                        | "fix"
                        | "add"
                        | "use"
                        | "for"
                        | "with"
                        | "from"
                        | "into"
                        | "that"
                        | "this"
                        | "when"
                        | "how"
                )
        })
        .map(|part| format!("\"{part}\""))
        .collect::<Vec<_>>()
        .join(" OR ");
    if query.is_empty() {
        return Err(io::Error::new(ErrorKind::NotFound, "task needs a target"));
    }
    let mut search = connection.prepare("SELECT name, path, bm25(symbol_search) AS score FROM symbol_search WHERE symbol_search MATCH ?1 ORDER BY score, path, name LIMIT 2").map_err(io::Error::other)?;
    let ranked = search
        .query_map([query], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, f64>(2)?,
            ))
        })
        .map_err(io::Error::other)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(io::Error::other)?;
    if let [first, second] = ranked.as_slice() {
        let scale = first.2.abs().max(second.2.abs()).max(1e-9);
        if (first.2 - second.2).abs() / scale < 0.25 {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "ambiguous task; specify target",
            ));
        }
    }
    let (name, _, _) = ranked
        .first()
        .ok_or_else(|| io::Error::new(ErrorKind::NotFound, "task needs a target"))?;
    context_current(connection, task, name, budget, include_source)
}

/// Build or refresh the native index when missing, stale, or using an old schema.
pub fn ensure_current(repo: &Path) -> io::Result<()> {
    open_current(repo).map(|_| ())
}

/// Open the index read-only, validated once per request.
/// Builds a missing index; refreshes a stale or old-schema one.
fn open_current(repo: &Path) -> io::Result<Connection> {
    let db = db_path(repo)?;
    if db.is_symlink() {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "native index is a symlink",
        ));
    }
    if !db.exists() {
        if discover(repo)?.len() > 500 {
            return Err(io::Error::new(
                ErrorKind::NotFound,
                "index required for repositories over 500 files",
            ));
        }
        build_index(repo)?;
    }
    let connection = open_read_only(&db)?;
    let version: i64 = connection
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(io::Error::other)?;
    if version == 14 {
        match validate_snapshot(repo, &connection) {
            Ok(()) => return Ok(connection),
            Err(error) if error.kind() == ErrorKind::InvalidData => {}
            Err(error) => return Err(error),
        }
    }
    drop(connection);
    refresh(repo)?;
    open_read_only(&db)
}

fn open_read_only(db: &Path) -> io::Result<Connection> {
    Connection::open_with_flags(db, OpenFlags::SQLITE_OPEN_READ_ONLY).map_err(io::Error::other)
}

fn tokens(value: &Value) -> io::Result<usize> {
    let text = serde_json::to_string_pretty(value).map_err(io::Error::other)?;
    Ok(tiktoken_rs::o200k_base_singleton()
        .encode_ordinary(&text)
        .len())
}

fn measure(value: &mut Value) -> io::Result<usize> {
    for _ in 0..8 {
        let count = tokens(value)?;
        if value["tokens"].as_u64() == Some(count as u64) {
            return Ok(count);
        }
        value["tokens"] = json!(count);
    }
    tokens(value)
}

/// Resolve the target on an already validated connection.
fn resolve_initial(connection: &Connection, task: &str, target: Option<&str>) -> io::Result<Value> {
    if let Some(id) = target.filter(|value| value.starts_with("symbol::")) {
        let row: Option<(String, String, u64, u64)> = connection.query_row("SELECT path,qualified_name,start_line,end_line FROM symbols WHERE ('symbol::' || path || '::' || kind || '::' || qualified_name)=?1", [id], |row| Ok((row.get(0)?,row.get(1)?,row.get(2)?,row.get(3)?))).optional().map_err(io::Error::other)?;
        let (path, name, start, end) =
            row.ok_or_else(|| io::Error::new(ErrorKind::NotFound, "symbol not found"))?;
        let mut value = context_current(connection, task, &path, 16384, false)?;
        value["target"]["name"] = json!(name);
        value["target"]["lines"] = json!([start, end]);
        return Ok(value);
    }
    match target.map(|value| value.strip_prefix("file::").unwrap_or(value)) {
        Some(requested) if requested.trim().is_empty() => Err(io::Error::new(
            ErrorKind::InvalidInput,
            "task and target required; budget must be between 256 and 16384",
        )),
        Some(requested) => context_current(connection, task, requested, 16384, false),
        None => task_context_on(connection, task, 16384, false),
    }
}

/// File-oriented context with explicit incomplete-graph reporting.
pub fn file_context(
    repo: &Path,
    task: &str,
    target: Option<&str>,
    budget: usize,
    include_source: bool,
) -> io::Result<Value> {
    let started = std::time::Instant::now();
    if !(256..=16384).contains(&budget) || task.trim().is_empty() {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "task required; budget must be between 256 and 16384",
        ));
    }
    let mut candidates = Vec::new();
    let opened = open_current(repo);
    let initial = match &opened {
        Err(error) => Err(io::Error::new(error.kind(), error.to_string())),
        Ok(connection) => resolve_initial(connection, task, target),
    };
    let native = match initial {
        Ok(value) => value,
        Err(error)
            if error.kind() == ErrorKind::InvalidInput
                && matches!(
                    error.to_string().as_str(),
                    "ambiguous symbol" | "ambiguous task; specify target"
                ) =>
        {
            let Ok(connection) = &opened else {
                return Err(error);
            };
            let mut rows = Vec::new();
            if let Some(requested) = target {
                let mut statement = connection.prepare("SELECT path,kind,qualified_name,start_line,end_line FROM symbols WHERE (?1=name COLLATE NOCASE AND ?1 NOT LIKE '%.%') OR qualified_name=?1 COLLATE NOCASE ORDER BY path,start_line LIMIT 5").map_err(io::Error::other)?;
                rows = statement
                    .query_map([requested], |row| {
                        Ok((
                            row.get::<_, String>(0)?,
                            row.get::<_, String>(1)?,
                            row.get::<_, String>(2)?,
                            row.get::<_, u64>(3)?,
                            row.get::<_, u64>(4)?,
                        ))
                    })
                    .map_err(io::Error::other)?
                    .collect::<Result<Vec<_>, _>>()
                    .map_err(io::Error::other)?;
            } else {
                let words: std::collections::BTreeSet<_> = task
                    .split(|c: char| !c.is_ascii_alphanumeric() && c != '_')
                    .filter(|word| !word.is_empty())
                    .collect();
                let mut statement = connection.prepare("SELECT path,kind,qualified_name,start_line,end_line FROM symbols WHERE name=?1 COLLATE NOCASE ORDER BY path,start_line LIMIT 5").map_err(io::Error::other)?;
                for word in &words {
                    rows.extend(
                        statement
                            .query_map([word], |row| {
                                Ok((
                                    row.get::<_, String>(0)?,
                                    row.get::<_, String>(1)?,
                                    row.get::<_, String>(2)?,
                                    row.get::<_, u64>(3)?,
                                    row.get::<_, u64>(4)?,
                                ))
                            })
                            .map_err(io::Error::other)?
                            .collect::<Result<Vec<_>, _>>()
                            .map_err(io::Error::other)?,
                    );
                }
                if rows.is_empty() {
                    let query = words
                        .iter()
                        .filter(|word| {
                            word.len() >= 3
                                && !matches!(
                                    word.to_ascii_lowercase().as_str(),
                                    "the"
                                        | "and"
                                        | "fix"
                                        | "add"
                                        | "use"
                                        | "for"
                                        | "with"
                                        | "from"
                                        | "into"
                                        | "that"
                                        | "this"
                                        | "when"
                                        | "how"
                                )
                        })
                        .map(|word| format!("\"{word}\""))
                        .collect::<Vec<_>>()
                        .join(" OR ");
                    if !query.is_empty() {
                        let mut search = connection.prepare("SELECT s.path,s.kind,s.qualified_name,s.start_line,s.end_line FROM symbol_search JOIN symbols s ON s.name=symbol_search.name AND s.path=symbol_search.path WHERE symbol_search MATCH ?1 ORDER BY bm25(symbol_search),s.path,s.start_line LIMIT 5").map_err(io::Error::other)?;
                        rows = search
                            .query_map([query], |row| {
                                Ok((
                                    row.get::<_, String>(0)?,
                                    row.get::<_, String>(1)?,
                                    row.get::<_, String>(2)?,
                                    row.get::<_, u64>(3)?,
                                    row.get::<_, u64>(4)?,
                                ))
                            })
                            .map_err(io::Error::other)?
                            .collect::<Result<Vec<_>, _>>()
                            .map_err(io::Error::other)?;
                    }
                } else {
                    rows.sort_by(|a, b| a.0.cmp(&b.0).then(a.3.cmp(&b.3)));
                    rows.truncate(5);
                }
            }
            for (path, kind, name, _, _) in &rows {
                candidates
                    .push(json!({"id":format!("symbol::{path}::{kind}::{name}"),"path":path}));
            }
            if rows.is_empty() {
                return Err(error);
            }
            // Never guess: packing the top candidate spends the budget on code that is
            // often unrelated. Return the alternatives so the agent can re-target.
            let mut value = json!({"schema_version":"csegraph-context-v6", "status":"ambiguous", "task":task, "token_budget":budget, "tokens":0, "target":null, "forms":{"code":0,"outline":0,"reference":0}, "files":[], "references":[], "more":{"count":0,"by_distance":{}}, "omitted":[], "candidates":candidates, "warnings":[], "next":{"tool":"csegraph_context","arguments":{"contract":"file"},"reason":"Retry with one candidate ID as target."}, "timings_ms":{"total":0}, "graph_complete":false});
            value["timings_ms"]["total"] = json!(started.elapsed().as_secs_f64() * 1000.0);
            let mut omitted = Vec::new();
            for (field, empty) in [("task", Value::Null), ("candidates", json!([]))] {
                if measure(&mut value)? <= budget {
                    break;
                }
                value[field] = empty;
                omitted.push(field);
                value["metadata_omitted"] = json!(omitted);
            }
            if measure(&mut value)? > budget {
                return Err(io::Error::new(
                    ErrorKind::InvalidInput,
                    "metadata exceeds budget",
                ));
            }
            return Ok(value);
        }
        Err(error)
            if error.kind() == ErrorKind::NotFound
                && matches!(
                    error.to_string().as_str(),
                    "symbol not found"
                        | "task needs a target"
                        | "index required for repositories over 500 files"
                ) =>
        {
            let mut value = json!({"schema_version":"csegraph-context-v6", "status":"needs_target", "task":task, "token_budget":budget, "tokens":0, "target":null, "forms":{"code":0,"outline":0,"reference":0}, "files":[], "references":[], "more":{"count":0,"by_distance":{}}, "omitted":[], "candidates":[], "warnings":[], "next":null, "timings_ms":{"total":0}, "graph_complete":false});
            if error.to_string() == "index required for repositories over 500 files" {
                value["status"] = json!("index_required");
                value["warnings"] = json!([error.to_string()]);
                value["next"] =
                    json!({"tool":"csegraph_index","reason":"Build the repository index."});
            }
            value["timings_ms"]["total"] = json!(started.elapsed().as_secs_f64() * 1000.0);
            if measure(&mut value)? > budget {
                value["task"] = Value::Null;
                value["metadata_omitted"] = json!(["task"]);
            }
            if measure(&mut value)? > budget {
                return Err(io::Error::new(
                    ErrorKind::InvalidInput,
                    "metadata exceeds budget",
                ));
            }
            return Ok(value);
        }
        Err(error) => return Err(error),
    };
    let connection = opened?;
    let snapshot = connection
        .unchecked_transaction()
        .map_err(io::Error::other)?;
    let path = native["target"]["path"]
        .as_str()
        .ok_or_else(|| io::Error::other("missing target path"))?;
    let name = native["target"]["name"]
        .as_str()
        .ok_or_else(|| io::Error::other("missing target name"))?;
    let start = native["target"]["lines"][0]
        .as_u64()
        .ok_or_else(|| io::Error::other("missing target line"))?;
    let end = native["target"]["lines"][1]
        .as_u64()
        .ok_or_else(|| io::Error::other("missing target line"))?;
    let source: String = snapshot
        .query_row("SELECT source FROM files WHERE path=?1", [path], |row| {
            row.get(0)
        })
        .map_err(io::Error::other)?;
    let kind: Option<String> = if name == path {
        None
    } else {
        snapshot
            .query_row(
                "SELECT kind FROM symbols WHERE path=?1 AND start_line=?2",
                rusqlite::params![path, start],
                |row| row.get(0),
            )
            .optional()
            .map_err(io::Error::other)?
    };
    let id = kind.as_ref().map_or_else(
        || format!("file::{path}"),
        |kind| format!("symbol::{path}::{kind}::{name}"),
    );
    let code = if include_source && kind.is_some() && source.len() <= 2 * 1024 * 1024 {
        Some(
            source
                .split_inclusive('\n')
                .skip(start.saturating_sub(1) as usize)
                .take(end.saturating_sub(start) as usize + 1)
                .collect::<Vec<_>>()
                .concat(),
        )
    } else {
        None
    };
    let mut value = json!({"schema_version":"csegraph-context-v6", "status":native["status"], "task":task, "token_budget":budget, "tokens":0, "target":{"id":id,"name":name,"path":path,"lines":if kind.is_some(){json!([start,end])}else{Value::Null},"code":code}, "forms":{"code":0,"outline":0,"reference":0}, "files":[], "references":[], "more":{"count":native["omitted"],"by_distance":{}}, "omitted":[], "candidates":candidates, "warnings":[], "next":null, "timings_ms":{"total":0}, "graph_complete":false});
    let mut hits = vec![(path.to_owned(), "changed".to_owned(), 0_u64, json!([]))];
    for reference in native["references"].as_array().into_iter().flatten() {
        if let (Some(path), Some(role), Some(distance)) = (
            reference["path"].as_str(),
            reference["role"].as_str(),
            reference["distance"].as_u64(),
        ) {
            hits.push((
                path.to_owned(),
                role.to_owned(),
                distance,
                reference["relations"].clone(),
            ));
        }
    }
    let mut outlines = connection.prepare("SELECT kind,name,start_line,end_line FROM symbols WHERE path=?1 ORDER BY start_line,name LIMIT 40").map_err(io::Error::other)?;
    let mut outline_count = connection
        .prepare("SELECT COUNT(*) FROM symbols WHERE path=?1")
        .map_err(io::Error::other)?;
    for (hit_path, role, distance, relations) in hits {
        let outline = outlines.query_map([&hit_path], |row| Ok(json!({"kind":row.get::<_,String>(0)?,"name":row.get::<_,String>(1)?,"lines":[row.get::<_,u64>(2)?,row.get::<_,u64>(3)?],"signature":row.get::<_,String>(1)?}))).map_err(io::Error::other)?.collect::<Result<Vec<_>,_>>().map_err(io::Error::other)?;
        if distance == 0 && include_source && kind.is_none() && source.len() <= 2 * 1024 * 1024 {
            value["files"].as_array_mut().unwrap().push(json!({"path":hit_path,"role":role,"distance":distance,"relations":relations,"form":"code","code":source}));
        } else if !outline.is_empty() {
            let total: usize = outline_count
                .query_row([&hit_path], |row| row.get(0))
                .map_err(io::Error::other)?;
            let mut entry = json!({"path":hit_path,"role":role,"distance":distance,"relations":relations,"form":"outline","outline":outline});
            if total > OUTLINE_CAP {
                entry["outline_omitted"] = json!(total - OUTLINE_CAP);
            }
            value["files"].as_array_mut().unwrap().push(entry);
        } else {
            value["references"]
                .as_array_mut()
                .unwrap()
                .push(json!(format!(
                    "{hit_path} {role} {distance}{}",
                    relations
                        .as_array()
                        .map(|v| if v.is_empty() {
                            String::new()
                        } else {
                            format!(
                                " {}",
                                v.iter()
                                    .filter_map(Value::as_str)
                                    .collect::<Vec<_>>()
                                    .join(",")
                            )
                        })
                        .unwrap_or_default()
                )));
        }
    }
    let mut omitted = 0_usize;
    value["timings_ms"]["total"] = json!(started.elapsed().as_secs_f64() * 1000.0);
    loop {
        let files = value["files"].as_array().unwrap();
        value["forms"] = json!({"code":files.iter().filter(|item|item["form"]=="code").count(),"outline":files.iter().filter(|item|item["form"]=="outline").count(),"reference":value["references"].as_array().unwrap().len()});
        if measure(&mut value)? <= budget {
            return Ok(value);
        }
        if !value["candidates"].as_array().unwrap().is_empty() {
            value["candidates"] = json!([]);
            value["metadata_omitted"] = json!(["candidates"]);
        } else if !value["task"].is_null() {
            value["task"] = Value::Null;
            if value["metadata_omitted"].is_null() {
                value["metadata_omitted"] = json!([]);
            }
            value["metadata_omitted"]
                .as_array_mut()
                .unwrap()
                .push(json!("task"));
        } else if !value["target"]["code"].is_null() {
            value["target"]["code"] = Value::Null;
            if value["metadata_omitted"].is_null() {
                value["metadata_omitted"] = json!([]);
            }
            value["metadata_omitted"]
                .as_array_mut()
                .unwrap()
                .push(json!("target.code"));
        } else if let Some(pos) = value["files"]
            .as_array()
            .unwrap()
            .iter()
            .rposition(|f| f["form"] == "code")
        {
            let hit_path = value["files"][pos]["path"]
                .as_str()
                .unwrap_or("")
                .to_owned();
            let outline = outlines
                .query_map([&hit_path], |row| {
                    Ok(json!({"kind":row.get::<_,String>(0)?,"name":row.get::<_,String>(1)?,"lines":[row.get::<_,u64>(2)?,row.get::<_,u64>(3)?],"signature":row.get::<_,String>(1)?}))
                })
                .map_err(io::Error::other)?
                .collect::<Result<Vec<_>, _>>()
                .map_err(io::Error::other)?;
            if !outline.is_empty() {
                let total: usize = outline_count
                    .query_row([&hit_path], |row| row.get(0))
                    .map_err(io::Error::other)?;
                let entry = value["files"][pos].as_object_mut().unwrap();
                entry.remove("code");
                entry.insert("form".to_owned(), json!("outline"));
                entry.insert("outline".to_owned(), json!(outline));
                if total > OUTLINE_CAP {
                    entry.insert("outline_omitted".to_owned(), json!(total - OUTLINE_CAP));
                }
                if value["metadata_omitted"].is_null() {
                    value["metadata_omitted"] = json!([]);
                }
                let omitted_meta = value["metadata_omitted"].as_array_mut().unwrap();
                if !omitted_meta.iter().any(|item| item == "files.code") {
                    omitted_meta.push(json!("files.code"));
                }
                if value["status"] == "ready" {
                    value["status"] = json!("partial");
                }
            } else {
                let file = value["files"].as_array_mut().unwrap().remove(pos);
                let role = file["role"].as_str().unwrap_or("related");
                let distance = file["distance"].as_u64().unwrap_or(0);
                value["references"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!(format!("{hit_path} {role} {distance}")));
                if value["status"] == "ready" {
                    value["status"] = json!("partial");
                }
            }
        } else if let Some(file) = value["files"].as_array_mut().unwrap().pop() {
            let path = file["path"].as_str().unwrap_or("");
            let role = file["role"].as_str().unwrap_or("related");
            let distance = file["distance"].as_u64().unwrap_or(0);
            let relations = file["relations"]
                .as_array()
                .map(|v| {
                    if v.is_empty() {
                        String::new()
                    } else {
                        format!(
                            " {}",
                            v.iter()
                                .filter_map(Value::as_str)
                                .collect::<Vec<_>>()
                                .join(",")
                        )
                    }
                })
                .unwrap_or_default();
            value["references"]
                .as_array_mut()
                .unwrap()
                .push(json!(format!("{path} {role} {distance}{}", relations)));
            if value["status"] == "ready" {
                value["status"] = json!("partial");
            }
        } else if !value["references"].as_array().unwrap().is_empty() {
            // Largest reference prefix that fits, found by binary search: one tokenizer
            // pass per probe instead of one per dropped reference.
            let all = value["references"].as_array().unwrap().clone();
            let (mut lo, mut hi) = (0_usize, all.len() - 1);
            while lo < hi {
                let mid = (lo + hi).div_ceil(2);
                value["references"] = Value::Array(all[..mid].to_vec());
                if measure(&mut value)? <= budget {
                    lo = mid;
                } else {
                    hi = mid - 1;
                }
            }
            value["references"] = Value::Array(all[..lo].to_vec());
            omitted += all.len() - lo;
            value["omitted"] = json!([{"count":omitted,"reason":"token_budget"}]);
            value["status"] = json!("partial");
        } else {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "metadata exceeds budget",
            ));
        }
    }
}

/// Experimental file context. Counts the entire pretty-printed JSON response.
pub fn context(
    repo: &Path,
    task: &str,
    target: &str,
    budget: usize,
    include_source: bool,
) -> io::Result<Value> {
    if !(256..=16384).contains(&budget) || task.trim().is_empty() || target.trim().is_empty() {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "task and target required; budget must be between 256 and 16384",
        ));
    }
    let connection = open_current(repo)?;
    context_current(&connection, task, target, budget, include_source)
}

fn context_current(
    connection: &Connection,
    task: &str,
    target: &str,
    budget: usize,
    include_source: bool,
) -> io::Result<Value> {
    let snapshot = connection
        .unchecked_transaction()
        .map_err(io::Error::other)?;
    let parse_errors: usize = snapshot
        .query_row("SELECT COUNT(*) FROM file_errors", [], |row| row.get(0))
        .map_err(io::Error::other)?;
    let mut file_stmt = snapshot
        .prepare("SELECT path, source FROM files WHERE path=?1")
        .map_err(io::Error::other)?;
    let file_rows = file_stmt
        .query_map([target], |row| {
            Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
        })
        .map_err(io::Error::other)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(io::Error::other)?;
    let mut rows = Vec::new();
    if let [(path, source)] = file_rows.as_slice() {
        rows.push((
            path.clone(),
            source.clone(),
            1,
            source.lines().count().max(1),
        ));
    } else {
        let leaf = target.rsplit('.').next().unwrap_or(target);
        let mut candidates = snapshot.prepare("SELECT path, start_line, end_line FROM symbols WHERE name=?1 ORDER BY path, start_line LIMIT 10001").map_err(io::Error::other)?;
        let mut source_query = snapshot
            .prepare("SELECT source FROM files WHERE path=?1")
            .map_err(io::Error::other)?;
        let mut cached_path = String::new();
        let mut cached_source = String::new();
        let mut cached_symbols = Vec::new();
        let mut count = 0;
        for candidate in candidates
            .query_map([leaf], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, usize>(1)?,
                    row.get::<_, usize>(2)?,
                ))
            })
            .map_err(io::Error::other)?
        {
            let (path, start, end) = candidate.map_err(io::Error::other)?;
            count += 1;
            if count == 10001 {
                return Err(io::Error::new(
                    ErrorKind::InvalidInput,
                    "too many target candidates",
                ));
            }
            if path != cached_path {
                cached_source = source_query
                    .query_row([&path], |row| row.get(0))
                    .map_err(io::Error::other)?;
                cached_symbols = if target == leaf {
                    Vec::new()
                } else {
                    extract_symbols(&path, &cached_source)?
                };
                cached_path = path.clone();
            }
            if target == leaf
                || cached_symbols.iter().any(|symbol| {
                    symbol.qualified_name == target
                        && symbol.start_line == start
                        && symbol.end_line == end
                })
            {
                rows.push((path, cached_source.clone(), start, end));
                if rows.len() > 1 {
                    break;
                }
            }
        }
    }
    let (path, source, start, end) = match rows.as_slice() {
        [row] => row,
        [] => return Err(io::Error::new(ErrorKind::NotFound, "symbol not found")),
        _ => return Err(io::Error::new(ErrorKind::InvalidInput, "ambiguous symbol")),
    };
    let mut value = json!({
        "schema_version":"csegraph-native-context-v1", "status":if parse_errors > 0 { "partial" } else { "ready" }, "task":task,
        "token_budget":budget, "tokens":0, "target":{"name":target,"path":path,"lines":[start,end]},
        "files":[], "references":[], "omitted":0, "parse_errors":parse_errors, "graph_complete":false, "traversal_limited":false
    });
    let mut omitted = 0_usize;
    if measure(&mut value)? > budget {
        value["task"] = Value::Null;
    }
    if measure(&mut value)? > budget {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "target metadata exceeds budget",
        ));
    }
    if include_source && source.chars().count() > 2 * 1024 * 1024 {
        omitted += 1;
    } else {
        let file = if include_source {
            json!({"path":path,"role":"changed","distance":0,"code":source})
        } else {
            json!({"path":path,"role":"changed","distance":0})
        };
        value["files"].as_array_mut().unwrap().push(file);
        if measure(&mut value)? > budget {
            value["files"].as_array_mut().unwrap().clear();
            omitted += 1;
        }
    }
    let mut seen = HashMap::from([(path.clone(), (0_usize, "changed"))]);
    let mut queue = VecDeque::from([path.clone()]);
    let words = task
        .to_ascii_lowercase()
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|word| !word.is_empty())
        .map(str::to_owned)
        .collect::<Vec<_>>();
    let max_depth = if words.iter().any(|word| word == "immediate")
        || words
            .windows(2)
            .any(|pair| matches!(pair[0].as_str(), "one" | "1") && pair[1] == "hop")
    {
        1
    } else {
        2
    };
    let mut stmt = snapshot.prepare("SELECT target, 'dependency', 'imports' FROM file_edges WHERE source=?1 UNION ALL SELECT source, 'dependent', 'imports' FROM file_edges WHERE target=?1 UNION ALL SELECT DISTINCT target_path, 'dependent', 'tested_by' FROM test_edges WHERE source_path=?1 AND target_path!=source_path UNION ALL SELECT DISTINCT source_path, 'dependent', 'tested_by' FROM test_edges WHERE target_path=?1 AND target_path!=source_path ORDER BY 1 LIMIT 5001").map_err(io::Error::other)?;
    while let Some(current) = queue.pop_front() {
        let (distance, parent_role) = seen[&current];
        if distance >= max_depth {
            continue;
        }
        let rows = stmt
            .query_map([&current], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                ))
            })
            .map_err(io::Error::other)?;
        let mut row_count = 0;
        for row in rows {
            row_count += 1;
            let (next, direction, relation) = row.map_err(io::Error::other)?;
            if seen
                .get(&next)
                .is_some_and(|(seen_distance, _)| *seen_distance == distance + 1)
            {
                if let Some(reference) = value["references"]
                    .as_array_mut()
                    .unwrap()
                    .iter_mut()
                    .find(|item| item["path"] == next)
                {
                    let relations = reference["relations"].as_array_mut().unwrap();
                    if !relations.iter().any(|item| item == &relation) {
                        relations.push(json!(relation));
                        relations.sort_by(|a, b| a.as_str().cmp(&b.as_str()));
                    }
                }
                continue;
            }
            if seen.contains_key(&next) {
                continue;
            }
            if seen.len() >= TRAVERSAL_CAP {
                value["traversal_limited"] = json!(true);
                break;
            }
            let role = if parent_role == "changed" || parent_role == direction {
                if direction == "dependent" {
                    "dependent"
                } else {
                    "dependency"
                }
            } else {
                "related"
            };
            seen.insert(next.clone(), (distance + 1, role));
            queue.push_back(next.clone());
            if seen.len() <= REFERENCE_CAP {
                value["references"].as_array_mut().unwrap().push(
                    json!({"path":next,"role":role,"distance":distance+1,"relations":[relation]}),
                );
            } else {
                omitted += 1;
            }
        }
        if row_count == 5001 {
            value["traversal_limited"] = json!(true);
        }
    }
    value["omitted"] = json!(omitted);
    if omitted > 0 || value["traversal_limited"] == true {
        value["status"] = json!("partial");
    }
    while measure(&mut value)? > budget {
        if value["references"].as_array_mut().unwrap().pop().is_some() {
            omitted += 1;
            value["omitted"] = json!(omitted);
            value["status"] = json!("partial");
        } else if !value["files"].as_array().unwrap().is_empty() {
            value["files"].as_array_mut().unwrap().clear();
            omitted += 1;
            value["omitted"] = json!(omitted);
            value["status"] = json!("partial");
        } else {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "metadata exceeds budget",
            ));
        }
    }
    Ok(value)
}
