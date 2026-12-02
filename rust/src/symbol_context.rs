use crate::{db_path, file_context, validate_snapshot};
use rusqlite::{params, Connection, OpenFlags, OptionalExtension};
use serde_json::{json, Value};
use std::{io, io::ErrorKind, path::Path};

fn tokens(value: &Value) -> io::Result<usize> {
    Ok(tiktoken_rs::o200k_base_singleton()
        .encode_ordinary(&serde_json::to_string_pretty(value).map_err(io::Error::other)?)
        .len())
}

/// Return the compact symbol-oriented context contract.
pub fn symbol_context(
    repo: &Path,
    task: &str,
    target: Option<&str>,
    budget: usize,
    source_mode: &str,
    task_kind: &str,
    diagnostic: bool,
) -> io::Result<Value> {
    if !(256..=16384).contains(&budget)
        || !matches!(source_mode, "auto" | "always" | "never")
        || !matches!(
            task_kind,
            "auto" | "edit" | "understand" | "review" | "test-impact"
        )
    {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "invalid source mode or task kind",
        ));
    }
    let resolved = file_context(repo, task, target, 16384, false)?;
    let mut result = json!({"schema_version":"csegraph-context-v5", "status":"ready", "slices":[], "graph_complete":false});
    if !matches!(resolved["status"].as_str(), Some("ready" | "partial")) {
        result["status"] = if resolved["status"] == "needs_target" {
            json!(if resolved["candidates"]
                .as_array()
                .is_some_and(|items| !items.is_empty())
            {
                "ambiguous"
            } else {
                "not_found"
            })
        } else {
            resolved["status"].clone()
        };
        if result["status"] == "ambiguous" {
            let connection =
                Connection::open_with_flags(db_path(repo)?, OpenFlags::SQLITE_OPEN_READ_ONLY)
                    .map_err(io::Error::other)?;
            let mut candidates = Vec::new();
            for item in resolved["candidates"].as_array().into_iter().flatten() {
                let id = item["id"].as_str().unwrap_or("");
                let row: Option<Value> = connection.query_row("SELECT name,kind,path,start_line,end_line FROM symbols WHERE ('symbol::' || path || '::' || kind || '::' || qualified_name)=?1", [id], |r| Ok(json!({"id":id,"name":r.get::<_,String>(0)?,"kind":r.get::<_,String>(1)?,"path":r.get::<_,String>(2)?,"lines":[r.get::<_,u64>(3)?,r.get::<_,u64>(4)?]}))).optional().map_err(io::Error::other)?;
                if let Some(row) = row {
                    candidates.push(row);
                }
            }
            if !candidates.is_empty() {
                result["candidates"] = json!(candidates);
            }
            result["next"] = json!({"tool":"csegraph_context","reason":"Retry with one candidate ID as target."});
        } else if !resolved["next"].is_null() {
            result["next"] = resolved["next"].clone();
        }
        return Ok(result);
    }
    let path = resolved["target"]["path"]
        .as_str()
        .ok_or_else(|| io::Error::other("missing target path"))?;
    let start = resolved["target"]["lines"][0]
        .as_u64()
        .ok_or_else(|| io::Error::new(ErrorKind::InvalidInput, "symbol target required"))?;
    let connection = Connection::open_with_flags(db_path(repo)?, OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(io::Error::other)?;
    validate_snapshot(repo, &connection)?;
    let target_row: (String, String, u64) = connection.query_row("SELECT name,kind,end_line FROM symbols WHERE path=?1 AND start_line=?2 ORDER BY qualified_name LIMIT 1", params![path,start], |r| Ok((r.get(0)?,r.get(1)?,r.get(2)?))).map_err(io::Error::other)?;
    result["target"] = json!({"id":resolved["target"]["id"],"name":target_row.0,"path":path,"lines":[start,target_row.2]});
    if resolved["status"] == "partial" {
        result["status"] = json!("partial");
    }
    let mut rows = vec![(
        path.to_owned(),
        start,
        target_row.2,
        target_row.0.clone(),
        "target",
    )];
    let lower = task.to_lowercase();
    let impact = [
        "caller",
        "depend",
        "test",
        "impact",
        "change",
        "edit",
        "refactor",
        "trace",
        "relationship",
        "graph",
    ]
    .iter()
    .any(|word| lower.contains(word))
        || matches!(task_kind, "edit" | "review" | "test-impact");
    if impact {
        let mut stmt = connection.prepare("SELECT s.path,s.start_line,s.end_line,s.name,CASE WHEN e.target_path=?1 AND e.target_line=?2 THEN 'caller' ELSE 'dependency' END FROM symbol_edges e JOIN symbols s ON (s.path=e.source_path AND s.start_line=e.source_line AND e.target_path=?1 AND e.target_line=?2) OR (s.path=e.target_path AND s.start_line=e.target_line AND e.source_path=?1 AND e.source_line=?2) ORDER BY s.path,s.start_line LIMIT 50").map_err(io::Error::other)?;
        let found = stmt
            .query_map(params![path, start], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, u64>(1)?,
                    r.get::<_, u64>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                ))
            })
            .map_err(io::Error::other)?;
        for row in found {
            let (p, s, e, n, role) = row.map_err(io::Error::other)?;
            if p == path && s == start {
                continue;
            }
            let is_test = p.starts_with("tests/") || n.starts_with("test_");
            let role = if is_test {
                "test"
            } else if role == "caller" {
                "caller"
            } else {
                "dependency"
            };
            if !rows
                .iter()
                .any(|(old_p, old_s, _, _, _)| *old_p == p && *old_s == s)
            {
                rows.push((p, s, e, n, role));
            }
        }
    }
    for (p, s, e, n, role) in rows {
        let include = source_mode == "always" || (source_mode == "auto" && role == "target");
        let code = if include {
            let source: String = connection
                .query_row("SELECT source FROM files WHERE path=?1", [&p], |r| r.get(0))
                .map_err(io::Error::other)?;
            let code = source
                .split_inclusive('\n')
                .skip(s.saturating_sub(1) as usize)
                .take(e.saturating_sub(s) as usize + 1)
                .collect::<String>();
            if source_mode == "auto"
                && impact
                && task_kind != "edit"
                && !lower.contains("edit")
                && !lower.contains("change")
            {
                code.lines()
                    .next()
                    .map_or(String::new(), |line| format!("{line}\n"))
            } else {
                code
            }
        } else {
            String::new()
        };
        let slice = json!({"path":p,"lines":[s,e],"symbol":n,"role":role,"code":code});
        result["slices"].as_array_mut().unwrap().push(slice);
        let required = tokens(&result)?;
        if required > budget {
            result["slices"].as_array_mut().unwrap().pop();
            if role == "target" && include {
                result["status"] = json!("insufficient");
                result["missing"] = json!([{"kind":"target_source","path":p,"lines":[s,e],"required_budget":required}]);
                result["next"] = json!({"tool":"csegraph_context","arguments":{"task":task,"repo":repo,"target":resolved["target"]["id"],"token_budget":required.min(16384)},"reason":"The complete target symbol does not fit the current budget."});
                break;
            }
        }
    }
    if diagnostic {
        result["diagnostics"] = json!({"target":{"id":resolved["target"]["id"],"name":target_row.0,"kind":target_row.1,"path":path,"lines":[start,target_row.2]},"usage":{"budget":budget,"encoding":"o200k_base","cache":"disabled"}});
        if tokens(&result)? > budget {
            result.as_object_mut().unwrap().remove("diagnostics");
        }
    }
    while tokens(&result)? > budget {
        if result.as_object_mut().unwrap().remove("next").is_some() {
            continue;
        }
        if result
            .as_object_mut()
            .unwrap()
            .remove("candidates")
            .is_some()
        {
            continue;
        }
        if result.get("missing").is_some() {
            result["missing"] = json!([{"kind":"response_budget"}]);
            break;
        }
        break;
    }
    Ok(result)
}
