# Changelog

All notable changes to CseGraph are recorded here.

## Unreleased

### Added
- Source indexing for C, C++, C#, Ruby, PHP, Kotlin, and Swift. Each ships as a
  Tree-sitter grammar dependency with symbol, call, and import extraction.
  Caller lookup is name-based; these languages have no compiler-resolved
  benchmark yet, unlike Rust, Java, and Go.

### Changed
- `context` with a `target` that names several definitions now lists only those
  definitions, without unrelated full-text matches, and includes their lines.
  It also includes their code when every body fits the budget, so the agent can
  often skip the retry. The status is still `ambiguous`. This applies to the file contract.

### Fixed
- `context` with a `target` that matches nothing no longer resolves to unrelated code
  that happens to match the task text. The file contract returns `needs_target` and
  the symbol contract returns `ambiguous`, each with task-text candidates.

### Removed
- The experimental, unpublished Rust runtime (`rust/`), its npm packaging (`npm/`),
  and its CI jobs and lookup benchmarks. Indexing of Rust source files is unchanged.

## 2.3.1

### Upgrading from 2.3.0

- Run `csegraph index` once if you used `refresh` with an earlier version.
  This restores `tested_by` and `decorates` edges that version dropped.
- Run `csegraph install --platform claude-code` again to add `alwaysLoad` to `.mcp.json`.

### Changed

- `csegraph install --platform claude-code` sets `alwaysLoad: true` on the `.mcp.json` entry.
  Claude Code then loads CseGraph tool schemas at start.
  Without it, the agent used a `ToolSearch` call to load schemas in 31 of 36 measured runs.
  With it, the agent needed a `ToolSearch` call in 0 of 36 runs.
  The agent used CseGraph in 35 of 36 runs instead of 31.
  This measurement covers Haiku and Sonnet (`tools/benchmarks/agent_adoption.py`, `docs/benchmarks.md`).
  Context tokens per run did not fall.
  Run `csegraph install --platform claude-code` again to update an existing entry.

### Fixed

- `refresh` no longer loses `tested_by` and `decorates` edges.
  Writers create these edges while writing the test's or decorated function's file.
  Refresh deleted them through the file they start from.
  Refreshing `app.py` dropped every edge to tests that were not re-parsed.
  This includes tests beyond the 50-dependent limit.
  A measurement edited 8 files in each of 10 repositories and compared with a fresh index
  (`tools/benchmarks/refresh_consistency.py`).
  Before, 48 of 80 refreshes matched; now 80 of 80 match.
  The losses were 8,008 `tested_by` and 1,728 `decorates` edges summed over the refreshes.
  The bug was present in 2.1.1, 2.2.0, and 2.3.0.
  Run `csegraph index` once to rebuild an index refreshed with an earlier version.
- The release indexing gate compares the median of 30 cold indexes per tree and fixture.
  It runs alternating rounds instead of one timing each.
  The one-sample gate failed 2.2.0 and 2.3.0 on noise.
  Locally, the median gate failed 0 of 30 runs without a regression.
  It caught every simulated 15% and 20% slowdown (`RELEASE.md`).
  Pull requests now run the same gate against the latest release in the benchmark job.
  The release no longer re-runs the whole adaptive benchmark on the previous tag only to time it.

## 2.3.0

### Upgrading from 2.2.0

- Run `csegraph index` once.
  The index schema is unchanged (`csegraph-sqlite-v13`), and an existing index keeps working.
  A rebuild picks up the new Go call edges and shrinks the index.
  An ambiguous call now stores two candidates instead of every definition.

### Changed

- Go method calls on indirectly typed receivers now reach the right method.
  Sources include `x := NewT()` and `x := pkg.NewT()` from the declared result type.
  They also include `x := v.(*T)` and `x, ok := v.(*T)`.
  They include `var x = ...` and a package-level `var` in the same file.
  Against go/types on six repositories, recall rose from 0.909 to 0.944.
  Precision rose from 0.982 to 0.984.
  On shared names, recall rose from 0.797 to 0.880.
  Run `csegraph index` to pick up the new edges.
- When `graph` truncates a neighborhood at its edge limit, it keeps the queried node's edges first.
  Edges between its neighbors used to sort ahead and push out real callers.
- An ambiguous call stores two candidate definitions instead of all of them.
  The only reader uses a call's candidates when there is exactly one.
  It treats two or more as ambiguous, so results do not change.
  Edges, occurrences, and symbols hash identically.
  Each `.fit()` call in scikit-learn had stored about 300 ids (up to 25 KB).
  These lists were 82% of the index.
  scikit-learn: index 721 to 308 MB.
  Peak memory went from 881 to 422 MB.
  Index time went from 15.9 to 12.8 s.
  django: index 913 to 657 MB.
  Peak memory went from 921 to 752 MB.
  Index time went from 26.7 to 24.2 s.
  hugo (Go) is unchanged.
  Run `csegraph index` to shrink an existing index; an old index keeps working.

### Fixed

- The competitor benchmark now counts every process of a tool for peak memory.
  It used to count only the largest one.
  Graphify extracts in one process per CPU.
  Its published memory was a third to a half of its total.
  `docs/benchmarks.md` is corrected.

## 2.2.0

### Upgrading from 2.1.1

- Run `csegraph index` once.
  The index schema is unchanged (`csegraph-sqlite-v13`).
  Call edges for JavaScript and TypeScript (nested functions) now resolve differently.
  The lookup rules also changed.
  An existing index is stale until rebuild.
- `graph` and `context --target` now prefer an exact-case name.
  A name that differs by case still resolves when nothing matches exactly.
- Rust, Java, and Go repositories are indexed.
  See the entries below.

### Added

- Go (`.go`) is indexed.
  It covers types, functions, and methods named `Type.method`.
  Generic receivers reduce to the bare type.
  It covers interface methods and calls from function literals.
  It skips `vendor/` and `testdata/`.
  New runtime dependency: `tree-sitter-go`.
  Run `csegraph index` on a Go repository to use it.
- Go calls resolve from how they were written and from the receiver's written type.
  A bare call reaches the same package only.
  `pkg.F()` follows the import and the module path in `go.mod`; an external import reaches nothing.
  `value.M()` reads the receiver type from a parameter, `var`, `x := T{}`, or a receiver field.
  Against go/types' type-resolved truth on six repositories (1,800 targets), micro precision rose from 0.567 to 0.982.
  Recall moved from 0.953 to 0.909.
  For shared names, precision rose from 0.291 to 0.941.
  See `docs/benchmarks.md`.
- `tools/benchmarks/go_ground_truth` (go/types) provides name-based and type-resolved Go truth.
  `tools/generate_go_std_names.py` reads the standard library's method names.
- Java (`.java`) is indexed.
  It covers classes, interfaces, enums (including constant bodies), records, and nested classes.
  It also covers inner and anonymous classes, methods, and constructors (`Class.<init>`).
  Overloads are separate symbols.
  Class-level calls (field initializers, static blocks) stay with the class.
  It skips `target/`, `build/`, and `out/`.
  New runtime dependency: `tree-sitter-java`.
  Run `csegraph index` on a Java repository to use it.
- Java calls resolve from how they were written and from the receiver's declared type.
  Types come from a parameter, local, field, `new Foo()`, or cast.
  `names.add(x)` on a `List` is not linked to a repository `add`.
  `Math.max` is not linked to a repository `max`.
  Against javac's type-resolved truth on six repositories (1,800 targets), micro precision rose from 0.537 to 0.966.
  Recall stayed at 0.875 (0.877 before).
  For shared names, precision rose from 0.352 to 0.928.
  See `docs/benchmarks.md`.
- The wheel size limit in `ci.yml` and `release.yml` rises from 175 KB to 216 KB.
  The standard library name tables are about 35 KB compressed.
  They stop a repository method from collecting library callers
  (`csegraph/_core/languages/*_std_members.py`).
- `tools/benchmarks/java_ground_truth/JavaTruth.java` (javac) provides both name-based and type-resolved Java truth.
  `tools/generate_java_std_names.py` reads the JDK's instance method names by reflection.
- Rust (`.rs`) is indexed.
  It covers functions and methods named `Type.method`.
  Generic and trait `impl` blocks reduce to the bare type.
  It also covers structs, enums, unions, traits, and nested functions.
  It covers items defined inside item macros (`cfg_time! { pub fn ... }`).
  It covers calls inside macro arguments (`println!("{}", f(x))`).
  The `target/` directory is skipped.
  New runtime dependency: `tree-sitter-rust`.
  Run `csegraph index` on a Rust repository to use it.
- Rust calls resolve from how they were written.
  `self.go()` and `Self::go()` reach the enclosing type.
  `Type::go()` reaches a repository type's method, never a function when `Type` is external.
  `module::go()` follows module and directory names.
  `value.go()` on an unknown receiver is not linked to a repository method when the standard library has that name.
  Names come from rustdoc, `tools/generate_rust_std_names.py`.
  Against rust-analyzer's type-resolved truth on six repositories (1,800 targets), micro precision rose from 0.639 to 0.878.
  Recall fell from 0.977 to 0.881.
  For shared names, precision rose from 0.389 to 0.693.
  See `docs/benchmarks.md` for the method, per-repository numbers, and truth limits.
- `tools/benchmarks/semantic_lookup.py` scores caller lookup against type-resolved truth.
  Truth sources are `tools/benchmarks/rust_semantic_truth.py` (rust-analyzer LSIF).
  Another truth uses `syn` for names (`tools/benchmarks/rust_ground_truth`).
  `tools/bootstrap_language_corpora.py` clones the pinned corpora.

### Changed

- `graph` and `context --target` prefer an exact-case symbol name.
  They fall back to a case-insensitive match only when nothing matches exactly.
  `batch` (a function) is no longer ambiguous with `Batch` (a type).
  On the Python benchmark, this removed a false ambiguity.
  The ambiguity was between the overloaded `progressbar` function and the `ProgressBar` class.
  Definition rate rose by 0.6 to 1.5 points in requests, click, and fastapi.
  JavaScript and TypeScript were unchanged.
- A call outside every function and class is recorded as a `calls` edge from the file.
  An example is a script's `if __name__ == "__main__":` block or a top-level statement.
  `graph` and `context` list the calling file as a caller.
  On the 16-repository benchmark, Python caller recall rose from 0.90 to 0.95.
  JavaScript and TypeScript rose from 0.56 to 0.63; precision stayed at 1.000.
  Run `csegraph index` once to pick up the new edges in an existing index.

### Fixed

- Unique-name call inference no longer links a call in one language to a definition in another.
  Example: a JavaScript `get_format()` linked to the Python `get_format`.
- `graph` reports an ambiguity when a module-level function and a method share a bare name.
  Example: `head` and `Session.head`; it used to return the function silently.
- Indexing a minified bundle no longer stores the whole one-line file as signature and source.
  This applies to every symbol.
  A 500 KB file of 14,000 functions needed more than 20 GB of memory.
  It now needs 94 MB.

### Added

- JavaScript and TypeScript functions declared inside other functions are indexed as symbols.
  Examples are `function helper() {}` and `const helper = () => {}` at any depth.
  This includes callbacks, class methods, anonymous `export default` functions, and generator functions.
  Each has its own calls, and the enclosing function keeps them too.
  Two nested functions with the same name in one file stay separate symbols.
  On the benchmark's four JavaScript and TypeScript repositories, definition rate went from 0.86 to 0.98.
  Caller recall went from 0.75 to 0.87.
  Ambiguity reported for duplicate names went from 0.44 to 0.85.
  Precision stayed at 1.000, and Python results did not change.
  Run `csegraph index` once to pick up the new symbols in an existing index.
- JavaScript and TypeScript functions defined by assignment are indexed as symbols.
  Examples are `obj.name = function () {}`, `exports.name = ...`, `X.prototype.name = ...`, and `const f = function () {}`.
  Calls inside them belong to them and not the file.
  This includes calls inside nested functions and parameter defaults.
  On the benchmark, Express caller recall went from 0.16 to 0.87.
  JavaScript and TypeScript recall went from 0.63 to 0.75.
- `tools/benchmarks/competitor_ops.py` and a rewritten `competitor_lookup.py` compare CseGraph with codegraph, CodeGraphContext, and Graphify.
  They cover lookup accuracy, duplicate names, latency, index cost, and incremental updates.
  They also cover robustness and determinism for Python, JavaScript, and TypeScript.
  Results are in `docs/benchmarks.md`.

## 2.1.1

### Fixed

- Calls inside a nested function, decorator expression (`@app.errorhandler(400)`), parameter default, or annotation now belong to the enclosing function.
  Nested functions are not symbols, so these calls were dropped before.
  Classes still stop at method boundaries.
  Caller recall on the sandbox lookup benchmark rose from 0.90 to 0.95.
  Precision stayed at 0.99.

## 2.1.0

### Upgrading from 2.0.1

- Run `csegraph index` once.
  The index schema is now `csegraph-sqlite-v13`.
  Existing indexes report `index_required`, and there is no migration.
- `context` returns `csegraph-context-v6` (file contract) by default.
  Pass `--contract symbol` (`contract="symbol"` in MCP) for the 2.0.1 v5 shape.
- In git repositories, CseGraph indexes only files in the git index.

### License

- CseGraph is now licensed under the Apache License 2.0.
  Releases up to and including 2.0.1 remain available under the MIT License.

### Changed

- File contract (`csegraph-context-v6`) now returns only `candidates` and a `next` retry for ambiguous targets.
  It no longer packs the top-ranked guess.
  In a 45-run agent pilot, the guessed code was unrelated to the task every time.
- Calls through a receiver (`runner.isolated_filesystem()`) or re-exported module attribute (`pkg.style()`) now resolve.
  They resolve when the member name has exactly one repository definition.
  These edges are `INFERRED` with confidence 0.6.
  Names shared with built-in types are skipped.
- `graph` resolves a bare method name (`cert_verify`) when exactly one method has that name.
  More than one still returns `ambiguous`.
- Native default `context` contract is now `symbol` (`csegraph-context-v5`, 800-token budget).
  It returns the target slice only.
  Select `--contract file` (`contract=file`) for `csegraph-context-v6` with a 2000-token budget.
  Sandbox lookup has the same correctness (75/96 each): 309 vs 1233 response tokens per correct answer.
- Native index schema is `PRAGMA user_version = 14`.
  Upgrading from 13 rebuilds symbols once on the next `index` or refresh.
  This removes duplicate symbol rows from `typing.overload` stubs.
- Native symbol extraction skips `@overload` stubs; only the implementation is indexed.
- Native discovery canonicalizes each parent directory once, not each file.
- Index schema is now `csegraph-sqlite-v13` (adds `file_edges`).
  Existing indexes report `index_required`; run `csegraph index` once.
  There is no migration.
- Git repositories discover only files in the git index.
  An empty index discovers nothing, and `index` warns when it skips untracked source files.
- `csegraph install` no longer adds files Git already tracks to `.gitignore`.
  An example is a shared `CLAUDE.md`.
  `--no-gitignore` skips the `.gitignore` update.
- `named_test` links pick the module whose directory matches the test's directory.
  They skip ambiguous basenames instead of linking every same-named file.
- Benchmarks run only on `sandbox/` repositories and `benchmarks/fixtures/`.
  The empty `benchmark` install extra is removed.

### Added

- Added `file_context` to refresh results and file-level test links (`named_test`, `mentions`).
- Added bidirectional two-hop cascade expansion to impact and structural retrieval.
  It includes cascade distance in diagnostics.
- Added pushed `context` slices and `impacted_files` to refresh results.
  A database update and its relevant retrieval now happen in one call.
- Added terse user-facing prose and internal compaction.

### Changed

- Reduced exact-target ambiguity thresholds and increased default role selection.
  Retrieval now returns cascading callers instead of a single match.

### Fixed

- Refresh removes rows for a dependent deleted from disk but not listed in changed paths.
  It also tolerates unreadable dependents.
- Preserve pushed context for deletions, mixed changes, and concurrent refresh reuse.
  This includes a revision published just before lease acquisition.
- Preserve dependent context when symbols are removed or renamed in a surviving file.
  Also preserve it when dependents connect only through file imports.
  This includes reused refresh results.
- Report dependent refresh overflow only when another dependent is omitted.
- Continue dependent refresh through files containing only imports.
  Expand inferred dispatch and registration references at deeper retrieval hops.
- Preserve direct relationship roles and honor explicit one-hop requests.
  Keep requested dependencies alongside relevant tests within slice limits.
- Skip oversized source slices without hiding smaller context.
  Report missing source and reject invalid refresh token budgets before writes.
- Preserve quoted whitespace, code blocks, signatures, and symbol names during ATSE/ATE compression.
- Preserve stopword symbol names in path summaries.
  Keep decorator roles consistent across retrieval paths.
  Bound cumulative expansion relationships.
- Offer the `csegraph_graph` continuation for structural wording.
  Examples are flow, routing, dispatch, and registration.
  Do not offer it only for graph, path, and architecture.

## 2.0.1

### Fixed

- Made exact `tiktoken` counting a runtime dependency so normal installations enforce token budgets exactly.
- Made bounded ripgrep benchmark candidate collection stable by sorting paths before truncation.

## 2.0.0

### Added

- Added the compact `csegraph-context-v5` response contract.
  It has status-specific `slices`, `candidates`, `missing`, `next`, `warnings`, and opt-in `diagnostics`.
- Added the boolean `diagnostic` context argument.
  Diagnostic data shares the same whole-response token budget as the rest of the response.
- Added versioned compact graph and path responses: `csegraph-graph-v2` and `csegraph-path-v2`.
- Added typed `IndexRequiredError` recovery through the public Python facade.
- Added atomic fresh-index replacement with integrity validation and failure-safe preservation of the active index.

### Changed

- Locked the CLI to exactly `index`, `refresh`, `context`, `graph`, `path`, `status`, `doctor`, `install`, and `serve`.
- Locked MCP to exactly `csegraph_index`, `csegraph_refresh`, `csegraph_minimal`, `csegraph_context`, `csegraph_graph`, and `csegraph_path`.
- Made every MCP input schema reject unknown properties.
- Standardized continuations as `{tool, arguments?, reason?}`.
- Made `csegraph_context` the direct entry point for ordinary tasks.
  Reserved `csegraph_minimal` for explicit health or orientation requests.
- Limited source indexing to Python, JavaScript, and TypeScript.
- Moved benchmark execution to repository-maintainer tools.

### Index compatibility

- Replaced the on-disk format with `csegraph-sqlite-v11`.
- Removed schema migration.
  Every non-v11 index must be regenerated with `csegraph index`.
- Made `files` and `symbols` canonical.
  Exposed their union through the zero-storage `entities` SQL view.
- Limited persisted data to retrieval, graph traversal, resolution, summaries, freshness coordination, and index metadata.

### Release gates

- Required `pytest -q`, Ruff, and mypy to pass.
- Added contract coverage for every context status and whole-response budgeting.
  It also covers diagnostics, JSON/Markdown parity, continuation shape, and graph/path output.
  It also covers CLI help, MCP schemas, and the public Python facade.
- Added indexing and retrieval coverage for Python, JavaScript, and TypeScript.
