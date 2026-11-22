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
