"""Readable, source-driven adaptive benchmark corpus definitions.

The benchmark runner builds these corpora in memory. JSON is produced only for
explicit benchmark reports or local generated stress corpora, never as a
repository source file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tools.benchmarks.models import AdaptiveBenchmarkCorpus
from tools.benchmarks.sandbox import SANDBOX_REPOSITORIES
from tools.benchmarks.schema import TASK_SCHEMA_VERSION_V2, load_corpus
from tools.benchmarks.workspace import _fixture_revision

CORPUS_NAMES = ("pr", "nightly", "release", "sandbox")
CORPUS_VERSIONS = {
    "pr": "2026.11.26",
    "nightly": "2026.11.26.2",
    "release": "2026.11.26",
    "sandbox": "2026.11.06-sandbox-lookup-v3",
}
REPOSITORY_URLS = {
    "benchmarks/fixtures/adaptive_pr": "fixture://local",
    "benchmarks/fixtures/adaptive_js_ts": "fixture://local",
}
REPOSITORY_URLS.update({spec.path: spec.url for spec in SANDBOX_REPOSITORIES})
PINNED_SANDBOX_COMMITS = {spec.path: spec.commit for spec in SANDBOX_REPOSITORIES}


def _target(
    path: str, line: int, *, name: str | None = None, id: str | None = None
) -> dict[str, Any]:
    value: dict[str, Any] = {"path": path, "line": line}
    if name is not None:
        value["name"] = name
    if id is not None:
        value["id"] = id
    return value


def _evidence(path: str, line: int, *, role: str | None = None) -> dict[str, Any]:
    value: dict[str, Any] = {"path": path, "line": line}
    if role is not None:
        value["role"] = role
    return value


def _range(path: str, start: int, end: int) -> dict[str, Any]:
    return {"path": path, "lines": [start, end]}


def _task(
    repo: str,
    task_id: str,
    category: str,
    prompt: str,
    *,
    target: str | None = None,
    status: str = "ready",
    expected_target: dict[str, Any] | None = None,
    candidates: tuple[dict[str, Any], ...] = (),
    evidence: tuple[dict[str, Any], ...] = (),
    permitted: tuple[dict[str, Any], ...] = (),
    **extra: Any,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "id": task_id,
        "repo": repo,
        "category": category,
        "task": prompt,
        "expected_status": status,
    }
    if target is not None:
        value["target"] = target
        value["visible_target"] = target
    if expected_target is not None:
        value["expected_target"] = expected_target
    if candidates:
        value["expected_candidates"] = list(candidates)
    if evidence:
        value["required_evidence"] = list(evidence)
    if permitted:
        value["permitted_ranges"] = list(permitted)
    value.update(extra)
    return value


_TASKS: dict[str, tuple[dict[str, Any], ...]] = {
    "pr": (
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-exact-add",
            "definition",
            "Explain the add function",
            target="add",
            expected_target=_target(
                "src/math_ops.py", 1, name="add", id="symbol::src/math_ops.py::function::add"
            ),
            evidence=(_evidence("src/math_ops.py", 1, role="target"),),
            permitted=(_range("src/math_ops.py", 1, 2),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-exact-multiply",
            "definition",
            "Explain the multiply function",
            target="multiply",
            expected_target=_target(
                "src/math_ops.py",
                5,
                name="multiply",
                id="symbol::src/math_ops.py::function::multiply",
            ),
            evidence=(_evidence("src/math_ops.py", 5, role="target"),),
            permitted=(_range("src/math_ops.py", 5, 6),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-exact-normalize",
            "definition",
            "Explain normalize",
            target="normalize",
            expected_target=_target(
                "src/math_ops.py",
                9,
                name="normalize",
                id="symbol::src/math_ops.py::function::normalize",
            ),
            evidence=(_evidence("src/math_ops.py", 9, role="target"),),
            permitted=(_range("src/math_ops.py", 9, 10),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-exact-user",
            "definition",
            "Explain the User model",
            target="User",
            expected_target=_target(
                "src/models.py", 1, name="User", id="symbol::src/models.py::class::User"
            ),
            evidence=(_evidence("src/models.py", 1, role="target"),),
            permitted=(_range("src/models.py", 1, 6),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-exact-dispatch",
            "definition",
            "Explain dispatch",
            target="dispatch",
            expected_target=_target(
                "src/router.py", 12, name="dispatch", id="symbol::src/router.py::function::dispatch"
            ),
            evidence=(_evidence("src/router.py", 12, role="target"),),
            permitted=(_range("src/router.py", 12, 13),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-targetless-create-user",
            "definition",
            "Explain create_user",
            expected_target=_target(
                "src/service.py",
                6,
                name="create_user",
                id="symbol::src/service.py::function::create_user",
            ),
            evidence=(_evidence("src/service.py", 6, role="target"),),
            permitted=(_range("src/service.py", 6, 8),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-targetless-display-name",
            "definition",
            "Find display_name",
            expected_target=_target(
                "src/service.py",
                11,
                name="display_name",
                id="symbol::src/service.py::function::display_name",
            ),
            evidence=(_evidence("src/service.py", 11, role="target"),),
            permitted=(_range("src/service.py", 11, 12),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-targetless-load-user",
            "definition",
            "Find load_user",
            expected_target=_target(
                "src/repository.py",
                8,
                name="load_user",
                id="symbol::src/repository.py::function::load_user",
            ),
            evidence=(_evidence("src/repository.py", 8, role="target"),),
            permitted=(_range("src/repository.py", 8, 9),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-targetless-run-signup",
            "definition",
            "Explain run_signup",
            expected_target=_target(
                "src/workflow.py",
                5,
                name="run_signup",
                id="symbol::src/workflow.py::function::run_signup",
            ),
            evidence=(_evidence("src/workflow.py", 5, role="target"),),
            permitted=(_range("src/workflow.py", 5, 7),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-ambiguous-handle",
            "ambiguous",
            "Update handle",
            status="ambiguous",
            candidates=(
                _target(
                    "src/order_handlers.py",
                    4,
                    name="handle",
                    id="symbol::src/order_handlers.py::function::handle",
                ),
                _target(
                    "src/user_handlers.py",
                    4,
                    name="handle",
                    id="symbol::src/user_handlers.py::function::handle",
                ),
            ),
            permitted=(
                _range("src/order_handlers.py", 4, 5),
                _range("src/user_handlers.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-ambiguous-save",
            "ambiguous",
            "Update save",
            status="ambiguous",
            candidates=(
                _target(
                    "src/models.py",
                    5,
                    name="User.save",
                    id="symbol::src/models.py::method::User.save",
                ),
                _target(
                    "src/models.py",
                    13,
                    name="Order.save",
                    id="symbol::src/models.py::method::Order.save",
                ),
            ),
            permitted=(_range("src/models.py", 5, 14),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-ambiguous-process",
            "ambiguous",
            "Update process",
            status="ambiguous",
            candidates=(
                _target(
                    "src/payments.py",
                    1,
                    name="process",
                    id="symbol::src/payments.py::function::process",
                ),
                _target(
                    "src/refunds.py",
                    1,
                    name="process",
                    id="symbol::src/refunds.py::function::process",
                ),
            ),
            permitted=(
                _range("src/payments.py", 1, 2),
                _range("src/refunds.py", 1, 2),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-ambiguous-validate",
            "ambiguous",
            "Update validate",
            status="ambiguous",
            candidates=(
                _target(
                    "src/payments.py",
                    5,
                    name="validate",
                    id="symbol::src/payments.py::function::validate",
                ),
                _target(
                    "src/refunds.py",
                    5,
                    name="validate",
                    id="symbol::src/refunds.py::function::validate",
                ),
            ),
            permitted=(
                _range("src/payments.py", 5, 6),
                _range("src/refunds.py", 5, 6),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-impact-create-user",
            "cross-file",
            "Update create_user and inspect its dependencies and tests",
            target="create_user",
            expected_target=_target(
                "src/service.py",
                6,
                name="create_user",
                id="symbol::src/service.py::function::create_user",
            ),
            evidence=(
                _evidence("src/service.py", 6, role="target"),
                _evidence("src/math_ops.py", 9, role="dependency"),
                _evidence("src/repository.py", 4, role="dependency"),
            ),
            permitted=(
                _range("src/service.py", 6, 8),
                _range("src/math_ops.py", 9, 10),
                _range("src/repository.py", 4, 5),
                _range("src/models.py", 1, 6),
                _range("tests/test_service.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-impact-dispatch",
            "cross-file",
            "Update dispatch and inspect registered handlers",
            target="dispatch",
            expected_target=_target(
                "src/router.py", 12, name="dispatch", id="symbol::src/router.py::function::dispatch"
            ),
            evidence=(_evidence("src/router.py", 12, role="target"),),
            permitted=(
                _range("src/router.py", 6, 13),
                _range("src/order_handlers.py", 4, 5),
                _range("src/user_handlers.py", 4, 5),
                _range("tests/test_router.py", 4, 9),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-impact-run-signup",
            "cross-file",
            "Update run_signup and inspect its dependencies",
            target="run_signup",
            expected_target=_target(
                "src/workflow.py",
                5,
                name="run_signup",
                id="symbol::src/workflow.py::function::run_signup",
            ),
            evidence=(
                _evidence("src/workflow.py", 5, role="target"),
                _evidence("src/router.py", 12, role="dependency"),
                _evidence("src/service.py", 11, role="dependency"),
            ),
            permitted=(
                _range("src/workflow.py", 5, 7),
                _range("src/router.py", 12, 13),
                _range("src/service.py", 11, 12),
                _range("tests/test_workflow.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-debug-save-user",
            "debug",
            "Debug save_user and inspect its immediate caller",
            target="save_user",
            expected_target=_target(
                "src/repository.py",
                4,
                name="save_user",
                id="symbol::src/repository.py::function::save_user",
            ),
            evidence=(
                _evidence("src/repository.py", 4, role="target"),
                _evidence("src/service.py", 6, role="caller"),
            ),
            permitted=(
                _range("src/repository.py", 4, 5),
                _range("src/service.py", 6, 8),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-impact-display-name",
            "cross-file",
            "Update display_name and inspect its normalization dependency and immediate test",
            target="display_name",
            expected_target=_target(
                "src/service.py",
                11,
                name="display_name",
                id="symbol::src/service.py::function::display_name",
            ),
            evidence=(
                _evidence("src/service.py", 11, role="target"),
                _evidence("src/math_ops.py", 9, role="dependency"),
                _evidence("tests/test_service.py", 8, role="test"),
            ),
            permitted=(
                _range("src/service.py", 11, 12),
                _range("src/math_ops.py", 9, 10),
                _range("tests/test_service.py", 8, 9),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-structural-create-user",
            "structural",
            "Explain the architecture around create_user",
            target="create_user",
            expected_target=_target(
                "src/service.py",
                6,
                name="create_user",
                id="symbol::src/service.py::function::create_user",
            ),
            evidence=(
                _evidence("src/service.py", 6, role="target"),
                _evidence("src/math_ops.py", 9, role="dependency"),
                _evidence("src/user_handlers.py", 4, role="caller"),
            ),
            permitted=(
                _range("src/service.py", 6, 8),
                _range("src/math_ops.py", 9, 10),
                _range("src/models.py", 1, 6),
                _range("src/repository.py", 4, 5),
                _range("src/user_handlers.py", 4, 5),
                _range("tests/test_service.py", 4, 5),
            ),
            expected_next_tool="csegraph_graph",
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-structural-run-signup",
            "structural",
            "Trace the flow path for run_signup",
            target="run_signup",
            expected_target=_target(
                "src/workflow.py",
                5,
                name="run_signup",
                id="symbol::src/workflow.py::function::run_signup",
            ),
            evidence=(
                _evidence("src/workflow.py", 5, role="target"),
                _evidence("src/router.py", 12, role="dependency"),
            ),
            permitted=(
                _range("src/workflow.py", 5, 7),
                _range("src/router.py", 12, 13),
                _range("src/service.py", 11, 12),
            ),
            expected_next_tool="csegraph_graph",
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-agent-create-user",
            "test-impact",
            "Update create_user and verify its test behavior",
            target="create_user",
            expected_target=_target(
                "src/service.py",
                6,
                name="create_user",
                id="symbol::src/service.py::function::create_user",
            ),
            evidence=(
                _evidence("src/service.py", 6, role="target"),
                _evidence("tests/test_service.py", 4),
            ),
            permitted=(
                _range("src/service.py", 6, 8),
                _range("src/user_handlers.py", 4, 5),
                _range("tests/test_service.py", 4, 5),
                _range("src/math_ops.py", 9, 10),
                _range("src/models.py", 1, 6),
            ),
            execution_mode="agent",
            test_command=[
                "python3",
                "-c",
                "import sys; sys.path.insert(0, '.'); from src.service import create_user; assert create_user(' Ada ') == 'user:ada'",
            ],
            hidden_checks=[
                [
                    "python3",
                    "-c",
                    "from src.service import create_user; assert create_user(' Ada ') == 'user:ada'",
                ]
            ],
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "fixture-insufficient-large-context",
            "definition",
            "Explain the complete large context function",
            target="explain_large_context",
            status="insufficient",
            permitted=(_range("src/large_context.py", 1, 134),),
        ),
    ),
    "nightly": (
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-definition-add",
            "definition",
            "Explain the add function",
            target="add",
            expected_target=_target(
                "src/math_ops.py", 1, name="add", id="symbol::src/math_ops.py::function::add"
            ),
            evidence=(_evidence("src/math_ops.py", 1, role="target"),),
            permitted=(_range("src/math_ops.py", 1, 2),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-definition-multiply",
            "definition",
            "Explain the multiply function",
            target="multiply",
            expected_target=_target(
                "src/math_ops.py",
                5,
                name="multiply",
                id="symbol::src/math_ops.py::function::multiply",
            ),
            evidence=(_evidence("src/math_ops.py", 5, role="target"),),
            permitted=(_range("src/math_ops.py", 5, 6),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-definition-normalize",
            "definition",
            "Explain normalize",
            target="normalize",
            expected_target=_target(
                "src/math_ops.py",
                9,
                name="normalize",
                id="symbol::src/math_ops.py::function::normalize",
            ),
            evidence=(_evidence("src/math_ops.py", 9, role="target"),),
            permitted=(_range("src/math_ops.py", 9, 10),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-definition-user",
            "definition",
            "Explain the User model",
            target="User",
            expected_target=_target(
                "src/models.py", 1, name="User", id="symbol::src/models.py::class::User"
            ),
            evidence=(_evidence("src/models.py", 1, role="target"),),
            permitted=(_range("src/models.py", 1, 6),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-definition-order",
            "definition",
            "Explain the Order model",
            target="Order",
            expected_target=_target(
                "src/models.py", 9, name="Order", id="symbol::src/models.py::class::Order"
            ),
            evidence=(_evidence("src/models.py", 9, role="target"),),
            permitted=(_range("src/models.py", 9, 14),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-definition-dispatch",
            "definition",
            "Explain dispatch",
            target="dispatch",
            expected_target=_target(
                "src/router.py", 12, name="dispatch", id="symbol::src/router.py::function::dispatch"
            ),
            evidence=(_evidence("src/router.py", 12, role="target"),),
            permitted=(_range("src/router.py", 6, 13),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-debug-create-user",
            "debug",
            "Debug create_user using immediate callers, dependencies, and tests",
            target="create_user",
            expected_target=_target(
                "src/service.py",
                6,
                name="create_user",
                id="symbol::src/service.py::function::create_user",
            ),
            evidence=(
                _evidence("src/service.py", 6, role="target"),
                _evidence("src/user_handlers.py", 4, role="caller"),
                _evidence("tests/test_service.py", 4, role="test"),
                _evidence("src/math_ops.py", 9, role="dependency"),
                _evidence("src/models.py", 1, role="dependency"),
            ),
            permitted=(
                _range("src/service.py", 6, 8),
                _range("src/math_ops.py", 9, 10),
                _range("src/repository.py", 4, 5),
                _range("src/models.py", 1, 6),
                _range("src/user_handlers.py", 4, 5),
                _range("tests/test_service.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-debug-save-user",
            "debug",
            "Debug save_user using immediate callers, dependencies, and tests",
            target="save_user",
            expected_target=_target(
                "src/repository.py",
                4,
                name="save_user",
                id="symbol::src/repository.py::function::save_user",
            ),
            evidence=(
                _evidence("src/repository.py", 4, role="target"),
                _evidence("src/service.py", 6, role="caller"),
            ),
            permitted=(
                _range("src/repository.py", 4, 5),
                _range("src/models.py", 1, 6),
                _range("src/service.py", 6, 8),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-debug-display-name",
            "debug",
            "Debug display_name using immediate callers, dependencies, and tests",
            target="display_name",
            expected_target=_target(
                "src/service.py",
                11,
                name="display_name",
                id="symbol::src/service.py::function::display_name",
            ),
            evidence=(
                _evidence("src/service.py", 11, role="target"),
                _evidence("src/workflow.py", 5, role="caller"),
                _evidence("tests/test_service.py", 8, role="test"),
                _evidence("src/math_ops.py", 9, role="dependency"),
            ),
            permitted=(
                _range("src/service.py", 11, 12),
                _range("src/math_ops.py", 9, 10),
                _range("tests/test_service.py", 8, 9),
                _range("src/workflow.py", 5, 7),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-debug-run-signup",
            "debug",
            "Debug run_signup using immediate callers, dependencies, and tests",
            target="run_signup",
            expected_target=_target(
                "src/workflow.py",
                5,
                name="run_signup",
                id="symbol::src/workflow.py::function::run_signup",
            ),
            evidence=(
                _evidence("src/workflow.py", 5, role="target"),
                _evidence("tests/test_workflow.py", 4, role="test"),
                _evidence("src/router.py", 12, role="dependency"),
                _evidence("src/service.py", 11, role="dependency"),
            ),
            permitted=(
                _range("src/workflow.py", 5, 7),
                _range("src/router.py", 6, 13),
                _range("src/service.py", 11, 12),
                _range("tests/test_workflow.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-debug-user-handler",
            "debug",
            "Debug handle using immediate callers, dependencies, and tests",
            target="symbol::src/user_handlers.py::function::handle",
            expected_target=_target(
                "src/user_handlers.py",
                4,
                name="handle",
                id="symbol::src/user_handlers.py::function::handle",
            ),
            evidence=(
                _evidence("src/user_handlers.py", 4, role="target"),
                _evidence("src/service.py", 6, role="dependency"),
            ),
            permitted=(
                _range("src/user_handlers.py", 4, 5),
                _range("src/service.py", 6, 8),
                _range("src/router.py", 6, 13),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-debug-order-handler",
            "debug",
            "Debug handle using immediate callers, dependencies, and tests",
            target="symbol::src/order_handlers.py::function::handle",
            expected_target=_target(
                "src/order_handlers.py",
                4,
                name="handle",
                id="symbol::src/order_handlers.py::function::handle",
            ),
            evidence=(
                _evidence("src/order_handlers.py", 4, role="target"),
                _evidence("src/models.py", 9, role="dependency"),
            ),
            permitted=(
                _range("src/order_handlers.py", 4, 5),
                _range("src/models.py", 9, 14),
                _range("src/router.py", 6, 13),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-refactor-normalize",
            "refactor",
            "Refactor normalize using immediate callers and dependencies",
            target="normalize",
            expected_target=_target(
                "src/math_ops.py",
                9,
                name="normalize",
                id="symbol::src/math_ops.py::function::normalize",
            ),
            evidence=(
                _evidence("src/math_ops.py", 9, role="target"),
                _evidence("src/service.py", 11, role="caller"),
                _evidence("src/service.py", 6, role="caller"),
            ),
            permitted=(
                _range("src/math_ops.py", 9, 10),
                _range("src/service.py", 6, 12),
                _range("tests/test_service.py", 4, 9),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-refactor-create-user",
            "refactor",
            "Refactor create_user using immediate callers and dependencies",
            target="create_user",
            expected_target=_target(
                "src/service.py",
                6,
                name="create_user",
                id="symbol::src/service.py::function::create_user",
            ),
            evidence=(
                _evidence("src/service.py", 6, role="target"),
                _evidence("src/math_ops.py", 9, role="dependency"),
                _evidence("src/models.py", 1, role="dependency"),
                _evidence("src/repository.py", 4, role="dependency"),
                _evidence("tests/test_service.py", 4, role="test"),
            ),
            permitted=(
                _range("src/service.py", 6, 8),
                _range("src/models.py", 1, 6),
                _range("src/repository.py", 4, 5),
                _range("src/math_ops.py", 9, 10),
                _range("src/user_handlers.py", 4, 5),
                _range("tests/test_service.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-refactor-user-save",
            "refactor",
            "Refactor save_user using immediate callers and dependencies",
            target="save_user",
            expected_target=_target(
                "src/repository.py",
                4,
                name="save_user",
                id="symbol::src/repository.py::function::save_user",
            ),
            evidence=(
                _evidence("src/repository.py", 4, role="target"),
                _evidence("src/service.py", 6, role="caller"),
            ),
            permitted=(
                _range("src/models.py", 1, 6),
                _range("src/repository.py", 4, 5),
                _range("src/service.py", 6, 8),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-refactor-order-save",
            "refactor",
            "Refactor handle using immediate callers and dependencies",
            target="symbol::src/order_handlers.py::function::handle",
            expected_target=_target(
                "src/order_handlers.py",
                4,
                name="handle",
                id="symbol::src/order_handlers.py::function::handle",
            ),
            evidence=(
                _evidence("src/order_handlers.py", 4, role="target"),
                _evidence("src/models.py", 9, role="dependency"),
            ),
            permitted=(
                _range("src/models.py", 9, 14),
                _range("src/order_handlers.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-refactor-dispatch",
            "refactor",
            "Refactor dispatch using immediate callers and dependencies",
            target="dispatch",
            expected_target=_target(
                "src/router.py", 12, name="dispatch", id="symbol::src/router.py::function::dispatch"
            ),
            evidence=(
                _evidence("src/router.py", 12, role="target"),
                _evidence("src/order_handlers.py", 4, role="dependency"),
                _evidence("src/user_handlers.py", 4, role="dependency"),
                _evidence("tests/test_router.py", 8, role="test"),
                _evidence("tests/test_router.py", 4, role="test"),
            ),
            permitted=(
                _range("src/router.py", 6, 13),
                _range("src/user_handlers.py", 4, 5),
                _range("src/order_handlers.py", 4, 5),
                _range("src/workflow.py", 5, 7),
                _range("tests/test_router.py", 8, 9),
                _range("tests/test_router.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-refactor-run-signup",
            "refactor",
            "Refactor run_signup using immediate callers and dependencies",
            target="run_signup",
            expected_target=_target(
                "src/workflow.py",
                5,
                name="run_signup",
                id="symbol::src/workflow.py::function::run_signup",
            ),
            evidence=(
                _evidence("src/workflow.py", 5, role="target"),
                _evidence("src/router.py", 12, role="dependency"),
                _evidence("src/service.py", 11, role="dependency"),
                _evidence("tests/test_workflow.py", 4, role="test"),
            ),
            permitted=(
                _range("src/workflow.py", 5, 7),
                _range("src/router.py", 6, 13),
                _range("src/service.py", 11, 12),
                _range("tests/test_workflow.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-cross-file-create-user",
            "cross-file",
            "Trace create_user across immediate callers and dependencies",
            target="create_user",
            expected_target=_target(
                "src/service.py",
                6,
                name="create_user",
                id="symbol::src/service.py::function::create_user",
            ),
            evidence=(
                _evidence("src/service.py", 6, role="target"),
                _evidence("src/math_ops.py", 9, role="dependency"),
                _evidence("src/models.py", 1, role="dependency"),
                _evidence("src/repository.py", 4, role="dependency"),
                _evidence("tests/test_service.py", 4, role="test"),
            ),
            permitted=(
                _range("src/service.py", 6, 8),
                _range("src/math_ops.py", 9, 10),
                _range("src/models.py", 1, 6),
                _range("src/repository.py", 4, 5),
                _range("src/user_handlers.py", 4, 5),
                _range("tests/test_service.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-cross-file-display-name",
            "cross-file",
            "Trace display_name across immediate callers and dependencies",
            target="display_name",
            expected_target=_target(
                "src/service.py",
                11,
                name="display_name",
                id="symbol::src/service.py::function::display_name",
            ),
            evidence=(
                _evidence("src/service.py", 11, role="target"),
                _evidence("src/math_ops.py", 9, role="dependency"),
                _evidence("tests/test_service.py", 8, role="test"),
                _evidence("src/workflow.py", 5, role="caller"),
            ),
            permitted=(
                _range("src/service.py", 11, 12),
                _range("src/math_ops.py", 9, 10),
                _range("src/workflow.py", 5, 7),
                _range("tests/test_service.py", 8, 9),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-cross-file-dispatch",
            "cross-file",
            "Trace dispatch across immediate callers and dependencies",
            target="dispatch",
            expected_target=_target(
                "src/router.py", 12, name="dispatch", id="symbol::src/router.py::function::dispatch"
            ),
            evidence=(
                _evidence("src/router.py", 12, role="target"),
                _evidence("src/order_handlers.py", 4, role="dependency"),
                _evidence("src/user_handlers.py", 4, role="dependency"),
                _evidence("tests/test_router.py", 8, role="test"),
                _evidence("tests/test_router.py", 4, role="test"),
            ),
            permitted=(
                _range("src/router.py", 6, 13),
                _range("src/user_handlers.py", 4, 5),
                _range("src/order_handlers.py", 4, 5),
                _range("src/workflow.py", 5, 7),
                _range("tests/test_router.py", 8, 9),
                _range("tests/test_router.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-cross-file-run-signup",
            "cross-file",
            "Trace run_signup across immediate callers and dependencies",
            target="run_signup",
            expected_target=_target(
                "src/workflow.py",
                5,
                name="run_signup",
                id="symbol::src/workflow.py::function::run_signup",
            ),
            evidence=(
                _evidence("src/workflow.py", 5, role="target"),
                _evidence("src/router.py", 12, role="dependency"),
                _evidence("src/service.py", 11, role="dependency"),
                _evidence("tests/test_workflow.py", 4, role="test"),
            ),
            permitted=(
                _range("src/workflow.py", 5, 7),
                _range("src/router.py", 6, 13),
                _range("src/service.py", 11, 12),
                _range("tests/test_workflow.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-cross-file-user-handler",
            "cross-file",
            "Trace handle across immediate callers and dependencies",
            target="symbol::src/user_handlers.py::function::handle",
            expected_target=_target(
                "src/user_handlers.py",
                4,
                name="handle",
                id="symbol::src/user_handlers.py::function::handle",
            ),
            evidence=(
                _evidence("src/user_handlers.py", 4, role="target"),
                _evidence("src/service.py", 6, role="dependency"),
            ),
            permitted=(
                _range("src/user_handlers.py", 4, 5),
                _range("src/service.py", 6, 8),
                _range("src/repository.py", 4, 5),
                _range("src/router.py", 6, 13),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-cross-file-order-handler",
            "cross-file",
            "Trace handle across immediate callers and dependencies",
            target="symbol::src/order_handlers.py::function::handle",
            expected_target=_target(
                "src/order_handlers.py",
                4,
                name="handle",
                id="symbol::src/order_handlers.py::function::handle",
            ),
            evidence=(
                _evidence("src/order_handlers.py", 4, role="target"),
                _evidence("src/models.py", 9, role="dependency"),
            ),
            permitted=(
                _range("src/order_handlers.py", 4, 5),
                _range("src/models.py", 9, 14),
                _range("src/router.py", 6, 13),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-test-impact-create-user",
            "test-impact",
            "Assess one-hop test impact for create_user",
            target="create_user",
            expected_target=_target(
                "src/service.py",
                6,
                name="create_user",
                id="symbol::src/service.py::function::create_user",
            ),
            evidence=(
                _evidence("src/service.py", 6, role="target"),
                _evidence("tests/test_service.py", 4, role="test"),
                _evidence("src/user_handlers.py", 4, role="caller"),
                _evidence("src/math_ops.py", 9, role="dependency"),
                _evidence("src/models.py", 1, role="dependency"),
            ),
            permitted=(
                _range("src/service.py", 6, 8),
                _range("src/user_handlers.py", 4, 5),
                _range("tests/test_service.py", 4, 5),
                _range("tests/test_router.py", 4, 5),
                _range("tests/test_workflow.py", 4, 5),
                _range("src/math_ops.py", 9, 10),
                _range("src/models.py", 1, 6),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-test-impact-display-name",
            "test-impact",
            "Assess one-hop test impact for display_name",
            target="display_name",
            expected_target=_target(
                "src/service.py",
                11,
                name="display_name",
                id="symbol::src/service.py::function::display_name",
            ),
            evidence=(
                _evidence("src/service.py", 11, role="target"),
                _evidence("tests/test_service.py", 8, role="test"),
                _evidence("src/workflow.py", 5, role="caller"),
                _evidence("src/math_ops.py", 9, role="dependency"),
            ),
            permitted=(
                _range("src/service.py", 11, 12),
                _range("src/workflow.py", 5, 7),
                _range("tests/test_service.py", 8, 9),
                _range("tests/test_workflow.py", 4, 5),
                _range("src/math_ops.py", 9, 10),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-test-impact-dispatch-user",
            "test-impact",
            "Assess one-hop test impact for dispatch on user handlers",
            target="dispatch",
            expected_target=_target(
                "src/router.py", 12, name="dispatch", id="symbol::src/router.py::function::dispatch"
            ),
            evidence=(
                _evidence("src/router.py", 12, role="target"),
                _evidence("tests/test_router.py", 4, role="test"),
                _evidence("tests/test_router.py", 8, role="test"),
                _evidence("src/workflow.py", 5, role="caller"),
                _evidence("src/order_handlers.py", 4, role="dependency"),
            ),
            permitted=(
                _range("src/router.py", 6, 13),
                _range("tests/test_router.py", 4, 9),
                _range("tests/test_workflow.py", 4, 5),
                _range("src/workflow.py", 5, 7),
                _range("src/order_handlers.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-test-impact-dispatch-order",
            "test-impact",
            "Assess one-hop test impact for dispatch on order handlers",
            target="dispatch",
            expected_target=_target(
                "src/router.py", 12, name="dispatch", id="symbol::src/router.py::function::dispatch"
            ),
            evidence=(
                _evidence("src/router.py", 12, role="target"),
                _evidence("tests/test_router.py", 8, role="test"),
                _evidence("tests/test_router.py", 4, role="test"),
                _evidence("src/workflow.py", 5, role="caller"),
                _evidence("src/order_handlers.py", 4, role="dependency"),
            ),
            permitted=(
                _range("src/router.py", 6, 13),
                _range("tests/test_router.py", 4, 9),
                _range("tests/test_workflow.py", 4, 5),
                _range("src/workflow.py", 5, 7),
                _range("src/user_handlers.py", 4, 5),
                _range("src/order_handlers.py", 4, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-test-impact-run-signup",
            "test-impact",
            "Assess one-hop test impact for run_signup",
            target="run_signup",
            expected_target=_target(
                "src/workflow.py",
                5,
                name="run_signup",
                id="symbol::src/workflow.py::function::run_signup",
            ),
            evidence=(
                _evidence("src/workflow.py", 5, role="target"),
                _evidence("tests/test_workflow.py", 4, role="test"),
                _evidence("src/router.py", 12, role="dependency"),
                _evidence("src/service.py", 11, role="dependency"),
            ),
            permitted=(
                _range("src/workflow.py", 5, 7),
                _range("tests/test_workflow.py", 4, 5),
                _range("src/router.py", 12, 13),
                _range("src/service.py", 11, 12),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_pr",
            "py-test-impact-create-user-persistence",
            "test-impact",
            "Assess one-hop test impact for create_user",
            target="create_user",
            expected_target=_target(
                "src/service.py",
                6,
                name="create_user",
                id="symbol::src/service.py::function::create_user",
            ),
            evidence=(
                _evidence("src/service.py", 6, role="target"),
                _evidence("tests/test_service.py", 4, role="test"),
                _evidence("src/user_handlers.py", 4, role="caller"),
                _evidence("src/math_ops.py", 9, role="dependency"),
                _evidence("src/models.py", 1, role="dependency"),
            ),
            permitted=(
                _range("src/math_ops.py", 9, 10),
                _range("src/service.py", 6, 12),
                _range("tests/test_service.py", 4, 9),
                _range("src/user_handlers.py", 4, 5),
                _range("src/models.py", 1, 6),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-definition-normalize-name",
            "definition",
            "Explain normalizeName",
            target="normalizeName",
            expected_target=_target(
                "src/text.ts",
                1,
                name="normalizeName",
                id="symbol::src/text.ts::function::normalizeName",
            ),
            evidence=(_evidence("src/text.ts", 1, role="target"),),
            permitted=(_range("src/text.ts", 1, 3),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-definition-format-label",
            "definition",
            "Explain formatLabel",
            target="formatLabel",
            expected_target=_target(
                "src/text.ts",
                5,
                name="formatLabel",
                id="symbol::src/text.ts::function::formatLabel",
            ),
            evidence=(_evidence("src/text.ts", 5, role="target"),),
            permitted=(_range("src/text.ts", 5, 7),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-definition-slugify",
            "definition",
            "Explain slugify",
            target="slugify",
            expected_target=_target(
                "src/text.ts", 9, name="slugify", id="symbol::src/text.ts::function::slugify"
            ),
            evidence=(_evidence("src/text.ts", 9, role="target"),),
            permitted=(_range("src/text.ts", 9, 11),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-definition-account",
            "definition",
            "Explain the Account model",
            target="Account",
            expected_target=_target(
                "src/models.ts", 1, name="Account", id="symbol::src/models.ts::class::Account"
            ),
            evidence=(_evidence("src/models.ts", 1, role="target"),),
            permitted=(_range("src/models.ts", 1, 7),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-definition-invoice",
            "definition",
            "Explain the Invoice model",
            target="Invoice",
            expected_target=_target(
                "src/models.ts", 9, name="Invoice", id="symbol::src/models.ts::class::Invoice"
            ),
            evidence=(_evidence("src/models.ts", 9, role="target"),),
            permitted=(_range("src/models.ts", 9, 15),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-definition-dispatch",
            "definition",
            "Explain dispatch",
            target="dispatch",
            expected_target=_target(
                "src/router.js", 9, name="dispatch", id="symbol::src/router.js::function::dispatch"
            ),
            evidence=(_evidence("src/router.js", 9, role="target"),),
            permitted=(_range("src/router.js", 4, 11),),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-debug-create-account",
            "debug",
            "Debug createAccount using immediate callers, dependencies, and tests",
            target="createAccount",
            expected_target=_target(
                "src/service.ts",
                5,
                name="createAccount",
                id="symbol::src/service.ts::function::createAccount",
            ),
            evidence=(
                _evidence("src/service.ts", 5, role="target"),
                _evidence("src/accountHandlers.js", 3, role="caller"),
                _evidence("tests/service.test.ts", 3, role="test"),
                _evidence("src/text.ts", 1, role="dependency"),
                _evidence("src/store.ts", 3, role="dependency"),
            ),
            permitted=(
                _range("src/service.ts", 5, 8),
                _range("src/text.ts", 1, 3),
                _range("src/store.ts", 3, 5),
                _range("src/models.ts", 1, 7),
                _range("src/accountHandlers.js", 3, 5),
                _range("tests/service.test.ts", 3, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-debug-save-account",
            "debug",
            "Debug saveAccount using immediate callers, dependencies, and tests",
            target="saveAccount",
            expected_target=_target(
                "src/store.ts",
                3,
                name="saveAccount",
                id="symbol::src/store.ts::function::saveAccount",
            ),
            evidence=(
                _evidence("src/store.ts", 3, role="target"),
                _evidence("src/service.ts", 5, role="caller"),
            ),
            permitted=(
                _range("src/store.ts", 3, 5),
                _range("src/models.ts", 1, 7),
                _range("src/service.ts", 5, 8),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-debug-display-account",
            "debug",
            "Debug displayAccount using immediate callers, dependencies, and tests",
            target="displayAccount",
            expected_target=_target(
                "src/service.ts",
                10,
                name="displayAccount",
                id="symbol::src/service.ts::function::displayAccount",
            ),
            evidence=(
                _evidence("src/service.ts", 10, role="target"),
                _evidence("src/workflow.js", 4, role="caller"),
                _evidence("tests/service.test.ts", 7, role="test"),
                _evidence("src/text.ts", 1, role="dependency"),
            ),
            permitted=(
                _range("src/service.ts", 10, 12),
                _range("src/text.ts", 1, 3),
                _range("tests/service.test.ts", 7, 9),
                _range("src/workflow.js", 4, 7),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-debug-run-onboarding",
            "debug",
            "Debug runOnboarding using immediate callers, dependencies, and tests",
            target="runOnboarding",
            expected_target=_target(
                "src/workflow.js",
                4,
                name="runOnboarding",
                id="symbol::src/workflow.js::function::runOnboarding",
            ),
            evidence=(
                _evidence("src/workflow.js", 4, role="target"),
                _evidence("tests/workflow.test.ts", 3, role="test"),
                _evidence("src/router.js", 9, role="dependency"),
                _evidence("src/service.ts", 10, role="dependency"),
            ),
            permitted=(
                _range("src/workflow.js", 4, 7),
                _range("src/router.js", 4, 11),
                _range("src/service.ts", 10, 12),
                _range("tests/workflow.test.ts", 3, 6),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-debug-account-handler",
            "debug",
            "Debug handleAccount using immediate callers, dependencies, and tests",
            target="handleAccount",
            expected_target=_target(
                "src/accountHandlers.js",
                3,
                name="handleAccount",
                id="symbol::src/accountHandlers.js::function::handleAccount",
            ),
            evidence=(
                _evidence("src/accountHandlers.js", 3, role="target"),
                _evidence("src/service.ts", 5, role="dependency"),
            ),
            permitted=(
                _range("src/accountHandlers.js", 3, 5),
                _range("src/service.ts", 5, 8),
                _range("src/router.js", 4, 11),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-debug-invoice-handler",
            "debug",
            "Debug dispatch using immediate callers, dependencies, and tests",
            target="dispatch",
            expected_target=_target(
                "src/router.js", 9, name="dispatch", id="symbol::src/router.js::function::dispatch"
            ),
            evidence=(
                _evidence("src/router.js", 9, role="target"),
                _evidence("src/workflow.js", 9, role="caller"),
                _evidence("src/workflow.js", 4, role="caller"),
                _evidence("tests/router.test.js", 7, role="test"),
                _evidence("tests/router.test.js", 3, role="test"),
            ),
            permitted=(
                _range("src/accountHandlers.js", 3, 5),
                _range("src/invoiceHandlers.js", 3, 5),
                _range("src/models.ts", 9, 15),
                _range("src/router.js", 4, 11),
                _range("src/workflow.js", 9, 11),
                _range("src/workflow.js", 4, 7),
                _range("tests/router.test.js", 7, 9),
                _range("tests/router.test.js", 3, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-refactor-normalize-name",
            "refactor",
            "Refactor normalizeName using immediate callers and dependencies",
            target="normalizeName",
            expected_target=_target(
                "src/text.ts",
                1,
                name="normalizeName",
                id="symbol::src/text.ts::function::normalizeName",
            ),
            evidence=(
                _evidence("src/text.ts", 1, role="target"),
                _evidence("src/text.ts", 9, role="caller"),
                _evidence("src/service.ts", 10, role="caller"),
                _evidence("src/text.ts", 5, role="caller"),
                _evidence("src/service.ts", 5, role="caller"),
            ),
            permitted=(
                _range("src/text.ts", 1, 11),
                _range("src/service.ts", 5, 12),
                _range("tests/service.test.ts", 3, 9),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-refactor-create-account",
            "refactor",
            "Refactor createAccount using immediate callers and dependencies",
            target="createAccount",
            expected_target=_target(
                "src/service.ts",
                5,
                name="createAccount",
                id="symbol::src/service.ts::function::createAccount",
            ),
            evidence=(
                _evidence("src/service.ts", 5, role="target"),
                _evidence("src/text.ts", 1, role="dependency"),
                _evidence("src/store.ts", 3, role="dependency"),
                _evidence("tests/service.test.ts", 3, role="test"),
                _evidence("src/accountHandlers.js", 3, role="caller"),
            ),
            permitted=(
                _range("src/service.ts", 5, 8),
                _range("src/models.ts", 1, 7),
                _range("src/store.ts", 3, 5),
                _range("src/text.ts", 1, 3),
                _range("src/accountHandlers.js", 3, 5),
                _range("tests/service.test.ts", 3, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-refactor-account-serialize",
            "refactor",
            "Refactor saveAccount using immediate callers and dependencies",
            target="saveAccount",
            expected_target=_target(
                "src/store.ts",
                3,
                name="saveAccount",
                id="symbol::src/store.ts::function::saveAccount",
            ),
            evidence=(
                _evidence("src/store.ts", 3, role="target"),
                _evidence("src/service.ts", 5, role="caller"),
            ),
            permitted=(
                _range("src/models.ts", 1, 7),
                _range("src/store.ts", 3, 5),
                _range("src/service.ts", 5, 8),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-refactor-invoice-serialize",
            "refactor",
            "Refactor runInvoice using immediate callers and dependencies",
            target="runInvoice",
            expected_target=_target(
                "src/workflow.js",
                9,
                name="runInvoice",
                id="symbol::src/workflow.js::function::runInvoice",
            ),
            evidence=(
                _evidence("src/workflow.js", 9, role="target"),
                _evidence("src/router.js", 9, role="dependency"),
                _evidence("tests/workflow.test.ts", 8, role="test"),
            ),
            permitted=(
                _range("src/models.ts", 9, 15),
                _range("src/invoiceHandlers.js", 3, 5),
                _range("src/workflow.js", 9, 11),
                _range("src/router.js", 9, 11),
                _range("tests/workflow.test.ts", 8, 10),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-refactor-dispatch",
            "refactor",
            "Refactor dispatch using immediate callers and dependencies",
            target="dispatch",
            expected_target=_target(
                "src/router.js", 9, name="dispatch", id="symbol::src/router.js::function::dispatch"
            ),
            evidence=(
                _evidence("src/router.js", 9, role="target"),
                _evidence("src/accountHandlers.js", 3, role="dependency"),
                _evidence("src/invoiceHandlers.js", 3, role="dependency"),
                _evidence("tests/router.test.js", 7, role="test"),
                _evidence("tests/router.test.js", 3, role="test"),
            ),
            permitted=(
                _range("src/router.js", 4, 11),
                _range("src/accountHandlers.js", 3, 5),
                _range("src/invoiceHandlers.js", 3, 5),
                _range("src/workflow.js", 4, 11),
                _range("tests/router.test.js", 7, 9),
                _range("tests/router.test.js", 3, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-refactor-run-onboarding",
            "refactor",
            "Refactor runOnboarding using immediate callers and dependencies",
            target="runOnboarding",
            expected_target=_target(
                "src/workflow.js",
                4,
                name="runOnboarding",
                id="symbol::src/workflow.js::function::runOnboarding",
            ),
            evidence=(
                _evidence("src/workflow.js", 4, role="target"),
                _evidence("src/router.js", 9, role="dependency"),
                _evidence("src/service.ts", 10, role="dependency"),
                _evidence("tests/workflow.test.ts", 3, role="test"),
            ),
            permitted=(
                _range("src/workflow.js", 4, 7),
                _range("src/router.js", 4, 11),
                _range("src/service.ts", 10, 12),
                _range("tests/workflow.test.ts", 3, 6),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-cross-file-create-account",
            "cross-file",
            "Trace createAccount across immediate callers and dependencies",
            target="createAccount",
            expected_target=_target(
                "src/service.ts",
                5,
                name="createAccount",
                id="symbol::src/service.ts::function::createAccount",
            ),
            evidence=(
                _evidence("src/service.ts", 5, role="target"),
                _evidence("src/text.ts", 1, role="dependency"),
                _evidence("src/store.ts", 3, role="dependency"),
                _evidence("tests/service.test.ts", 3, role="test"),
                _evidence("src/accountHandlers.js", 3, role="caller"),
            ),
            permitted=(
                _range("src/service.ts", 5, 8),
                _range("src/text.ts", 1, 3),
                _range("src/models.ts", 1, 7),
                _range("src/store.ts", 3, 5),
                _range("src/accountHandlers.js", 3, 5),
                _range("tests/service.test.ts", 3, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-cross-file-display-account",
            "cross-file",
            "Trace displayAccount across immediate callers and dependencies",
            target="displayAccount",
            expected_target=_target(
                "src/service.ts",
                10,
                name="displayAccount",
                id="symbol::src/service.ts::function::displayAccount",
            ),
            evidence=(
                _evidence("src/service.ts", 10, role="target"),
                _evidence("src/text.ts", 1, role="dependency"),
                _evidence("tests/service.test.ts", 7, role="test"),
                _evidence("src/workflow.js", 4, role="caller"),
            ),
            permitted=(
                _range("src/service.ts", 10, 12),
                _range("src/text.ts", 1, 3),
                _range("src/workflow.js", 4, 7),
                _range("tests/service.test.ts", 7, 9),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-cross-file-dispatch",
            "cross-file",
            "Trace dispatch across immediate callers and dependencies",
            target="dispatch",
            expected_target=_target(
                "src/router.js", 9, name="dispatch", id="symbol::src/router.js::function::dispatch"
            ),
            evidence=(
                _evidence("src/router.js", 9, role="target"),
                _evidence("src/accountHandlers.js", 3, role="dependency"),
                _evidence("src/invoiceHandlers.js", 3, role="dependency"),
                _evidence("tests/router.test.js", 7, role="test"),
                _evidence("tests/router.test.js", 3, role="test"),
            ),
            permitted=(
                _range("src/router.js", 4, 11),
                _range("src/accountHandlers.js", 3, 5),
                _range("src/invoiceHandlers.js", 3, 5),
                _range("src/workflow.js", 4, 11),
                _range("tests/router.test.js", 7, 9),
                _range("tests/router.test.js", 3, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-cross-file-run-onboarding",
            "cross-file",
            "Trace runOnboarding across immediate callers and dependencies",
            target="runOnboarding",
            expected_target=_target(
                "src/workflow.js",
                4,
                name="runOnboarding",
                id="symbol::src/workflow.js::function::runOnboarding",
            ),
            evidence=(
                _evidence("src/workflow.js", 4, role="target"),
                _evidence("src/router.js", 9, role="dependency"),
                _evidence("src/service.ts", 10, role="dependency"),
                _evidence("tests/workflow.test.ts", 3, role="test"),
            ),
            permitted=(
                _range("src/workflow.js", 4, 7),
                _range("src/router.js", 4, 11),
                _range("src/service.ts", 10, 12),
                _range("tests/workflow.test.ts", 3, 6),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-cross-file-account-handler",
            "cross-file",
            "Trace handleAccount across immediate callers and dependencies",
            target="handleAccount",
            expected_target=_target(
                "src/accountHandlers.js",
                3,
                name="handleAccount",
                id="symbol::src/accountHandlers.js::function::handleAccount",
            ),
            evidence=(
                _evidence("src/accountHandlers.js", 3, role="target"),
                _evidence("src/service.ts", 5, role="dependency"),
            ),
            permitted=(
                _range("src/accountHandlers.js", 3, 5),
                _range("src/service.ts", 5, 8),
                _range("src/store.ts", 3, 5),
                _range("src/router.js", 4, 11),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-cross-file-invoice-handler",
            "cross-file",
            "Trace handleInvoice across immediate callers and dependencies",
            target="handleInvoice",
            expected_target=_target(
                "src/invoiceHandlers.js",
                3,
                name="handleInvoice",
                id="symbol::src/invoiceHandlers.js::function::handleInvoice",
            ),
            evidence=(_evidence("src/invoiceHandlers.js", 3, role="target"),),
            permitted=(
                _range("src/invoiceHandlers.js", 3, 5),
                _range("src/models.ts", 9, 15),
                _range("src/router.js", 4, 11),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-test-impact-create-account",
            "test-impact",
            "Assess one-hop test impact for createAccount",
            target="createAccount",
            expected_target=_target(
                "src/service.ts",
                5,
                name="createAccount",
                id="symbol::src/service.ts::function::createAccount",
            ),
            evidence=(
                _evidence("src/service.ts", 5, role="target"),
                _evidence("tests/service.test.ts", 3, role="test"),
                _evidence("src/accountHandlers.js", 3, role="caller"),
                _evidence("src/text.ts", 1, role="dependency"),
                _evidence("src/store.ts", 3, role="dependency"),
            ),
            permitted=(
                _range("src/service.ts", 5, 8),
                _range("src/accountHandlers.js", 3, 5),
                _range("tests/service.test.ts", 3, 5),
                _range("tests/router.test.js", 3, 5),
                _range("tests/workflow.test.ts", 3, 6),
                _range("src/text.ts", 1, 3),
                _range("src/store.ts", 3, 5),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-test-impact-display-account",
            "test-impact",
            "Assess one-hop test impact for displayAccount",
            target="displayAccount",
            expected_target=_target(
                "src/service.ts",
                10,
                name="displayAccount",
                id="symbol::src/service.ts::function::displayAccount",
            ),
            evidence=(
                _evidence("src/service.ts", 10, role="target"),
                _evidence("tests/service.test.ts", 7, role="test"),
                _evidence("src/workflow.js", 4, role="caller"),
                _evidence("src/text.ts", 1, role="dependency"),
            ),
            permitted=(
                _range("src/service.ts", 10, 12),
                _range("src/workflow.js", 4, 7),
                _range("tests/service.test.ts", 7, 9),
                _range("tests/workflow.test.ts", 3, 6),
                _range("src/text.ts", 1, 3),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-test-impact-dispatch-account",
            "test-impact",
            "Assess one-hop test impact for dispatch on account handlers",
            target="dispatch",
            expected_target=_target(
                "src/router.js", 9, name="dispatch", id="symbol::src/router.js::function::dispatch"
            ),
            evidence=(
                _evidence("src/router.js", 9, role="target"),
                _evidence("tests/router.test.js", 3, role="test"),
                _evidence("tests/router.test.js", 7, role="test"),
                _evidence("src/workflow.js", 4, role="caller"),
                _evidence("src/workflow.js", 9, role="caller"),
            ),
            permitted=(
                _range("src/router.js", 4, 11),
                _range("tests/router.test.js", 3, 9),
                _range("tests/workflow.test.ts", 3, 10),
                _range("src/workflow.js", 4, 7),
                _range("src/workflow.js", 9, 11),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-test-impact-dispatch-invoice",
            "test-impact",
            "Assess one-hop test impact for dispatch on invoice handlers",
            target="dispatch",
            expected_target=_target(
                "src/router.js", 9, name="dispatch", id="symbol::src/router.js::function::dispatch"
            ),
            evidence=(
                _evidence("src/router.js", 9, role="target"),
                _evidence("tests/router.test.js", 7, role="test"),
                _evidence("tests/router.test.js", 3, role="test"),
                _evidence("src/workflow.js", 9, role="caller"),
                _evidence("src/workflow.js", 4, role="caller"),
            ),
            permitted=(
                _range("src/router.js", 4, 11),
                _range("tests/router.test.js", 3, 9),
                _range("tests/workflow.test.ts", 3, 10),
                _range("src/workflow.js", 9, 11),
                _range("src/workflow.js", 4, 7),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-test-impact-run-onboarding",
            "test-impact",
            "Assess one-hop test impact for runOnboarding",
            target="runOnboarding",
            expected_target=_target(
                "src/workflow.js",
                4,
                name="runOnboarding",
                id="symbol::src/workflow.js::function::runOnboarding",
            ),
            evidence=(
                _evidence("src/workflow.js", 4, role="target"),
                _evidence("tests/workflow.test.ts", 3, role="test"),
                _evidence("src/router.js", 9, role="dependency"),
                _evidence("src/service.ts", 10, role="dependency"),
            ),
            permitted=(
                _range("src/workflow.js", 4, 7),
                _range("tests/workflow.test.ts", 3, 6),
                _range("src/router.js", 9, 11),
                _range("src/service.ts", 10, 12),
            ),
        ),
        _task(
            "benchmarks/fixtures/adaptive_js_ts",
            "js-test-impact-run-invoice",
            "test-impact",
            "Assess one-hop test impact for runInvoice",
            target="runInvoice",
            expected_target=_target(
                "src/workflow.js",
                9,
                name="runInvoice",
                id="symbol::src/workflow.js::function::runInvoice",
            ),
            evidence=(
                _evidence("src/workflow.js", 9, role="target"),
                _evidence("tests/workflow.test.ts", 8, role="test"),
                _evidence("src/router.js", 9, role="dependency"),
            ),
            permitted=(
                _range("src/workflow.js", 9, 11),
                _range("tests/workflow.test.ts", 8, 10),
                _range("src/router.js", 9, 11),
            ),
        ),
    ),
    "release": (
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-definition-backward",
            "definition",
            "Explain Value.backward",
            target="Value.backward",
            expected_target=_target(
                "micrograd/engine.py",
                54,
                name="Value.backward",
                id="symbol::micrograd/engine.py::method::Value.backward",
            ),
            evidence=(_evidence("micrograd/engine.py", 54, role="target"),),
            permitted=(_range("micrograd/engine.py", 54, 70),),
        ),
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-definition-mul",
            "definition",
            "Explain Value.__mul__",
            target="Value.__mul__",
            expected_target=_target(
                "micrograd/engine.py",
                24,
                name="Value.__mul__",
                id="symbol::micrograd/engine.py::method::Value.__mul__",
            ),
            evidence=(_evidence("micrograd/engine.py", 24, role="target"),),
            permitted=(_range("micrograd/engine.py", 24, 33),),
        ),
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-test-definition",
            "definition",
            "Explain test_sanity_check",
            target="test_sanity_check",
            expected_target=_target(
                "test/test_engine.py",
                4,
                name="test_sanity_check",
                id="symbol::test/test_engine.py::function::test_sanity_check",
            ),
            evidence=(_evidence("test/test_engine.py", 4, role="target"),),
            permitted=(_range("test/test_engine.py", 4, 26),),
        ),
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-insufficient-value",
            "definition",
            "Explain the Value class",
            target="Value",
            status="insufficient",
            permitted=(_range("micrograd/engine.py", 2, 94),),
        ),
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-targetless-backward",
            "ambiguous",
            "Find backward",
            status="ambiguous",
            candidates=(
                _target(
                    "micrograd/engine.py",
                    54,
                    name="Value.backward",
                    id="symbol::micrograd/engine.py::method::Value.backward",
                ),
                _target(
                    "micrograd/engine.py",
                    45,
                    name="Value.relu",
                    id="symbol::micrograd/engine.py::method::Value.relu",
                ),
            ),
            permitted=(_range("micrograd/engine.py", 45, 70),),
        ),
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-ambiguous-parameters",
            "ambiguous",
            "Update parameters",
            target="parameters",
            status="ambiguous",
            candidates=(
                _target(
                    "micrograd/nn.py",
                    10,
                    name="Module.parameters",
                    id="symbol::micrograd/nn.py::method::Module.parameters",
                ),
                _target(
                    "micrograd/nn.py",
                    24,
                    name="Neuron.parameters",
                    id="symbol::micrograd/nn.py::method::Neuron.parameters",
                ),
            ),
            permitted=(_range("micrograd/nn.py", 10, 40),),
        ),
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-structural-backward",
            "structural",
            "Trace the flow path for Value.backward",
            target="Value.backward",
            expected_target=_target(
                "micrograd/engine.py",
                54,
                name="Value.backward",
                id="symbol::micrograd/engine.py::method::Value.backward",
            ),
            evidence=(_evidence("micrograd/engine.py", 54, role="target"),),
            permitted=(_range("micrograd/engine.py", 54, 70),),
            expected_next_tool="csegraph_graph",
        ),
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-test-impact-add",
            "test-impact",
            "Assess one-hop test impact for Value.__add__",
            target="Value.__add__",
            expected_target=_target(
                "micrograd/engine.py",
                13,
                name="Value.__add__",
                id="symbol::micrograd/engine.py::method::Value.__add__",
            ),
            evidence=(
                _evidence("micrograd/engine.py", 13, role="target"),
                _evidence("micrograd/engine.py", 2, role="dependency"),
            ),
            permitted=(
                _range("micrograd/engine.py", 13, 22),
                _range("micrograd/engine.py", 2, 94),
            ),
        ),
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-refactor-relu",
            "refactor",
            "Refactor Value.relu using immediate callers and dependencies",
            target="Value.relu",
            expected_target=_target(
                "micrograd/engine.py",
                45,
                name="Value.relu",
                id="symbol::micrograd/engine.py::method::Value.relu",
            ),
            evidence=(
                _evidence("micrograd/engine.py", 45, role="target"),
                _evidence("micrograd/engine.py", 2, role="dependency"),
                _evidence("micrograd/engine.py", 5, role="dependency"),
            ),
            permitted=(
                _range("micrograd/engine.py", 45, 52),
                _range("micrograd/engine.py", 2, 2),
                _range("micrograd/engine.py", 5, 11),
            ),
        ),
        _task(
            "sandbox/micrograd",
            "sandbox-micrograd-debug-backward",
            "debug",
            "Debug Value.backward using immediate callers, dependencies, and tests",
            target="Value.backward",
            expected_target=_target(
                "micrograd/engine.py",
                54,
                name="Value.backward",
                id="symbol::micrograd/engine.py::method::Value.backward",
            ),
            evidence=(_evidence("micrograd/engine.py", 54, role="target"),),
            permitted=(_range("micrograd/engine.py", 54, 70),),
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-definition-route",
            "definition",
            "Explain Flask route registration",
            target="route",
            expected_target=_target(
                "src/flask/sansio/scaffold.py",
                336,
                name="Scaffold.route",
                id="symbol::src/flask/sansio/scaffold.py::method::Scaffold.route",
            ),
            evidence=(_evidence("src/flask/sansio/scaffold.py", 336, role="target"),),
            permitted=(_range("src/flask/sansio/scaffold.py", 335, 365),),
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-definition-full-dispatch",
            "definition",
            "Explain full_dispatch_request",
            target="full_dispatch_request",
            expected_target=_target(
                "src/flask/app.py",
                992,
                name="Flask.full_dispatch_request",
                id="symbol::src/flask/app.py::method::Flask.full_dispatch_request",
            ),
            evidence=(_evidence("src/flask/app.py", 992, role="target"),),
            permitted=(_range("src/flask/app.py", 992, 1019),),
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-test-definition",
            "definition",
            "Explain test_request_dispatching",
            target="test_request_dispatching",
            expected_target=_target(
                "tests/test_basic.py",
                129,
                name="test_request_dispatching",
                id="symbol::tests/test_basic.py::function::test_request_dispatching",
            ),
            evidence=(_evidence("tests/test_basic.py", 129, role="target"),),
            permitted=(_range("tests/test_basic.py", 129, 149),),
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-targetless-add-url-rule",
            "ambiguous",
            "Find add_url_rule",
            status="ambiguous",
            candidates=(
                _target(
                    "src/flask/sansio/blueprints.py",
                    413,
                    name="Blueprint.add_url_rule",
                    id="symbol::src/flask/sansio/blueprints.py::method::Blueprint.add_url_rule",
                ),
                _target(
                    "src/flask/sansio/blueprints.py",
                    87,
                    name="BlueprintSetupState.add_url_rule",
                    id="symbol::src/flask/sansio/blueprints.py::method::BlueprintSetupState.add_url_rule",
                ),
            ),
            permitted=(_range("src/flask/sansio/blueprints.py", 87, 441),),
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-ambiguous-add-url-rule",
            "ambiguous",
            "Update add_url_rule",
            target="add_url_rule",
            status="ambiguous",
            candidates=(
                _target(
                    "src/flask/sansio/app.py",
                    604,
                    name="App.add_url_rule",
                    id="symbol::src/flask/sansio/app.py::method::App.add_url_rule",
                ),
                _target(
                    "src/flask/sansio/blueprints.py",
                    87,
                    name="BlueprintSetupState.add_url_rule",
                    id="symbol::src/flask/sansio/blueprints.py::method::BlueprintSetupState.add_url_rule",
                ),
            ),
            permitted=(
                _range("src/flask/sansio/app.py", 604, 661),
                _range("src/flask/sansio/blueprints.py", 87, 441),
            ),
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-structural-full-dispatch",
            "structural",
            "Trace the flow path for full_dispatch_request",
            target="full_dispatch_request",
            expected_target=_target(
                "src/flask/app.py",
                992,
                name="Flask.full_dispatch_request",
                id="symbol::src/flask/app.py::method::Flask.full_dispatch_request",
            ),
            evidence=(
                _evidence("src/flask/app.py", 992, role="target"),
                _evidence("src/flask/app.py", 966, role="dependency"),
            ),
            permitted=(
                _range("src/flask/app.py", 992, 1019),
                _range("src/flask/app.py", 966, 990),
            ),
            expected_next_tool="csegraph_graph",
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-debug-full-dispatch",
            "debug",
            "Debug full_dispatch_request using immediate callers, dependencies, and tests",
            target="full_dispatch_request",
            expected_target=_target(
                "src/flask/app.py",
                992,
                name="Flask.full_dispatch_request",
                id="symbol::src/flask/app.py::method::Flask.full_dispatch_request",
            ),
            evidence=(
                _evidence("src/flask/app.py", 992, role="target"),
                _evidence("src/flask/app.py", 1566, role="caller"),
                _evidence("src/flask/app.py", 966, role="dependency"),
                _evidence("src/flask/app.py", 1021, role="dependency"),
                _evidence("src/flask/app.py", 865, role="dependency"),
                _evidence("src/flask/app.py", 1366, role="dependency"),
            ),
            permitted=(
                _range("src/flask/app.py", 992, 1019),
                _range("src/flask/app.py", 1566, 1616),
                _range("src/flask/app.py", 966, 990),
                _range("src/flask/app.py", 1021, 1051),
                _range("src/flask/app.py", 865, 895),
                _range("src/flask/app.py", 1366, 1392),
            ),
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-blueprint-add-url-rule",
            "cross-file",
            "Update Blueprint.add_url_rule and inspect registration flow",
            target="Blueprint.add_url_rule",
            expected_target=_target(
                "src/flask/sansio/blueprints.py",
                413,
                name="Blueprint.add_url_rule",
                id="symbol::src/flask/sansio/blueprints.py::method::Blueprint.add_url_rule",
            ),
            evidence=(_evidence("src/flask/sansio/blueprints.py", 413, role="target"),),
            permitted=(
                _range("src/flask/sansio/blueprints.py", 412, 441),
                _range("src/flask/sansio/blueprints.py", 223, 230),
                _range("src/flask/sansio/scaffold.py", 42, 49),
            ),
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-test-method-route",
            "definition",
            "Explain test_method_route",
            target="test_method_route",
            expected_target=_target(
                "tests/test_basic.py",
                56,
                name="test_method_route",
                id="symbol::tests/test_basic.py::function::test_method_route",
            ),
            evidence=(_evidence("tests/test_basic.py", 56, role="target"),),
            permitted=(_range("tests/test_basic.py", 55, 64),),
        ),
        _task(
            "sandbox/flask",
            "sandbox-flask-insufficient-test-client",
            "test-impact",
            "Assess one-hop test impact for Flask.test_client",
            target="Flask.test_client",
            expected_target=_target(
                "src/flask/app.py",
                755,
                name="Flask.test_client",
                id="symbol::src/flask/app.py::method::Flask.test_client",
            ),
            evidence=(_evidence("src/flask/app.py", 755, role="target"),),
            permitted=(_range("src/flask/app.py", 755, 811),),
        ),
        _task(
            "sandbox/django",
            "sandbox-django-definition-render",
            "definition",
            "Explain render shortcut",
            target="render",
            expected_target=_target(
                "django/shortcuts.py",
                20,
                name="render",
                id="symbol::django/shortcuts.py::function::render",
            ),
            evidence=(_evidence("django/shortcuts.py", 20, role="target"),),
            permitted=(_range("django/shortcuts.py", 20, 28),),
        ),
        _task(
            "sandbox/django",
            "sandbox-django-definition-get-object",
            "definition",
            "Explain get_object_or_404",
            target="get_object_or_404",
            expected_target=_target(
                "django/shortcuts.py",
                79,
                name="get_object_or_404",
                id="symbol::django/shortcuts.py::function::get_object_or_404",
            ),
            evidence=(_evidence("django/shortcuts.py", 79, role="target"),),
            permitted=(_range("django/shortcuts.py", 79, 107),),
        ),
        _task(
            "sandbox/django",
            "sandbox-django-targetless-redirect",
            "ambiguous",
            "Find redirect shortcut",
            status="ambiguous",
            candidates=(
                _target(
                    "django/contrib/contenttypes/views.py",
                    9,
                    name="shortcut",
                    id="symbol::django/contrib/contenttypes/views.py::function::shortcut",
                ),
                _target(
                    "django/contrib/redirects/models.py",
                    6,
                    name="Redirect",
                    id="symbol::django/contrib/redirects/models.py::class::Redirect",
                ),
            ),
            permitted=(
                _range("django/contrib/contenttypes/views.py", 9, 88),
                _range("django/contrib/redirects/models.py", 6, 35),
            ),
        ),
        _task(
            "sandbox/django",
            "sandbox-django-ambiguous-reverse",
            "ambiguous",
            "Update reverse",
            target="reverse",
            status="ambiguous",
            candidates=(
                _target(
                    "django/contrib/gis/db/models/functions.py",
                    565,
                    name="Reverse",
                    id="symbol::django/contrib/gis/db/models/functions.py::class::Reverse",
                ),
                _target(
                    "django/db/models/functions/text.py",
                    260,
                    name="Reverse",
                    id="symbol::django/db/models/functions/text.py::class::Reverse",
                ),
            ),
            permitted=(
                _range("django/contrib/gis/db/models/functions.py", 565, 566),
                _range("django/db/models/functions/text.py", 260, 279),
                _range("django/urls/base.py", 28, 108),
            ),
        ),
        _task(
            "sandbox/django",
            "sandbox-django-structural-get-object",
            "structural",
            "Trace the flow path for get_object_or_404",
            target="get_object_or_404",
            expected_target=_target(
                "django/shortcuts.py",
                79,
                name="get_object_or_404",
                id="symbol::django/shortcuts.py::function::get_object_or_404",
            ),
            evidence=(
                _evidence("django/shortcuts.py", 79, role="target"),
                _evidence("django/shortcuts.py", 66, role="dependency"),
            ),
            permitted=(
                _range("django/shortcuts.py", 79, 107),
                _range("django/shortcuts.py", 66, 76),
            ),
            expected_next_tool="csegraph_graph",
        ),
        _task(
            "sandbox/django",
            "sandbox-django-definition-http-response",
            "definition",
            "Explain HttpResponse",
            target="HttpResponse",
            expected_target=_target(
                "django/http/response.py",
                377,
                name="HttpResponse",
                id="symbol::django/http/response.py::class::HttpResponse",
            ),
            evidence=(_evidence("django/http/response.py", 377, role="target"),),
            permitted=(_range("django/http/response.py", 377, 447),),
        ),
        _task(
            "sandbox/django",
            "sandbox-django-insufficient-url-resolver",
            "definition",
            "Trace URLResolver routing structure",
            target="URLResolver",
            status="insufficient",
            permitted=(_range("django/urls/resolvers.py", 503, 769),),
        ),
        _task(
            "sandbox/django",
            "sandbox-django-ambiguous-redirect",
            "debug",
            "Debug redirect using immediate callers, dependencies, and tests",
            target="redirect",
            status="ambiguous",
            candidates=(
                _target(
                    "django/contrib/redirects/models.py",
                    6,
                    name="Redirect",
                    id="symbol::django/contrib/redirects/models.py::class::Redirect",
                ),
                _target(
                    "django/shortcuts.py",
                    31,
                    name="redirect",
                    id="symbol::django/shortcuts.py::function::redirect",
                ),
            ),
            permitted=(
                _range("django/contrib/redirects/models.py", 6, 35),
                _range("django/shortcuts.py", 31, 63),
            ),
        ),
        _task(
            "sandbox/django",
            "sandbox-django-test-impact-object",
            "test-impact",
            "Assess one-hop test impact for get_object_or_404",
            target="get_object_or_404",
            expected_target=_target(
                "django/shortcuts.py",
                79,
                name="get_object_or_404",
                id="symbol::django/shortcuts.py::function::get_object_or_404",
            ),
            evidence=(
                _evidence("django/shortcuts.py", 79, role="target"),
                _evidence("django/contrib/flatpages/views.py", 22, role="caller"),
                _evidence("tests/test_utils/views.py", 8, role="caller"),
                _evidence("tests/get_object_or_404/tests.py", 88, role="test"),
                _evidence("tests/get_object_or_404/tests.py", 10, role="test"),
            ),
            permitted=(
                _range("django/shortcuts.py", 79, 107),
                _range("django/contrib/flatpages/views.py", 22, 45),
                _range("tests/test_utils/views.py", 8, 10),
                _range("tests/get_object_or_404/tests.py", 88, 114),
                _range("tests/get_object_or_404/tests.py", 10, 86),
            ),
        ),
        _task(
            "sandbox/django",
            "sandbox-django-insufficient-test-target",
            "definition",
            "Explain test_get_object_or_404",
            target="test_get_object_or_404",
            status="insufficient",
            permitted=(_range("tests/get_object_or_404/tests.py", 1, 200),),
        ),
    ),
}


def _repository_commit(repo: str, repo_root: Path) -> str:
    if repo.startswith("benchmarks/fixtures/"):
        return _fixture_revision(repo_root / repo)
    return PINNED_SANDBOX_COMMITS[repo]


def build_adaptive_corpus(name: str, *, repo_root: Path) -> AdaptiveBenchmarkCorpus:
    """Build a named corpus without reading a tracked manifest file."""

    normalized = name.strip().lower()
    if normalized not in CORPUS_NAMES:
        raise ValueError(f"Unknown adaptive corpus {name!r}; expected one of {CORPUS_NAMES!r}")
    root = Path(repo_root).resolve()
    if normalized == "sandbox":
        from tools.benchmarks.sandbox_corpus import build_sandbox_corpus

        return build_sandbox_corpus(root)
    tasks = [dict(task) for task in _TASKS[normalized]]
    repositories = sorted({task["repo"] for task in tasks})
    commits = {repo: _repository_commit(repo, root) for repo in repositories}
    payload = {
        "schema_version": TASK_SCHEMA_VERSION_V2,
        "corpus_version": CORPUS_VERSIONS[normalized],
        "tier": normalized,
        "status": "ready",
        "repositories": {
            repo: {"url": REPOSITORY_URLS[repo], "commit": commits[repo]} for repo in repositories
        },
        "tasks": [dict(task, commit=commits[task["repo"]]) for task in tasks],
    }
    return load_corpus(payload, path=Path(f"<generated:{normalized}>"))
