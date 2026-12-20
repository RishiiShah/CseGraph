use rusqlite::OptionalExtension;
use rusqlite::{params, Connection};
use std::io::{self, ErrorKind};
use std::path::{Path, PathBuf};
use std::process::Command;

mod calls;
mod context;
mod symbol_context;
pub use context::{context, ensure_current, file_context, task_context};
pub use symbol_context::symbol_context;

fn db_path(repo: &Path) -> io::Result<PathBuf> {
    let directory = repo.canonicalize()?.join(".csegraph");
    if directory.is_symlink() {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "index directory is a symlink",
        ));
    }
    Ok(directory.join("native-index.db"))
}

/// Build an experimental native index in a separate database.
pub fn build_index(repo: &Path) -> io::Result<()> {
    write_index(repo, false)
}

fn write_index(repo: &Path, incremental: bool) -> io::Result<()> {
    let root = repo.canonicalize()?;
    let paths = discover(&root)?;
    let db = db_path(&root)?;
    if db.is_symlink() {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "index is a symlink",
        ));
    }
    let mut parsed = Vec::new();
    let mut stats: Vec<(String, i64, i64)> = Vec::new();
    for path in paths {
        let rel = path
            .to_str()
            .ok_or_else(|| io::Error::new(ErrorKind::InvalidData, "non-UTF-8 path"))?
            .to_owned();
        let meta = std::fs::metadata(root.join(&path))?;
        stats.push((rel.clone(), meta.len() as i64, mtime_ns(&meta)?));
        let source = std::fs::read_to_string(root.join(&path))?;
        let symbols = if incremental {
            None
        } else {
            Some(indexed_symbols(&rel, &source)?)
        };
        parsed.push((rel, source, symbols));
    }
    std::fs::create_dir_all(db.parent().unwrap())?;
    let new_db = match std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&db)
    {
        Ok(_) => true,
        Err(error) if error.kind() == ErrorKind::AlreadyExists => false,
        Err(error) => return Err(error),
    };
    let mut connection = Connection::open(&db).map_err(io::Error::other)?;
    connection
        .busy_timeout(std::time::Duration::from_millis(5000))
        .map_err(io::Error::other)?;
    let transaction = connection.transaction().map_err(io::Error::other)?;
    let mut rebuild_calls = new_db || !incremental;
    let mut upgrade_symbols = false;
    if !new_db {
        let application_id: i64 = transaction
            .pragma_query_value(None, "application_id", |row| row.get(0))
            .map_err(io::Error::other)?;
        let version: i64 = transaction
            .pragma_query_value(None, "user_version", |row| row.get(0))
            .map_err(io::Error::other)?;
        if application_id != 0x43534547 || !(1..=14).contains(&version) {
            return Err(io::Error::new(
                ErrorKind::InvalidData,
                "unrecognized native index",
            ));
        }
        rebuild_calls |= version < 14;
        // Schema 14 fixed overload-stub symbols; older indexes rebuild symbols once.
        upgrade_symbols = version < 14;
    }
    transaction
        .pragma_update(None, "application_id", 0x43534547_i64)
        .map_err(io::Error::other)?;
    transaction
        .pragma_update(None, "user_version", 14_i64)
        .map_err(io::Error::other)?;
    transaction.execute_batch("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, source TEXT NOT NULL); CREATE TABLE IF NOT EXISTS file_stat (path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL); CREATE TABLE IF NOT EXISTS symbols (path TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, qualified_name TEXT NOT NULL, start_line INTEGER NOT NULL, end_line INTEGER NOT NULL); CREATE INDEX IF NOT EXISTS symbols_path_name ON symbols(path, name); CREATE INDEX IF NOT EXISTS symbols_path_line ON symbols(path, start_line); CREATE TABLE IF NOT EXISTS file_errors (path TEXT PRIMARY KEY, error TEXT NOT NULL); CREATE TABLE IF NOT EXISTS file_edges (source TEXT NOT NULL, target TEXT NOT NULL, PRIMARY KEY (source, target)); CREATE TABLE IF NOT EXISTS raw_calls (path TEXT NOT NULL, source_line INTEGER NOT NULL, callee TEXT NOT NULL, PRIMARY KEY(path, source_line, callee)); CREATE TABLE IF NOT EXISTS symbol_imports (path TEXT NOT NULL, local_name TEXT NOT NULL, target_path TEXT NOT NULL, target_name TEXT NOT NULL, PRIMARY KEY(path, local_name, target_path, target_name)); CREATE TABLE IF NOT EXISTS symbol_edges (source_path TEXT NOT NULL, source_line INTEGER NOT NULL, target_path TEXT NOT NULL, target_line INTEGER NOT NULL, origin TEXT NOT NULL DEFAULT 'EXTRACTED', PRIMARY KEY(source_path, source_line, target_path, target_line)); DELETE FROM file_edges; DELETE FROM symbol_edges;").map_err(io::Error::other)?;
    transaction.execute_batch("CREATE TABLE IF NOT EXISTS raw_inherits (path TEXT NOT NULL, source_line INTEGER NOT NULL, base TEXT NOT NULL, PRIMARY KEY(path, source_line, base)); CREATE TABLE IF NOT EXISTS inherit_edges (source_path TEXT NOT NULL, source_line INTEGER NOT NULL, target_path TEXT NOT NULL, target_line INTEGER NOT NULL, PRIMARY KEY(source_path,source_line,target_path,target_line)); DELETE FROM inherit_edges;").map_err(io::Error::other)?;
    transaction.execute_batch("CREATE TABLE IF NOT EXISTS raw_decorators (path TEXT NOT NULL, source_line INTEGER NOT NULL, name TEXT NOT NULL, PRIMARY KEY(path,source_line,name)); CREATE TABLE IF NOT EXISTS decorator_edges (source_path TEXT NOT NULL, source_line INTEGER NOT NULL, target_path TEXT NOT NULL, target_line INTEGER NOT NULL, PRIMARY KEY(source_path,source_line,target_path,target_line)); CREATE INDEX IF NOT EXISTS decorator_edges_target ON decorator_edges(target_path,target_line); DELETE FROM decorator_edges;").map_err(io::Error::other)?;
    transaction.execute_batch("CREATE TABLE IF NOT EXISTS test_edges (source_path TEXT NOT NULL, source_line INTEGER NOT NULL, target_path TEXT NOT NULL, target_line INTEGER NOT NULL, origin TEXT NOT NULL, PRIMARY KEY(source_path,source_line,target_path,target_line)); CREATE INDEX IF NOT EXISTS test_edges_target ON test_edges(target_path,target_line); DELETE FROM test_edges;").map_err(io::Error::other)?;
    transaction.execute_batch("CREATE INDEX IF NOT EXISTS file_edges_target ON file_edges(target,source); CREATE INDEX IF NOT EXISTS symbol_edges_target ON symbol_edges(target_path,target_line); CREATE INDEX IF NOT EXISTS inherit_edges_target ON inherit_edges(target_path,target_line);").map_err(io::Error::other)?;
    if upgrade_symbols {
        let mut statement = transaction
            .prepare("PRAGMA table_info(symbols)")
            .map_err(io::Error::other)?;
        let columns = statement
            .query_map([], |row| row.get::<_, String>(1))
            .map_err(io::Error::other)?
            .collect::<Result<std::collections::HashSet<_>, _>>()
            .map_err(io::Error::other)?;
        drop(statement);
        if !columns.contains("kind") {
            transaction
                .execute(
                    "ALTER TABLE symbols ADD COLUMN kind TEXT NOT NULL DEFAULT 'function'",
                    [],
                )
                .map_err(io::Error::other)?;
        }
        if !columns.contains("qualified_name") {
            transaction
                .execute(
                    "ALTER TABLE symbols ADD COLUMN qualified_name TEXT NOT NULL DEFAULT ''",
                    [],
                )
                .map_err(io::Error::other)?;
        }
    }
    let has_origin: bool = {
        let mut statement = transaction
            .prepare("PRAGMA table_info(symbol_edges)")
            .map_err(io::Error::other)?;
        let columns = statement
            .query_map([], |row| row.get::<_, String>(1))
            .map_err(io::Error::other)?;
        let names = columns
            .collect::<Result<Vec<_>, _>>()
            .map_err(io::Error::other)?;
        names.iter().any(|name| name == "origin")
    };
    if !has_origin {
        transaction
            .execute_batch(
                "ALTER TABLE symbol_edges ADD COLUMN origin TEXT NOT NULL DEFAULT 'EXTRACTED';",
            )
            .map_err(io::Error::other)?;
    }
    transaction.execute_batch("CREATE INDEX IF NOT EXISTS symbols_name ON symbols(name); CREATE INDEX IF NOT EXISTS symbols_qualified_name ON symbols(qualified_name);").map_err(io::Error::other)?;
    transaction
        .execute("DELETE FROM symbol_imports", [])
        .map_err(io::Error::other)?;
    if !incremental || upgrade_symbols {
        transaction
            .execute_batch("DELETE FROM symbols; DELETE FROM files; DELETE FROM file_errors; DELETE FROM raw_calls; DELETE FROM raw_inherits; DELETE FROM raw_decorators; DELETE FROM symbol_imports;")
            .map_err(io::Error::other)?;
    }
    let mut previous = std::collections::HashMap::new();
    {
        let mut statement = transaction
            .prepare("SELECT path, source FROM files")
            .map_err(io::Error::other)?;
        for row in statement
            .query_map([], |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
            })
            .map_err(io::Error::other)?
        {
            let (path, source) = row.map_err(io::Error::other)?;
            previous.insert(path, source);
        }
    }
    let known_paths: std::collections::HashSet<String> =
        parsed.iter().map(|item| item.0.clone()).collect();
    let mut exports = std::collections::HashMap::new();
    for (path, source, _) in &parsed {
        match javascript_exports(path, source) {
            Ok(names) if !names.is_empty() => {
                exports.insert(path.clone(), names);
            }
            Ok(_) => (),
            Err(error) if error.kind() == ErrorKind::InvalidData => (),
            Err(error) => return Err(error),
        }
    }
    let old_errors = {
        let mut statement = transaction
            .prepare("SELECT path FROM file_errors")
            .map_err(io::Error::other)?;
        let rows = statement
            .query_map([], |row| row.get::<_, String>(0))
            .map_err(io::Error::other)?;
        rows.collect::<Result<std::collections::HashSet<_>, _>>()
            .map_err(io::Error::other)?
    };
    for path in previous.keys().filter(|path| !known_paths.contains(*path)) {
        transaction
            .execute("DELETE FROM symbols WHERE path = ?1", [path])
            .map_err(io::Error::other)?;
        transaction
            .execute("DELETE FROM files WHERE path = ?1", [path])
            .map_err(io::Error::other)?;
        transaction
            .execute("DELETE FROM file_errors WHERE path = ?1", [path])
            .map_err(io::Error::other)?;
        transaction
            .execute("DELETE FROM raw_calls WHERE path = ?1", [path])
            .map_err(io::Error::other)?;
        transaction
            .execute("DELETE FROM raw_inherits WHERE path = ?1", [path])
            .map_err(io::Error::other)?;
        transaction
            .execute("DELETE FROM raw_decorators WHERE path = ?1", [path])
            .map_err(io::Error::other)?;
    }
    for (rel, source, symbols) in parsed {
        let changed = previous.get(&rel) != Some(&source);
        let analysis = if changed {
            Some(match symbols {
                Some(analysis) => analysis,
                None => indexed_symbols(&rel, &source)?,
            })
        } else {
            None
        };
        let has_error = analysis
            .as_ref()
            .map_or_else(|| old_errors.contains(&rel), |(_, error)| error.is_some());
        if changed || rebuild_calls {
            transaction
                .execute("DELETE FROM raw_calls WHERE path = ?1", [&rel])
                .map_err(io::Error::other)?;
            transaction
                .execute("DELETE FROM raw_inherits WHERE path = ?1", [&rel])
                .map_err(io::Error::other)?;
            transaction
                .execute("DELETE FROM raw_decorators WHERE path = ?1", [&rel])
                .map_err(io::Error::other)?;
            if !has_error {
                for decorator in calls::extract_decorators(&rel, &source)? {
                    transaction
                        .execute(
                            "INSERT OR IGNORE INTO raw_decorators VALUES (?1,?2,?3)",
                            params![rel, decorator.source_line, decorator.callee],
                        )
                        .map_err(io::Error::other)?;
                }
                for call in calls::extract_calls(&rel, &source)? {
                    transaction.execute("INSERT OR IGNORE INTO raw_calls(path, source_line, callee) VALUES (?1, ?2, ?3)", params![rel, call.source_line, call.callee]).map_err(io::Error::other)?;
                }
                for base in calls::extract_inherits(&rel, &source)? {
                    transaction.execute("INSERT OR IGNORE INTO raw_inherits(path,source_line,base) VALUES (?1,?2,?3)", params![rel, base.source_line, base.callee]).map_err(io::Error::other)?;
                }
            }
        }
        if !has_error {
            for (local, target_path, target_name) in
                python_import_bindings(&rel, &source, &known_paths)?
            {
                transaction.execute("INSERT OR IGNORE INTO symbol_imports(path,local_name,target_path,target_name) VALUES (?1,?2,?3,?4)", params![rel, local, target_path, target_name]).map_err(io::Error::other)?;
            }
            for (local, target_path, target_name) in
                javascript_import_bindings(&rel, &source, &known_paths, &exports)?
            {
                transaction.execute("INSERT OR IGNORE INTO symbol_imports(path,local_name,target_path,target_name) VALUES (?1,?2,?3,?4)", params![rel, local, target_path, target_name]).map_err(io::Error::other)?;
            }
            for module in python_imports(&rel, &source)? {
                let file = format!("{}.py", module.replace('.', "/"));
                let package = format!("{}/__init__.py", module.replace('.', "/"));
                let targets: Vec<_> = [file, package]
                    .into_iter()
                    .filter(|candidate| known_paths.contains(candidate) && candidate != &rel)
                    .collect();
                if let [target] = targets.as_slice() {
                    transaction
                        .execute(
                            "INSERT OR IGNORE INTO file_edges (source, target) VALUES (?1, ?2)",
                            params![rel, target],
                        )
                        .map_err(io::Error::other)?;
                }
            }
            for target in javascript_imports(&rel, &source, &known_paths)? {
                transaction
                    .execute(
                        "INSERT OR IGNORE INTO file_edges (source, target) VALUES (?1, ?2)",
                        params![rel, target],
                    )
                    .map_err(io::Error::other)?;
            }
        }
        if let Some((symbols, parse_error)) = analysis {
            transaction
                .execute("DELETE FROM symbols WHERE path = ?1", [&rel])
                .map_err(io::Error::other)?;
            transaction
                .execute("DELETE FROM file_errors WHERE path = ?1", [&rel])
                .map_err(io::Error::other)?;
            transaction.execute("INSERT INTO files (path, source) VALUES (?1, ?2) ON CONFLICT(path) DO UPDATE SET source=excluded.source", params![rel, source]).map_err(io::Error::other)?;
            if let Some(error) = parse_error {
                transaction
                    .execute(
                        "INSERT INTO file_errors(path, error) VALUES (?1, ?2)",
                        params![rel, error],
                    )
                    .map_err(io::Error::other)?;
            }
            for symbol in symbols {
                transaction.execute("INSERT INTO symbols (path, name, kind, qualified_name, start_line, end_line) VALUES (?1, ?2, ?3, ?4, ?5, ?6)", params![rel, symbol.name, symbol.kind, symbol.qualified_name, symbol.start_line, symbol.end_line]).map_err(io::Error::other)?;
            }
        }
    }
    transaction.execute_batch("INSERT OR IGNORE INTO symbol_edges(source_path,source_line,target_path,target_line) SELECT c.path, c.source_line, s.path, s.start_line FROM raw_calls c JOIN symbols s ON s.path=c.path AND s.name=c.callee AND s.qualified_name=s.name WHERE NOT EXISTS(SELECT 1 FROM symbol_imports i WHERE i.path=c.path AND i.local_name=c.callee) AND (SELECT COUNT(*) FROM symbols x WHERE x.path=c.path AND x.name=c.callee)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=c.path AND x.start_line=c.source_line)=1; INSERT OR IGNORE INTO symbol_edges(source_path,source_line,target_path,target_line) SELECT c.path,c.source_line,s.path,s.start_line FROM raw_calls c JOIN symbol_imports i ON i.path=c.path AND i.local_name=c.callee JOIN symbols s ON s.path=i.target_path AND s.name=i.target_name AND s.qualified_name=s.name WHERE NOT EXISTS(SELECT 1 FROM symbols x WHERE x.path=c.path AND x.name=c.callee) AND (SELECT COUNT(*) FROM symbol_imports x WHERE x.path=c.path AND x.local_name=c.callee)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=i.target_path AND x.name=i.target_name)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=c.path AND x.start_line=c.source_line)=1; CREATE VIRTUAL TABLE IF NOT EXISTS symbol_search USING fts5(name, path, tokens, tokenize='porter unicode61'); DELETE FROM symbol_search; INSERT INTO symbol_search(name, path, tokens) SELECT name, path, replace(replace(name, '_', ' '), '.', ' ') || ' ' || replace(replace(path, '/', ' '), '_', ' ') FROM symbols;").map_err(io::Error::other)?;
    transaction.execute_batch("INSERT OR IGNORE INTO symbol_edges(source_path,source_line,target_path,target_line,origin) SELECT c.path,c.source_line,t.path,t.start_line,'INFERRED' FROM raw_calls c JOIN symbols s ON s.path=c.path AND s.start_line=c.source_line AND s.kind='method' JOIN symbols t ON t.path=c.path AND t.qualified_name=c.callee AND t.kind='method' JOIN symbols cls ON cls.path=c.path AND cls.kind='class' AND cls.qualified_name=substr(s.qualified_name,1,instr(s.qualified_name,'.')-1) AND cls.qualified_name=cls.name WHERE t.qualified_name=cls.name || '.' || t.name AND (SELECT COUNT(*) FROM symbols x WHERE x.path=c.path AND x.start_line=c.source_line)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=c.path AND x.qualified_name=c.callee)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=c.path AND x.qualified_name=cls.name)=1; INSERT OR IGNORE INTO inherit_edges SELECT c.path,c.source_line,s.path,s.start_line FROM raw_inherits c JOIN symbols s ON s.path=c.path AND s.name=c.base AND s.kind='class' AND s.qualified_name=s.name WHERE NOT EXISTS(SELECT 1 FROM symbol_imports i WHERE i.path=c.path AND i.local_name=c.base) AND (SELECT COUNT(*) FROM symbols x WHERE x.path=c.path AND x.name=c.base)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=c.path AND x.start_line=c.source_line AND x.kind='class')=1; INSERT OR IGNORE INTO inherit_edges SELECT c.path,c.source_line,s.path,s.start_line FROM raw_inherits c JOIN symbol_imports i ON i.path=c.path AND i.local_name=c.base JOIN symbols s ON s.path=i.target_path AND s.name=i.target_name AND s.kind='class' AND s.qualified_name=s.name WHERE NOT EXISTS(SELECT 1 FROM symbols x WHERE x.path=c.path AND x.name=c.base) AND (SELECT COUNT(*) FROM symbol_imports x WHERE x.path=c.path AND x.local_name=c.base)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=i.target_path AND x.name=i.target_name)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=c.path AND x.start_line=c.source_line AND x.kind='class')=1;").map_err(io::Error::other)?;
    transaction.execute_batch("INSERT OR IGNORE INTO decorator_edges SELECT s.path,s.start_line,d.path,d.source_line FROM raw_decorators d JOIN symbols s ON s.path=d.path AND s.name=d.name AND s.qualified_name=s.name WHERE NOT EXISTS(SELECT 1 FROM symbol_imports i WHERE i.path=d.path AND i.local_name=d.name) AND (SELECT COUNT(*) FROM symbols x WHERE x.path=d.path AND x.name=d.name)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=d.path AND x.start_line=d.source_line)=1; INSERT OR IGNORE INTO decorator_edges SELECT s.path,s.start_line,d.path,d.source_line FROM raw_decorators d JOIN symbol_imports i ON i.path=d.path AND i.local_name=d.name JOIN symbols s ON s.path=i.target_path AND s.name=i.target_name AND s.qualified_name=s.name WHERE NOT EXISTS(SELECT 1 FROM symbols x WHERE x.path=d.path AND x.name=d.name) AND (SELECT COUNT(*) FROM symbol_imports x WHERE x.path=d.path AND x.local_name=d.name)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=i.target_path AND x.name=i.target_name)=1 AND (SELECT COUNT(*) FROM symbols x WHERE x.path=d.path AND x.start_line=d.source_line)=1;").map_err(io::Error::other)?;
    let test_calls = {
        let mut statement = transaction.prepare("SELECT e.source_path,e.source_line,e.target_path,e.target_line,e.origin,s.name FROM symbol_edges e JOIN symbols s ON s.path=e.source_path AND s.start_line=e.source_line WHERE e.source_path!=e.target_path OR e.source_line!=e.target_line").map_err(io::Error::other)?;
        let rows = statement
            .query_map([], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, i64>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, i64>(3)?,
                    row.get::<_, String>(4)?,
                    row.get::<_, String>(5)?,
                ))
            })
            .map_err(io::Error::other)?;
        rows.collect::<Result<Vec<_>, _>>()
            .map_err(io::Error::other)?
    };
    for (test_path, test_line, called_path, called_line, origin, name) in test_calls {
        if is_test_symbol(&test_path, &name) {
            transaction.execute("INSERT OR IGNORE INTO test_edges(source_path,source_line,target_path,target_line,origin) VALUES (?1,?2,?3,?4,?5)", params![called_path,called_line,test_path,test_line,origin]).map_err(io::Error::other)?;
        }
    }
    for (rel, size, mtime) in &stats {
        transaction
            .execute(
                "INSERT INTO file_stat(path, size, mtime_ns) VALUES (?1, ?2, ?3) ON CONFLICT(path) DO UPDATE SET size=excluded.size, mtime_ns=excluded.mtime_ns",
                params![rel, size, mtime],
            )
            .map_err(io::Error::other)?;
    }
    transaction.commit().map_err(io::Error::other)
}

fn is_test_symbol(path: &str, name: &str) -> bool {
    let file = Path::new(path);
    let stem = file
        .file_stem()
        .and_then(|stem| stem.to_str())
        .unwrap_or("");
    let python = file.extension().and_then(|ext| ext.to_str()) == Some("py");
    let is_file = path.starts_with("tests/")
        || path.starts_with("test/")
        || path.contains("/__tests__/")
        || path.contains("/__test__/")
        || stem.starts_with("test_")
        || if python {
            stem.ends_with("_test")
        } else {
            path.starts_with("__tests__/") || stem.ends_with(".test") || stem.ends_with(".spec")
        };
    is_file
        && (name.starts_with("test")
            || (!python && (name.starts_with("it") || name.starts_with("describe"))))
}

fn indexed_symbols(path: &str, source: &str) -> io::Result<(Vec<Symbol>, Option<String>)> {
    match extract_symbols(path, source) {
        Ok(symbols) => Ok((symbols, None)),
        Err(error) if error.kind() == ErrorKind::InvalidData => {
            Ok((Vec::new(), Some(error.to_string())))
        }
        Err(error) => Err(error),
    }
}

/// Update changed files in an existing experimental index.
pub fn refresh(repo: &Path) -> io::Result<()> {
    let db = db_path(repo)?;
    if !db.is_file() || db.is_symlink() {
        return Err(io::Error::new(ErrorKind::NotFound, "native index missing"));
    }
    write_index(repo, true)
}

/// Report native index counts and freshness without modifying it.
pub fn status(repo: &Path) -> io::Result<serde_json::Value> {
    let db = db_path(repo)?;
    if !db.is_file() || db.is_symlink() {
        return Err(io::Error::new(ErrorKind::NotFound, "native index missing"));
    }
    let connection = Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(io::Error::other)?;
    let snapshot = connection
        .unchecked_transaction()
        .map_err(io::Error::other)?;
    let fresh = match validate_snapshot(repo, &snapshot) {
        Ok(()) => true,
        Err(error) if error.kind() == ErrorKind::InvalidData => false,
        Err(error) => return Err(error),
    };
    let counts: (i64, i64, i64) = snapshot.query_row("SELECT (SELECT COUNT(*) FROM files), (SELECT COUNT(*) FROM symbols), (SELECT COUNT(*) FROM file_edges)", [], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?))).map_err(io::Error::other)?;
    let version: i64 = snapshot
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(io::Error::other)?;
    let symbol_edges: i64 = if version >= 4 {
        snapshot
            .query_row("SELECT COUNT(*) FROM symbol_edges", [], |row| row.get(0))
            .map_err(io::Error::other)?
    } else {
        0
    };
    let inherit_edges: i64 = if version >= 8 {
        snapshot
            .query_row("SELECT COUNT(*) FROM inherit_edges", [], |row| row.get(0))
            .map_err(io::Error::other)?
    } else {
        0
    };
    let decorator_edges: i64 = if version >= 13 {
        snapshot
            .query_row("SELECT COUNT(*) FROM decorator_edges", [], |row| row.get(0))
            .map_err(io::Error::other)?
    } else {
        0
    };
    let test_edges: i64 = if version >= 12 {
        snapshot
            .query_row("SELECT COUNT(*) FROM test_edges", [], |row| row.get(0))
            .map_err(io::Error::other)?
    } else {
        0
    };
    let parse_errors: Option<i64> = if version >= 3 {
        Some(
            snapshot
                .query_row("SELECT COUNT(*) FROM file_errors", [], |row| row.get(0))
                .map_err(io::Error::other)?,
        )
    } else {
        None
    };
    Ok(
        serde_json::json!({"files_indexed":counts.0,"symbols_indexed":counts.1,"edges_indexed":counts.2 + symbol_edges + inherit_edges + test_edges + decorator_edges,"fresh":fresh,"parse_errors":parse_errors,"graph_complete":false,"schema_version":version}),
    )
}

fn javascript_imports(
    path: &str,
    source: &str,
    known: &std::collections::HashSet<String>,
) -> io::Result<Vec<String>> {
    let language = match Path::new(path).extension().and_then(|part| part.to_str()) {
        Some("js" | "jsx" | "mjs" | "cjs") => tree_sitter_javascript::LANGUAGE,
        Some("ts") => tree_sitter_typescript::LANGUAGE_TYPESCRIPT,
        Some("tsx") => tree_sitter_typescript::LANGUAGE_TSX,
        _ => return Ok(Vec::new()),
    };
    let mut parser = tree_sitter::Parser::new();
    parser
        .set_language(&language.into())
        .map_err(io::Error::other)?;
    let tree = parser
        .parse(source, None)
        .ok_or_else(|| io::Error::other("parse failed"))?;
    fn walk(node: tree_sitter::Node<'_>, source: &str, found: &mut Vec<String>) {
        if matches!(node.kind(), "import_statement" | "export_statement") {
            if let Some(specifier) = node.child_by_field_name("source") {
                if let Ok(text) = specifier.utf8_text(source.as_bytes()) {
                    if text.len() >= 2 && (text.starts_with('"') || text.starts_with('\'')) {
                        found.push(text[1..text.len() - 1].to_owned());
                    }
                }
            }
        }
        let mut cursor = node.walk();
        for child in node.named_children(&mut cursor) {
            walk(child, source, found);
        }
    }
    let mut imports = Vec::new();
    walk(tree.root_node(), source, &mut imports);
    let mut resolved = Vec::new();
    for import in imports {
        if let Some(target) = resolve_javascript_module(path, &import, known) {
            resolved.push(target);
        }
    }
    Ok(resolved)
}

fn resolve_javascript_module(
    path: &str,
    import: &str,
    known: &std::collections::HashSet<String>,
) -> Option<String> {
    if !import.starts_with("./") && !import.starts_with("../") {
        return None;
    }
    let mut parts: Vec<&str> = path.split('/').collect();
    parts.pop();
    for part in import.split('/') {
        match part {
            "." | "" => (),
            ".." => {
                parts.pop()?;
            }
            other => parts.push(other),
        }
    }
    let base = parts.join("/");
    let mut candidates = vec![base.clone()];
    for ext in ["ts", "tsx", "js", "jsx", "mjs", "cjs"] {
        candidates.push(format!("{base}.{ext}"));
        candidates.push(format!("{base}/index.{ext}"));
    }
    let matches: Vec<_> = candidates
        .into_iter()
        .filter(|candidate| known.contains(candidate) && candidate != path)
        .collect();
    match matches.as_slice() {
        [target] => Some(target.clone()),
        _ => None,
    }
}

fn is_javascript(path: &str) -> bool {
    matches!(
        Path::new(path).extension().and_then(|part| part.to_str()),
        Some("js" | "jsx" | "mjs" | "cjs" | "ts" | "tsx")
    )
}

fn javascript_exports(path: &str, source: &str) -> io::Result<std::collections::HashSet<String>> {
    let mut names = std::collections::HashSet::new();
    if !is_javascript(path) {
        return Ok(names);
    }
    let tree = parse_tree(path, source)?;
    let root = tree.root_node();
    let mut cursor = root.walk();
    for node in root
        .named_children(&mut cursor)
        .filter(|node| node.kind() == "export_statement")
    {
        if let Some(declaration) = node.child_by_field_name("declaration") {
            if matches!(
                declaration.kind(),
                "function_declaration" | "generator_function_declaration" | "class_declaration"
            ) {
                if let Some(name) = declaration
                    .child_by_field_name("name")
                    .and_then(|node| node.utf8_text(source.as_bytes()).ok())
                {
                    names.insert(name.to_owned());
                }
            }
        }
    }
    fn remove_rebound(
        node: tree_sitter::Node<'_>,
        source: &str,
        names: &mut std::collections::HashSet<String>,
    ) {
        if matches!(
            node.kind(),
            "function_declaration"
                | "function_expression"
                | "arrow_function"
                | "class_declaration"
                | "method_definition"
        ) {
            return;
        }
        if matches!(
            node.kind(),
            "assignment_expression" | "augmented_assignment_expression" | "update_expression"
        ) {
            if let Some(left) = node
                .child_by_field_name("left")
                .or_else(|| node.child_by_field_name("argument"))
            {
                if let Ok(name) = left.utf8_text(source.as_bytes()) {
                    names.remove(name);
                }
            }
        }
        let mut cursor = node.walk();
        for child in node.named_children(&mut cursor) {
            remove_rebound(child, source, names);
        }
    }
    remove_rebound(root, source, &mut names);
    Ok(names)
}

fn javascript_import_bindings(
    path: &str,
    source: &str,
    known: &std::collections::HashSet<String>,
    exports: &std::collections::HashMap<String, std::collections::HashSet<String>>,
) -> io::Result<Vec<(String, String, String)>> {
    if !is_javascript(path) {
        return Ok(Vec::new());
    }
    let tree = parse_tree(path, source)?;
    let root = tree.root_node();
    let mut cursor = root.walk();
    let mut bindings = Vec::new();
    fn collect(
        node: tree_sitter::Node<'_>,
        source: &str,
        target: &str,
        type_only: bool,
        exports: &std::collections::HashMap<String, std::collections::HashSet<String>>,
        bindings: &mut Vec<(String, String, String)>,
    ) {
        if node.kind() == "import_specifier" {
            let name = node
                .child_by_field_name("name")
                .and_then(|node| node.utf8_text(source.as_bytes()).ok());
            let local = node
                .child_by_field_name("alias")
                .and_then(|node| node.utf8_text(source.as_bytes()).ok())
                .or(name);
            if let (Some(name), Some(local)) = (name, local) {
                let is_type = type_only
                    || node
                        .utf8_text(source.as_bytes())
                        .is_ok_and(|text| text.trim_start().starts_with("type "));
                let resolved = !is_type
                    && exports
                        .get(target)
                        .is_some_and(|names| names.contains(name));
                bindings.push((
                    local.to_owned(),
                    if resolved {
                        target.to_owned()
                    } else {
                        String::new()
                    },
                    name.to_owned(),
                ));
            }
            return;
        }
        let mut cursor = node.walk();
        for child in node.named_children(&mut cursor) {
            collect(child, source, target, type_only, exports, bindings);
        }
    }
    for node in root
        .named_children(&mut cursor)
        .filter(|node| node.kind() == "import_statement")
    {
        let target = node
            .child_by_field_name("source")
            .and_then(|node| node.utf8_text(source.as_bytes()).ok())
            .and_then(|text| text.get(1..text.len().saturating_sub(1)))
            .and_then(|import| resolve_javascript_module(path, import, known))
            .unwrap_or_default();
        let type_only = node
            .utf8_text(source.as_bytes())
            .is_ok_and(|text| text.trim_start().starts_with("import type "));
        collect(node, source, &target, type_only, exports, &mut bindings);
    }
    Ok(bindings)
}

fn python_imports(path: &str, source: &str) -> io::Result<Vec<String>> {
    if !path.ends_with(".py") {
        return Ok(Vec::new());
    }
    let mut parser = tree_sitter::Parser::new();
    parser
        .set_language(&tree_sitter_python::LANGUAGE.into())
        .map_err(io::Error::other)?;
    let tree = parser
        .parse(source, None)
        .ok_or_else(|| io::Error::other("parse failed"))?;
    fn walk(node: tree_sitter::Node<'_>, source: &str, found: &mut Vec<String>) {
        if node.kind() == "import_from_statement" {
            if let Some(module) = node.child_by_field_name("module_name") {
                if let Ok(name) = module.utf8_text(source.as_bytes()) {
                    found.push(name.to_owned());
                }
            }
        } else if node.kind() == "import_statement" {
            let mut cursor = node.walk();
            for child in node.named_children(&mut cursor) {
                let module = if child.kind() == "aliased_import" {
                    child.child_by_field_name("name")
                } else {
                    Some(child)
                };
                if let Some(module) = module.filter(|node| node.kind() == "dotted_name") {
                    if let Ok(name) = module.utf8_text(source.as_bytes()) {
                        found.push(name.to_owned());
                    }
                }
            }
        }
        let mut cursor = node.walk();
        for child in node.named_children(&mut cursor) {
            walk(child, source, found);
        }
    }
    let mut found = Vec::new();
    walk(tree.root_node(), source, &mut found);
    Ok(found
        .into_iter()
        .filter_map(|name| normalize_python_module(path, &name))
        .collect())
}

fn normalize_python_module(path: &str, name: &str) -> Option<String> {
    let package: Vec<_> = Path::new(path)
        .parent()
        .into_iter()
        .flat_map(|parent| parent.components())
        .filter_map(|component| component.as_os_str().to_str())
        .collect();
    let dots = name.bytes().take_while(|byte| *byte == b'.').count();
    if dots == 0 {
        return Some(name.to_owned());
    }
    if dots > package.len() + 1 {
        return None;
    }
    let mut parts = package[..package.len() + 1 - dots].to_vec();
    let suffix = &name[dots..];
    if !suffix.is_empty() {
        parts.push(suffix);
    }
    if parts.is_empty() {
        None
    } else {
        Some(parts.join("."))
    }
}

fn python_import_bindings(
    path: &str,
    source: &str,
    known: &std::collections::HashSet<String>,
) -> io::Result<Vec<(String, String, String)>> {
    if !path.ends_with(".py") {
        return Ok(Vec::new());
    }
    let tree = parse_tree(path, source)?;
    let root = tree.root_node();
    let mut cursor = root.walk();
    let mut result = Vec::new();
    for node in root
        .named_children(&mut cursor)
        .filter(|node| node.kind() == "import_from_statement")
    {
        let module = node
            .child_by_field_name("module_name")
            .and_then(|node| node.utf8_text(source.as_bytes()).ok())
            .and_then(|name| normalize_python_module(path, name));
        let target = module
            .map(|module| {
                let stem = module.replace('.', "/");
                let candidates: Vec<_> = [format!("{stem}.py"), format!("{stem}/__init__.py")]
                    .into_iter()
                    .filter(|candidate| known.contains(candidate))
                    .collect();
                match candidates.as_slice() {
                    [path] => path.clone(),
                    _ => String::new(),
                }
            })
            .unwrap_or_default();
        let mut cursor = node.walk();
        for import in node.children_by_field_name("name", &mut cursor) {
            let name = if import.kind() == "aliased_import" {
                import.child_by_field_name("name")
            } else {
                Some(import)
            };
            let alias = if import.kind() == "aliased_import" {
                import.child_by_field_name("alias")
            } else {
                name
            };
            if let (Some(name), Some(alias)) = (name, alias) {
                if let (Ok(name), Ok(alias)) = (
                    name.utf8_text(source.as_bytes()),
                    alias.utf8_text(source.as_bytes()),
                ) {
                    result.push((alias.to_owned(), target.clone(), name.to_owned()));
                }
            }
        }
    }
    Ok(result)
}

pub fn file_dependencies(repo: &Path, path: &str) -> io::Result<Vec<String>> {
    let db = db_path(repo)?;
    if !db.is_file() || db.is_symlink() {
        return Err(io::Error::new(ErrorKind::NotFound, "native index missing"));
    }
    let connection = Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(io::Error::other)?;
    validate_snapshot(repo, &connection)?;
    let exists: bool = connection
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM files WHERE path = ?1)",
            [path],
            |row| row.get(0),
        )
        .map_err(io::Error::other)?;
    if !exists {
        return Err(io::Error::new(ErrorKind::NotFound, "file not indexed"));
    }
    let mut statement = connection
        .prepare("SELECT target FROM file_edges WHERE source = ?1 ORDER BY target")
        .map_err(io::Error::other)?;
    let values = statement
        .query_map([path], |row| row.get(0))
        .map_err(io::Error::other)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(io::Error::other)?;
    Ok(values)
}

/// Find a directed path through the experimental file-import graph.
pub fn file_path(repo: &Path, source: &str, target: &str) -> io::Result<Option<Vec<String>>> {
    let db = db_path(repo)?;
    if !db.is_file() || db.is_symlink() {
        return Err(io::Error::new(ErrorKind::NotFound, "native index missing"));
    }
    let connection = Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(io::Error::other)?;
    validate_snapshot(repo, &connection)?;
    for path in [source, target] {
        let exists: bool = connection
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM files WHERE path = ?1)",
                [path],
                |row| row.get(0),
            )
            .map_err(io::Error::other)?;
        if !exists {
            return Err(io::Error::new(ErrorKind::NotFound, "file not indexed"));
        }
    }
    let mut queue = std::collections::VecDeque::from([source.to_owned()]);
    let mut parents =
        std::collections::HashMap::<String, Option<String>>::from([(source.to_owned(), None)]);
    let mut statement = connection
        .prepare("SELECT target FROM file_edges WHERE source = ?1 ORDER BY target")
        .map_err(io::Error::other)?;
    while let Some(current) = queue.pop_front() {
        if current == target {
            let mut path = Vec::new();
            let mut cursor = Some(current);
            while let Some(node) = cursor {
                cursor = parents[&node].clone();
                path.push(node);
            }
            path.reverse();
            return Ok(Some(path));
        }
        for row in statement
            .query_map([&current], |row| row.get::<_, String>(0))
            .map_err(io::Error::other)?
        {
            let next = row.map_err(io::Error::other)?;
            if !parents.contains_key(&next) {
                if parents.len() >= 5000 {
                    return Err(io::Error::other("traversal limit reached"));
                }
                parents.insert(next.clone(), Some(current.clone()));
                queue.push_back(next);
            }
        }
    }
    Ok(None)
}

/// Find a path through resolved same-file calls between uniquely named symbols.
pub fn symbol_path(repo: &Path, source: &str, target: &str) -> io::Result<Option<Vec<String>>> {
    context::ensure_current(repo)?;
    let db = db_path(repo)?;
    if !db.is_file() || db.is_symlink() {
        return Err(io::Error::new(ErrorKind::NotFound, "native index missing"));
    }
    let connection = Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(io::Error::other)?;
    let snapshot = connection
        .unchecked_transaction()
        .map_err(io::Error::other)?;
    validate_snapshot(repo, &snapshot)?;
    let resolve = |name: &str| -> io::Result<(String, i64)> {
        let mut statement = snapshot.prepare("SELECT path, start_line FROM symbols WHERE name=?1 ORDER BY path,start_line LIMIT 2").map_err(io::Error::other)?;
        let rows = statement
            .query_map([name], |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?))
            })
            .map_err(io::Error::other)?
            .collect::<Result<Vec<_>, _>>()
            .map_err(io::Error::other)?;
        match rows.as_slice() {
            [row] => Ok(row.clone()),
            [] => Err(io::Error::new(ErrorKind::NotFound, "symbol not found")),
            _ => Err(io::Error::new(ErrorKind::InvalidInput, "ambiguous symbol")),
        }
    };
    let start = resolve(source)?;
    let end = resolve(target)?;
    let mut queue = std::collections::VecDeque::from([start.clone()]);
    let mut parents = std::collections::HashMap::from([(start.clone(), None)]);
    let mut names = std::collections::HashMap::from([(start, source.to_owned())]);
    let mut statement = snapshot.prepare("SELECT e.target_path, e.target_line, s.name FROM (SELECT source_path,source_line,target_path,target_line FROM symbol_edges UNION SELECT source_path,source_line,target_path,target_line FROM inherit_edges UNION SELECT source_path,source_line,target_path,target_line FROM test_edges UNION SELECT source_path,source_line,target_path,target_line FROM decorator_edges) e JOIN symbols s ON s.path=e.target_path AND s.start_line=e.target_line WHERE e.source_path=?1 AND e.source_line=?2 ORDER BY e.target_path,e.target_line").map_err(io::Error::other)?;
    while let Some(current) = queue.pop_front() {
        if current == end {
            let mut result = Vec::new();
            let mut cursor = Some(current);
            while let Some(node) = cursor {
                result.push(names[&node].clone());
                cursor = parents[&node].clone();
            }
            result.reverse();
            return Ok(Some(result));
        }
        for row in statement
            .query_map(params![current.0, current.1], |row| {
                Ok((
                    (row.get::<_, String>(0)?, row.get::<_, i64>(1)?),
                    row.get::<_, String>(2)?,
                ))
            })
            .map_err(io::Error::other)?
        {
            let (next, name) = row.map_err(io::Error::other)?;
            if !parents.contains_key(&next) {
                if parents.len() >= 5000 {
                    return Err(io::Error::other("traversal limit reached"));
                }
                parents.insert(next.clone(), Some(current.clone()));
                names.insert(next.clone(), name);
                queue.push_back(next);
            }
        }
    }
    Ok(None)
}

fn mtime_ns(meta: &std::fs::Metadata) -> io::Result<i64> {
    let since_epoch = meta
        .modified()?
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(io::Error::other)?;
    Ok(since_epoch.as_nanos() as i64)
}

/// Freshness check: stat each file against the stored size and mtime; read and compare
/// source only when the stat differs. Keeps the common case O(files) stat calls, not O(bytes).
fn validate_snapshot(repo: &Path, connection: &Connection) -> io::Result<()> {
    let root = repo.canonicalize()?;
    let paths = discover(&root)?;
    let mut statement = connection
        .prepare("SELECT path FROM files ORDER BY path")
        .map_err(io::Error::other)?;
    let stored: Vec<String> = statement
        .query_map([], |row| row.get::<_, String>(0))
        .map_err(io::Error::other)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(io::Error::other)?;
    if paths.len() != stored.len() {
        return Err(io::Error::new(
            ErrorKind::InvalidData,
            "index is stale; rebuild required",
        ));
    }
    let mut stat_query = connection
        .prepare("SELECT size, mtime_ns FROM file_stat WHERE path=?1")
        .map_err(io::Error::other)?;
    let mut source_query = connection
        .prepare("SELECT source FROM files WHERE path=?1")
        .map_err(io::Error::other)?;
    for (path, stored_path) in paths.iter().zip(stored) {
        if path != Path::new(&stored_path) {
            return Err(io::Error::new(
                ErrorKind::InvalidData,
                "index is stale; rebuild required",
            ));
        }
        let meta = std::fs::metadata(root.join(path))?;
        let key = stored_path.as_str();
        let stat_matches = stat_query
            .query_row([key], |row| {
                Ok((row.get::<_, i64>(0)?, row.get::<_, i64>(1)?))
            })
            .optional()
            .map_err(io::Error::other)?
            .is_some_and(|(size, mtime)| {
                size == meta.len() as i64 && mtime == mtime_ns(&meta).unwrap_or(-1)
            });
        if stat_matches {
            continue;
        }
        let source: String = source_query
            .query_row([key], |row| row.get(0))
            .map_err(io::Error::other)?;
        if std::fs::read_to_string(root.join(path))? != source {
            return Err(io::Error::new(
                ErrorKind::InvalidData,
                "index is stale; rebuild required",
            ));
        }
    }
    Ok(())
}

/// Read an exact symbol's indexed source from the experimental native database.
pub fn get_context(repo: &Path, name: &str) -> io::Result<String> {
    let db = db_path(repo)?;
    if !db.is_file() || db.is_symlink() {
        return Err(io::Error::new(ErrorKind::NotFound, "native index missing"));
    }
    let connection = Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(io::Error::other)?;
    validate_snapshot(repo, &connection)?;
    let mut statement = connection.prepare("SELECT f.path, f.source FROM files f JOIN symbols s ON f.path = s.path WHERE s.name = ?1 ORDER BY f.path, s.start_line LIMIT 2").map_err(io::Error::other)?;
    let rows = statement
        .query_map([name], |row| {
            Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
        })
        .map_err(io::Error::other)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(io::Error::other)?;
    match rows.as_slice() {
        [(path, source)] => {
            let root = repo.canonicalize()?;
            let current = root.join(path).canonicalize()?;
            if !current.starts_with(&root) || std::fs::read_to_string(current)? != *source {
                return Err(io::Error::new(
                    ErrorKind::InvalidData,
                    "index is stale; rebuild required",
                ));
            }
            Ok(source.clone())
        }
        [] => Err(io::Error::new(ErrorKind::NotFound, "symbol not found")),
        _ => Err(io::Error::new(ErrorKind::InvalidInput, "ambiguous symbol")),
    }
}

#[derive(Debug, PartialEq, Eq)]
pub struct Symbol {
    pub name: String,
    pub kind: String,
    pub qualified_name: String,
    pub start_line: usize,
    pub end_line: usize,
}

pub fn extract_symbols(path: &str, source: &str) -> io::Result<Vec<Symbol>> {
    let tree = parse_tree(path, source)?;
    let mut symbols = Vec::new();
    collect_symbols(tree.root_node(), source, &mut symbols, &mut Vec::new());
    Ok(symbols)
}

fn parse_tree(path: &str, source: &str) -> io::Result<tree_sitter::Tree> {
    let extension = Path::new(path).extension().and_then(|value| value.to_str());
    let language = match extension {
        Some("py") => tree_sitter_python::LANGUAGE,
        Some("js" | "jsx" | "mjs" | "cjs") => tree_sitter_javascript::LANGUAGE,
        Some("ts") => tree_sitter_typescript::LANGUAGE_TYPESCRIPT,
        Some("tsx") => tree_sitter_typescript::LANGUAGE_TSX,
        _ => {
            return Err(io::Error::new(
                ErrorKind::Unsupported,
                "unsupported language",
            ))
        }
    };
    let mut parser = tree_sitter::Parser::new();
    parser
        .set_language(&language.into())
        .map_err(io::Error::other)?;
    let tree = parser
        .parse(source, None)
        .ok_or_else(|| io::Error::other("parse failed"))?;
    if tree.root_node().has_error() {
        return Err(io::Error::new(
            ErrorKind::InvalidData,
            "source contains syntax errors",
        ));
    }
    Ok(tree)
}

fn collect_symbols(
    node: tree_sitter::Node<'_>,
    source: &str,
    symbols: &mut Vec<Symbol>,
    scope: &mut Vec<(String, &'static str)>,
) {
    let is_function_variable = node.kind() == "variable_declarator"
        && node.child_by_field_name("value").is_some_and(|value| {
            matches!(
                value.kind(),
                "arrow_function" | "function_expression" | "generator_function"
            )
        });
    let mut pushed = false;
    // typing.overload stubs repeat the name; index only the implementation.
    let is_overload_stub = node.kind() == "function_definition"
        && node.parent().is_some_and(|parent| {
            parent.kind() == "decorated_definition" && {
                let mut cursor = parent.walk();
                let found = parent.named_children(&mut cursor).any(|child| {
                    child.kind() == "decorator"
                        && child
                            .utf8_text(source.as_bytes())
                            .is_ok_and(|text| text.trim_end().ends_with("overload"))
                });
                found
            }
        });
    if !is_overload_stub
        && (is_function_variable
            || matches!(
                node.kind(),
                "function_definition"
                    | "function_declaration"
                    | "class_definition"
                    | "class_declaration"
                    | "method_definition"
            ))
    {
        if let Some(name) = node.child_by_field_name("name") {
            if let Ok(name) = name.utf8_text(source.as_bytes()) {
                let kind = if matches!(node.kind(), "class_definition" | "class_declaration") {
                    "class"
                } else if node.kind() == "method_definition"
                    || scope.last().is_some_and(|(_, kind)| *kind == "class")
                {
                    "method"
                } else {
                    "function"
                };
                scope.push((name.to_owned(), kind));
                pushed = true;
                symbols.push(Symbol {
                    name: name.to_owned(),
                    kind: kind.to_owned(),
                    qualified_name: scope
                        .iter()
                        .map(|(name, _)| name.as_str())
                        .collect::<Vec<_>>()
                        .join("."),
                    start_line: node.start_position().row + 1,
                    end_line: node.end_position().row + 1,
                });
            }
        }
    }
    let mut cursor = node.walk();
    for child in node.named_children(&mut cursor) {
        collect_symbols(child, source, symbols, scope);
    }
    if pushed {
        scope.pop();
    }
}

/// Discover supported files without executing repository code.
pub fn discover(repo: &Path) -> io::Result<Vec<PathBuf>> {
    let root = repo.canonicalize()?;
    let mut builder = ignore::gitignore::GitignoreBuilder::new(&root);
    let ignore_file = root.join(".csegraphignore");
    if ignore_file.exists() {
        if let Some(error) = builder.add(ignore_file) {
            return Err(io::Error::other(error));
        }
    }
    let matcher = builder.build().map_err(io::Error::other)?;
    // One spawn for tracked files doubles as the repository probe.
    let cached = Command::new("git")
        .current_dir(&root)
        .args(["ls-files", "--cached", "--recurse-submodules", "-z"])
        .output();
    let mut candidates = Vec::new();
    if cached.as_ref().is_ok_and(|output| output.status.success()) {
        let untracked = Command::new("git")
            .current_dir(&root)
            .args(["ls-files", "--others", "--exclude-standard", "-z"])
            .output()?;
        for output in [cached?, untracked] {
            if !output.status.success() {
                return Err(io::Error::other(
                    String::from_utf8_lossy(&output.stderr).into_owned(),
                ));
            }
            for item in output
                .stdout
                .split(|byte| *byte == 0)
                .filter(|item| !item.is_empty())
            {
                let name = std::str::from_utf8(item)
                    .map_err(|_| io::Error::new(ErrorKind::InvalidData, "non-UTF-8 filename"))?;
                candidates.push(PathBuf::from(name));
            }
        }
    } else {
        if root
            .ancestors()
            .any(|ancestor| ancestor.join(".git").exists())
        {
            return Err(match cached {
                Ok(output) => {
                    io::Error::other(String::from_utf8_lossy(&output.stderr).into_owned())
                }
                Err(error) => error,
            });
        }
        let mut walk = ignore::WalkBuilder::new(&root);
        walk.hidden(false)
            .require_git(false)
            .add_custom_ignore_filename(".csegraphignore");
        walk.filter_entry(|entry| {
            !entry.file_type().is_some_and(|kind| kind.is_dir())
                || entry.depth() == 0
                || !entry.file_name().to_string_lossy().starts_with('.')
        });
        for entry in walk.build() {
            let entry = entry.map_err(io::Error::other)?;
            if entry.file_type().is_some_and(|kind| kind.is_file()) {
                candidates.push(
                    entry
                        .path()
                        .strip_prefix(&root)
                        .map_err(io::Error::other)?
                        .to_path_buf(),
                );
            }
        }
    }
    let include = root.join(".csegraphinclude");
    if include.exists() {
        let mut patterns = globset::GlobSetBuilder::new();
        for line in std::fs::read_to_string(include)?.lines().map(str::trim) {
            if line.is_empty() || line.starts_with('#') || line.starts_with('!') {
                continue;
            }
            let path = Path::new(line);
            if path.is_absolute()
                || path
                    .components()
                    .any(|part| !matches!(part, std::path::Component::Normal(_)))
            {
                continue;
            }
            patterns.add(
                globset::GlobBuilder::new(line)
                    .literal_separator(true)
                    .build()
                    .map_err(io::Error::other)?,
            );
        }
        let patterns = patterns.build().map_err(io::Error::other)?;
        let mut walk = ignore::WalkBuilder::new(&root);
        walk.standard_filters(false).follow_links(false);
        walk.filter_entry(|entry| {
            entry.depth() == 0 || !matches!(entry.file_name().to_str(), Some(".git" | ".csegraph"))
        });
        for entry in walk.build() {
            let entry = entry.map_err(io::Error::other)?;
            if !entry.file_type().is_some_and(|kind| kind.is_file()) {
                continue;
            }
            let path = entry.path().strip_prefix(&root).map_err(io::Error::other)?;
            if !safe_include(path)
                || entry.metadata().map_err(io::Error::other)?.len() > 2 * 1024 * 1024
            {
                continue;
            }
            if path
                .ancestors()
                .any(|ancestor| !ancestor.as_os_str().is_empty() && patterns.is_match(ancestor))
            {
                candidates.push(path.to_path_buf());
            }
        }
    }
    let mut paths = Vec::new();
    let mut parents = std::collections::HashMap::new();
    for path in candidates {
        if !matches!(
            path.extension().and_then(|v| v.to_str()),
            Some("py" | "js" | "jsx" | "mjs" | "cjs" | "ts" | "tsx")
        ) {
            continue;
        }
        let full = root.join(&path);
        if matcher
            .matched_path_or_any_parents(&full, false)
            .is_ignore()
            || full.is_symlink()
            || !full.is_file()
            || !parent_inside(&mut parents, &root, &full)?
        {
            continue;
        }
        paths.push(path);
    }
    paths.sort();
    paths.dedup();
    Ok(paths)
}

/// Canonicalize each parent directory once; a non-symlink file is inside the root
/// exactly when its parent directory is.
fn parent_inside(
    cache: &mut std::collections::HashMap<PathBuf, bool>,
    root: &Path,
    full: &Path,
) -> io::Result<bool> {
    let parent = full.parent().unwrap_or(root).to_path_buf();
    if let Some(inside) = cache.get(&parent) {
        return Ok(*inside);
    }
    let inside = parent.canonicalize()?.starts_with(root);
    cache.insert(parent, inside);
    Ok(inside)
}

fn safe_include(path: &Path) -> bool {
    let name = path
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_lowercase();
    if matches!(
        name.as_str(),
        ".env"
            | ".npmrc"
            | ".pypirc"
            | "credentials"
            | "credentials.json"
            | "id_dsa"
            | "id_ed25519"
            | "id_rsa"
            | "secrets"
            | "secrets.json"
    ) || name.starts_with(".env.")
        || [".key", ".pem", ".p12", ".pfx", ".jks", ".keystore"]
            .iter()
            .any(|suffix| name.ends_with(suffix))
    {
        return false;
    }
    !path.components().any(|part| {
        matches!(
            part.as_os_str().to_string_lossy().to_lowercase().as_str(),
            "secret" | "secrets" | "credential" | "credentials" | "private-keys"
        )
    })
}
