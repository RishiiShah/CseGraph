# Changelog

All notable changes to CseGraph are recorded here.

## 2.3.1

### Upgrading from 2.3.0

- Run `csegraph index` once if you used `refresh` with an earlier version, to restore
  `tested_by` and `decorates` edges it dropped.
- Run `csegraph install --platform claude-code` again to add `alwaysLoad` to `.mcp.json`.

### Changed

- `csegraph install --platform claude-code` sets `alwaysLoad: true` on the `.mcp.json` entry,
  so Claude Code loads the CseGraph tool schemas at start. Without it, the agent spent a
  `ToolSearch` call loading them in 31 of 36 measured runs; with it, in 0 of 36, and the agent
  used CseGraph in 35 of 36 runs instead of 31 (`tools/benchmarks/agent_adoption.py`, Haiku
  and Sonnet, `docs/benchmarks.md`). Context tokens per run did not fall. Run
  `csegraph install --platform claude-code` again to update an existing entry.

### Fixed

- `refresh` no longer loses `tested_by` and `decorates` edges. These edges are created while
  writing the test's or the decorated function's file, but refresh deleted them through the
  file they start from, so refreshing `app.py` dropped every edge from it to tests that were not
  re-parsed (for example beyond the 50-dependent limit). Measured by editing 8 files in each of
  10 repositories and comparing with a fresh index (`tools/benchmarks/refresh_consistency.py`):
  48 of 80 refreshes matched before, 80 of 80 now; the losses were 8,008 `tested_by` and 1,728
  `decorates` edges summed over the refreshes. The bug was present in 2.1.1, 2.2.0, and 2.3.0.
  Run `csegraph index` once to rebuild an index that was refreshed with an earlier version.
- The release indexing gate compares the median of 30 cold indexes per tree and fixture, run in
  alternating rounds, instead of one timing each. The one-sample gate failed 2.2.0 and 2.3.0 on
  noise. Measured locally, the median gate failed 0 of 30 runs without a regression and caught
  every simulated 15% and 20% slowdown (`RELEASE.md`). Pull requests now run the same gate
  against the latest release in the benchmark job, and the release no longer re-runs the whole
  adaptive benchmark on the previous tag only to time it.

## 2.3.0

### Upgrading from 2.2.0

- Run `csegraph index` once. The index schema is unchanged (`csegraph-sqlite-v13`) and an
  existing index keeps working, but a rebuild picks up the new Go call edges and shrinks the
  index (an ambiguous call now stores two candidates instead of every definition).

### Changed

- Go method calls on a receiver whose type the source states indirectly reach the right method:
  `x := NewT()` and `x := pkg.NewT()` (from the function's declared result type), `x := v.(*T)`
  and `x, ok := v.(*T)`, `var x = ...`, and a package-level `var` in the same file. Against
  go/types on six repositories recall rose from 0.909 to 0.944 and precision from 0.982 to
  0.984; on names something else shares recall rose from 0.797 to 0.880. Run `csegraph index`
  to pick up the new edges.
- When `graph` truncates a neighbourhood at its edge limit it keeps the queried node's own edges
  first; edges between its neighbours used to sort ahead and push out real callers.
- An ambiguous call stores two of its candidate definitions instead of all of them. The only
  reader uses a call's candidates when there is exactly one and treats two or more as
  ambiguous, so results do not change: edges, occurrences, and symbols hash identically. Each
  `.fit()` call in scikit-learn had stored about 300 ids (up to 25 KB), and these lists were 82%
  of the index. scikit-learn: index 721 to 308 MB, peak memory 881 to 422 MB, index time 15.9 to
  12.8 s; django: 913 to 657 MB, 921 to 752 MB, 26.7 to 24.2 s; hugo (Go) unchanged. Run
  `csegraph index` to shrink an existing index; an old index keeps working.

### Fixed

- The competitor benchmark's peak memory now counts every process of a tool, not only the
  largest one. Graphify extracts in one process per CPU, so its published memory was a third to
  a half of its total; `docs/benchmarks.md` is corrected.

## 2.2.0

### Upgrading from 2.1.1

- Run `csegraph index` once. The index schema is unchanged (`csegraph-sqlite-v13`), but call
  edges are resolved differently for JavaScript and TypeScript (nested functions) and the lookup
  rules changed, so an existing index is stale until it is rebuilt.
- `graph` and `context --target` now prefer an exact-case name. A name that differs from a
  symbol only by case still resolves when nothing matches exactly.
- Rust, Java, and Go repositories are indexed. See the entries below.

### Added

- Go (`.go`) is indexed: types, functions, methods (named `Type.method`, generic receivers
  reduced to the bare type), interface methods, and calls from function literals. `vendor/` and
  `testdata/` are skipped. New runtime dependency: `tree-sitter-go`. Run `csegraph index` on a
  Go repository to use it.
- Go calls resolve from how they were written and from the receiver's written type: a bare call
  reaches the same package only, `pkg.F()` follows the import and the module path in `go.mod`
  (an external import reaches nothing), and `value.M()` reads the receiver's type from a
  parameter, `var`, `x := T{}`, or a receiver field. Against go/types' type-resolved truth on six
  repositories (1,800 targets) micro precision rose from 0.567 to 0.982 and recall moved from
  0.953 to 0.909; for names that something else shares, precision rose from 0.291 to 0.941. See
  `docs/benchmarks.md`.
- `tools/benchmarks/go_ground_truth` (go/types) provides the name-based and type-resolved Go
  truth, and `tools/generate_go_std_names.py` reads the standard library's method names.

- Java (`.java`) is indexed: classes, interfaces, enums (including constant bodies), records,
  nested, inner and anonymous classes, methods, constructors (`Class.<init>`), and overloads as
  separate symbols. Class-level calls (field initializers, static blocks) stay with the class.
  `target/`, `build/`, and `out/` are skipped. New runtime dependency: `tree-sitter-java`. Run
  `csegraph index` on a Java repository to use it.
- Java calls resolve from how they were written and from the receiver's declared type
  (parameter, local, field, `new Foo()`, cast): `names.add(x)` on a `List` is not linked to a
  repository `add`, and `Math.max` is not linked to a repository `max`. Against javac's
  type-resolved truth on six repositories (1,800 targets) micro precision rose from 0.537 to
  0.966 and recall stayed at 0.875 (0.877 before); for names that something else shares,
  precision rose from 0.352 to 0.928. See `docs/benchmarks.md`.
- The wheel size limit in `ci.yml` and `release.yml` rises from 175 KB to 216 KB. The standard
  library name tables that stop a repository method from collecting library callers
  (`csegraph/_core/languages/*_std_members.py`) are about 35 KB compressed.
- `tools/benchmarks/java_ground_truth/JavaTruth.java` (javac) provides both the name-based and
  the type-resolved Java truth, and `tools/generate_java_std_names.py` reads the JDK's instance
  method names by reflection.

- Rust (`.rs`) is indexed: functions, methods (named `Type.method`, with generic and trait
  `impl` blocks reduced to the bare type), structs, enums, unions, traits, nested
  functions, items defined inside item macros (`cfg_time! { pub fn ... }`), and calls
  inside macro arguments (`println!("{}", f(x))`). The `target/` directory is skipped. New
  runtime dependency: `tree-sitter-rust`. Run `csegraph index` on a Rust repository to use it.
- Rust calls resolve from how they were written: `self.go()` and `Self::go()` reach the
  enclosing type, `Type::go()` reaches a repository type's method and never a function when
  `Type` is external, `module::go()` follows module and directory names, and `value.go()` on an
  unknown receiver is not linked to a repository method when the standard library has a
  method of that name (names read from rustdoc, `tools/generate_rust_std_names.py`). Against
  rust-analyzer's type-resolved truth on six repositories (1,800 targets) micro precision
  rose from 0.639 to 0.878 and recall fell from 0.977 to 0.881; for names that something else
  shares, precision rose from 0.389 to 0.693. See `docs/benchmarks.md` for the method, the
  numbers per repository, and what the truth cannot see.
- `tools/benchmarks/semantic_lookup.py` scores caller lookup against type-resolved truth, with
  `tools/benchmarks/rust_semantic_truth.py` (rust-analyzer LSIF) and a `syn`-based name truth
  (`tools/benchmarks/rust_ground_truth`). `tools/bootstrap_language_corpora.py` clones the
  pinned corpora.

### Changed

- `graph` and `context --target` prefer an exact-case symbol name and fall back to a
  case-insensitive match only when nothing matches exactly, so `batch` (a function) is not
  ambiguous with `Batch` (a type). On the Python benchmark this removed a false ambiguity
  between the overloaded `progressbar` function and the `ProgressBar` class (requests, click,
  and fastapi definition rate rose by 0.6 to 1.5 points; JavaScript and TypeScript were
  unchanged).
- A call made outside every function and class, such as a script's
  `if __name__ == "__main__":` block or a top-level statement, is recorded as a `calls`
  edge from the file, so `graph` and `context` list the calling file as a caller. On the
  16-repository benchmark Python caller recall rose from 0.90 to 0.95 and JavaScript and
  TypeScript from 0.56 to 0.63; precision stayed at 1.000. Run `csegraph index` once to
  pick up the new edges in an existing index.

### Fixed

- Unique-name call inference no longer links a call in one language to a definition in
  another (a JavaScript `get_format()` to the Python `get_format`).
- `graph` reports an ambiguity when a module-level function and a method share a
  bare name (`head` and `Session.head`) instead of returning the function silently.
- Indexing a minified bundle no longer stores the whole one-line file as the signature
  and source of every symbol. A 500 KB file of 14,000 functions needed more than 20 GB
  of memory and now needs 94 MB.

### Added

- JavaScript and TypeScript functions declared inside other functions are indexed as
  symbols: `function helper() {}` and `const helper = () => {}` at any depth, including
  inside callbacks, class methods, and anonymous `export default` functions, plus generator
  functions. Each has its own calls, and the enclosing function keeps them too. Two nested
  functions with the same name in one file stay separate symbols. On the benchmark's four
  JavaScript and TypeScript repositories definition rate went from 0.86 to 0.98, caller
  recall from 0.75 to 0.87, and ambiguity reported for duplicate names from 0.44 to 0.85;
  precision stayed at 1.000 and Python results did not change. Run `csegraph index` once
  to pick up the new symbols in an existing index.
- JavaScript and TypeScript functions defined by assignment are indexed as symbols:
  `obj.name = function () {}`, `exports.name = ...`, `X.prototype.name = ...`, and
  `const f = function () {}`. Calls inside them, including inside nested functions and
  parameter defaults, belong to them and not to the file. On the benchmark Express caller
  recall went from 0.16 to 0.87 and JavaScript and TypeScript recall from 0.63 to 0.75.

- `tools/benchmarks/competitor_ops.py` and a rewritten `competitor_lookup.py` compare
  CseGraph with codegraph, CodeGraphContext, and Graphify on lookup accuracy,
  duplicate names, latency, index cost, incremental updates, robustness, and
  determinism, for Python, JavaScript, and TypeScript. Results are in `docs/benchmarks.md`.

## 2.1.1

### Fixed

- Calls inside a nested function, a decorator expression (`@app.errorhandler(400)`),
  a parameter default, or a parameter annotation now belong to the enclosing
  function. Nested functions are not symbols, so these calls were dropped before.
  Classes still stop at method boundaries. Caller recall on the sandbox lookup
  benchmark rose from 0.90 to 0.95; precision stayed at 0.99.

## 2.1.0

### Upgrading from 2.0.1

- Run `csegraph index` once. The index schema is now `csegraph-sqlite-v13`;
  existing indexes report `index_required` and there is no migration.
- `context` returns `csegraph-context-v6` (file contract) by default. Pass
  `--contract symbol` (`contract="symbol"` in MCP) for the 2.0.1 v5 shape.
- In git repositories, only files in the git index are indexed.

### License

- CseGraph is now licensed under the Apache License 2.0. Releases up to and
  including 2.0.1 remain available under the MIT License.

### Changed

- File contract (`csegraph-context-v6`): an ambiguous target now returns only
  `candidates` and a `next` retry instead of packing the top-ranked guess. In a
  45-run agent pilot, the guessed code was unrelated to the task every time.
- Calls through a receiver (`runner.isolated_filesystem()`) or a module attribute
  that reaches a definition through a re-export (`pkg.style()`) now resolve when
  the member name has exactly one definition in the repository. These edges are
  `INFERRED` with confidence 0.6; names shared with built-in types are skipped.
- `graph` resolves a bare method name (`cert_verify`) when exactly one method has
  that name; more than one still returns `ambiguous`.
- Native default `context` contract is now `symbol` (`csegraph-context-v5`,
  800-token budget): target slice only. Select `--contract file` (`contract=file`)
  for `csegraph-context-v6` with a 2000-token budget. Sandbox lookup: same
  correctness (75/96 each), 309 vs 1233 response tokens per correct answer.
- Native index schema is `PRAGMA user_version = 14`. Upgrading from 13 rebuilds
  symbols once on next `index` or refresh; this removes duplicate symbol rows from
  `typing.overload` stubs.
- Native symbol extraction skips `@overload` stubs; only the implementation is indexed.
- Native discovery canonicalizes each parent directory once, not each file.
- Index schema is now `csegraph-sqlite-v13` (adds `file_edges`). Existing indexes
  report `index_required`; run `csegraph index` once. There is no migration.
- Git repositories discover only files in the git index; an empty index discovers
  nothing, and `index` warns when untracked source files were skipped.
- `csegraph install` no longer adds files Git already tracks (such as a shared
  `CLAUDE.md`) to `.gitignore`; `--no-gitignore` skips the `.gitignore` update.
- `named_test` links pick the module whose directory matches the test's and skip
  ambiguous basenames instead of linking every same-named file.
- Benchmarks run only on `sandbox/` repositories and `benchmarks/fixtures/`.
  The `benchmark` install extra, which was empty, is removed.

### Added

- Added `file_context` to refresh results and file-level test links
  (`named_test`, `mentions`).
- Added bidirectional two-hop cascade expansion to impact and structural
  retrieval, including cascade distance in diagnostics.
- Added pushed `context` slices and `impacted_files` to refresh results, so a
  database update and its relevant retrieval happen in one call.
- Added user-facing ATSE-1000 terse prose and internal ATE-1000 compaction.

### Changed

- Reduced exact-target ambiguity thresholds and increased default role
  selection so retrieval returns cascading callers instead of a single match.

### Fixed

- Refresh removes rows for a dependent deleted from disk but not listed in the
  changed paths, and tolerates unreadable dependents.
- Preserve pushed context for deletions, mixed changes, and concurrent refresh
  reuse, including a revision published just before lease acquisition.
- Preserve dependent context when symbols are removed or renamed inside a
  surviving file or dependents connect only through file imports, including reused
  refresh results.
- Report dependent refresh overflow only when another dependent is omitted.
- Continue dependent refresh through files containing only imports; expand
  inferred dispatch and registration references at deeper retrieval hops.
- Preserve direct relationship roles, honor explicit one-hop requests, and keep
  requested dependencies alongside relevant tests within slice limits.
- Skip oversized source slices without hiding smaller context; report missing
  source and reject invalid refresh token budgets before writes.
- Preserve quoted whitespace, code blocks, signatures, and symbol names during
  ATSE/ATE compression.
- Preserve stopword symbol names in path summaries, keep decorator roles
  consistent across retrieval paths, and bound cumulative expansion relationships.
- Offer the `csegraph_graph` continuation for structural wording such as flow,
  routing, dispatch, and registration, not only graph, path, and architecture.

## 2.0.1

### Fixed

- Made exact `tiktoken` counting a runtime dependency so normal installations
  enforce token budgets exactly.
- Made bounded ripgrep benchmark candidate collection stable by sorting paths
  before truncation.

## 2.0.0

### Added

- Added the compact `csegraph-context-v5` response contract with
  status-specific `slices`, `candidates`, `missing`, `next`, `warnings`, and
  opt-in `diagnostics`.
- Added the boolean `diagnostic` context argument. Diagnostic data shares the
  same whole-response token budget as the rest of the response.
- Added versioned compact graph and path responses:
  `csegraph-graph-v2` and `csegraph-path-v2`.
- Added typed `IndexRequiredError` recovery through the public Python facade.
- Added atomic fresh-index replacement with integrity validation and
  failure-safe preservation of the active index.

### Changed

- Locked the CLI to exactly `index`, `refresh`, `context`, `graph`, `path`,
  `status`, `doctor`, `install`, and `serve`.
- Locked MCP to exactly `csegraph_index`, `csegraph_refresh`,
  `csegraph_minimal`, `csegraph_context`, `csegraph_graph`, and
  `csegraph_path`.
- Made every MCP input schema reject unknown properties.
- Standardized continuations as `{tool, arguments?, reason?}`.
- Made `csegraph_context` the direct entry point for ordinary tasks and
  reserved `csegraph_minimal` for explicit health or orientation requests.
- Limited source indexing to Python, JavaScript, and TypeScript.
- Moved benchmark execution to repository-maintainer tools.

### Index compatibility

- Replaced the on-disk format with `csegraph-sqlite-v11`.
- Removed schema migration. Every non-v11 index must be regenerated with
  `csegraph index`.
- Made `files` and `symbols` canonical and exposed their union through the
  zero-storage `entities` SQL view.
- Limited persisted data to retrieval, graph traversal, resolution, summaries,
  freshness coordination, and index metadata.

### Release gates

- Required `pytest -q`, Ruff, and mypy to pass.
- Added contract coverage for every context status, whole-response budgeting,
  diagnostics, JSON/Markdown parity, continuation shape, graph/path output,
  CLI help, MCP schemas, and the public Python facade.
- Added indexing and retrieval coverage for Python, JavaScript, and TypeScript.
