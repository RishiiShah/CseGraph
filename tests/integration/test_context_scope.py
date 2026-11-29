from __future__ import annotations

from pathlib import Path

import pytest

from csegraph import ContextRequest, ContextService, IndexService, to_dict
from csegraph._core.retrieval.file_context import FileContextService
from tools.benchmarks.scope_corpus import ADDITIONAL_SPECS, SPECS, TASKS
from tools.benchmarks.scope_metrics import evaluate_scope, expected_scope


@pytest.fixture(scope="module", params=SPECS + ADDITIONAL_SPECS, ids=lambda spec: spec["name"])
def scope_project(request, tmp_path_factory):
    spec = request.param
    repo = tmp_path_factory.mktemp(spec["name"])
    for name, source in spec["sources"].items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8", newline="\n")
    db = repo / ".csegraph" / "index.db"
    IndexService(db).index(repo)
    return spec, repo, db


@pytest.mark.parametrize("query", TASKS)
@pytest.mark.parametrize("contract", ["symbol", "file"])
def test_frozen_scope_expectations(scope_project, query, contract):
    spec, repo, db = scope_project
    request = ContextRequest(
        task=TASKS[query], repo=str(repo), target="focus", contract=contract, token_budget=2000
    )
    service = ContextService(db) if contract == "symbol" else FileContextService(db)
    payload = to_dict(service.retrieve(request))
    evaluation = evaluate_scope(payload, expected_scope(spec, query))
    assert evaluation["complete"], evaluation
    if contract == "file":
        assert evaluation["source_evidence_recall"] == 1.0, evaluation


@pytest.mark.parametrize("contract", ["symbol", "file"])
def test_always_supplies_selected_bodies(scope_project, contract):
    spec, repo, db = scope_project
    request = ContextRequest(
        task=TASKS["dependencies"],
        repo=str(repo),
        target="focus",
        contract=contract,
        source_mode="always",
        token_budget=2000,
    )
    service = ContextService(db) if contract == "symbol" else FileContextService(db)
    evaluation = evaluate_scope(
        to_dict(service.retrieve(request)), expected_scope(spec, "dependencies")
    )
    assert evaluation["source_evidence_recall"] == 1.0, evaluation
    assert evaluation["complete"], evaluation


@pytest.mark.parametrize(
    "query,task,kind",
    [
        ("dependencies", "Update focus and inspect its dependencies", "auto"),
        ("callers", "Debug focus and inspect its callers", "auto"),
        ("tests", "Update focus and verify its test behavior", "test-impact"),
    ],
)
@pytest.mark.parametrize("contract", ["symbol", "file"])
def test_named_roles_do_not_need_only_or_immediate_keywords(
    scope_project, query, task, kind, contract
):
    spec, repo, db = scope_project
    request = ContextRequest(
        task=task,
        repo=str(repo),
        target="focus",
        task_kind=kind,
        contract=contract,
        token_budget=2000,
    )
    service = ContextService(db) if contract == "symbol" else FileContextService(db)
    expected = expected_scope(spec, query)
    if query == "dependencies":
        expected += expected_scope(spec, "tests")[1:]
    evaluation = evaluate_scope(to_dict(service.retrieve(request)), expected)
    assert evaluation["complete"], evaluation


@pytest.mark.parametrize("contract", ["symbol", "file"])
def test_only_edit_scope_can_explicitly_exclude_verification_tests(scope_project, contract):
    spec, repo, db = scope_project
    request = ContextRequest(
        task="Update focus using only immediate dependencies",
        repo=str(repo),
        target="focus",
        contract=contract,
        token_budget=2000,
    )
    service = ContextService(db) if contract == "symbol" else FileContextService(db)
    evaluation = evaluate_scope(
        to_dict(service.retrieve(request)), expected_scope(spec, "dependencies")
    )
    assert evaluation["complete"], evaluation


@pytest.mark.parametrize("contract", ["symbol", "file"])
def test_safety_cap_reports_missing_callers(tmp_path: Path, contract):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "core.py").write_text("def focus():\n    return 1\n", encoding="utf-8")
    for number in range(30):
        (repo / f"caller_{number}.py").write_text(
            f"from core import focus\n\ndef caller_{number}():\n    return focus()\n",
            encoding="utf-8",
        )
    db = repo / ".csegraph" / "index.db"
    IndexService(db).index(repo)
    request = ContextRequest(
        task=TASKS["callers"], repo=str(repo), target="focus", contract=contract, token_budget=8000
    )
    service = ContextService(db) if contract == "symbol" else FileContextService(db)
    payload = to_dict(service.retrieve(request))
    assert payload["status"] == "partial"
    assert payload.get("missing") or payload.get("omitted") or payload.get("more", {}).get("count")
