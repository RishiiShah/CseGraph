# CseGraph

CseGraph is a local-first context system for coding agents. It indexes a
repository into SQLite, retrieves the smallest useful code slices for a task,
and exposes focused graph expansion only when structural evidence is needed.

CseGraph 2.0 is a hard compatibility cutoff:

- the index schema is `csegraph-sqlite-v13`;
- an index created by another schema must be rebuilt with `csegraph index`;
- there is no schema migration path;
- indexed source languages are Python, JavaScript, and TypeScript;
- the public surface is nine CLI commands and six strict MCP tools.

## Install

An experimental Python-free Rust runtime is available as a local npm package.
Build and package it on the target machine:

```bash
cargo build --release --manifest-path rust/Cargo.toml
mkdir -p /tmp/csegraph-package
node npm/pack.mjs rust/target/release/csegraph-native /tmp/csegraph-package
npm install /tmp/csegraph-package/*.tgz
```

The package includes a Node launcher and a platform-specific native executable;
neither requires Python or Rust. Its graph coverage and
CLI/MCP response contracts remain incomplete; see [native port](rust/README.md).

The existing Python release remains available:

CseGraph requires Python 3.10 or newer.

```bash
python -m pip install csegraph
```

Create a fresh index:

```bash
csegraph index /path/to/repository
```

Retrieve task-specific context:

```bash
csegraph context "Fix stale cache invalidation" \
  --repo /path/to/repository \
  --target Cache.invalidate \
  --token-budget 800 \
  --format markdown
```

Register the MCP server for a supported coding client:

```bash
csegraph install /path/to/repository --platform codex
```

Install adds machine-local setup files to `.gitignore`.
Files Git already tracks stay shared.
Pass `--no-gitignore` to skip the `.gitignore` update.

## CLI

The CLI has exactly nine commands:

| Command | Purpose |
|---|---|
| `csegraph index` | Build and atomically install a fresh v13 index. |
| `csegraph refresh` | Apply changed and deleted files to an existing v13 index. |
| `csegraph context` | Retrieve compact, budgeted task context. |
| `csegraph graph` | Inspect a focused graph neighborhood. |
| `csegraph path` | Find a focused dependency path. |
| `csegraph status` | Report index health and freshness. |
| `csegraph doctor` | Diagnose MCP client setup. |
| `csegraph install` | Register CseGraph with an MCP client. |
| `csegraph serve` | Start the MCP stdio server. |

Run `csegraph --help` or `csegraph <command> --help` for accepted arguments.

## Agent workflow

Call `csegraph_context` for coding tasks.
Use `csegraph_minimal` for index health or repository orientation.
Use graph/path tools when focused structural evidence is needed.
Refresh returns changed and impacted context in the same call.

| MCP tool | Purpose |
|---|---|
| `csegraph_index` | Build a fresh repository index. |
| `csegraph_refresh` | Refresh files and return impacted context. |
| `csegraph_minimal` | Report health or repository orientation. |
| `csegraph_context` | Retrieve task-specific context. |
| `csegraph_graph` | Inspect a focused neighborhood. |
| `csegraph_path` | Find a dependency path. |

Every MCP input schema rejects unknown properties.

## Context defaults

| Operation | Default response | Token budget |
|---|---|---:|
| `context` | Symbol contract v5 | 800 |
| `context --contract file` | File contract v6 | 2000 |
| `refresh` | Symbol context plus optional file context | 1600 |

Budgets accept integers from 256 through 16384 and bound the complete serialized
response. Partial output includes omission metadata.
See [architecture and contracts](docs/architecture.md) for fields, limits, and freshness behavior.

## Documentation

- [Architecture](docs/architecture.md): indexing, refresh, response contracts, and open work.
- [Benchmarks](docs/benchmarks.md): measured results, limitations, and reproduction.
- [ATSE-1000](docs/standards/ATSE-1000.md): user-facing prose.
- [ATE-1000](docs/standards/ATE-1000.md): stored and internal text.
- [Contributing](CONTRIBUTING.md): development workflow.
- [Releases](RELEASE.md): release procedure.

## Development

```bash
python -m pip install -e ".[test,dev]"
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

Generated indexes, caches, reports, clones, build outputs, and dependencies are
ignored by git.

## Privacy

Indexing, retrieval, refresh, and MCP operation run locally without executing
indexed code. Tiktoken may download its public vocabulary on a cache miss.
Offline retrieval requires a populated tokenizer cache; `TIKTOKEN_CACHE_DIR`
selects its location.

## License

Apache License 2.0. See [LICENSE](LICENSE).
