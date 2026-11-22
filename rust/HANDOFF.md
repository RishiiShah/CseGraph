# Handoff: Rust native port (experimental)

Branch: `feat/cascade-refresh-context`. Read `rust/PORTING.md` first (checklist).

## State
- Python checks green: `python -m pytest -q`, `python -m ruff check .`, `python -m ruff format --check .`, `python -m mypy`.
- Rust green: `cargo fmt --check`, `cargo test --locked`, `cargo clippy --locked --all-targets -- -D warnings`, `cargo build --locked`.
- npm green: `node --test` in `npm/` (3 pass, 1 skip).
- Fixture parity: `python tools/benchmarks/lookup_v1.py --csegraph <venv>/bin/csegraph --native rust/target/debug/csegraph-native` → 9/9 python, 9/9 native.

## Environment gotchas
- `python` and `cargo` are not on default PATH here. Use `venv/bin/python`. Cargo is at `~/.rustup/toolchains/stable-aarch64-apple-darwin/bin`.
- `rust/target/` (~900M) is gitignored build cache. Do not delete without asking.

## Decisions
- Experimental scope. Full Python parity deferred; items marked `(post-experimental)` in `rust/PORTING.md`.
- Verify Claude Code client only; not all 7 MCP clients.
- No perf or paid-agent tests yet.

## Open work (priority)
1. Preservation tests: `rust/tests/index.rs`, `rust/tests/lifecycle.rs`. Covered: unchanged-file rows kept on refresh; parse error reported without dropping other files. Still open: oversize-file reporting.
2. Parity gap list: diff Python vs native on `benchmarks/fixtures/` beyond the 9 lookup checks. Record gaps under deferred items.
3. CI: push and read results of `.github/workflows/ci.yml` (rust, rust-windows-package jobs) and `native-artifacts.yml`. Not yet verified on hosted runners.
4. npm packaging: no `package.json` tracked in `npm/`. Python-free install test not run.

## Needs approval before doing
- `npm publish`. Use `--dry-run` first. Scope `@csegraph` ownership unverified. Use prerelease + `--tag experimental`.
- `tools/benchmarks/agent_pilot.py` (paid Haiku runs). Start with `--suite click --repeats 1`.
- Deleting `rust/target/`.

## Rules (AGENTS.md)
- Never run `csegraph index|refresh|context` or MCP tools on this repo.
- Benchmarks only on `sandbox/` and `benchmarks/fixtures/`.
- Tests use `tmp_path` / temp dirs, never repo root.
- Before finishing: pytest, ruff check, ruff format --check, mypy (plus cargo checks above for Rust work).
