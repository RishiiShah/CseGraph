# Native port (in progress)

The Rust runtime is experimental and is not yet a replacement for CseGraph.
It runs without Python and stores a separate index in
`.csegraph/native-index.db`.
Its CLI provides `index`, `refresh`, `status`, `context`, `graph`, `path`,
`install`, `doctor`, and `serve`.
Their behavior and output do not fully match the Python implementation.

The index covers Python, JavaScript, and TypeScript files.
It records file imports and conservative direct calls.
It records explicit Python and named JavaScript or TypeScript imports.
It records some class inheritance and test relationships from resolved calls.
Graph coverage and resolution remain incomplete; `graph_complete` is false.
CseGraph reports same-class receiver calls as inferred because dynamic dispatch
can change their targets.
Do not interpret missing edges or paths as proof of independence.
Refresh reuses unchanged symbols, scans source files, and rebuilds edges.
Syntax-error files remain indexed without symbols and are counted in status.
Other read errors abort refresh.
Discovery, submodule handling, and language extraction still differ from Python.

CLI context and the public MCP context tool return experimental
`csegraph-context-v5` symbol (default) and `csegraph-context-v6` file envelopes.
They do not implement the complete Python retrieval contracts, ranking, or graph coverage.
The separate native context API retains `csegraph-native-context-v1`.
Context uses `o200k_base`, counts the pretty-printed JSON payload, and reports
budget omissions.
It builds missing indexes automatically for repositories of at most 500 files.

`serve` advertises the six public MCP tools and supports a subset of their arguments.
Refresh reports changed files, known dependents up to two hops, and optional
task-selected context.
Minimal provides task-based guidance without key-entity ranking.
Symbol diagnostics and task kinds use a limited native implementation and differ from Python.
Graph and path queries cover known relationships only.
MCP schemas and responses are not yet equivalent to Python.
`install` and `doctor` support project-level configurations for `codex`,
`claude-code`, `cursor`, `gemini-cli`, `kiro`, `antigravity-cli`, `copilot`, and VS Code.
`auto` configures the seven MCP clients.
Unix install and doctor can verify the MCP handshake; Windows verification remains unavailable.

Run isolated tests with `cargo test --manifest-path rust/Cargo.toml`.
To create npm tarballs for the current host, build the binary.
Then run `node npm/pack.mjs <native-binary> <output-directory>`.
Install both generated tarballs for local testing.
The launcher selects an optional native package for Linux, macOS, or Windows on
x64 or arm64.
It requires Node.js 18+ but neither Python nor Rust at runtime.
Packages are unpublished.
The manual `Native npm artifacts` workflow builds six target packages.
It verifies their architecture and manifests and assembles tarballs with checksums.
It does not publish.
The workflow has not yet been verified on every target.
Linux builds target glibc and do not provide musl packages.
