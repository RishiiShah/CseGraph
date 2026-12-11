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

Measured 2026-12-03 on an Apple M4 (10 cores, 16 GB, macOS 27) with two scripts,
`tools/benchmarks/competitor_lookup.py` and `tools/benchmarks/competitor_ops.py`.
One run per tool, so small differences are not significant. Totals: 6,794 caller
lookups, 2,559 ambiguity probes, 5,444 repeat answers for the determinism check, and
466 incremental update cycles, plus a hostile-input repository.

| Tool | Version |
|---|---|
| CseGraph | 2.1.1, plus the unreleased changes listed under "Found by this benchmark" and "Changes after the benchmark" |
| [codegraph](https://github.com/colbymchenry/codegraph) | 1.6.7 |
| [CodeGraphContext](https://github.com/CodeGraphContext/CodeGraphContext) | 0.6.13 |
| [Graphify](https://github.com/Graphify-Labs/graphify) | 0.9.125 (code only, no LLM) |

**Repositories** (16, shallow or pinned clones in `sandbox/`, never CseGraph itself).
Python: requests f361ead, click b67832c, flask 36e4a82, micrograd c911406, nanoGPT
3adf61e, pytest efc0134, celery 1432d9b, fastapi 7cb06f3, scikit-learn 6b9e392, pandas
10b8417, django 65a9f14, transformers 1f8daee (5 to 4,641 files). JavaScript and
TypeScript: express 43fca52, axios c3ce6ee, got c196ad0, ky 3541888 (98 to 288 files).

**Ground truth never comes from a tool.** Python uses `ast`. JavaScript and TypeScript use
the TypeScript compiler API (`tools/benchmarks/js_ground_truth.cjs`). Per repository the
script samples up to 150 functions or methods whose name is defined once, and records the
definition and every file that calls that name. It also samples names defined two or more
times. Each tool gets its own fresh copy of each repository, an isolated `HOME`, and
telemetry off, and is asked by bare name through its own CLI. A definition counts as found
when the path matches and the reported line is the `def` line or the first decorator line,
within two lines. TypeScript declaration files (`.d.ts`, `.d.cts`, `.d.mts`) are not counted.
Index commands stop after 60 minutes. The CseGraph lookup rerun and the
update and robustness runs also had a 9 GB memory cap; the first lookup run of the other three
tools did not, and none of them passed 5.4 GB.

### Caller lookup

| Tool | Lookups | Definition found | Caller recall | Caller precision | F1 |
|---|---:|---:|---:|---:|---:|
| CseGraph | 1,811 | 0.93 | **0.90** | **1.000** | **0.91** |
| codegraph | 1,811 | 0.97 | **0.90** | 0.996 | 0.90 |
| CodeGraphContext | 1,361 | **1.00** | 0.83 | 0.985 | 0.85 |
| Graphify | 1,811 | 0.94 | 0.69 | 0.965 | 0.70 |

CseGraph and codegraph are tied overall; one run on name-matched truth cannot separate 0.90
from 0.90. By language, recall: Python (1,382 lookups) CseGraph 0.95, codegraph 0.93,
CodeGraphContext 0.88, Graphify 0.70. JavaScript and TypeScript (429 lookups): codegraph 0.80,
CseGraph 0.75, CodeGraphContext 0.73, Graphify 0.66. CodeGraphContext ran 932 of the Python lookups because it
was skipped on django and transformers and did not finish pandas (see Index).

Caller recall by repository:

| Repository (files) | CseGraph | codegraph | CodeGraphContext | Graphify |
|---|---:|---:|---:|---:|
| requests (37) | 0.97 | 0.98 | 0.98 | 0.91 |
| click (76) | 0.93 | 0.96 | 0.82 | 0.59 |
| flask (83) | 0.99 | 0.96 | 0.83 | 0.59 |
| pytest (270) | 0.89 | 0.90 | 0.90 | 0.70 |
| celery (416) | 0.96 | 0.84 | 0.77 | 0.63 |
| fastapi (1,129) | 0.99 | 0.96 | 0.94 | 0.86 |
| scikit-learn (1,015) | 0.96 | 0.93 | 0.92 | 0.58 |
| pandas (1,510) | 0.95 | 0.92 | timed out | 0.69 |
| django (2,926) | 0.95 | 0.92 | not run | 0.69 |
| transformers (4,641) | 0.94 | 0.96 | not run | 0.78 |
| express (142, JS) | 0.87 | 0.28 | 0.40 | 0.33 |
| axios (287, JS) | 0.70 | 0.73 | 0.72 | 0.53 |
| got (181, TS) | 0.73 | 0.96 | 0.81 | 0.81 |
| ky (98, TS) | 0.82 | 0.94 | 0.81 | 0.83 |

micrograd (3 targets) and nanoGPT (8) are in the pooled totals but too small to compare.

Where CseGraph missed callers, in the first measurement against the ast truth on the Python
repositories: 782 of 4,031 expected caller files. 244 (31%) were files whose only calls are at
module level, such as `if __name__ == "__main__":` blocks and example scripts (155 of
sklearn's 231 misses, 43 of transformers' 52, all 10 of nanoGPT's). CseGraph now attributes
those calls to the file (see "Changes after the benchmark"). The remaining misses are mostly
method calls whose name is also a Python built-in method name (`copy`, `index`, `update`),
which CseGraph does not infer, and it is why precision is 1.000. On JavaScript and
TypeScript the main remaining gap is local helper functions declared inside other functions
(`const onFinished = () => {}` inside a function), which are not symbols: 59 of the 66
definitions CseGraph still misses in the four repositories are of that kind.

### Duplicate names

For 696 names defined two or more times (471 for CodeGraphContext), did the tool say so?

| Tool | Reported ambiguity | Picked one silently | No answer |
|---|---:|---:|---:|
| CodeGraphContext | 1.00 | 0.00 | 0.00 |
| codegraph | 0.92 | 0.08 | 0.00 |
| Graphify | 0.90 | 0.09 | 0.02 |
| CseGraph | 0.85 | 0.09 | 0.05 |

A silent pick can also be a tool that does not index nested functions seeing one definition,
so this slightly overstates silent picks for every tool.

### Query latency

Per command, including process start.

| Tool | p50 | p95 | p99 |
|---|---:|---:|---:|
| CseGraph | 0.06 s | 0.10 s | 0.10 s |
| codegraph | 0.09 s | 0.10 s | 0.13 s |
| Graphify | 0.39 s | 4.6 s | 4.6 s |
| CodeGraphContext | 10.8 s | 11.0 s | 11.1 s |

Graphify's slow tail is repositories of 1,000 files or more, where each call reloads the whole
graph. CodeGraphContext pays about 10 seconds of startup per command; its accuracy runs used
one query for many names and this row comes from 8 single-call samples per repository.

### Index

Cold index time, peak memory while indexing, and index size on disk.

| Repository (files) | CseGraph | codegraph | Graphify | CodeGraphContext |
|---|---|---|---|---|
| requests (37) | 0.5 s, 59 MB, 9 MB | 1.0 s, 230 MB, 3 MB | 1.1 s, 72 MB, 3 MB | 45 s, 774 MB, 108 MB |
| flask (83) | 0.5 s, 63 MB, 11 MB | 1.3 s, 275 MB, 6 MB | 2.4 s, 73 MB, 4 MB | 81 s, 985 MB, 2 MB |
| pytest (270) | 2.5 s, 200 MB, 76 MB | 2.5 s, 584 MB, 27 MB | 4.3 s, 189 MB, 24 MB | 266 s, 1.9 GB, 22 MB |
| fastapi (1,129) | 2.6 s, 187 MB, 63 MB | 3.2 s, 597 MB, 27 MB | 7.9 s, 291 MB, 54 MB | 498 s, 2.9 GB, 1 MB |
| scikit-learn (1,015) | 15.1 s, 885 MB, 721 MB | 6.4 s, 1.7 GB, 102 MB | 10.8 s, 414 MB, 71 MB | 1,208 s, 5.4 GB, 182 MB |
| pandas (1,510) | 27.5 s, 891 MB, 892 MB | 16.4 s, 2.0 GB, 175 MB | 20.9 s, 541 MB, 138 MB | over 60 min (stopped) |
| django (2,926) | 24.6 s, 899 MB, 891 MB | 11.4 s, 2.3 GB, 173 MB | 23.1 s, 648 MB, 146 MB | not run |
| transformers (4,641) | 74.9 s, 1.8 GB, 1.8 GB | 33.4 s, 4.1 GB, 447 MB | 62.8 s, 1.9 GB, 414 MB | not run |

CseGraph is fastest up to a few hundred files and ties codegraph at pytest (270). Above 400
files codegraph is faster on celery and on the four largest repositories (2.2 to 2.4 times
faster on scikit-learn, django, and transformers); CseGraph wins fastapi. CseGraph uses 40 to
52% of codegraph's memory, and Graphify uses less memory than either on the middle sizes.
CseGraph's index is the largest on disk: 2 to 7 times codegraph's and 4 to 10 times
Graphify's for repositories of 1,000 files or more. CodeGraphContext was skipped above 1,600
files to protect the 16 GB machine and stopped at 60 minutes on pandas. Its index command used
one CPU core, and its `update` re-indexes the whole repository (below).

### Incremental update

Each iteration appends a uniquely named function and two callers (one in the same file, one
in another file, calling it by bare name) to tracked files, runs the tool's update command,
then queries for the new function. 25 iterations per tool and repository, 4 for CodeGraphContext.

| Repository | CseGraph | codegraph | Graphify | CodeGraphContext |
|---|---|---|---|---|
| requests | 0.60 s | 0.41 s | 0.57 s | 66 s |
| click | 0.84 s | 0.48 s | 0.89 s | 127 s |
| flask | 0.61 s | 0.45 s | 0.79 s | 113 s |
| fastapi (1,129) | 0.68 s | 1.02 s | 5.3 s | not run |
| express (JS) | 0.43 s | 0.47 s | 0.43 s | 74 s |
| got (TS) | 0.47 s | 0.72 s | 0.62 s | not run |

Median seconds. All four tools found the new definition and the same-file caller in every
iteration. For the cross-file caller by bare name, with no import: CseGraph found it every
time; codegraph found it on every Python repository and express but 0 of 25 on got; Graphify
found it on every Python repository, 2 of 25 on got, and 4 of 25 on express. No tool failed an
update.

### Robustness

A synthetic repository of 54 hostile cases: syntax errors, a binary file named `.py`, a
Latin-1 file, an empty file, a 1 MB file of 22,000 functions, a 300 KB line, 600 nested
parentheses, CRLF, Japanese and accented file names, a symlink loop, a broken link, circular
imports, 30 files defining one name, a 40-level directory, a 500 KB minified JavaScript file
of 14,000 functions, malformed JavaScript, TypeScript generics, JSX, and mixed ESM and CJS.

| Tool | Survived | Index time | Peak memory | Valid files still searchable (of 12) | Duplicate name reported |
|---|---|---:|---:|---:|---|
| Graphify | yes | 3.5 s | 245 MB | 12 | yes |
| codegraph | yes | 1.4 s | 459 MB | 11 | yes |
| CodeGraphContext | yes | 197 s | 4.4 GB | 11 | yes |
| CseGraph | yes | 1.5 s | 189 MB | 10 | yes |

CseGraph does not index the Latin-1 file (invalid UTF-8, which Python itself rejects) or the
extensionless script with a shebang. codegraph and CodeGraphContext miss the shebang script.

### Determinism

A second index of identical files gave identical answers to all 1,361 repeat lookups for all
four tools (repositories up to 1,200 files).

### Found by this benchmark

Running the suite against CseGraph exposed three defects, fixed with test-first changes
(the benchmark numbers above include the first two):

- `graph head` returned one definition without warning when a module-level function and
  methods shared the name (requests defines `head` and `patch` both ways). It now reports
  the ambiguity.
- Indexing a 500 KB minified JavaScript bundle exceeded 20 GB of memory, because every one of
  14,000 symbols stored the whole one-line file as its signature. It now takes 0.8 s and 94 MB.
- Definitions reported at a decorator's first line were scored as wrong; that was the
  benchmark's scoring, and it is fixed there.

### Changes after the benchmark

Two more changes were made from these results and the whole CseGraph column was re-measured
(1,811 lookups, same repositories, one clean run):

- A call outside every function and class now belongs to the file, as a `calls` edge whose
  source is the file. Python caller recall rose from 0.896 to 0.951, overall from 0.816 to
  0.875, JavaScript and TypeScript from 0.557 to 0.629; sklearn went from 0.71 to 0.96,
  transformers from 0.83 to 0.94, nanoGPT from 0.13 to 1.00. Precision stayed at 1.000
  (one extra caller on `pandas_dtype`), determinism stayed at 100%, and indexing took about
  6% longer.
- Unique-name inference now stays within a language. The first version of the change above
  linked three JavaScript files in django that call a JavaScript `get_format` to the Python
  function of the same name, which lowered precision to 0.997.

- JavaScript functions defined by assignment are now symbols: `req.send = function () {}`,
  `exports.compile = function () {}`, `View.prototype.lookup = function () {}`, and
  `const f = function () {}`. Express went from 0.16 to 0.87 caller recall and from 0.18 to 0.92
  definitions found; JavaScript and TypeScript recall went from 0.63 to 0.75 and definitions
  from 0.75 to 0.86. Python is unchanged, and the incremental update, robustness, and
  determinism results are unchanged. Local helper functions inside other functions, and
  functions assigned inside a top-level `if` block, are still not symbols.
- The first ground truth counted function signatures in TypeScript declaration files
  (`.d.cts` in axios) as definitions, which no tool can be expected to find. They are now
  skipped, and every tool's axios row was measured again; the other rows are unchanged.

### Limits

- One run per tool on one machine. Latency and index times vary by a few percent run to run.
- Ground truth matches calls by name. It does not follow imports or types, so it can count a
  call to an unrelated function of the same name, and it cannot penalize name-based tools.
- JavaScript and TypeScript were four small repositories, with 429 lookups.
- Context packs, impact analysis, and whether an agent finishes more tasks are not measured
  here; see the agent pilot below.
- A tool that skips a file by design, such as one that rejects invalid UTF-8, loses recall
  there without being wrong.
- CodeGraphContext's speed is its CLI's. Used through a long-lived MCP server it would not
  pay the per-command startup.

Rerun with the tools you have installed (`NODE_PATH` must point at a `typescript` 5.x
install for JavaScript and TypeScript):

```bash
python -m tools.benchmarks.competitor_lookup --per-repo 150 --determinism \
  --codegraph PATH --codegraphcontext PATH --graphify PATH \
  --repos sandbox/requests sandbox/click --js-repos sandbox/express
python -m tools.benchmarks.competitor_ops --aspect all --codegraph PATH --graphify PATH
```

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

Rerun the pilot:

```bash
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
