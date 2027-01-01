# Architecture

## Index lifecycle

Discovery selects Python, JavaScript, TypeScript, Rust, Java, Go, C, C++, C#,
Ruby, PHP, Kotlin, and Swift files.
Tree-sitter extracts symbols and relationships.
SQLite stores schema v13 (`PRAGMA user_version = 13`).
Canonical tables cover files, symbols, edges, file edges, imports/bindings,
occurrences, summaries, lookups, metadata, and refresh leases.
`entities` is a view.
FTS5 provides lexical retrieval.
Foreign keys and FTS triggers keep updates atomic.

The repository index is stored at `.csegraph/index.db`.
`csegraph index` builds and validates a new database beside the active database.
It then replaces the active database atomically.
A failed build leaves the active database intact.
Successful replacement leaves no backup or migration artifact.

A call belongs to the smallest unit that contains it.
A call inside a function belongs to that function.
This includes nested functions, decorators, parameter defaults, and annotations.
A call in a class body belongs to the class.
A call in no function or class belongs to the file.
An example is a script's `if __name__ == "__main__":` block.
The edge source is the file, and `graph` and `context` list that file as a caller.
A call resolves by same-file name, explicit import, or module attribute.
If those fail, the call resolves to a unique repository definition with that name.
The definition must be in the caller's language and not a built-in method name.
Such an edge is `INFERRED` with confidence 0.6.

Context retrieval automatically builds a missing index for repositories with at
most 500 discoverable source files.
Larger repositories and incompatible indexes report `index_required`.
Rebuild with `csegraph_index` or `csegraph index`.
Git discovery uses staged/committed paths and explicit includes.
Failed Git listings abort indexing or refresh.
They are not treated as empty repositories.

## Context contracts

`csegraph_context` accepts `task`, `repo`, `target`, `task_kind`,
`contract`, `token_budget`, `source_mode`, and `diagnostic`.
`task` and `repo` are required.
`diagnostic` is a boolean and defaults to `false`.

`contract="symbol"` returns `csegraph-context-v5` and has an 800-token default budget.
It was the default before 2.1.0.
Required fields are `schema_version`, `status`, and `slices`.
Slices carry `path`, `lines`, `symbol`, `role`, and `code`.
The response also carries `target` (`id`, `name`, `path`, `lines`) even when
budget omits code.
Optional fields are `candidates`, `missing`, `next`, `warnings`, and requested
`diagnostics`.
These fields share the same response budget.
Symbol mode returns target source by default.
It returns the first line for non-edit impact requests.
`source_mode="always"` includes selected symbols.
`source_mode="never"` omits code.
Every continuation is `{tool, arguments?, reason?}`.
Statuses: `ready`, `partial`, `ambiguous`, `not_found`, `insufficient`.

CseGraph never guesses ambiguity.
A name with several definitions, methods included, returns `ambiguous` with
`candidates`.
Retry with one candidate `id` as target.
Exact-case symbol matches win over case-folded matches.

The default is `contract="file"` in MCP and `--contract file` in the CLI.
It returns `csegraph-context-v6` with a 2000-token default.
It resolves a target and follows file relationships for two hops.
Explicit immediate or one-hop tasks use one hop.
It prioritizes path coverage.
`files` contains whole-file code for changed files when it fits.
Otherwise it contains symbol outlines of at most 40 entries per file.
The rest appear as `outline_omitted`.
`references` contains compact `path role distance relations` strings.
References are capped at 20; extra paths count in `more` and `omitted`.
Traversal stops after 200 files and sets `traversal_limited`.
Counts describe discovered paths, not an exhaustive dependency inventory.
`forms` counts returned code, outline, and reference entries.
An `ambiguous` response returns only `candidates` and a `next` retry.
CseGraph does not guess or pack a target.
When the request's `target` names several definitions, `candidates` lists only those
definitions with their `lines`, at most five.
Each candidate also carries `code` when all of them are listed and all bodies fit the budget.
Otherwise no candidate carries `code`.
Statuses add `needs_target`, `index_required`, and `refresh_required`.
An explicit `target` that matches no symbol or file returns `needs_target`.
Its `candidates` then match the task text only and carry no `code`.
The symbol contract reports the same case as `ambiguous`.

The complete response fits the requested budget.
Under pressure, omission paths can become a count.
Advisory fields can be cleared with their names recorded in `metadata_omitted`.
`tokens` counts the complete response.
`source_mode="never"` excludes code bodies.

File-mode reads have a 2097152-character ceiling.
Target source reserves at most 90% of the budget before reference packing.
Graph/path schemas are `csegraph-graph-v2` and `csegraph-path-v2`.
Retrieval avoids complete-graph snapshots.
The Python facade remains lazy.

## Refresh

Explicit refresh defaults to 1600 tokens and accepts integers from 256 through 16384.
The budget covers the complete serialized response, including metadata.
The Python result retains full collections.
Serialization shortens a copy and preserves counters and flags.
`omitted` records exact removed-item counts.

Refresh updates affected rows under a repository lease.
Deleted or renamed symbols surface surviving dependents.
Concurrent callers reconstruct symbol context from published revision metadata in
a read snapshot.
Dependent-file symbols unreachable from direct relationships become fallback seeds.
No-op refreshes or changes without surviving symbols can return null context.

Dependent discovery spans two hops and at most 50 files by default.
`dependents_cap_hit` reports overflow.
Symbol impact selects at most 160 seeds by role, task overlap, path, and line.
Expansion stays within 160 nodes and 400 adjacent-edge results.
It bridges at most eight symbols per imported file.
`missing` reports `seed_limit`, `traversal_limit`, and `source_limit`.
Source reads reject lines or ranges above 262144 characters.
If no symbol source fits, context reports `insufficient`.

Optional `file_context` gets 85% of the remaining budget after metadata and symbol
context, when enough remains.
Serialization trims metadata collections, then advisory file context before symbol slices.
Retained form and token counts stay accurate.
Source entries remain whole.
Automatic freshness refresh skips pushed context.
It reports `refresh_required` if refresh exceeds five seconds.

## Open work

- Fix strict precision/latency gates and curate independently reviewed multi-hop evidence.
- Report traversal completeness separately from content coverage.
- Bound high-fanout SQL work.
- Improve freshness/impact costs; targets remain unverified.
- Target refresh under 100 ms here and under 1 s at 10k files.
- Target 20-seed impact under 10 SQL statements and 50 ms.
- Add sentence-level compression regressions and the planned 200-summary preservation check.
- Add `--format paths`/`paths0` and matching literal-search guidance.
- Run controlled live-agent coding comparisons; replay/retrieval scores do not establish patch success.
- Retain legacy symbol mode and additive refresh file context until measured compatibility decisions.
