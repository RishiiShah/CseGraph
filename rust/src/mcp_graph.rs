use rusqlite::{params, Connection, OpenFlags};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap, VecDeque};
use std::io;
use std::path::Path;

#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd, Hash)]
struct Key(String, Option<i64>);

#[derive(Clone)]
struct Node {
    key: Key,
    id: String,
    name: String,
    kind: String,
    end: Option<i64>,
}
impl Node {
    fn view(&self, step: bool) -> Value {
        let mut value = json!({"kind":self.kind,"name":self.name,"path":self.key.0});
        value[if step { "node_id" } else { "id" }] = json!(self.id);
        if let (Some(start), Some(end)) = (self.key.1, self.end) {
            value["line_range"] = json!([start, end]);
        }
        value
    }
}
#[derive(Clone)]
struct Edge {
    source: Node,
    target: Node,
    relation: &'static str,
    tier: String,
}
impl Edge {
    fn view(&self) -> Value {
        json!({"source":self.source.id,"target":self.target.id,"relation":self.relation})
    }
    fn graph_view(&self) -> Value {
        let mut value = self.view();
        if self.tier == "INFERRED" {
            value["confidence"] = Value::Null;
            value["confidence_tier"] = json!("INFERRED");
        }
        value
    }
    fn key(&self) -> (Key, Key, &'static str) {
        (
            self.source.key.clone(),
            self.target.key.clone(),
            self.relation,
        )
    }
}

struct Graph {
    db: Connection,
    relations: Vec<String>,
    tiers: Vec<String>,
}
impl Graph {
    fn open(repo: &Path, args: &serde_json::Map<String, Value>) -> io::Result<Self> {
        let tiers = strings(args, "confidence_tiers");
        if tiers
            .iter()
            .any(|tier| !matches!(tier.as_str(), "EXTRACTED" | "INFERRED" | "AMBIGUOUS"))
        {
            return Err(io::Error::other("unknown confidence tier"));
        }
        csegraph_native::ensure_current(repo)?;
        let db_path = repo.canonicalize()?.join(".csegraph/native-index.db");
        let db = Connection::open_with_flags(db_path, OpenFlags::SQLITE_OPEN_READ_ONLY)
            .map_err(io::Error::other)?;
        db.execute_batch("BEGIN").map_err(io::Error::other)?;
        Ok(Self {
            db,
            relations: strings(args, "relations"),
            tiers,
        })
    }
    fn includes(&self, relation: &str) -> bool {
        self.relations.is_empty() || self.relations.iter().any(|item| item == relation)
    }
    fn node(&self, key: &Key) -> io::Result<Node> {
        if let Some(line) = key.1 {
            let (name,kind,qualified,end): (String,String,String,i64) = self.db.query_row("SELECT name,kind,qualified_name,end_line FROM symbols WHERE path=?1 AND start_line=?2", params![key.0,line], |r| Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?))).map_err(io::Error::other)?;
            Ok(Node {
                key: key.clone(),
                id: format!("symbol::{}::{}::{}", key.0, kind, qualified),
                name: if kind == "method" { qualified } else { name },
                kind,
                end: Some(end),
            })
        } else {
            Ok(Node {
                key: key.clone(),
                id: format!("file::{}", key.0),
                name: Path::new(&key.0)
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .into_owned(),
                kind: "file".into(),
                end: None,
            })
        }
    }
    fn resolve(&self, input: &str) -> io::Result<Node> {
        let candidate = input
            .strip_prefix("file::")
            .unwrap_or(input)
            .trim_start_matches("./");
        let path: Option<String> = self
            .db
            .query_row("SELECT path FROM files WHERE path=?1", [candidate], |row| {
                row.get(0)
            })
            .optional()
            .map_err(io::Error::other)?;
        if let Some(path) = path {
            return self.node(&Key(path, None));
        }
        let mut statement = self.db.prepare("SELECT path,start_line FROM symbols WHERE name=?1 COLLATE NOCASE OR qualified_name=?1 COLLATE NOCASE OR ('symbol::' || path || '::' || kind || '::' || qualified_name)=?1 ORDER BY path,start_line LIMIT 2").map_err(io::Error::other)?;
        let mut rows = statement.query([input]).map_err(io::Error::other)?;
        let mut matches = Vec::new();
        while let Some(row) = rows.next().map_err(io::Error::other)? {
            let path: String = row.get(0).map_err(io::Error::other)?;
            let line: i64 = row.get(1).map_err(io::Error::other)?;
            matches.push(Key(path, Some(line)));
            if matches.len() > 1 {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "ambiguous symbol",
                ));
            }
        }
        match matches.first() {
            Some(key) => self.node(key),
            None => Err(io::Error::new(io::ErrorKind::NotFound, "node not found")),
        }
    }
    fn edges(&self, key: &Key) -> io::Result<Vec<Edge>> {
        let mut edges = Vec::new();
        let mut push = |source: Key, target: Key, relation, tier: String| -> io::Result<()> {
            if !self.tiers.is_empty() && !self.tiers.contains(&tier) {
                return Ok(());
            }
            edges.push(Edge {
                source: self.node(&source)?,
                target: self.node(&target)?,
                relation,
                tier,
            });
            Ok(())
        };
        if key.1.is_none() {
            if self.includes("imports")
                && (self.tiers.is_empty() || self.tiers.iter().any(|tier| tier == "EXTRACTED"))
            {
                let mut s=self.db.prepare("SELECT source,target FROM file_edges WHERE source=?1 OR target=?1 ORDER BY source,target LIMIT 4001").map_err(io::Error::other)?;
                let rows = s
                    .query_map([&key.0], |r| {
                        Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
                    })
                    .map_err(io::Error::other)?;
                for row in rows {
                    let (a, b) = row.map_err(io::Error::other)?;
                    push(Key(a, None), Key(b, None), "imports", "EXTRACTED".into())?;
                }
            }
            if self.includes("tested_by") {
                let mut s = self.db.prepare("SELECT source_path,target_path,CASE WHEN MAX(origin='EXTRACTED')=1 THEN 'EXTRACTED' ELSE 'INFERRED' END FROM test_edges WHERE source_path!=target_path AND (source_path=?1 OR target_path=?1) AND (?2=1 OR (origin='EXTRACTED' AND ?3=1) OR (origin='INFERRED' AND ?4=1)) GROUP BY source_path,target_path ORDER BY source_path,target_path LIMIT 4001").map_err(io::Error::other)?;
                let rows = s
                    .query_map(
                        params![
                            key.0,
                            self.tiers.is_empty(),
                            self.tiers.iter().any(|tier| tier == "EXTRACTED"),
                            self.tiers.iter().any(|tier| tier == "INFERRED")
                        ],
                        |r| {
                            Ok((
                                r.get::<_, String>(0)?,
                                r.get::<_, String>(1)?,
                                r.get::<_, String>(2)?,
                            ))
                        },
                    )
                    .map_err(io::Error::other)?;
                for row in rows {
                    let (source, target, tier) = row.map_err(io::Error::other)?;
                    push(Key(source, None), Key(target, None), "tested_by", tier)?;
                }
            }
        } else {
            for (relation, table) in [
                ("calls", "symbol_edges"),
                ("inherits", "inherit_edges"),
                ("tested_by", "test_edges"),
                ("decorates", "decorator_edges"),
            ] {
                if !self.includes(relation) {
                    continue;
                }
                let origin = if table == "symbol_edges" || table == "test_edges" {
                    "origin"
                } else {
                    "'EXTRACTED'"
                };
                let sql=format!("SELECT source_path,source_line,target_path,target_line,{origin} FROM {table} WHERE ((source_path=?1 AND source_line=?2) OR (target_path=?1 AND target_line=?2)) AND (?3=1 OR ({origin}='EXTRACTED' AND ?4=1) OR ({origin}='INFERRED' AND ?5=1)) ORDER BY source_path,source_line,target_path,target_line LIMIT 4001");
                let mut s = self.db.prepare(&sql).map_err(io::Error::other)?;
                let rows = s
                    .query_map(
                        params![
                            key.0,
                            key.1,
                            self.tiers.is_empty(),
                            self.tiers.iter().any(|tier| tier == "EXTRACTED"),
                            self.tiers.iter().any(|tier| tier == "INFERRED")
                        ],
                        |r| {
                            Ok((
                                r.get::<_, String>(0)?,
                                r.get::<_, i64>(1)?,
                                r.get::<_, String>(2)?,
                                r.get::<_, i64>(3)?,
                                r.get::<_, String>(4)?,
                            ))
                        },
                    )
                    .map_err(io::Error::other)?;
                for row in rows {
                    let (a, b, c, d, tier) = row.map_err(io::Error::other)?;
                    push(Key(a, Some(b)), Key(c, Some(d)), relation, tier)?;
                }
            }
        }
        Ok(edges)
    }
}
use rusqlite::OptionalExtension;
fn strings(args: &serde_json::Map<String, Value>, key: &str) -> Vec<String> {
    args.get(key)
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_owned)
        .collect()
}

pub fn neighborhood(repo: &Path, args: &serde_json::Map<String, Value>) -> io::Result<Value> {
    let graph = Graph::open(repo, args)?;
    let node_name = args
        .get("node")
        .and_then(Value::as_str)
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "node must be a string"))?;
    let start = graph.resolve(node_name)?;
    let depth = args.get("depth").and_then(Value::as_u64).unwrap_or(1);
    let mut nodes = BTreeMap::from([(start.key.clone(), start.clone())]);
    let mut edges = BTreeMap::new();
    let mut frontier = vec![start.key.clone()];
    let mut truncated = false;
    for _ in 0..depth {
        let mut next = Vec::new();
        for key in frontier {
            let adjacent = graph.edges(&key)?;
            if adjacent.len() > 4000 {
                truncated = true;
            }
            for edge in adjacent.into_iter().take(4000) {
                for node in [&edge.source, &edge.target] {
                    if !nodes.contains_key(&node.key) {
                        if nodes.len() >= 100 {
                            truncated = true;
                            continue;
                        }
                        nodes.insert(node.key.clone(), node.clone());
                        next.push(node.key.clone());
                    }
                }
                if nodes.contains_key(&edge.source.key) && nodes.contains_key(&edge.target.key) {
                    edges.insert(edge.key(), edge);
                }
            }
        }
        frontier = next;
    }
    // Include edges between all selected nodes, including edges not traversed on the last level.
    for key in nodes.keys() {
        let adjacent = graph.edges(key)?;
        if adjacent.len() > 4000 {
            truncated = true;
        }
        for edge in adjacent.into_iter().take(4000) {
            if nodes.contains_key(&edge.source.key) && nodes.contains_key(&edge.target.key) {
                edges.insert(edge.key(), edge);
            }
        }
    }
    let selected: Vec<_> = edges
        .values()
        .filter(|edge| nodes.contains_key(&edge.source.key) && nodes.contains_key(&edge.target.key))
        .take(201)
        .collect();
    if selected.len() > 200 {
        truncated = true;
    }
    let mut summary = format!(
        "{} entities, {} edges within depth {} around '{}'.",
        nodes.len(),
        selected.len().min(200),
        depth,
        start.name
    );
    if truncated {
        summary.push_str(" Result truncated to focused-query limits.");
    }
    let mut result = json!({"schema_version":"csegraph-graph-v2","target":start.id,"nodes":nodes.values().map(|n|n.view(false)).collect::<Vec<_>>(),"graph_complete":false,"summary":summary,"total_nodes":nodes.len()});
    if depth != 1 {
        result["depth"] = json!(depth);
    }
    if truncated {
        result["truncated"] = json!(true);
    }
    if !selected.is_empty() {
        result["total_edges"] = json!(selected.len().min(200));
        result["edges"] = json!(selected
            .iter()
            .take(200)
            .map(|e| e.graph_view())
            .collect::<Vec<_>>());
    }
    Ok(result)
}

pub fn path(repo: &Path, args: &serde_json::Map<String, Value>) -> io::Result<Value> {
    let graph = Graph::open(repo, args)?;
    let source_name = args
        .get("source")
        .and_then(Value::as_str)
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "source must be a string"))?;
    let target_name = args
        .get("target")
        .and_then(Value::as_str)
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "target must be a string"))?;
    let start = graph.resolve(source_name)?;
    let end = graph.resolve(target_name)?;
    let mut queue = VecDeque::from([(start.key.clone(), 0)]);
    let mut visited = BTreeSet::from([start.key.clone()]);
    let mut parents: HashMap<Key, (Key, Edge)> = HashMap::new();
    let mut found = start.key == end.key;
    while let Some((key, depth)) = queue.pop_front() {
        if found || depth >= 15 || visited.len() >= 2000 {
            break;
        }
        for edge in graph.edges(&key)?.into_iter().take(4000) {
            let next = if edge.source.key == key {
                edge.target.key.clone()
            } else {
                edge.source.key.clone()
            };
            if visited.insert(next.clone()) {
                parents.insert(next.clone(), (key.clone(), edge));
                if next == end.key {
                    found = true;
                    break;
                }
                queue.push_back((next, depth + 1));
                if visited.len() >= 2000 {
                    break;
                }
            }
        }
    }
    let mut result = json!({"schema_version":"csegraph-path-v2","source":start.id,"target":end.id,"found":found,"graph_complete":false});
    if found {
        let mut keys = vec![end.key.clone()];
        let mut edges = Vec::new();
        let mut cursor = end.key.clone();
        while cursor != start.key {
            let (previous, edge) = parents[&cursor].clone();
            edges.push(edge);
            keys.push(previous.clone());
            cursor = previous;
        }
        keys.reverse();
        edges.reverse();
        let nodes = keys
            .iter()
            .map(|key| graph.node(key))
            .collect::<io::Result<Vec<_>>>()?;
        result["length"] = json!(edges.len());
        result["nodes"] = json!(nodes.iter().map(|n| n.view(true)).collect::<Vec<_>>());
        let names = nodes
            .iter()
            .map(|n| n.name.as_str())
            .collect::<Vec<_>>()
            .join(" → ");
        result["summary"] = json!(format!("{names} ({} hops)", edges.len()));
        if !edges.is_empty() {
            result["edges"] = json!(edges.iter().map(Edge::view).collect::<Vec<_>>());
        }
    } else {
        result["summary"] = json!(format!("No path: '{source_name}' ↛ '{target_name}'."));
    }
    Ok(result)
}
