# Architecture

## Index lifecycle

Discovery selects Python, JavaScript, TypeScript, Rust, Java, and Go files; tree-sitter extracts
symbols and relationships; SQLite stores schema v13 (`PRAGMA user_version = 13`).
Canonical tables cover files, symbols, edges, file edges, imports/bindings,
occurrences, summaries, lookups, metadata, and refresh leases. `entities` is a view;
FTS5 provides lexical retrieval. Foreign keys and FTS triggers keep updates atomic.

The repository index is stored at `.csegraph/index.db`. `csegraph index` builds
and validates a new database beside the active database, then replaces the
active database atomically. A failed build leaves the active database intact.
Successful replacement leaves no backup or migration artifact.
A call belongs to the smallest unit that contains it. A call inside a function, including
a nested function, a decorator, a parameter default, or an annotation, belongs to that
function. A call in a class body belongs to the class. A call in no function or class,
such as a script's `if __name__ == "__main__":` block, belongs to the file: the edge's
source is the file, and `graph` and `context` list that file as a caller. A call resolves
by same-file name, explicit import, or a module attribute. Failing those, it resolves to a
definition when the member name is defined once in the repository in the caller's language
and is not a built-in method name; such an edge is `INFERRED` with confidence 0.6.

Context retrieval automatically builds a missing index for repositories with at
most 500 discoverable source files. Larger repositories and incompatible indexes
report `index_required`; rebuild with `csegraph_index` or `csegraph index`.
Git discovery uses staged/committed paths and explicit includes. Failed Git
listings abort indexing or refresh rather than being treated as empty repositories.

## Context contracts

`csegraph_context` accepts `task`, `repo`, `target`, `task_kind`,
`contract`, `token_budget`, `source_mode`, and `diagnostic`. The first two are required.
`diagnostic` is a boolean and defaults to `false`.

`contract="symbol"` (the default before 2.1.0) returns `csegraph-context-v5` with an
800-token default budget. Required fields are `schema_version`, `status`, and `slices`;
slices carry `path`, `lines`, `symbol`, `role`, and `code`. The response also
carries `target` (`id`, `name`, `path`, `lines`) even when code is omitted by budget.
Optional fields are `candidates`, `missing`, `next`, `warnings`, and requested
`diagnostics`, all within the same response budget. Symbol mode returns target source
by default, its first line for non-edit impact requests; `source_mode="always"`
includes selected symbols and `"never"` omits code. Every continuation is
`{tool, arguments?, reason?}`. Statuses: `ready`, `partial`, `ambiguous`,
`not_found`, `insufficient`.

Ambiguity is never guessed. A name with several definitions (methods included)
returns `ambiguous` with `candidates`; retry with one candidate `id` as target.
Exact-case symbol matches win over case-folded matches.

The default, `contract="file"` in MCP and `--contract file` in the CLI, returns
`csegraph-context-v6`, with a 2000-token default. It resolves a target, follows file
relationships for two hops (one for explicit immediate/one-hop tasks), and prioritizes
path coverage. `files` contains whole-file code for changed files when it fits,
otherwise symbol outlines (at most 40 entries per file; the rest appear as
`outline_omitted`). `references` contains compact `path role distance relations`
strings, capped at 20; extra paths count in `more` and `omitted`. Traversal stops
after 200 files and sets `traversal_limited`. Counts describe discovered paths, not
an exhaustive dependency inventory. `forms` counts returned code, outline, and
reference entries. An `ambiguous` target returns only `candidates` and a `next` retry;
no target is guessed or packed. Statuses add `needs_target`, `index_required`, and
`refresh_required`.
The complete response fits the requested budget. Under pressure, omission paths
can become a count, and advisory fields can be cleared with their names recorded
in `metadata_omitted`. `tokens` counts the complete response. `source_mode="never"`
excludes code bodies.

File-mode reads have a 2097152-character ceiling.
Target source reserves at most 90% of the budget before reference packing.
Graph/path schemas are `csegraph-graph-v2` and `csegraph-path-v2`.
Retrieval avoids complete-graph snapshots; the Python facade remains lazy.

## Refresh

Explicit refresh defaults to 1600 tokens, accepting integers from 256 through
16384. The budget covers the complete serialized response, including metadata.
The Python result retains full collections; serialization shortens a copy and
preserves counters and flags. `omitted` records exact removed-item counts.

Refresh updates affected rows under a repository lease.
Deleted or renamed symbols surface surviving dependents.
Concurrent callers reconstruct symbol context from published revision metadata
in a read snapshot; dependent-file symbols unreachable from direct relationships
become fallback seeds. No-op refreshes or changes without surviving symbols can
return null context.

Dependent discovery spans two hops and at most 50 files by default;
`dependents_cap_hit` reports overflow. Symbol impact selects at most 160 seeds
by role, task overlap, path, and line; expansion stays within 160 nodes and
400 adjacent-edge results, bridging at most eight symbols per imported file.
`missing` reports `seed_limit`, `traversal_limit`, and `source_limit`.
Source reads reject lines/ranges above 262144 characters.
If no symbol source fits, context reports `insufficient`.

Optional `file_context` gets 85% of the budget remaining after metadata and symbol
context when enough remains. Serialization trims metadata collections, then
advisory file context before symbol slices; retained form/token counts stay
accurate. Source entries remain whole.
Automatic freshness refresh skips pushed context and reports `refresh_required`
if refresh exceeds five seconds.

## Text handling

User-facing prose follows [ATSE-1000](standards/ATSE-1000.md).
Stored summaries and metadata follow [ATE-1000](standards/ATE-1000.md).

## Open work

- Fix strict precision/latency gates and curate independently reviewed multi-hop evidence.
- Report traversal completeness separately from content coverage; bound high-fanout SQL work.
- Improve freshness/impact costs; targets remain unverified: refresh under 100 ms here and under 1 s at 10k files; 20-seed impact under 10 SQL statements and 50 ms.
- Add sentence-level compression regressions and the planned 200-summary preservation check.
- Add `--format paths`/`paths0` and matching literal-search guidance.
- Run controlled live-agent coding comparisons; replay/retrieval scores do not establish patch success.
- Retain legacy symbol mode and additive refresh file context until measured compatibility decisions.
