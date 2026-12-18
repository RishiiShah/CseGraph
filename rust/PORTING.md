# Port completion checklist

- [ ] Match the six MCP tool schemas, validation, and response contracts.
  - [x] Advertise six public tools with subset implementations and explicit unsupported errors.
  - [x] Accept refresh task and budget, provide task-based minimal guidance, and filter known edges by confidence tier.
  - [x] Provide experimental symbol context, task-kind selection, diagnostics, and bounded dependent refresh impact.
  - [ ] Match Python's refresh impact, minimal entity ranking, symbol context, and diagnostics semantics. (post-experimental)
- [ ] Match CLI commands, options, output formats, and client installation.
  - [x] Provide nine native commands and project-level configuration for seven MCP clients and VS Code.
  - [ ] Match command behavior and verify configured clients end to end. (post-experimental: verify Claude Code only)
- [ ] Port symbol-level calls, imports, inheritance, tests, and resolution.
  - [x] Resolve conservative direct calls within a file.
  - [x] Resolve explicit Python imports and named TypeScript/JavaScript imports.
  - [x] Resolve conservative same-file and explicitly imported class inheritance.
  - [x] Record conservative same-class receiver calls as inferred edges.
  - [x] Record test relationships derived from resolved calls.
  - [x] Record conservative Python decorator relationships.
  - [ ] Resolve remaining relationship forms and report uncertainty. (post-experimental; documented limit only)
- [ ] Match file and symbol retrieval contracts, token budgets, and freshness.
  - [x] Return an experimental v6-shaped file context with budget accounting.
  - [ ] Match Python v6 semantics, ranking, coverage, and symbol contract. (post-experimental)
    Known gaps (123 `context` queries on `benchmarks/fixtures/`, file contract):
    - Status, target, and candidates match; native never omits a file Python returns.
    - Native returns 7-10 files per target; Python returns the target plus direct relations only (108/123 queries).
    - Native ignores task kind: inspect, caller, and test tasks return the same files.
    - Native labels some symbol calls as `imports` where Python reports `calls` (54 files).
    - Python infers receiver and re-exported module calls to uniquely named members
      (`INFERRED`, 0.6).
      Python also resolves bare method names in `graph`; native does neither.
- [x] Verify indexing and refresh preserve data and expose incomplete results.
- [ ] Package standalone binaries for supported platforms through npm.
  - [x] Generate launcher and host-specific packages with offline local install tests.
  - [x] Define a six-target artifact workflow with metadata and binary architecture validation.
  - [ ] Verify the workflow and npm installation on every supported platform; publish packages when authorized.
- [ ] Run parity, agent, performance, and Python-free installation tests. (perf and agent tests post-experimental)
- [ ] Add CI coverage for Rust and npm, then update documentation.
  - [x] Define Rust and npm tests on Linux and macOS, and a Windows npm smoke job.
  - [x] Verify CI on hosted runners (Rust on Linux and macOS, npm on Windows).
  - [ ] Verify supported-target builds: `native-artifacts.yml` is dispatch-only and runs after merge to the default branch.
