from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from csegraph import ContextService, IndexService
from tools.benchmarks import agent as benchmark_agent
from tools.benchmarks.agent import RepositoryAgent, RepositoryAgentProfile
from tools.benchmarks.baseline import PyrightLspProvider, StrongBaselineAdapter, _lsp_locations
from tools.benchmarks.corpus_definitions import build_adaptive_corpus
from tools.benchmarks.execution import execute_benchmark_task
from tools.benchmarks.models import (
    AdaptiveBenchmarkCorpus,
    AdaptiveBenchmarkTask,
    BenchmarkPermittedRange,
    BenchmarkRepository,
)
from tools.benchmarks.quality import corpus_completeness, corpus_quality
from tools.benchmarks.reporting import _evaluate_v2_result
from tools.benchmarks.sandbox import SANDBOX_REPOSITORIES, validate_sandbox_manifest
from tools.benchmarks.sandbox_corpus import build_sandbox_corpus
from tools.benchmarks.schema import load_corpus as load_adaptive_corpus
from tools.benchmarks.workspace import (
    _fixture_revision,
    copy_benchmark_repository,
    prepare_benchmark_repository,
)
from tools.run_adaptive_retrieval_benchmark import (
    REPORT_SCHEMA_VERSION,
    _measure_pair,
)
from tools.run_adaptive_retrieval_benchmark import (
    main as run_adaptive_benchmark,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "csegraph-adaptive-benchmark-v2"
requires_rg = pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep (rg) not installed")


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _git_repo(path: Path, files: dict[str, str]) -> str:
    path.mkdir()
    for name, text in files.items():
        _write(path / name, text)
    git = ["git", "-C", str(path)]
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run([*git, "config", "user.email", "benchmark@example.test"], check=True)
    subprocess.run([*git, "config", "user.name", "Benchmark"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "fixture"], check=True)
    return subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()


def _corpus_payload(tasks: list[dict], repositories: dict | None = None, **extra: object) -> dict:
    return {
        "schema_version": SCHEMA,
        "corpus_version": "test",
        "tier": "pr",
        "status": "ready",
        "repositories": repositories or {},
        "tasks": tasks,
    } | extra


def _bare_task(**overrides: object) -> AdaptiveBenchmarkTask:
    fields: dict = {
        "id": "exact-only",
        "repo": "fixture",
        "commit": "a" * 40,
        "category": "definition",
        "task": "Explain greet",
        "target": "greet",
        "visible_target": "greet",
        "expected_status": "ready",
    }
    return AdaptiveBenchmarkTask(**(fields | overrides))


def _one_task_corpus(tmp_path: Path, tier: str, task: AdaptiveBenchmarkTask):
    return AdaptiveBenchmarkCorpus(
        path=tmp_path / "corpus.json",
        schema_version=SCHEMA,
        version="test",
        tier=tier,
        status="ready",
        unsupported_reason=None,
        repositories={
            "fixture": BenchmarkRepository(path="fixture", url="fixture://local", commit="a" * 40)
        },
        tasks=(task,),
    )


GREET = "def greet(name: str) -> str:\n    return f'hello {name}'\n"


def test_bounded_ripgrep_search_sorts_paths_before_truncating(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    recorded: list[str] = []

    class Process:
        stdout: list[str] = []

        def terminate(self) -> None:
            pass

        def wait(self, *, timeout: float) -> None:
            pass

        def kill(self) -> None:
            pass

    def fake_popen(command: list[str], **_kwargs: object) -> Process:
        recorded.extend(command)
        return Process()

    monkeypatch.setattr(benchmark_agent.subprocess, "Popen", fake_popen)
    assert (
        benchmark_agent._rg_matches(tmp_path, "match", roots=(), globs=("*.py",), result_limit=1)
        == []
    )
    assert recorded[recorded.index("--sort") + 1] == "path"


@requires_rg
def test_repository_agent_does_not_use_hidden_target_and_records_tool_trace(tmp_path: Path):
    _write(tmp_path / "app.py", "def greet(name):\n    return f'hello {name}'\n")
    _write(tmp_path / "secrets.py", "def secret_target():\n    return 'hidden'\n")

    result = StrongBaselineAdapter().retrieve(
        tmp_path, "Explain the greet function", target="secret_target", token_budget=800
    )

    assert result.slices[0].path == "app.py"
    searches = [event for event in result.usage["trace"] if event["action"] == "search"]
    assert searches
    assert all("secret_target" not in event["query"] for event in searches)
    assert result.usage["query_count"] == len(searches)


@requires_rg
def test_repository_agent_reads_only_bounded_source_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _write(
        tmp_path / "app.py",
        "\n".join(["# filler"] * 1000 + ["def greet(value):", "    return value"]),
    )
    profile = RepositoryAgentProfile(
        name="bounded",
        source_globs=("*.py",),
        query_budgets={"definition": 1},
        read_budgets={"definition": 1},
        read_windows=(12,),
    )

    def fail_on_whole_file_read(*_args, **_kwargs):
        raise AssertionError("agent must stream bounded source windows")

    monkeypatch.setattr(Path, "read_text", fail_on_whole_file_read)
    result = RepositoryAgent().retrieve(
        tmp_path, "Explain greet", profile=profile, token_budget=800
    )

    assert result.slices[0].lines[1] - result.slices[0].lines[0] + 1 <= 12


@requires_rg
def test_repository_agent_caps_search_results_per_repo_policy(tmp_path: Path):
    for index in range(12):
        _write(tmp_path / f"module_{index}.py", "def common(value):\n    return value\n")
    profile = RepositoryAgentProfile(
        name="capped",
        source_globs=("*.py",),
        query_budgets={"definition": 1},
        read_budgets={"definition": 2},
        read_windows=(24,),
        match_budgets={"definition": 2},
    )

    result = RepositoryAgent().retrieve(
        tmp_path, "Explain common", profile=profile, token_budget=800
    )

    search = next(event for event in result.usage["trace"] if event["action"] == "search")
    assert search["result_limit"] == 2
    assert search["match_count"] <= 2


def test_benchmark_precision_rejects_unjudged_role_scoped_context():
    task = AdaptiveBenchmarkTask(
        id="impact",
        repo="fixture",
        commit="0" * 40,
        category="cross-file",
        task="Trace callers for greet",
        required_evidence=(),
        permitted_ranges=(BenchmarkPermittedRange(path="app.py", start_line=1, end_line=3),),
    )
    result = {
        "status": "ready",
        "slices": [
            {"path": "app.py", "lines": [1, 3], "role": "target"},
            {"path": "caller.py", "lines": [8, 12], "role": "caller"},
        ],
    }

    assert _evaluate_v2_result(task, result, adaptive=True)["precision"] == 0.5


@requires_rg
def test_strong_baseline_reads_selectively_and_stays_inside_budget(tmp_path: Path):
    _write(tmp_path / "helpers.py", "def clean_name(value):\n    return value.strip().title()\n")
    _write(
        tmp_path / "users.py",
        "from helpers import clean_name\n\n"
        "def create_user(name):\n    return {'name': clean_name(name)}\n",
    )
    _write(tmp_path / "docs" / "users.md", "create_user implementation and examples.\n")

    result = StrongBaselineAdapter().retrieve(
        tmp_path,
        "Implement create_user with clean_name",
        target="symbol::users.py::function::create_user",
        token_budget=800,
    )

    assert result.slices[0].path == "users.py"
    assert any(item.path == "helpers.py" for item in result.slices)
    assert result.usage["tokens"] <= 800
    assert all(item.lines[1] - item.lines[0] + 1 <= 80 for item in result.slices)
    assert result.usage["rg_calls"] >= 1 and result.usage["file_read_calls"] >= 1


class _LspRecorder:
    last_latency_ms = 0.0

    def __init__(self, warning: str | None = None):
        self.warning = warning
        self.calls: list[str] = []

    def definitions(self, *_args):
        self.calls.append("definitions")
        return []

    def references(self, *_args):
        self.calls.append("references")
        return []


@requires_rg
@pytest.mark.parametrize(
    ("kind", "prompt", "budget", "calls"),
    [
        ("definition", "Explain greet", 512, []),
        ("cross-file", "Update greet and inspect its callers", 800, ["references"]),
    ],
)
def test_strong_baseline_calls_lsp_only_for_impact_tasks(
    tmp_path: Path, kind: str, prompt: str, budget: int, calls: list[str]
):
    _write(tmp_path / "app.py", GREET)
    provider = _LspRecorder("optional language server unavailable " * 20 if not calls else None)

    result = StrongBaselineAdapter(definition_provider=provider).retrieve(
        tmp_path, prompt, target="greet", task_kind=kind, token_budget=budget
    )

    assert provider.calls == calls
    assert result.usage["lsp_calls"] == len(calls)
    assert result.usage["tokens"] <= budget


def test_lsp_locations_accepts_location_and_location_link():
    assert _lsp_locations(
        [
            {"uri": "file:///tmp/example.py", "range": {"start": {"line": 4, "character": 2}}},
            {
                "targetUri": "file:///tmp/linked.py",
                "targetSelectionRange": {"start": {"line": 8, "character": 1}},
            },
        ]
    ) == [(Path("/tmp/example.py"), 5), (Path("/tmp/linked.py"), 9)]


def test_pyright_provider_disables_version_mismatch(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("tools.benchmarks.baseline.shutil.which", lambda c: f"/bin/{c}")
    monkeypatch.setattr(
        "tools.benchmarks.baseline.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=args[0], returncode=0, stdout="pyright 0.0.1\n", stderr=""
        ),
    )

    provider = PyrightLspProvider(expected_version="1.1.407")

    assert provider.available is False
    assert "expected version 1.1.407" in str(provider.warning)


def test_sandbox_manifest_covers_repositories_at_multiple_scales(tmp_path: Path):
    from tools.bootstrap_benchmark_sandbox import bootstrap_sandbox

    validate_sandbox_manifest(SANDBOX_REPOSITORIES)
    assert {spec.size_tier for spec in SANDBOX_REPOSITORIES} >= {
        "tiny",
        "small",
        "medium",
        "large",
    }
    assert len({spec.path for spec in SANDBOX_REPOSITORIES}) == len(SANDBOX_REPOSITORIES)

    report = bootstrap_sandbox(tmp_path, specs=SANDBOX_REPOSITORIES[:2], dry_run=True)
    assert [item["status"] for item in report] == ["would_clone", "would_clone"]
    assert not (tmp_path / "sandbox").exists()


@pytest.mark.parametrize(
    ("source", "check"),
    [
        (
            "def alpha(value):\n    return value\n\ndef beta(value):\n    return alpha(value)\n",
            lambda corpus, spec: (
                corpus.tier == "sandbox"
                and corpus.tasks
                and all(task.target is None for task in corpus.tasks)
                and all(
                    task.token_budget == spec.token_budgets["definition"] for task in corpus.tasks
                )
                and all(task.agent_profile == "sandbox/tiny" for task in corpus.tasks)
            ),
        ),
        (
            "def public_api():\n    def nested_helper():\n        return 1\n    return nested_helper()\n"
            "\nfor _ in range(1):\n    def loop_helper():\n        return 2\n",
            lambda corpus, spec: (
                {task.visible_target for task in corpus.tasks}
                == {"symbol::src/app.py::function::public_api"}
            ),
        ),
        (
            "class Large:\n" + "\n".join(f"    value_{n} = {n}" for n in range(120)) + "\n",
            lambda corpus, spec: corpus.tasks[0].token_budget > spec.token_budgets["definition"],
        ),
        (
            "def duplicate():\n    return 1\n\ndef duplicate():\n    return 2\n",
            lambda corpus, spec: corpus.tasks[0].expected_target.line == 4,
        ),
    ],
    ids=["no-oracle-targets", "skips-unindexed-nested", "expands-large-budget", "last-duplicate"],
)
def test_sandbox_corpus_generation(tmp_path: Path, source: str, check):
    _write(tmp_path / "sandbox" / "tiny" / "src" / "app.py", source)
    spec = replace(
        SANDBOX_REPOSITORIES[0],
        name="tiny",
        path="sandbox/tiny",
        source_roots=("src",),
        scenario_templates=(("definition", "Explain {name}"),),
    )

    assert check(build_sandbox_corpus(tmp_path, specs=(spec,)), spec)


@pytest.mark.parametrize(
    ("tier", "task_count", "repos"),
    [
        ("pr", 22, {"benchmarks/fixtures/adaptive_pr"}),
        (
            "nightly",
            60,
            {"benchmarks/fixtures/adaptive_pr", "benchmarks/fixtures/adaptive_js_ts"},
        ),
        ("release", 30, {"sandbox/micrograd", "sandbox/flask", "sandbox/django"}),
    ],
)
def test_builtin_corpora_are_complete_consistent_and_pass_quality(tier, task_count, repos):
    corpus = build_adaptive_corpus(tier, repo_root=REPO_ROOT)
    tasks = corpus.tasks

    assert not list((REPO_ROOT / "benchmarks" / "adaptive").glob("*.json"))
    assert corpus.schema_version == SCHEMA
    assert len(tasks) == task_count
    assert len({task.id for task in tasks}) == task_count
    assert repos <= set(corpus.repositories)
    assert all(task.commit == corpus.repositories[task.repo].commit for task in tasks)
    assert all(len(task.commit) == 40 and task.permitted_ranges for task in tasks)
    assert all(task.visible_target == task.target for task in tasks if task.target is not None)
    assert all(
        task.expected_target is not None for task in tasks if task.expected_status == "ready"
    )
    for task in tasks:
        for evidence in task.required_evidence:
            assert any(
                permitted.path == evidence.path
                and permitted.start_line <= evidence.line <= permitted.end_line
                for permitted in task.permitted_ranges
            ), (task.id, evidence)
    assert corpus_completeness(corpus)["complete"] is True
    assert corpus_quality(corpus)["passed"] is True


def test_pr_corpus_mix_covers_targetless_ambiguous_structural_and_agent_tasks():
    corpus = build_adaptive_corpus("pr", repo_root=REPO_ROOT)
    tasks = corpus.tasks
    gates = corpus_quality(corpus)["gates"]

    assert sum(task.target is None for task in tasks) >= 8
    assert sum(task.category == "ambiguous" for task in tasks) == 4
    assert sum(task.category == "structural" for task in tasks) == 2
    assert sum(task.execution_mode == "agent" for task in tasks) >= 1
    assert sum(task.expected_status in {"partial", "insufficient"} for task in tasks) >= 1
    assert gates["agent_task_coverage"] and gates["required_test_evidence"]
    assert gates["insufficient_budget_coverage"]


def test_nightly_corpus_has_twelve_tasks_per_category():
    nightly = build_adaptive_corpus("nightly", repo_root=REPO_ROOT)

    assert nightly.status == "ready"
    assert all(task.expected_status == "ready" for task in nightly.tasks)
    assert {
        category: sum(task.category == category for task in nightly.tasks)
        for category in {"definition", "debug", "refactor", "cross-file", "test-impact"}
    } == dict.fromkeys(["definition", "debug", "refactor", "cross-file", "test-impact"], 12)


def test_corpus_completeness_rejects_required_evidence_outside_permitted_ranges():
    corpus = build_adaptive_corpus("nightly", repo_root=REPO_ROOT)
    task = next(task for task in corpus.tasks if task.id == "py-test-impact-dispatch-order")
    contradictory = replace(
        task,
        permitted_ranges=tuple(
            permitted
            for permitted in task.permitted_ranges
            if permitted.path != "src/order_handlers.py"
        ),
    )
    invalid = replace(
        corpus,
        tasks=tuple(contradictory if item.id == task.id else item for item in corpus.tasks),
    )

    report = corpus_completeness(invalid)

    assert report["invalid_task_ids"] == [task.id]
    assert not report["gates"]["task_contracts_complete"]
    assert not report["complete"]


@pytest.mark.parametrize(
    ("tier", "task_id", "expected_roles", "exact_scope"),
    [
        ("pr", "fixture-debug-save-user", {"save_user": "target", "create_user": "caller"}, True),
        (
            "pr",
            "fixture-impact-display-name",
            {
                "display_name": "target",
                "normalize": "dependency",
                "test_display_name_formats_name": "test",
            },
            True,
        ),
        (
            "pr",
            "fixture-structural-create-user",
            {"create_user": "target", "normalize": "dependency", "handle": "caller"},
            False,
        ),
        (
            "pr",
            "fixture-structural-run-signup",
            {"run_signup": "target", "dispatch": "dependency"},
            False,
        ),
        (
            "nightly",
            "js-debug-invoice-handler",
            {"handleAccount": "dependency", "handleInvoice": "dependency"},
            False,
        ),
    ],
)
def test_fixture_tasks_match_requested_scope(tmp_path, tier, task_id, expected_roles, exact_scope):
    corpus = build_adaptive_corpus(tier, repo_root=REPO_ROOT)
    task = next(task for task in corpus.tasks if task.id == task_id)
    repo = tmp_path / "fixture"
    copy_benchmark_repository(REPO_ROOT / task.repo, repo)
    db = tmp_path / "index.db"
    IndexService(db).index(repo)

    result = _measure_pair(
        task,
        repo,
        ContextService(db),
        StrongBaselineAdapter(),
        budget=task.token_budget,
        temperature="cold",
    )["adaptive"]

    roles = {item["symbol"]: item["role"] for item in result["slices"]}
    assert expected_roles.items() <= roles.items()
    if exact_scope:
        assert roles == expected_roles
    evaluation = _evaluate_v2_result(task, result, adaptive=True)
    assert evaluation["precision"] == 1.0
    assert evaluation["success"]


def test_named_corpus_can_run_without_a_manifest_file(tmp_path: Path):
    output = tmp_path / "report.json"

    assert (
        run_adaptive_benchmark(
            [
                *("--corpus", "pr", "--repo-root", str(REPO_ROOT), "--limit", "0"),
                *("--pyright", "off", "--output", str(output)),
            ]
        )
        == 0
    )

    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["corpus"]["tier"] == "pr"
    assert report["corpus"]["path"] == "<generated:pr>"


def test_runner_reports_index_diagnostics_and_adaptive_usage(tmp_path: Path):
    repo = tmp_path / "sandbox" / "fixture"
    _write(repo / "app.py", GREET)
    commit = _fixture_revision(repo)
    task = {
        "id": "greet",
        "repo": "sandbox/fixture",
        "commit": commit,
        "category": "definition",
        "task": "Explain greet",
        "target": "greet",
        "expected_status": "ready",
        "expected_target": {"path": "app.py", "line": 1, "name": "greet"},
        "required_evidence": [{"path": "app.py", "line": 1, "role": "target"}],
        "permitted_ranges": [{"path": "app.py", "lines": [1, 2]}],
    }
    corpus_path = _write(
        tmp_path / "corpus.json",
        json.dumps(
            _corpus_payload(
                [task], {"sandbox/fixture": {"url": "fixture://local", "commit": commit}}
            )
        ),
    )
    output = tmp_path / "report.json"

    assert (
        run_adaptive_benchmark(
            [
                *("--corpus", str(corpus_path), "--repo-root", str(tmp_path)),
                *("--modes", "warm", "--samples", "2", "--pyright", "off"),
                *("--output", str(output)),
            ]
        )
        == 0
    )

    report = json.loads(output.read_text(encoding="utf-8"))
    index = report["repositories"]["sandbox/fixture"]["index"]
    result = report["tasks"][0]
    assert REPORT_SCHEMA_VERSION == "csegraph-adaptive-retrieval-report-v6"
    assert report["repositories"]["sandbox/fixture"]["workspace_hygiene"]["clean"] is True
    assert index["files_indexed"] == 1 and index["cache_misses"] == 1
    assert index["db_size_bytes"] > 0 and index["parse_cache_size_bytes"] > 0
    assert report["corpus"]["quality"]["warnings"]
    assert report["configuration"]["samples"] == 2
    assert report["summary"]["by_repo"]["sandbox/fixture"]["adaptive_sample_count"] == 2
    assert result["selected_mode"] == "warm"
    assert result["adaptive"]["sample_count"] == 2
    assert result["adaptive"]["tokens"] > 0


@pytest.mark.parametrize(
    ("tier", "warnings", "failed_gates"),
    [
        (
            "pr",
            {"all_tasks_have_explicit_targets", "agent_task_coverage_missing"},
            {"agent_task_coverage"},
        ),
        ("release", set(), {"targetless_coverage", "required_test_evidence"}),
    ],
)
def test_corpus_quality_flags_flattering_retrieval_corpus(
    tmp_path: Path, tier, warnings, failed_gates
):
    quality = corpus_quality(_one_task_corpus(tmp_path, tier, _bare_task()))

    assert quality["passed"] is False
    assert warnings <= set(quality["warnings"])
    assert all(quality["gates"][gate] is False for gate in failed_gates)


def test_local_pr_fixture_revision_is_content_addressed(tmp_path: Path):
    corpus = build_adaptive_corpus("pr", repo_root=REPO_ROOT)
    repository = corpus.repositories["benchmarks/fixtures/adaptive_pr"]

    prepared = prepare_benchmark_repository(
        repository, repo_root=REPO_ROOT, cache_root=tmp_path, bootstrap_missing=False
    )

    assert prepared.path == (REPO_ROOT / repository.path).resolve()
    assert prepared.observed_commit == repository.commit
    assert prepared.commit_matches is True
    assert prepared.bootstrapped is False


def test_benchmark_repository_copy_scrubs_runtime_artifacts(tmp_path: Path):
    source = tmp_path / "source"
    _write(source / "app.py", "def greet():\n    return 'hi'\n")
    before = _fixture_revision(source)
    ignored_files = [
        ".git/HEAD",
        ".csegraph/index.db",
        "__pycache__/app.cpython-314.pyc",
        ".pytest_cache/README.md",
        "build/artifact.txt",
        ".DS_Store",
        "nested/module.pyc",
        "nested/module.pyo",
    ]
    for name in ignored_files:
        _write(source / name, "x")
    _write(source / "nested" / "keep.py", "pass\n")
    _write(source / "nested" / "keep.PYC", "keep")

    hygiene = copy_benchmark_repository(source, tmp_path / "copy")

    copied = tmp_path / "copy"
    assert not any((copied / name).exists() for name in ignored_files)
    assert (copied / "app.py").is_file()
    assert (copied / "nested" / "keep.py").is_file()
    assert (copied / "nested" / "keep.PYC").is_file()
    assert hygiene["clean"] is True
    assert ".csegraph" in hygiene["ignored_names"]
    (source / "nested" / "keep.py").unlink()
    (source / "nested" / "keep.PYC").unlink()
    (source / "build").rename(source / "build_gone")
    shutil.rmtree(source / "build_gone")
    assert _fixture_revision(source) == before


def _loader_task(**overrides: object) -> dict:
    return {
        "id": "same",
        "repo": "sandbox/repo",
        "commit": "a" * 40,
        "category": "definition",
        "task": "one",
    } | overrides


@pytest.mark.parametrize(
    "repo_path",
    ["", ".", "./", "csegraph", "./csegraph", "csegraph/src", "tools", "sandbox"]
    + ["benchmarks/fixtures", "sandbox/../tools"],
)
def test_corpus_loader_rejects_csegraph_self_repository(tmp_path: Path, repo_path: str):
    payload = _corpus_payload(
        [
            _loader_task(
                repo=repo_path,
                expected_status="ready",
                expected_target={"path": "csegraph/x.py", "line": 57, "id": "symbol::x"},
                required_evidence=[{"path": "csegraph/x.py", "line": 57, "role": "target"}],
                permitted_ranges=[{"path": "csegraph/x.py", "lines": [57, 66]}],
            )
        ],
        {repo_path: {"url": "fixture://local", "commit": "a" * 40}},
    )
    path = _write(tmp_path / "corpus.json", json.dumps(payload))

    with pytest.raises(ValueError, match="CseGraph itself"):
        load_adaptive_corpus(path)


@pytest.mark.parametrize(
    ("tasks", "match"),
    [
        ([_loader_task(), _loader_task(task="two")], "Duplicate benchmark task id"),
        (
            [
                _loader_task(
                    expected_status="ready",
                    expected_locations=["app.py"],
                    permitted_files=["app.py"],
                )
            ],
            "expected_target",
        ),
    ],
)
def test_corpus_loader_rejects_invalid_tasks(tmp_path: Path, tasks, match):
    payload = _corpus_payload(
        tasks, {"sandbox/repo": {"url": "https://example.invalid/r.git", "commit": "a" * 40}}
    )
    if match.startswith("Duplicate"):
        payload["schema_version"] = "csegraph-adaptive-benchmark-v1"
    path = _write(tmp_path / "corpus.json", json.dumps(payload))

    with pytest.raises(ValueError, match=match):
        load_adaptive_corpus(path)


def test_repository_bootstrap_uses_pinned_local_commit(tmp_path: Path):
    source = tmp_path / "source"
    commit = _git_repo(source, {"app.py": "def hello():\n    return 'hello'\n"})

    prepared = prepare_benchmark_repository(
        BenchmarkRepository(path="missing/repo", url=str(source), commit=commit),
        repo_root=tmp_path / "workspace",
        cache_root=tmp_path / "cache",
        bootstrap_missing=True,
    )

    assert prepared.path is not None
    assert prepared.bootstrapped is True
    assert prepared.commit_matches is True
    assert prepared.observed_commit == commit


def test_prepare_repository_rejects_symlink_to_csegraph_itself(tmp_path: Path):
    (tmp_path / "sandbox").mkdir()
    (tmp_path / "sandbox" / "self").symlink_to(tmp_path, target_is_directory=True)
    repository = BenchmarkRepository(
        path="sandbox/self", url="https://x.invalid/r.git", commit="a" * 40
    )

    with pytest.raises(ValueError, match="outside sandbox or fixtures"):
        prepare_benchmark_repository(
            repository, repo_root=tmp_path, cache_root=tmp_path / "cache", bootstrap_missing=False
        )


def test_agent_task_executor_runs_argv_checks_and_enforces_permitted_files(tmp_path: Path):
    repo = tmp_path / "repo"
    _git_repo(repo, {"app.py": "VALUE = 1\n"})
    task = AdaptiveBenchmarkTask(
        id="agent-fixture",
        repo="repo",
        commit="a" * 40,
        category="debug",
        task="Set value to two",
        expected_locations=("app.py",),
        permitted_files=("app.py",),
        test_command=(
            sys.executable,
            "-c",
            "from pathlib import Path; assert 'VALUE = 2' in Path('app.py').read_text()",
        ),
        hidden_checks=(
            (sys.executable, "-c", "from pathlib import Path; assert Path('app.py').exists()"),
        ),
        execution_mode="agent",
    )

    result = execute_benchmark_task(
        task,
        repo,
        agent_command=(
            sys.executable,
            "-c",
            "from pathlib import Path; Path('app.py').write_text('VALUE = 2\\n')",
        ),
    )

    assert result.status == "passed"
    assert result.changed_files == ("app.py",)
    assert result.permitted_files_ok is True
    assert (repo / "app.py").read_text() == "VALUE = 1\n"
