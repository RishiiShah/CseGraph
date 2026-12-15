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

## Comparison with other code-graph tools (2.2.0)

Measured 2026-12-12 on an Apple M4 (10 cores, 16 GB, macOS 27), one run per tool and
repository, all four tools on the same pinned repositories. The 34 repositories are the 16
from the earlier comparison (12 Python, 4 JavaScript and TypeScript) and the 18 Rust, Java,
and Go corpora below (`tools/bootstrap_language_corpora.py`).

| Tool | Version |
|---|---|
| CseGraph | 2.2.0 |
| [codegraph](https://github.com/colbymchenry/codegraph) | 1.6.7 |
| [CodeGraphContext](https://github.com/CodeGraphContext/CodeGraphContext) | 0.6.15 |
| [Graphify](https://github.com/Graphify-Labs/graphify) | 0.9.129 (code only, no LLM) |

Two measurements. **Name-based**: `tools/benchmarks/competitor_lookup.py`, with each tool asked
by bare name for up to 150 uniquely named functions per repository, and the truth listing every
file that calls that name (Python `ast`, the TypeScript compiler API, `syn`, `javac`,
`go/types`). **Type-resolved**: `tools/benchmarks/semantic_lookup.py`, Rust, Java, and Go only,
where a caller counts only if the compiler front end resolves the call to that definition
(rust-analyzer, `javac`, `go/types`). That one detects false callers that share a name, and the
name-based one cannot. CodeGraphContext was skipped above 1,400 files (pandas, django,
transformers, guava): it stopped at 60 minutes on pandas in the earlier run, and it used up to
4.5 GB below that size. Every tool gets its own fresh copy, an isolated `HOME`, and telemetry
off. Results are not committed; rerun the commands at the end of this section.

### Type-resolved caller lookup (Rust, Java, Go)

Micro-averaged over targets whose definition the tool found. Targets are 1,800 per language
(1,500 for CodeGraphContext on Java), all names that something else shares plus an even sample
of the rest.

| Tool | Rust precision / recall | Java precision / recall | Go precision / recall | All three: precision / recall | Targets with a false caller |
|---|---:|---:|---:|---:|---:|
| CseGraph | 0.878 / 0.881 | 0.966 / 0.875 | 0.982 / 0.909 | 0.941 / 0.891 | 2.3% |
| codegraph | 0.874 / 0.898 | 0.965 / 0.923 | 0.986 / 0.989 | **0.943 / 0.943** | 2.4% |
| CodeGraphContext | 0.732 / 0.606 | 0.934 / 0.769 | 0.808 / 0.378 | 0.816 / 0.554 | 3.8% |
| Graphify | **0.938** / 0.469 | **0.977** / 0.914 | **0.992** / 0.715 | **0.974** / 0.687 | **1.4%** |

codegraph and CseGraph are equally precise; codegraph finds more of the real callers (0.943
against 0.891), mostly in Go (0.989 against 0.909) and Java (0.923 against 0.875). Graphify is
the most precise and misses the most. On names that something else shares, the hard case,
precision was CseGraph 0.693, codegraph 0.695, CodeGraphContext 0.437, and Graphify 0.703 for
Rust; and 0.941, 0.965, 0.377, and 0.963 for Go.

Where CseGraph misses Go callers that codegraph finds (162 caller files), 131 (81%) are names
the Go standard library also defines (`Get`, `Done`, `Wait`, `New`). CseGraph does not link a
call on a receiver whose type the source does not state. Inferring a receiver's type from a constructor or a
function's return type is the clearest improvement this measurement points to.

### Name-based caller lookup (all five languages)

| Tool | Python (1,382) | JS and TS (429) | Rust (858) | Java (842) | Go (900) | All (4,411) | Precision, all |
|---|---:|---:|---:|---:|---:|---:|---:|
| CseGraph | **0.953** | **0.870** | **0.912** | **0.940** | 0.946 | **0.933** | 0.998 |
| codegraph | 0.931 | 0.795 | 0.867 | 0.912 | **0.959** | 0.907 | 0.996 |
| CodeGraphContext | 0.874 | 0.697 | 0.699 | 0.859 | 0.478 | 0.721 | 0.988 |
| Graphify | 0.695 | 0.658 | 0.630 | 0.893 | 0.775 | 0.733 | 0.984 |

Caller recall, mean per lookup (lookups per language in parentheses; CodeGraphContext ran 3,869
of the 4,411). Every tool's precision is 0.98 to 1.00 against this truth, so this table mostly
measures recall. CseGraph leads on four of the five languages; codegraph leads on Go. Definition
found: CseGraph 0.976, codegraph 0.968, CodeGraphContext 0.986, Graphify 0.951. Duplicate names
reported as ambiguous instead of answered with one silent pick, on Rust, Java, and Go: CseGraph
0.993, codegraph 0.922, CodeGraphContext 0.956, Graphify 0.944.

Python caller recall by repository:

| Repository (files) | CseGraph | codegraph | CodeGraphContext | Graphify |
|---|---:|---:|---:|---:|
| requests (37) | 0.98 | 0.98 | 0.99 | 0.91 |
| click (76) | 0.95 | 0.96 | 0.83 | 0.59 |
| flask (83) | 0.99 | 0.96 | 0.81 | 0.59 |
| pytest (270) | 0.89 | 0.90 | 0.91 | 0.70 |
| celery (416) | 0.96 | 0.84 | 0.77 | 0.62 |
| fastapi (1,129) | 0.99 | 0.96 | 0.94 | 0.86 |
| scikit-learn (1,015) | 0.96 | 0.93 | 0.90 | 0.58 |
| pandas (1,510) | 0.95 | 0.92 | not run | 0.69 |
| django (2,926) | 0.95 | 0.92 | not run | 0.69 |
| transformers (4,641) | 0.94 | 0.96 | not run | 0.78 |

### Speed and cost

| Tool | Query p50 | Query p95 | Index transformers (4,641 files) | Index guava (3,234 files) | Index hugo (966 files) |
|---|---:|---:|---|---|---|
| CseGraph | **0.06 s** | **0.10 s** | 78 s, 1.9 GB peak, 1.9 GB on disk | 63 s, 629 MB, 872 MB | 7.1 s, 251 MB, 127 MB |
| codegraph | 0.09 s | 0.11 s | **40 s**, 3.8 GB, 447 MB | **22 s**, 2.2 GB, 427 MB | **4.2 s**, 932 MB, 72 MB |
| CodeGraphContext | 10.8 s | 11.4 s | not run | not run | 643 s, 4.5 GB, 133 MB |
| Graphify | 0.30 to 0.81 s | 0.63 to 4.8 s | 58 s, 2.0 GB\*, **414 MB** | 23 s, 814 MB\*, **350 MB** | 8.4 s, 306 MB\*, **57 MB** |

Query latency per command, including process start (Graphify's slow tail is the repositories of
1,000 files or more). CseGraph answers fastest; codegraph indexes large repositories about twice
as fast; CseGraph's index is the largest on disk (median 2.1 times codegraph's over the 34
repositories, and 1.8 to 7.1 times on the seven of 900 files or more). The guava index time was
34 s in a quieter run on the same machine, so treat single index timings as ±50%.

\* Graphify's peak memory in this run is its largest single process. Graphify extracts in one
worker process per CPU, and the benchmark took peak memory from `time -l`, which reports only
the largest process. Sampling the whole process group every 50 ms
(2026-12-12, same machine) gave:

| Repository | CseGraph | codegraph | Graphify, all processes | Graphify, largest process | Graphify processes |
|---|---:|---:|---:|---:|---:|
| scikit-learn (1,015 `.py`) | **882 MB** | 1,568 MB | 898 MB | 412 MB | 12 |
| django (2,926 `.py`) | **920 MB** | 2,095 MB | 1,079 MB | 637 MB | 12 |
| hugo (966 `.go`) | **250 MB** | 1,038 MB | 954 MB | 297 MB | 12 |

Counted across its processes, Graphify uses as much memory as CseGraph or more. The runner now
records the larger of the group sample and `time`'s figure (`Runner.run`), so later runs
compare like with like.

### CPU use during indexing

`/usr/bin/time` on scikit-learn (1,015 files, 2026-12-12):

| Tool | Wall | CPU (user + sys) | CPU ÷ wall |
|---|---:|---:|---:|
| CseGraph | 16.5 s | 16.0 s | 0.96 |
| codegraph | 6.5 s | 26.3 s | 4.0 |
| Graphify | 9.6 s | 42.4 s | 4.4 |

codegraph uses about four cores (CPU ÷ wall 4.0) and finishes sooner, at 26.3 s of CPU against
CseGraph's 16.0 s. CseGraph uses about one core (0.96) and runs every phase on it.

CseGraph's cold index of scikit-learn, by phase:

| Phase | Time | Resident memory at the end |
|---|---:|---:|
| Discover and parse 1,019 files | 5.4 s | 170 MB |
| Write symbols, edges, and call occurrences | 7.2 s | 791 MB |
| Secondary indexes, file edges | 0.8 s | 873 MB |
| `PRAGMA integrity_check` and `foreign_key_check` | 1.3 s | 873 MB |
| `PRAGMA optimize` and close | 0.3 s | 856 MB |

The write, not the parse, was most of the time and all of the memory growth. 82% of the
index's payload (369 of 452 MB) was the `candidate_targets` column of `edge_occurrences`: every
ambiguous call stored the full list of definitions of its name, so each of scikit-learn's
44,102 ambiguous calls such as `.fit()` repeated a list of about 300 ids (up to 25 KB). The
only reader acts on a single candidate and skips any list of two or more, so CseGraph now
stores two (since 2.3.0). With identical edges, occurrences, and symbols
(checked by hashing every other column):

| Repository | Index on disk | Peak memory | Index time |
|---|---:|---:|---:|
| scikit-learn | 721 → **308 MB** | 881 → **422 MB** | 15.9 → **12.8 s** |
| django | 913 → **657 MB** | 921 → **752 MB** | 26.7 → **24.2 s** |
| hugo | 129 → 129 MB | 250 → 249 MB | 7.1 → 7.2 s |

Medians of two runs each. Sorting the occurrence rows by key before inserting would remove
another 3 to 6% of the file (the hash key leaves pages about two-thirds full) and about a
second on django, but it added 36 to 90 MB of peak memory, so it was not kept. Parsing in
parallel is the remaining lever for index time.

### After the comparison: Go receiver types (2.3.0)

The Go gap to codegraph was mostly receivers whose type the source states indirectly. Of the
Go callers codegraph found and CseGraph missed, classified by how the receiver was declared:
`x := f()` 33%, a package-level `var` 25%, a parameter of another package's type 16%,
`x := v.(*T)` 11%. 27% of all Go misses were not resolution at all: `graph` keeps 200 edges,
and edges between the target's neighbours sorted ahead of the target's own callers.

CseGraph now takes the receiver's type from `x := f()` and `x := pkg.F()` (the function's
declared result type, read from the stored signature so a refresh agrees with a full index),
from `x := v.(*T)` and `x, ok := v.(*T)`, from `var x = ...`, and from a package-level `var` in
the same file; and `graph` keeps the queried node's own edges first when it truncates.
Compiler-resolved truth, same 1,800 Go targets:

| | Precision | Recall | Recall, names something else shares |
|---|---:|---:|---:|
| CseGraph 2.2.0 | 0.982 | 0.909 | 0.797 |
| CseGraph after | **0.984** | **0.944** | **0.880** |
| codegraph 1.6.7 | 0.986 | 0.989 | 0.993 |

Rust and Java are unchanged to the third decimal; name-based Python, JavaScript, and
TypeScript are identical; name-based Go recall per repository rose by up to 2.2 points (gin
0.936 to 0.958) with precision unchanged except caddy (0.993 to 0.992).

### What this does not show

- One run per tool and repository; differences of a point or two are not significant.
- Incremental updates, hostile input, and determinism were not rerun; the earlier results
  below (2.1.1 and the earlier tool versions) still describe them.
- Whether an agent finishes more tasks with any of these tools (see the agent pilot below).
- [Serena](https://github.com/oraios/serena), which answers through real language servers, is
  a different kind of tool and is not measured here.

Rerun (paths to the competitors' executables):

```bash
python -m tools.benchmarks.semantic_lookup --language go --repos sandbox/go_cobra ... \
  --codegraph PATH --codegraphcontext PATH --graphify PATH --cgc-max-files 1400
python -m tools.benchmarks.competitor_lookup --per-repo 150 --cgc-max-files 1400 \
  --codegraph PATH --codegraphcontext PATH --graphify PATH \
  --repos sandbox/requests ... --js-repos ... --rust-repos ... --java-repos ... --go-repos ...
```

## Agent adoption: do agents use the installed tool? (2.3.0)

`tools/benchmarks/agent_adoption.py`, measured 2026-12-15 with Claude Code
2.1.347 in `claude -p` on the logged-in plan, Haiku and Sonnet. The suites were django
(`slugify-nfkc`, `rename-camel-case`, `get-text-list-or`) and click_hard (`envvar-split`,
`star-args-order`, `join-options-count`). Each task ran 3 times per arm and model: 36 runs
per arm, 252 runs in total.

Unlike the agent pilot below, the harness adds nothing to the prompt. Each arm runs the tool's
own installer in a throwaway copy of the repository. The agent sees only that arm's MCP servers
(`--strict-mcp-config`).

- `csegraph`: CseGraph 2.3.0, `csegraph index` and `csegraph install --platform claude-code`.
- `codegraph`: codegraph 1.6.7, `codegraph init` and `codegraph install --target claude
  --location local`. The installer adds `alwaysLoad`, an auto-allow rule, and a
  UserPromptSubmit hook that adds 725 to 9,223 characters of context to every prompt.
- `codegraph_nohook`: the same without the hook.
- `graphify`: Graphify 0.9.129, `graphify update` and `graphify install --platform claude`.
  The installer writes a skill and a CLAUDE.md rule; Graphify has no MCP server.
- `csegraph_alwaysload` and `csegraph_hook`: prototypes, one change each on top of
  `csegraph`. The first adds `alwaysLoad: true` to `.mcp.json`; `csegraph install` does this
  since 2.3.1. The second adds a
  UserPromptSubmit hook (`tools/benchmarks/csegraph_prompt_hook.py`) that injects
  `csegraph context` output for the prompt (749 to 902 characters in these runs).

A run uses the tool when the agent calls one of the tool's MCP tools, runs its executable, or
loads its skill. Shell commands that only mention the index directory, such as
`grep --exclude-dir=.codegraph`, do not count. Hook context is what the prompt hook printed,
logged by the harness, because stream-json does not report UserPromptSubmit hooks.

| Arm | Runs using the tool | Tool calls per run | Hook context | Hidden tests | Turns (Haiku / Sonnet) | Context tokens per run (Haiku / Sonnet) |
|---|---:|---:|---:|---:|---:|---:|
| plain | — | — | — | 36/36 | 9.2 / 6.1 | 556k / 218k |
| csegraph | 31/36 | 1.36 | — | 36/36 | 10.4 / 7.1 | 671k / 289k |
| codegraph | 14/36 | 0.39 | 36/36 | 36/36 | 7.8 / 5.3 | 563k / 228k |
| codegraph_nohook | 20/36 | 0.64 | — | 36/36 | 8.4 / 5.9 | 570k / 241k |
| graphify | 0/36 | 0 | — | 36/36 | 10.1 / 6.5 | 575k / 233k |
| csegraph_alwaysload | 35/36 | 1.39 | — | 36/36 | 10.1 / 6.3 | 674k / 255k |
| csegraph_hook | 25/36 | 0.83 | 36/36 | 36/36 | 9.3 / 6.9 | 557k / 272k |

Per model, CseGraph was used in 14/18 Haiku runs and 17/18 Sonnet runs, and codegraph's
agent called it in 10/18 and 4/18. Context tokens include cached tokens. Over the 12 model and
task cells, the median ratio of context tokens to `plain` was 1.18 for `csegraph`, 0.99 for
`codegraph`, 0.97 for `codegraph_nohook`, 1.06 for `graphify`, 1.19 for
`csegraph_alwaysload`, and 1.04 for `csegraph_hook`.

Findings:

- Every arm passed every hidden test (252/252). These tasks do not show that any tool helps
  an agent finish work; they show only use and cost.
- Agents call CseGraph more often than codegraph or Graphify. Its CLAUDE.md block is what
  makes the difference. In the agent pilot below, the MCP server alone, without that block,
  was called in 0 to 2 of 6 to 15 runs.
- No agent ran Graphify in 36 runs. Agents excluded `graphify-out/` from grep but never
  ran `graphify` or loaded its skill.
- codegraph's hook supplies context in every run, so its agent needs fewer turns (median 0.8
  fewer than `plain`) and costs about the same as `plain`.
- CseGraph's tools are deferred, so in 31 of 36 runs the agent spent a `ToolSearch` call
  loading their schemas first. With `alwaysLoad` that dropped to 0 of 36, use rose from 31 to
  35, and the median turn difference from `plain` fell from +0.7 to 0. Context tokens did not
  fall (median ratio 1.19).
- The CseGraph prompt-hook prototype cut Haiku context from 671k to 557k but not Sonnet's
  (272k against 289k), and it still needed `ToolSearch` in 26 runs. On a vague question in a
  smoke test, `csegraph context` on the raw prompt returned `ambiguous` with wrong candidates;
  codegraph's hook found the right symbol for the same prompt.
- A `csegraph_context` result is smaller than a `codegraph_explore` result (median 4,053
  against 15,622 characters). CseGraph runs took about 6 seconds longer than `plain` on both
  models. The Stop hook's `csegraph refresh` takes 1.1 s on django with no change and 3.7 s
  after an edit, and each `context` call takes about 1 s; together these account for part
  of the difference.

Limits: 3 repeats on 6 small tasks in two Python repositories, one agent (Claude Code), and
a ceiling on pass rates. Prototype arms ran after the others, in a separate batch. Differences in context
tokens within about 20% are within the spread seen between cells (for example, `csegraph`
ranged from 0.91 to 2.05 times `plain`).

Rerun (prototype arms are opt-in through `--arms`):

```bash
python -m tools.benchmarks.agent_adoption --suite django --repeats 3 --models haiku sonnet \
  --csegraph PATH --codegraph PATH --graphify PATH
```

## Earlier comparison (2.1.1, 2026-12-03)


Measured 2026-12-03 on an Apple M4 (10 cores, 16 GB, macOS 27) with two scripts,
`tools/benchmarks/competitor_lookup.py` and `tools/benchmarks/competitor_ops.py`.
One run per tool, so small differences are not significant. Totals: 6,794 caller
lookups, 2,559 ambiguity probes, 5,444 repeat answers for the determinism check, and
466 incremental update cycles, plus a hostile-input repository.

| Tool | Version |
|---|---|
| CseGraph | measured as 2.1.1 plus the changes listed under "Found by this benchmark" and "Changes after the benchmark", all released in 2.2.0 |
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
52% of codegraph's memory. (Graphify's figures in this table are its largest single process,
not its total; see "Speed and cost" above.)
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

## Rust

Measured 2026-12-10 on an Apple M4 (macOS, rustc 1.100.0, rust-analyzer 1.100.0), one run
per repository, CseGraph only. Six repositories pinned in `tools/bootstrap_language_corpora.py`
(`python tools/bootstrap_language_corpora.py --language rust`):
fd 5c8c805 (25 `.rs` files), bat 51f0085 (68), ripgrep 3e85c6c (105), serde_json fb0e084 (73),
regex fde4946 (227), tokio b1ad429 (816). All are under `sandbox/`, never CseGraph itself.

Two measurements, because a name-based truth cannot tell a real caller from a different
function that shares the name.

### Name-based lookup

Same method as the other languages (`tools/benchmarks/competitor_lookup.py --rust-repos`). The
truth is the `syn` parser (`tools/benchmarks/rust_ground_truth`, no tree-sitter code): per
repository up to 150 functions whose name is defined once, and every file that calls that
name. It also parses the arguments of macros that read as expressions or statements
(`println!`, `assert_eq!`, `vec!`, `cfg_time! { fn ... }`).

| Repository (files) | Lookups | Definition found | Caller recall | Caller precision | Duplicate names reported | Index |
|---|---:|---:|---:|---:|---:|---|
| fd (25) | 108 | 0.991 | 0.932 | 1.000 | 17/17 | 0.29 s, 50 MB, 4.4 MB |
| bat (68) | 150 | 0.987 | 0.936 | 1.000 | 35/35 | 1.42 s, 126 MB, 30.5 MB |
| ripgrep (105) | 150 | 0.987 | 0.936 | 1.000 | 75/75 | 1.09 s, 95 MB, 21.8 MB |
| serde_json (73) | 150 | 0.980 | 0.821 | 1.000 | 75/75 | 0.48 s, 59 MB, 8.0 MB |
| regex (227) | 150 | 1.000 | 0.962 | 1.000 | 75/75 | 2.06 s, 129 MB, 34.3 MB |
| tokio (816) | 150 | 0.967 | 0.891 | 0.983 | 73/75 | 3.27 s, 191 MB, 61.4 MB |
| **All** | **858** | **0.985** | **0.912** | **0.997** | **350/352** | |

A second index of identical files gave identical answers to all 858 repeat lookups. Query
latency was 0.06 s (p50) and 0.06 s (p95).

### Type-resolved lookup

`tools/benchmarks/semantic_lookup.py --language rust`. The truth is rust-analyzer's LSIF output
(`rust-analyzer lsif`), which resolves each call with the compiler front end: `m.lock()` is
`Mutex::lock`, not a repository function that happens to be named `lock`. A reference counts
as a call when the identifier is directly followed by `(` or a turbofish and `(`
(`tools/benchmarks/rust_semantic_truth.py`).

Targets are functions whose name is defined once. Common names are **not** excluded, because
they are where false links appear. A target is *exposed* when some file calls a function of
that name that is not this definition. Per repository the exposed targets are all measured
(274 in total); the clean targets are sampled evenly, up to 300 targets per repository.

Before: the first Rust support, which resolved a call by its bare name as Python does. After:
resolution uses how the call was written.

| Repository | Targets | Exposed | Precision before → after | Recall before → after | Targets with a false link |
|---|---:|---:|---:|---:|---:|
| fd | 300 | 12 | 0.835 → 0.980 | 0.987 → 0.966 | 10 → 3 |
| bat | 300 | 25 | 0.668 → 0.948 | 0.970 → 0.941 | 20 → 7 |
| ripgrep | 300 | 57 | 0.584 → 0.895 | 0.987 → 0.800 | 52 → 19 |
| serde_json | 300 | 22 | 0.806 → 0.962 | 0.979 → 0.913 | 19 → 7 |
| regex | 300 | 31 | 0.744 → 0.986 | 0.964 → 0.928 | 24 → 4 |
| tokio | 300 | 127 | 0.524 → 0.738 | 0.977 → 0.835 | 87 → 45 |
| **All** | **1,800** | **274** | **0.639 → 0.878** | **0.977 → 0.881** | **212 → 85** |

| Group | Targets | Precision before → after | Recall before → after | Targets with a false link |
|---|---:|---:|---:|---:|
| Names with no collision | 1,526 | 0.998 → 0.998 | 0.990 → 0.961 | 0.1% → 0.1% |
| Names with a collision | 274 | 0.389 → 0.693 | 0.953 → 0.745 | 80.2% → 31.7% |

For names that nothing else shares, results are almost the same before and after. For names
that something else shares, name matching alone was wrong for 80% of targets, and it now is for
32% (rates are over targets whose definition was found). The cost is recall: 0.953 → 0.745 on
those names. Of the 177 caller files CseGraph now misses across the six repositories, 152
(86%) involve a name the standard library also defines (`elapsed`, `offset`, `contains`),
which CseGraph declines to link when the receiver's type is unknown.

What the resolver does, each rule backed by a false link measured above:

- `self.go()` and `Self::go()` reach the enclosing type's method only.
- `Type::go()` reaches a repository type's method, never a function when `Type` is external
  (`Vec::new`, `Mutex::lock`).
- `module::go()` reaches a function defined in a module of that name, or in a directory of
  that name (`time::sleep_until` is defined in `time/sleep.rs`). When no repository module
  matches and the standard library has that function in that module (`panic::catch_unwind`),
  the call is the standard one. The pairs come from rustdoc's HTML for std
  (`tools/generate_rust_std_names.py`).
- `value.go()` on an unknown receiver reaches a unique repository method unless the standard
  library defines a method of that name. The 1,890 names come from the same rustdoc source.
  Neither `syn` nor tree-sitter can read all of `core` (nightly syntax in `option.rs` and
  `result.rs`), which first left `map`, `unwrap`, and `and_then` out of the set.
- A call inside macro arguments (`println!("{}", f(x))`) counts, with its form read from the
  tokens before the name (`.`, `::`).
- Lookup by name prefers an exact-case match (`batch` is not `Batch`), and falls back to a
  case-insensitive match only when nothing matches exactly.

### Limits of this measurement

- **Truth gaps.** rust-analyzer analyses the active `cfg` for this machine, so code behind
  `cfg(windows)`, `cfg(loom)` and similar is not in its truth. A caller in such a file
  (53 in total, 46 of them in tokio) is reported as unverifiable and does not count for or
  against CseGraph. A `cfg`-disabled function inside an analysed file is not detected, which
  understates precision.
- **`syn` skips files it cannot parse**: 2 of bat's `.rs` files. Calls in macros whose
  arguments read as neither expressions nor statements (`select!`, `quote!`) are not in the
  name-based truth, so CseGraph's calls found there count as false callers (tokio, precision
  0.983).
- **Still wrong without receiver types**: `builder.max_depth(n)` on a type from another crate
  links to a repository method of the same name (fd: `max_depth`, `threads`).
- **Not handled**: `use` imports are not parsed, so a method on a type reached only through
  an import is linked by name; calls through a type alias (`type OwnedDFA = DFA<Vec<u32>>`),
  trait objects and generics are not resolved by type.
- **One run per repository.** The sample of non-colliding names is evenly spaced, not random.
  Repositories are libraries and command-line tools; none is a service with heavy generated
  code.

## Java

Measured 2026-12-11 on an Apple M4 (macOS, OpenJDK 25.0.3), one run per repository, CseGraph
only. Six repositories pinned in `tools/bootstrap_language_corpora.py`
(`python tools/bootstrap_language_corpora.py --language java`): gson b222bd6 (268 `.java`
files), jsoup d90d575 (215), commons-lang 30975d5 (664), picocli 10509c0 (410), junit4 890f3c9
(471), guava a9904bf (3,234). All are under `sandbox/`, never CseGraph itself.

The ground truth for both measurements is `javac`'s compiler API
(`tools/benchmarks/java_ground_truth/JavaTruth.java`), which shares no code with tree-sitter. It
parses and attributes every file with the repository's own source roots on the source path and
no class path.

### Name-based lookup

`tools/benchmarks/competitor_lookup.py --java-repos`. Per repository up to 150 methods whose
name is declared once, and every file that invokes that name. Constructors are not definitions;
`super(...)` and `this(...)` are not method calls.

| Repository (files) | Lookups | Definition found | Caller recall | Caller precision | Duplicate names reported | Index |
|---|---:|---:|---:|---:|---:|---|
| gson (268) | 150 | 0.993 | 0.887 | 1.000 | 74/75 | 2.0 s, 180 MB, 80 MB |
| jsoup (215) | 150 | 0.987 | 0.964 | 1.000 | 75/75 | 2.4 s, 187 MB, 65 MB |
| commons-lang (664) | 150 | 0.993 | 0.971 | 1.000 | 74/75 | 8.4 s, 373 MB, 321 MB |
| picocli (410) | 150 | 0.980 | 0.951 | 1.000 | 73/75 | 5.9 s, 282 MB, 172 MB |
| junit4 (471) | 150 | 0.960 | 0.921 | 0.998 | 73/75 | 1.2 s, 114 MB, 35 MB |
| guava (3,234) | 92 | 0.967 | 0.946 | 1.000 | 75/75 | 34.0 s, 863 MB, 872 MB |
| **All** | **842** | **0.981** | **0.940** | **1.000** | **444/450** | |

A second index of identical files gave identical answers to all 750 repeat lookups (guava was
over the 1,200-file determinism limit and was not repeated). Query latency was 0.07 s (p50) and
0.11 s (p95). Guava's index database is 872 MB for 3,234 files, the largest in this report.

### Type-resolved lookup

`tools/benchmarks/semantic_lookup.py --language java`. javac resolves each invocation to the
method it calls, so `names.add(x)` on a `List` is `List.add`, not a repository `add`. Targets
are methods whose name is declared once; common names are not excluded. A target is *exposed*
when some file invokes a different method of that name. All 309 exposed targets are measured;
the clean targets are sampled evenly, up to 300 targets per repository.

Before: a call resolved by its bare name. After: resolution uses how the call was written and
the receiver's declared type.

| Repository | Methods | Exposed | Calls javac resolved | Precision before → after | Recall before → after | Targets with a false link |
|---|---:|---:|---:|---:|---:|---:|
| gson | 3,296 | 36 | 59% | 0.486 → 0.891 | 0.833 → 0.839 | 30 → 4 |
| jsoup | 4,744 | 36 | 79% | 0.665 → 0.975 | 0.921 → 0.918 | 23 → 4 |
| commons-lang | 11,644 | 68 | 66% | 0.374 → 0.959 | 0.972 → 0.966 | 64 → 6 |
| picocli | 6,555 | 51 | 75% | 0.607 → 0.996 | 0.777 → 0.766 | 23 → 1 |
| junit4 | 4,001 | 26 | 90% | 0.512 → 0.981 | 0.975 → 0.987 | 19 → 1 |
| guava | 55,742 | 92 | 37% | 0.750 → 1.000 | 1.000 → 1.000 | 3 → 0 |
| **All (1,800 targets)** | | **309** | | **0.537 → 0.966** | **0.877 → 0.875** | **162 → 16** |

| Group | Targets | Precision before → after | Recall before → after | Targets with a false link |
|---|---:|---:|---:|---:|
| Names with no collision | 1,491 | 1.000 → 1.000 | 0.948 → 0.975 | 0% → 0% |
| Names with a collision | 309 | 0.352 → 0.928 | 0.809 → 0.778 | 55.3% → 5.4% |

Rates are over targets whose definition was found. For names that something else shares, name
matching alone was wrong for 55% of targets and now is for 5%. Recall on those names fell
0.809 → 0.778. Of the 142 caller files CseGraph misses, 49 (35%) involve a name the JDK also
defines; most of the rest call through a receiver whose type the source does not state, such
as `a.b().c()`.

What the resolver does, each rule backed by a false link measured above:

- `go()` and `this.go()` reach the enclosing class's method; failing that, a unique method in
  the same file (an outer class), then a unique repository method, unless the JDK defines an
  instance method of that name (an inherited `toString()`).
- `Type.go()` reaches that repository type's method, never a repository method when `Type` is
  external (`Math.max`).
- `value.go()` reads the receiver's declared type from the source: a parameter, a local
  variable, a field, `this.field`, `new Foo()`, a cast, or a for-each variable. A repository
  type gives that type's method. An external type (`List`) gives no repository method. With no
  written type (`a.b().c()`), a unique repository method is linked unless the JDK has a method
  of that name.
- Overloads are separate symbols and are not told apart without argument types, so a call to
  an overloaded name stays unlinked.
- The 4,008 JDK names are the public and protected instance methods of `java.base`, by
  reflection (`tools/generate_java_std_names.py`). The first version read every `java.*` module
  (10,478 names, 5,698 of them from `java.desktop`); on five of the repositories the narrower
  list gave the same precision (0.965 against 0.967) and higher recall (picocli 0.741 → 0.766,
  jsoup 0.906 → 0.918), and it keeps the wheel under its size limit.

### Limits of this measurement

- **Truth gaps.** javac resolved 37% to 90% of invocations because the repositories' own
  dependencies (JUnit, Truth, checker annotations) are not on the class path. A caller whose
  call javac could not resolve is reported as unverifiable and counts for neither side (174
  caller files across the six repositories). Guava's 37% makes its sample the weakest: most of
  its measurable targets have no resolved callers.
- **The JDK name list stops at `java.base`.** A repository method named like a method in
  `java.xml`, `java.sql`, or `java.logging` can be linked to a call that is really the JDK's.
- **Not handled**: imports (a method reached only through a static import is linked by name),
  inheritance from a repository superclass beyond a unique-name guess, generics and lambdas'
  parameter types, `var` initialized by a method call, method references, and Kotlin, Scala or
  Groovy sources in the same repository.
- **One run per repository.** The sample of non-colliding names is evenly spaced, not random.

## Go

Measured 2026-12-11 on an Apple M4 (macOS arm64, go1.27.3), one run per repository, CseGraph
only. Six repositories pinned in `tools/bootstrap_language_corpora.py`
(`python tools/bootstrap_language_corpora.py --language go`): cobra adbc881 (36 `.go` files),
testify 87a7b9d (61), fzf 75bf7e1 (91), gin eb4d4b5 (98), caddy 23ef0d1 (429), hugo 165d80e
(966). All are under `sandbox/`, never CseGraph itself.

The ground truth for both measurements is `go/parser` and `go/types` through
`golang.org/x/tools/go/packages` (`tools/benchmarks/go_ground_truth`), the type checker the
compiler uses, with test files loaded alongside their packages. It shares no code with
tree-sitter.

### Name-based lookup

`tools/benchmarks/competitor_lookup.py --go-repos`. Per repository up to 150 functions or
methods whose name is declared once (interface methods count as declarations), and every file
that calls that name. A conversion such as `[]byte(x)` is not a call.

| Repository (files) | Lookups | Definition found | Caller recall | Caller precision | Duplicate names reported | Index |
|---|---:|---:|---:|---:|---:|---|
| cobra (36) | 150 | 1.000 | 0.968 | 0.996 | 6/6 | 0.56 s, 60 MB, 10 MB |
| testify (61) | 150 | 0.973 | 0.930 | 0.996 | 75/75 | 0.98 s, 84 MB, 20 MB |
| fzf (91) | 150 | 0.947 | 0.913 | 0.981 | 67/67 | 1.01 s, 74 MB, 13 MB |
| gin (98) | 150 | 0.987 | 0.936 | 1.000 | 68/68 | 1.07 s, 87 MB, 19 MB |
| caddy (429) | 150 | 0.993 | 0.943 | 0.993 | 75/75 | 4.31 s, 188 MB, 76 MB |
| hugo (966) | 150 | 1.000 | 0.984 | 0.993 | 75/75 | 7.32 s, 250 MB, 127 MB |
| **All** | **900** | **0.983** | **0.946** | **0.993** | **366/366** | |

A second index of identical files gave identical answers to all 900 repeat lookups. Query
latency was 0.06 s (p50) and 0.08 s (p95). The fzf definition misses are functions defined in
both `x_unix.go` and `x_windows.go`: the truth type-checks only this platform's file, while
CseGraph indexes both and correctly reports the name as ambiguous.

### Type-resolved lookup

`tools/benchmarks/semantic_lookup.py --language go`. go/types resolves each call to the
declaration it invokes, so `buf.Write(x)` on a `bytes.Buffer` is never a repository `Write`.
Targets are functions and methods whose name is declared once; common names are not excluded.
A target is *exposed* when some file calls a different function of that name. All 243 exposed
targets are measured; the clean targets are sampled evenly, up to 300 targets per repository.

Before: a call resolved by its bare name. After: resolution uses how the call was written and
the receiver's written type.

| Repository | Functions | Exposed | Calls go/types resolved | Precision before → after | Recall before → after | Targets with a false link |
|---|---:|---:|---:|---:|---:|---:|
| cobra | 595 | 11 | 92% | 0.860 → 0.985 | 0.972 → 0.937 | 11 → 2 |
| testify | 1,529 | 14 | 88% | 0.873 → 1.000 | 0.993 → 0.954 | 12 → 0 |
| fzf | 974 | 20 | 64% | 0.898 → 0.987 | 0.991 → 0.963 | 16 → 1 |
| gin | 1,342 | 15 | 95% | 0.730 → 1.000 | 0.950 → 0.933 | 13 → 0 |
| caddy | 3,918 | 65 | 87% | 0.565 → 0.970 | 0.899 → 0.835 | 62 → 12 |
| hugo | 9,443 | 118 | 89% | 0.285 → 0.977 | 0.978 → 0.933 | 101 → 7 |
| **All (1,800 targets)** | | **243** | | **0.567 → 0.982** | **0.953 → 0.909** | **215 → 22** |

| Group | Targets | Precision before → after | Recall before → after | Targets with a false link |
|---|---:|---:|---:|---:|
| Names with no collision | 1,557 | 1.000 → 1.000 | 0.969 → 0.964 | 0% → 0% |
| Names with a collision | 243 | 0.291 → 0.941 | 0.920 → 0.797 | 96.0% → 9.8% |

Rates are over targets whose definition was found. For names that something else shares, name
matching alone was wrong for 96% of targets (hugo: 101 of 300 targets had a false caller) and
now is for 10%. Recall on those names fell 0.920 → 0.797. Of the 167 caller files CseGraph
misses, 134 (80%) involve a name the standard library also defines (`Write`, `Get`, `Close`).

What the resolver does, each rule backed by a false link measured above:

- `f()` reaches a function in the same package (directory) and nothing elsewhere: Go has no
  repository-wide lookup for a bare name.
- `recv.M()` on the method's own receiver variable reaches that type's method; a method promoted
  from an embedded type falls back to a unique method in the package.
- `pkg.F()` reaches a function in the directory the import names. The module path is read from
  `go.mod`; an import outside the module (`fmt`, `gopkg.in/yaml.v3`) reaches nothing.
- `value.M()` reads the receiver's written type: a parameter, a `var x T`, `x := T{...}` or
  `&T{...}`, or a field of the receiver (`p.cache.Get()`). A repository type gives its method;
  an external type (`bytes.Buffer`) gives none. With no written type, a unique repository
  method is linked unless the standard library has an exported method of that name. The 1,183
  names come from go/types over `std` (`tools/generate_go_std_names.py`).
- Interface methods are declarations of their own (`Sink.Flush`), so a call through an interface
  variable reaches the interface method, as in go/types, not an implementation.

### Limits of this measurement

- **Truth gaps.** go/types resolved 64% to 95% of calls (fzf is lowest). Packages that only
  build on another platform are not analysed. A caller whose call go/types did not resolve is
  reported as unverifiable and counts for neither side (29 caller files across the six
  repositories).
- **One platform.** Files excluded by build constraints on macOS arm64 are not in the truth, but
  CseGraph indexes them.
- **Not handled**: the result type of a method call (`x := a.B(); x.M()`), a package-level
  `var` declared in another file of the package, methods promoted from an embedded struct,
  method values, dot imports, generic type parameters' methods, modules that import each other
  through `replace`, and cgo. A plain function call's result type (`x := NewT()`,
  `x := pkg.NewT()`) is resolved since the change below.
- **Cost of the truth**: type-checking dependencies from source took 4.7 GB for hugo.
- **One run per repository.** The sample of non-colliding names is evenly spaced, not random.
