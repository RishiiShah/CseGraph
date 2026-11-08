# Architecture

## Index lifecycle

Discovery selects Python, JavaScript, and TypeScript files; tree-sitter extracts
symbols and relationships; SQLite stores schema v13 (`PRAGMA user_version = 13`).
Canonical tables cover files, symbols, edges, file edges, imports/bindings,
occurrences, summaries, lookups, metadata, and refresh leases. `entities` is a view;
FTS5 provides lexical retrieval. Foreign keys and FTS triggers keep updates atomic.

The repository index is stored at `.csegraph/index.db`. `csegraph index` builds
and validates a new database beside the active database, then replaces the
active database atomically. A failed build leaves the active database intact.
Successful replacement leaves no backup or migration artifact.

Context retrieval automatically builds a missing index for repositories with at
most 500 discoverable source files. Larger repositories and incompatible indexes
report `index_required`; rebuild with `csegraph_index` or `csegraph index`.
Git discovery uses staged/committed paths and explicit includes. Failed Git
listings abort indexing or refresh rather than being treated as empty repositories.

## Context contracts

`csegraph_context` accepts `task`, `repo`, `target`, `task_kind`,
`contract`, `token_budget`, `source_mode`, and `diagnostic`. The first two are required.
`diagnostic` is a boolean and defaults to `false`.

The default `contract="file"` returns `csegraph-context-v6` with a default budget
of 2000 tokens. It resolves a target, follows file relationships for two hops
(one for explicit immediate/one-hop tasks), and prioritizes path coverage.
`files` contains whole-file code for changed files when it fits, otherwise
symbol outlines; `references` contains compact `path role distance relations`
strings. `forms` counts the returned code, outline, and reference entries.
`more` counts additional paths beyond the 60-entry cap by distance; `omitted`
reports budget omissions. File traversal has a 5000-node discovered-node ceiling, so counts
describe discovered paths rather than an exhaustive dependency inventory. This
ceiling limits discovered nodes; a dense adjacency query can still read more rows.
Statuses include `ready`, `partial` (budget omissions or a non-zero `more` count), `ambiguous`, `needs_target`, `index_required`,
and `refresh_required`. Ambiguous results can include the top candidate's files
and alternative targets. Read returned files directly for complete source.
The complete response fits the requested budget. Under pressure, omission paths
can become a count, and advisory fields can be cleared with their names recorded
in `metadata_omitted`. `tokens` counts the complete response. `source_mode="never"`
excludes code bodies; `auto` and `always` use the same file-packing policy.
`task_kind` and `diagnostic` affect legacy symbol mode only.

Select `contract="symbol"` in MCP or `--contract symbol` in the CLI for legacy
`csegraph-context-v5`, with an 800-token default. Required fields are
`schema_version`, `status`, and `slices`; slices carry `path`, `lines`, `symbol`,
`role`, and `code`. Optional fields are `candidates`, `missing`, `next`, `warnings`,
and requested `diagnostics`, all within the same response budget.
Symbol mode returns target source by default, its first line for non-edit impact
requests; `source_mode="always"` includes selected symbols and `"never"` omits code.
Every continuation is `{tool, arguments?, reason?}`.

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
