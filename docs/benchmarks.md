# Benchmarks

Maintainer runners measure legacy v5 symbol retrieval through `ContextService`;
these results do not measure native retrieval or model coding success.

Native lookup (2026-11-21, `tools/benchmarks/lookup_sandbox_v1.py`, 96 definition
tasks on pinned sandbox repositories, Python index and native index):

| System | Correct | Silent wrong | Refused (duplicate names) | Response tokens per correct | p50 query |
|---|---:|---:|---:|---:|---:|
| Python `graph` | 77 | 0 | 18 | 529 | 0.06 s |
| Native `context --contract symbol` | 75 | 0 | 21 | 309 | 0.13 s |
| Native `context --contract file` | 75 | 0 | 21 | 1233 | 0.16 s |

Python answers three of the native refusals only because its symbol table omits
methods; native refuses, by design, any name with more than one definition.

## Comparison with other code-graph tools

Measured 2026-12-02 with `tools/benchmarks/competitor_lookup.py` on requests,
click, flask, and fastapi (37, 76, 83, and 1,129 tracked Python files), on one
macOS machine, one run each. For each repository the script samples 30 functions
or methods whose name is defined exactly once. Python's `ast` supplies the
expected definition and every file that calls the name; no tool output defines
an expectation. Each tool indexes its own fresh copy with an isolated `HOME` and
telemetry off, then answers by bare name through its own CLI.

| Tool | Version | Definition found | Caller recall | Caller precision | Index time, 4 repos | Query p50 | Peak RSS indexing fastapi |
|---|---|---:|---:|---:|---:|---:|---:|
| CseGraph | 2.1.1 (unreleased) | 0.96 | 0.95 | 0.99 | 4.3 s | 0.06 s | 184 MB |
| [codegraph](https://github.com/colbymchenry/codegraph) | 1.6.7 | 0.98 | 0.97 | 0.99 | 5.6 s | 0.09 s | 602 MB |
| [CodeGraphContext](https://github.com/CodeGraphContext/CodeGraphContext) | 0.6.13 | 1.00 | 0.87 | 0.98 | 615 s | 10.7 s | 3.8 GB |
| [Graphify](https://github.com/Graphify-Labs/graphify) | 0.9.124 | 0.94 | 0.72 | 0.97 | 15.0 s | 0.17 s | 290 MB |

Caller recall per repository:

| Tool | requests | click | flask | fastapi |
|---|---:|---:|---:|---:|
| CseGraph | 0.93 | 0.92 | 0.99 | 0.97 |
| codegraph | 0.97 | 0.99 | 0.96 | 0.98 |
| CodeGraphContext | 0.97 | 0.83 | 0.73 | 0.93 |
| Graphify | 0.90 | 0.61 | 0.50 | 0.86 |

Before the 2.1.0 resolver change, CseGraph scored 0.52 on definitions and 0.33
on caller recall with the same method. `graph` did not resolve bare method names,
and calls through an object (`runner.isolated_filesystem()`) or a re-exporting
module (`click.style()`) stayed unresolved. Those calls now resolve as `INFERRED`
edges when the member name has one definition in the repository. A second change
attributes calls inside nested functions, decorators, parameter defaults, and
annotations to the enclosing function; it raised caller recall from 0.90 to 0.95
with precision unchanged. Remaining misses are module-level calls, receiver calls
whose method name has several definitions, and definitions of nested functions.

Response sizes are CLI output in o200k tokens: CseGraph 707 mean, codegraph 1,726,
Graphify 232. The CodeGraphContext adapter issues a minimal Cypher query, so its
160 is not comparable. Graphify ran code-only extraction with no LLM.

Limits: Python only; ground truth matches calls by unique name, so it cannot
penalize name-based resolution and may count a few calls to unrelated library
methods. Context packs, impact analysis, refresh, and other languages are not
measured here.

### Agent pilot

`tools/benchmarks/agent_pilot.py --suite click_hard --repeats 5` (Claude Haiku,
45 runs, 2026-12-02). Each arm prepends its tool's context pack, labelled
"Repository context", to the same prompt. Tasks: a root cause in `types.py`
reported through options, an ordering bug in `parser.py`, and an API change that
must reach every caller.

| Arm | Hidden tests passed | Turns | Context tokens per run | Pack size |
|---|---:|---:|---:|---:|
| Plain tools | 15/15 | 16.9 | 589k | none |
| CseGraph 2.1.0 `context` | 15/15 | 15.2 | 516k (−12%) | 639 chars |
| codegraph 1.6.7 `context` | 15/15 | 16.7 | 588k (0%) | 4,123 chars |

Every arm solved every task, so this suite does not separate success rates.
The CseGraph difference from plain (p=0.11) and from codegraph (p=0.16, paired
permutation test by task) is within run-to-run noise at five repeats.

Rerun the comparison with the tools you have installed:

```bash
python -m tools.benchmarks.competitor_lookup \
  --codegraph PATH --codegraphcontext PATH --graphify PATH
python -m tools.benchmarks.agent_pilot --suite click_hard --repeats 5 --codegraph PATH
```

The agent pilot runs paid model calls through the logged-in Claude plan.
The comparison agent searches and reads source without expected answers.
Precision credits a slice when it overlaps a judged range; unrelated relationship
labels earn no credit. Joint success also requires correct target, status, evidence,
roles, continuation, and response budget. Unjudged nonoverlapping slices lower precision.

Strict report-v5 results from 2026-11-07:

| Suite | Tasks | Recall | Precision | Joint success | Gates |
|---|---:|---:|---:|---:|---|
| PR | 22 | 100% | 88.26% | 77.27% | Failed precision/correctness |
| Nightly | 60 | 100% | 99.43% | 96.67% | Failed correctness |
| Release | 30 | 100% | 91.22% | 86.67% | Failed precision/correctness/latency |
| Sandbox | 364 | 99.73% | 63.43% | 38.46% | Failed correctness/quality/latency |

All tasks were measured at production budgets with Pyright off; all responses fit.
PR/nightly/release used cold and warm modes; sandbox used cold mode across 12 pinned
repositories. Cleanup reruns preserved PR/nightly correctness metrics.
Sandbox supplies exact targets and zero required relationship evidence items;
it cannot establish multi-hop coverage. Django's nested `Meta` target is absent
from the index: corpus and parser coverage still disagree.
Earlier scoring is not comparable coding-success evidence.

Benchmarks run only on pinned `sandbox/` repositories and `benchmarks/fixtures/`;
corpora that point at CseGraph itself are rejected. Reports go to git-ignored
`benchmark_results/` and retain revisions and individual failures.

```bash
python tools/run_adaptive_retrieval_benchmark.py \
  --corpus pr --modes cold,warm --warm-runs 1 --pyright off \
  --output benchmark_results/pr.json --fail-on-gates
```

Use `nightly`, `release`, or `sandbox` for other corpora; bootstrap missing sandbox
clones with `python tools/bootstrap_benchmark_sandbox.py` and use `--modes cold`
to reproduce sandbox measurements. Failing gates produce exit status 1.
Agent execution requires explicit `--execute-tasks` and `--agent-command`;
passing requires a nonempty permitted patch, tests, and hidden checks.
Disposable copies protect measurement state, not the host; commands inherit its
environment, and `--allow-network` is not a firewall. Run trusted commands only.
