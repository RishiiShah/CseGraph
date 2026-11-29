from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from tools.benchmarks.models import (
    AdaptiveBenchmarkTask,
    BenchmarkEvidenceExpectation,
    BenchmarkPermittedRange,
    BenchmarkTargetExpectation,
)
from tools.benchmarks.reporting import _evaluate_v2_result, _summary


def test_source_spanning_unrelated_lines_cannot_get_perfect_joint_success():
    task = AdaptiveBenchmarkTask(
        id="span",
        repo="fixture",
        commit="0" * 40,
        category="definition",
        task="Show run",
        expected_target=BenchmarkTargetExpectation("app.py", 1, name="run"),
        required_evidence=(BenchmarkEvidenceExpectation("app.py", 1, role="target"),),
        permitted_ranges=(BenchmarkPermittedRange("app.py", 1, 2),),
    )
    result = {
        "status": "ready",
        "target": {"name": "run", "path": "app.py", "lines": [1, 2]},
        "slices": [{"path": "app.py", "lines": [1, 62], "role": "target"}],
        "tokens": 600,
        "budget": 800,
    }
    evaluation = _evaluate_v2_result(task, result, adaptive=True)
    assert evaluation["slice_overlap_precision"] == 1.0
    assert evaluation["span_precision"] == 2 / 62
    assert not evaluation["success"]


def test_joint_success_checks_roles_continuation_and_budget():
    task = AdaptiveBenchmarkTask(
        id="test",
        repo="fixture",
        commit="0" * 40,
        category="cross-file",
        task="Trace run",
        expected_target=BenchmarkTargetExpectation("app.py", 1, name="run"),
        required_evidence=(BenchmarkEvidenceExpectation("app.py", 1, role="dependency"),),
        permitted_ranges=(BenchmarkPermittedRange("app.py", 1, 3),),
        expected_next_tool="csegraph_graph",
    )
    result = {
        "status": "ready",
        "target": {"path": "app.py", "lines": [1, 3], "name": "run"},
        "slices": [{"path": "app.py", "lines": [1, 3], "role": "caller"}],
        "next": {"tool": "csegraph_context"},
        "tokens": 801,
        "budget": 800,
    }

    evaluation = _evaluate_v2_result(task, result, adaptive=True)

    assert evaluation["recall"] == 1
    assert evaluation["precision"] == 1
    assert evaluation["relationship_role_total"] == 1
    assert evaluation["relationship_role_hits"] == 0
    assert not evaluation["success"]
    result.update(next={"tool": "csegraph_graph"}, tokens=800)
    result["slices"][0]["role"] = "dependency"
    assert _evaluate_v2_result(task, result, adaptive=True)["success"]
    assert (
        _evaluate_v2_result(replace(task, required_evidence=()), result, adaptive=True)[
            "relationship_role_total"
        ]
        == 0
    )


def test_cold_failure_is_visible_when_selected_warm_result_passes():
    good = {
        "status": "ready",
        "tokens": 100,
        "budget": 800,
        "target_found": True,
        "status_matched": True,
        "recall": 1.0,
        "precision": 1.0,
        "role_recall": 1.0,
        "next_tool_matched": True,
        "success": True,
        "f1": 1.0,
        "tool_observed_latency_ms": 1.0,
        "engine_latency_ms": 1.0,
        "tool_calls": 1,
    }
    bad = {**good, "success": False, "recall": 0.0, "f1": 0.0}
    task = {
        "id": "test",
        "status": "measured",
        "repo": "fixture",
        "category": "definition",
        "selected_mode": "warm",
        "adaptive": good,
        "baseline": good,
        "measurements": {
            "cold": {"samples": [{"adaptive": bad, "baseline": good}]},
            "warm": {"samples": [{"adaptive": good, "baseline": good}]},
        },
    }

    summary = _summary(
        [task],
        None,
        completeness={"complete": True, "tier": "pr"},
        quality={"passed": True, "gates": {}},
        evaluated_complete_corpus=True,
        pyright_required=False,
        pyright_available=False,
    )

    assert summary["adaptive_joint_success_rate"] == 1
    assert summary["by_mode"]["cold"]["adaptive_joint_success_rate"] == 0
    assert summary["by_mode"]["warm"]["adaptive_joint_success_rate"] == 1
    assert not summary["gates"]["all_modes_correct"]
    assert not summary["release_gates_passed"]
    assert summary["relationship_role_recall"] is None
    assert summary["relationship_evidence_count"] == 0
    assert not summary["execution_run"]


def test_benchmark_uses_actual_budget_without_diagnostics(tmp_path: Path, monkeypatch):
    from csegraph import ContextService, IndexService
    from tools.benchmarks.baseline import StrongBaselineAdapter
    from tools.run_adaptive_retrieval_benchmark import _measure_pair

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def run():\n    return 1\n")
    db = str(tmp_path / "index.db")
    IndexService(db).index(repo)
    requests = []
    retrieve = ContextService.retrieve

    def record_request(service, request):
        requests.append(request)
        return retrieve(service, request)

    monkeypatch.setattr(ContextService, "retrieve", record_request)
    task = AdaptiveBenchmarkTask(
        id="test",
        repo="fixture",
        commit="0" * 40,
        category="definition",
        task="Explain run",
        visible_target="run",
    )
    result = _measure_pair(
        task, repo, ContextService(db), StrongBaselineAdapter(), budget=256, temperature="cold"
    )

    assert [(request.token_budget, request.diagnostic) for request in requests] == [(256, False)]
    assert result["adaptive"]["tokens"] <= 256
    assert "file_read_calls" not in result["adaptive"]
    assert "query_count" not in result["adaptive"]
