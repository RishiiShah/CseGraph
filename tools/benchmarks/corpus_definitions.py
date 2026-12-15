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


_PR = "benchmarks/fixtures/adaptive_pr"
_JS = "benchmarks/fixtures/adaptive_js_ts"


def _target(spec: str) -> dict[str, Any]:
    """Parse ``path:line:name[=kind::qualified_name]`` (kind defaults to ``function::name``)."""
    path, line, rest = spec.split(":", 2)
    name, _, kind = rest.partition("=")
    return {
        "path": path,
        "line": int(line),
        "name": name,
        "id": f"symbol::{path}::{kind or 'function::' + name}",
    }


def _evidence(spec: str) -> dict[str, Any]:
    path, line, *role = spec.split(":")
    return {"path": path, "line": int(line), **({"role": role[0]} if role else {})}


def _range(spec: str) -> dict[str, Any]:
    path, lines = spec.rsplit(":", 1)
    start, end = lines.split("-")
    return {"path": path, "lines": [int(start), int(end)]}


def _task(
    repo: str,
    task_id: str,
    category: str,
    prompt: str,
    *,
    rng: str,
    target: str | None = None,
    status: str = "ready",
    exp: str = "",
    cands: str = "",
    ev: str = "",
    **extra: Any,
) -> dict[str, Any]:
    """Build one task. ``exp``, ``cands``, ``ev``, ``rng`` are space-separated compact specs."""
    value: dict[str, Any] = {
        "id": task_id,
        "repo": repo,
        "category": category,
        "task": prompt,
        "expected_status": status,
    }
    if target is not None:
        value["target"] = value["visible_target"] = target
    if exp:
        value["expected_target"] = _target(exp)
    if cands:
        value["expected_candidates"] = [_target(spec) for spec in cands.split()]
    if ev:
        value["required_evidence"] = [_evidence(spec) for spec in ev.split()]
    value["permitted_ranges"] = [_range(spec) for spec in rng.split()]
    return value | extra


# fmt: off
_TASKS: dict[str, tuple[dict[str, Any], ...]] = {
    "pr": (
        _task(_PR, "fixture-exact-add", "definition", "Explain the add function",
            target="add",
            exp="src/math_ops.py:1:add",
            ev="src/math_ops.py:1:target",
            rng="src/math_ops.py:1-2",
        ),
        _task(_PR, "fixture-exact-multiply", "definition", "Explain the multiply function",
            target="multiply",
            exp="src/math_ops.py:5:multiply",
            ev="src/math_ops.py:5:target",
            rng="src/math_ops.py:5-6",
        ),
        _task(_PR, "fixture-exact-normalize", "definition", "Explain normalize",
            target="normalize",
            exp="src/math_ops.py:9:normalize",
            ev="src/math_ops.py:9:target",
            rng="src/math_ops.py:9-10",
        ),
        _task(_PR, "fixture-exact-user", "definition", "Explain the User model",
            target="User",
            exp="src/models.py:1:User=class::User",
            ev="src/models.py:1:target",
            rng="src/models.py:1-6",
        ),
        _task(_PR, "fixture-exact-dispatch", "definition", "Explain dispatch",
            target="dispatch",
            exp="src/router.py:12:dispatch",
            ev="src/router.py:12:target",
            rng="src/router.py:12-13",
        ),
        _task(_PR, "fixture-targetless-create-user", "definition", "Explain create_user",
            exp="src/service.py:6:create_user",
            ev="src/service.py:6:target",
            rng="src/service.py:6-8",
        ),
        _task(_PR, "fixture-targetless-display-name", "definition", "Find display_name",
            exp="src/service.py:11:display_name",
            ev="src/service.py:11:target",
            rng="src/service.py:11-12",
        ),
        _task(_PR, "fixture-targetless-load-user", "definition", "Find load_user",
            exp="src/repository.py:8:load_user",
            ev="src/repository.py:8:target",
            rng="src/repository.py:8-9",
        ),
        _task(_PR, "fixture-targetless-run-signup", "definition", "Explain run_signup",
            exp="src/workflow.py:5:run_signup",
            ev="src/workflow.py:5:target",
            rng="src/workflow.py:5-7",
        ),
        _task(_PR, "fixture-ambiguous-handle", "ambiguous", "Update handle",
            status="ambiguous",
            cands="src/order_handlers.py:4:handle src/user_handlers.py:4:handle",
            rng="src/order_handlers.py:4-5 src/user_handlers.py:4-5",
        ),
        _task(_PR, "fixture-ambiguous-save", "ambiguous", "Update save",
            status="ambiguous",
            cands=(
    "src/models.py:5:User.save=method::User.save "
    "src/models.py:13:Order.save=method::Order.save"
),
            rng="src/models.py:5-14",
        ),
        _task(_PR, "fixture-ambiguous-process", "ambiguous", "Update process",
            status="ambiguous",
            cands="src/payments.py:1:process src/refunds.py:1:process",
            rng="src/payments.py:1-2 src/refunds.py:1-2",
        ),
        _task(_PR, "fixture-ambiguous-validate", "ambiguous", "Update validate",
            status="ambiguous",
            cands="src/payments.py:5:validate src/refunds.py:5:validate",
            rng="src/payments.py:5-6 src/refunds.py:5-6",
        ),
        _task(_PR, "fixture-impact-create-user", "cross-file", "Update create_user and inspect its dependencies and tests",
            target="create_user",
            exp="src/service.py:6:create_user",
            ev="src/service.py:6:target src/math_ops.py:9:dependency src/repository.py:4:dependency",
            rng=(
    "src/service.py:6-8 src/math_ops.py:9-10 src/repository.py:4-5 src/models.py:1-6 "
    "tests/test_service.py:4-5"
),
        ),
        _task(_PR, "fixture-impact-dispatch", "cross-file", "Update dispatch and inspect registered handlers",
            target="dispatch",
            exp="src/router.py:12:dispatch",
            ev="src/router.py:12:target",
            rng=(
    "src/router.py:6-13 src/order_handlers.py:4-5 src/user_handlers.py:4-5 "
    "tests/test_router.py:4-9"
),
        ),
        _task(_PR, "fixture-impact-run-signup", "cross-file", "Update run_signup and inspect its dependencies",
            target="run_signup",
            exp="src/workflow.py:5:run_signup",
            ev="src/workflow.py:5:target src/router.py:12:dependency src/service.py:11:dependency",
            rng="src/workflow.py:5-7 src/router.py:12-13 src/service.py:11-12 tests/test_workflow.py:4-5",
        ),
        _task(_PR, "fixture-debug-save-user", "debug", "Debug save_user and inspect its immediate caller",
            target="save_user",
            exp="src/repository.py:4:save_user",
            ev="src/repository.py:4:target src/service.py:6:caller",
            rng="src/repository.py:4-5 src/service.py:6-8",
        ),
        _task(_PR, "fixture-impact-display-name", "cross-file", "Update display_name and inspect its normalization dependency and immediate test",
            target="display_name",
            exp="src/service.py:11:display_name",
            ev="src/service.py:11:target src/math_ops.py:9:dependency tests/test_service.py:8:test",
            rng="src/service.py:11-12 src/math_ops.py:9-10 tests/test_service.py:8-9",
        ),
        _task(_PR, "fixture-structural-create-user", "structural", "Explain the architecture around create_user",
            target="create_user",
            exp="src/service.py:6:create_user",
            ev="src/service.py:6:target src/math_ops.py:9:dependency src/user_handlers.py:4:caller",
            rng=(
    "src/service.py:6-8 src/math_ops.py:9-10 src/models.py:1-6 src/repository.py:4-5 "
    "src/user_handlers.py:4-5 tests/test_service.py:4-5"
),
            expected_next_tool='csegraph_graph',
        ),
        _task(_PR, "fixture-structural-run-signup", "structural", "Trace the flow path for run_signup",
            target="run_signup",
            exp="src/workflow.py:5:run_signup",
            ev="src/workflow.py:5:target src/router.py:12:dependency",
            rng="src/workflow.py:5-7 src/router.py:12-13 src/service.py:11-12",
            expected_next_tool='csegraph_graph',
        ),
        _task(_PR, "fixture-agent-create-user", "test-impact", "Update create_user and verify its test behavior",
            target="create_user",
            exp="src/service.py:6:create_user",
            ev="src/service.py:6:target tests/test_service.py:4",
            rng=(
    "src/service.py:6-8 src/user_handlers.py:4-5 tests/test_service.py:4-5 "
    "src/math_ops.py:9-10 src/models.py:1-6"
),
            execution_mode='agent',
            test_command=['python3', '-c', "import sys; sys.path.insert(0, '.'); from src.service import create_user; assert create_user(' Ada ') == 'user:ada'"],
            hidden_checks=[['python3', '-c', "from src.service import create_user; assert create_user(' Ada ') == 'user:ada'"]],
        ),
        _task(_PR, "fixture-insufficient-large-context", "definition", "Explain the complete large context function",
            target="explain_large_context",
            status="partial",
            rng="src/large_context.py:1-134",
        ),
    ),
    "nightly": (
        _task(_PR, "py-definition-add", "definition", "Explain the add function",
            target="add",
            exp="src/math_ops.py:1:add",
            ev="src/math_ops.py:1:target",
            rng="src/math_ops.py:1-2",
        ),
        _task(_PR, "py-definition-multiply", "definition", "Explain the multiply function",
            target="multiply",
            exp="src/math_ops.py:5:multiply",
            ev="src/math_ops.py:5:target",
            rng="src/math_ops.py:5-6",
        ),
        _task(_PR, "py-definition-normalize", "definition", "Explain normalize",
            target="normalize",
            exp="src/math_ops.py:9:normalize",
            ev="src/math_ops.py:9:target",
            rng="src/math_ops.py:9-10",
        ),
        _task(_PR, "py-definition-user", "definition", "Explain the User model",
            target="User",
            exp="src/models.py:1:User=class::User",
            ev="src/models.py:1:target",
            rng="src/models.py:1-6",
        ),
        _task(_PR, "py-definition-order", "definition", "Explain the Order model",
            target="Order",
            exp="src/models.py:9:Order=class::Order",
            ev="src/models.py:9:target",
            rng="src/models.py:9-14",
        ),
        _task(_PR, "py-definition-dispatch", "definition", "Explain dispatch",
            target="dispatch",
            exp="src/router.py:12:dispatch",
            ev="src/router.py:12:target",
            rng="src/router.py:6-13",
        ),
        _task(_PR, "py-debug-create-user", "debug", "Debug create_user using immediate callers, dependencies, and tests",
            target="create_user",
            exp="src/service.py:6:create_user",
            ev=(
    "src/service.py:6:target src/user_handlers.py:4:caller tests/test_service.py:4:test "
    "src/math_ops.py:9:dependency src/models.py:1:dependency"
),
            rng=(
    "src/service.py:6-8 src/math_ops.py:9-10 src/repository.py:4-5 src/models.py:1-6 "
    "src/user_handlers.py:4-5 tests/test_service.py:4-5"
),
        ),
        _task(_PR, "py-debug-save-user", "debug", "Debug save_user using immediate callers, dependencies, and tests",
            target="save_user",
            exp="src/repository.py:4:save_user",
            ev="src/repository.py:4:target src/service.py:6:caller",
            rng="src/repository.py:4-5 src/models.py:1-6 src/service.py:6-8",
        ),
        _task(_PR, "py-debug-display-name", "debug", "Debug display_name using immediate callers, dependencies, and tests",
            target="display_name",
            exp="src/service.py:11:display_name",
            ev=(
    "src/service.py:11:target src/workflow.py:5:caller tests/test_service.py:8:test "
    "src/math_ops.py:9:dependency"
),
            rng="src/service.py:11-12 src/math_ops.py:9-10 tests/test_service.py:8-9 src/workflow.py:5-7",
        ),
        _task(_PR, "py-debug-run-signup", "debug", "Debug run_signup using immediate callers, dependencies, and tests",
            target="run_signup",
            exp="src/workflow.py:5:run_signup",
            ev=(
    "src/workflow.py:5:target tests/test_workflow.py:4:test src/router.py:12:dependency "
    "src/service.py:11:dependency"
),
            rng="src/workflow.py:5-7 src/router.py:6-13 src/service.py:11-12 tests/test_workflow.py:4-5",
        ),
        _task(_PR, "py-debug-user-handler", "debug", "Debug handle using immediate callers, dependencies, and tests",
            target="symbol::src/user_handlers.py::function::handle",
            exp="src/user_handlers.py:4:handle",
            ev="src/user_handlers.py:4:target src/service.py:6:dependency",
            rng="src/user_handlers.py:4-5 src/service.py:6-8 src/router.py:6-13",
        ),
        _task(_PR, "py-debug-order-handler", "debug", "Debug handle using immediate callers, dependencies, and tests",
            target="symbol::src/order_handlers.py::function::handle",
            exp="src/order_handlers.py:4:handle",
            ev="src/order_handlers.py:4:target src/models.py:9:dependency",
            rng="src/order_handlers.py:4-5 src/models.py:9-14 src/router.py:6-13",
        ),
        _task(_PR, "py-refactor-normalize", "refactor", "Refactor normalize using immediate callers and dependencies",
            target="normalize",
            exp="src/math_ops.py:9:normalize",
            ev="src/math_ops.py:9:target src/service.py:11:caller src/service.py:6:caller",
            rng="src/math_ops.py:9-10 src/service.py:6-12 tests/test_service.py:4-9",
        ),
        _task(_PR, "py-refactor-create-user", "refactor", "Refactor create_user using immediate callers and dependencies",
            target="create_user",
            exp="src/service.py:6:create_user",
            ev=(
    "src/service.py:6:target src/math_ops.py:9:dependency src/models.py:1:dependency "
    "src/repository.py:4:dependency tests/test_service.py:4:test"
),
            rng=(
    "src/service.py:6-8 src/models.py:1-6 src/repository.py:4-5 src/math_ops.py:9-10 "
    "src/user_handlers.py:4-5 tests/test_service.py:4-5"
),
        ),
        _task(_PR, "py-refactor-user-save", "refactor", "Refactor save_user using immediate callers and dependencies",
            target="save_user",
            exp="src/repository.py:4:save_user",
            ev="src/repository.py:4:target src/service.py:6:caller",
            rng="src/models.py:1-6 src/repository.py:4-5 src/service.py:6-8",
        ),
        _task(_PR, "py-refactor-order-save", "refactor", "Refactor handle using immediate callers and dependencies",
            target="symbol::src/order_handlers.py::function::handle",
            exp="src/order_handlers.py:4:handle",
            ev="src/order_handlers.py:4:target src/models.py:9:dependency",
            rng="src/models.py:9-14 src/order_handlers.py:4-5",
        ),
        _task(_PR, "py-refactor-dispatch", "refactor", "Refactor dispatch using immediate callers and dependencies",
            target="dispatch",
            exp="src/router.py:12:dispatch",
            ev=(
    "src/router.py:12:target src/order_handlers.py:4:dependency "
    "src/user_handlers.py:4:dependency tests/test_router.py:8:test "
    "tests/test_router.py:4:test"
),
            rng=(
    "src/router.py:6-13 src/user_handlers.py:4-5 src/order_handlers.py:4-5 "
    "src/workflow.py:5-7 tests/test_router.py:8-9 tests/test_router.py:4-5"
),
        ),
        _task(_PR, "py-refactor-run-signup", "refactor", "Refactor run_signup using immediate callers and dependencies",
            target="run_signup",
            exp="src/workflow.py:5:run_signup",
            ev=(
    "src/workflow.py:5:target src/router.py:12:dependency src/service.py:11:dependency "
    "tests/test_workflow.py:4:test"
),
            rng="src/workflow.py:5-7 src/router.py:6-13 src/service.py:11-12 tests/test_workflow.py:4-5",
        ),
        _task(_PR, "py-cross-file-create-user", "cross-file", "Trace create_user across immediate callers and dependencies",
            target="create_user",
            exp="src/service.py:6:create_user",
            ev=(
    "src/service.py:6:target src/math_ops.py:9:dependency src/models.py:1:dependency "
    "src/repository.py:4:dependency tests/test_service.py:4:test"
),
            rng=(
    "src/service.py:6-8 src/math_ops.py:9-10 src/models.py:1-6 src/repository.py:4-5 "
    "src/user_handlers.py:4-5 tests/test_service.py:4-5"
),
        ),
        _task(_PR, "py-cross-file-display-name", "cross-file", "Trace display_name across immediate callers and dependencies",
            target="display_name",
            exp="src/service.py:11:display_name",
            ev=(
    "src/service.py:11:target src/math_ops.py:9:dependency tests/test_service.py:8:test "
    "src/workflow.py:5:caller"
),
            rng="src/service.py:11-12 src/math_ops.py:9-10 src/workflow.py:5-7 tests/test_service.py:8-9",
        ),
        _task(_PR, "py-cross-file-dispatch", "cross-file", "Trace dispatch across immediate callers and dependencies",
            target="dispatch",
            exp="src/router.py:12:dispatch",
            ev=(
    "src/router.py:12:target src/order_handlers.py:4:dependency "
    "src/user_handlers.py:4:dependency tests/test_router.py:8:test "
    "tests/test_router.py:4:test"
),
            rng=(
    "src/router.py:6-13 src/user_handlers.py:4-5 src/order_handlers.py:4-5 "
    "src/workflow.py:5-7 tests/test_router.py:8-9 tests/test_router.py:4-5"
),
        ),
        _task(_PR, "py-cross-file-run-signup", "cross-file", "Trace run_signup across immediate callers and dependencies",
            target="run_signup",
            exp="src/workflow.py:5:run_signup",
            ev=(
    "src/workflow.py:5:target src/router.py:12:dependency src/service.py:11:dependency "
    "tests/test_workflow.py:4:test"
),
            rng="src/workflow.py:5-7 src/router.py:6-13 src/service.py:11-12 tests/test_workflow.py:4-5",
        ),
        _task(_PR, "py-cross-file-user-handler", "cross-file", "Trace handle across immediate callers and dependencies",
            target="symbol::src/user_handlers.py::function::handle",
            exp="src/user_handlers.py:4:handle",
            ev="src/user_handlers.py:4:target src/service.py:6:dependency",
            rng="src/user_handlers.py:4-5 src/service.py:6-8 src/repository.py:4-5 src/router.py:6-13",
        ),
        _task(_PR, "py-cross-file-order-handler", "cross-file", "Trace handle across immediate callers and dependencies",
            target="symbol::src/order_handlers.py::function::handle",
            exp="src/order_handlers.py:4:handle",
            ev="src/order_handlers.py:4:target src/models.py:9:dependency",
            rng="src/order_handlers.py:4-5 src/models.py:9-14 src/router.py:6-13",
        ),
        _task(_PR, "py-test-impact-create-user", "test-impact", "Assess one-hop test impact for create_user",
            target="create_user",
            exp="src/service.py:6:create_user",
            ev=(
    "src/service.py:6:target tests/test_service.py:4:test src/user_handlers.py:4:caller "
    "src/math_ops.py:9:dependency src/models.py:1:dependency"
),
            rng=(
    "src/service.py:6-8 src/user_handlers.py:4-5 tests/test_service.py:4-5 "
    "tests/test_router.py:4-5 tests/test_workflow.py:4-5 src/math_ops.py:9-10 "
    "src/models.py:1-6"
),
        ),
        _task(_PR, "py-test-impact-display-name", "test-impact", "Assess one-hop test impact for display_name",
            target="display_name",
            exp="src/service.py:11:display_name",
            ev=(
    "src/service.py:11:target tests/test_service.py:8:test src/workflow.py:5:caller "
    "src/math_ops.py:9:dependency"
),
            rng=(
    "src/service.py:11-12 src/workflow.py:5-7 tests/test_service.py:8-9 "
    "tests/test_workflow.py:4-5 src/math_ops.py:9-10"
),
        ),
        _task(_PR, "py-test-impact-dispatch-user", "test-impact", "Assess one-hop test impact for dispatch on user handlers",
            target="dispatch",
            exp="src/router.py:12:dispatch",
            ev=(
    "src/router.py:12:target tests/test_router.py:4:test tests/test_router.py:8:test "
    "src/workflow.py:5:caller src/order_handlers.py:4:dependency"
),
            rng=(
    "src/router.py:6-13 tests/test_router.py:4-9 tests/test_workflow.py:4-5 "
    "src/workflow.py:5-7 src/order_handlers.py:4-5"
),
        ),
        _task(_PR, "py-test-impact-dispatch-order", "test-impact", "Assess one-hop test impact for dispatch on order handlers",
            target="dispatch",
            exp="src/router.py:12:dispatch",
            ev=(
    "src/router.py:12:target tests/test_router.py:8:test tests/test_router.py:4:test "
    "src/workflow.py:5:caller src/order_handlers.py:4:dependency"
),
            rng=(
    "src/router.py:6-13 tests/test_router.py:4-9 tests/test_workflow.py:4-5 "
    "src/workflow.py:5-7 src/user_handlers.py:4-5 src/order_handlers.py:4-5"
),
        ),
        _task(_PR, "py-test-impact-run-signup", "test-impact", "Assess one-hop test impact for run_signup",
            target="run_signup",
            exp="src/workflow.py:5:run_signup",
            ev=(
    "src/workflow.py:5:target tests/test_workflow.py:4:test src/router.py:12:dependency "
    "src/service.py:11:dependency"
),
            rng="src/workflow.py:5-7 tests/test_workflow.py:4-5 src/router.py:12-13 src/service.py:11-12",
        ),
        _task(_PR, "py-test-impact-create-user-persistence", "test-impact", "Assess one-hop test impact for create_user",
            target="create_user",
            exp="src/service.py:6:create_user",
            ev=(
    "src/service.py:6:target tests/test_service.py:4:test src/user_handlers.py:4:caller "
    "src/math_ops.py:9:dependency src/models.py:1:dependency"
),
            rng=(
    "src/math_ops.py:9-10 src/service.py:6-12 tests/test_service.py:4-9 "
    "src/user_handlers.py:4-5 src/models.py:1-6"
),
        ),
        _task(_JS, "js-definition-normalize-name", "definition", "Explain normalizeName",
            target="normalizeName",
            exp="src/text.ts:1:normalizeName",
            ev="src/text.ts:1:target",
            rng="src/text.ts:1-3",
        ),
        _task(_JS, "js-definition-format-label", "definition", "Explain formatLabel",
            target="formatLabel",
            exp="src/text.ts:5:formatLabel",
            ev="src/text.ts:5:target",
            rng="src/text.ts:5-7",
        ),
        _task(_JS, "js-definition-slugify", "definition", "Explain slugify",
            target="slugify",
            exp="src/text.ts:9:slugify",
            ev="src/text.ts:9:target",
            rng="src/text.ts:9-11",
        ),
        _task(_JS, "js-definition-account", "definition", "Explain the Account model",
            target="Account",
            exp="src/models.ts:1:Account=class::Account",
            ev="src/models.ts:1:target",
            rng="src/models.ts:1-7",
        ),
        _task(_JS, "js-definition-invoice", "definition", "Explain the Invoice model",
            target="Invoice",
            exp="src/models.ts:9:Invoice=class::Invoice",
            ev="src/models.ts:9:target",
            rng="src/models.ts:9-15",
        ),
        _task(_JS, "js-definition-dispatch", "definition", "Explain dispatch",
            target="dispatch",
            exp="src/router.js:9:dispatch",
            ev="src/router.js:9:target",
            rng="src/router.js:4-11",
        ),
        _task(_JS, "js-debug-create-account", "debug", "Debug createAccount using immediate callers, dependencies, and tests",
            target="createAccount",
            exp="src/service.ts:5:createAccount",
            ev=(
    "src/service.ts:5:target src/accountHandlers.js:3:caller tests/service.test.ts:3:test "
    "src/text.ts:1:dependency src/store.ts:3:dependency"
),
            rng=(
    "src/service.ts:5-8 src/text.ts:1-3 src/store.ts:3-5 src/models.ts:1-7 "
    "src/accountHandlers.js:3-5 tests/service.test.ts:3-5"
),
        ),
        _task(_JS, "js-debug-save-account", "debug", "Debug saveAccount using immediate callers, dependencies, and tests",
            target="saveAccount",
            exp="src/store.ts:3:saveAccount",
            ev="src/store.ts:3:target src/service.ts:5:caller",
            rng="src/store.ts:3-5 src/models.ts:1-7 src/service.ts:5-8",
        ),
        _task(_JS, "js-debug-display-account", "debug", "Debug displayAccount using immediate callers, dependencies, and tests",
            target="displayAccount",
            exp="src/service.ts:10:displayAccount",
            ev=(
    "src/service.ts:10:target src/workflow.js:4:caller tests/service.test.ts:7:test "
    "src/text.ts:1:dependency"
),
            rng="src/service.ts:10-12 src/text.ts:1-3 tests/service.test.ts:7-9 src/workflow.js:4-7",
        ),
        _task(_JS, "js-debug-run-onboarding", "debug", "Debug runOnboarding using immediate callers, dependencies, and tests",
            target="runOnboarding",
            exp="src/workflow.js:4:runOnboarding",
            ev=(
    "src/workflow.js:4:target tests/workflow.test.ts:3:test src/router.js:9:dependency "
    "src/service.ts:10:dependency"
),
            rng="src/workflow.js:4-7 src/router.js:4-11 src/service.ts:10-12 tests/workflow.test.ts:3-6",
        ),
        _task(_JS, "js-debug-account-handler", "debug", "Debug handleAccount using immediate callers, dependencies, and tests",
            target="handleAccount",
            exp="src/accountHandlers.js:3:handleAccount",
            ev="src/accountHandlers.js:3:target src/service.ts:5:dependency",
            rng="src/accountHandlers.js:3-5 src/service.ts:5-8 src/router.js:4-11",
        ),
        _task(_JS, "js-debug-invoice-handler", "debug", "Debug dispatch using immediate callers, dependencies, and tests",
            target="dispatch",
            exp="src/router.js:9:dispatch",
            ev=(
    "src/router.js:9:target src/workflow.js:9:caller src/workflow.js:4:caller "
    "tests/router.test.js:7:test tests/router.test.js:3:test"
),
            rng=(
    "src/accountHandlers.js:3-5 src/invoiceHandlers.js:3-5 src/models.ts:9-15 "
    "src/router.js:4-11 src/workflow.js:9-11 src/workflow.js:4-7 tests/router.test.js:7-9 "
    "tests/router.test.js:3-5"
),
        ),
        _task(_JS, "js-refactor-normalize-name", "refactor", "Refactor normalizeName using immediate callers and dependencies",
            target="normalizeName",
            exp="src/text.ts:1:normalizeName",
            ev=(
    "src/text.ts:1:target src/text.ts:9:caller src/service.ts:10:caller src/text.ts:5:caller "
    "src/service.ts:5:caller"
),
            rng="src/text.ts:1-11 src/service.ts:5-12 tests/service.test.ts:3-9",
        ),
        _task(_JS, "js-refactor-create-account", "refactor", "Refactor createAccount using immediate callers and dependencies",
            target="createAccount",
            exp="src/service.ts:5:createAccount",
            ev=(
    "src/service.ts:5:target src/text.ts:1:dependency src/store.ts:3:dependency "
    "tests/service.test.ts:3:test src/accountHandlers.js:3:caller"
),
            rng=(
    "src/service.ts:5-8 src/models.ts:1-7 src/store.ts:3-5 src/text.ts:1-3 "
    "src/accountHandlers.js:3-5 tests/service.test.ts:3-5"
),
        ),
        _task(_JS, "js-refactor-account-serialize", "refactor", "Refactor saveAccount using immediate callers and dependencies",
            target="saveAccount",
            exp="src/store.ts:3:saveAccount",
            ev="src/store.ts:3:target src/service.ts:5:caller",
            rng="src/models.ts:1-7 src/store.ts:3-5 src/service.ts:5-8",
        ),
        _task(_JS, "js-refactor-invoice-serialize", "refactor", "Refactor runInvoice using immediate callers and dependencies",
            target="runInvoice",
            exp="src/workflow.js:9:runInvoice",
            ev="src/workflow.js:9:target src/router.js:9:dependency tests/workflow.test.ts:8:test",
            rng=(
    "src/models.ts:9-15 src/invoiceHandlers.js:3-5 src/workflow.js:9-11 src/router.js:9-11 "
    "tests/workflow.test.ts:8-10"
),
        ),
        _task(_JS, "js-refactor-dispatch", "refactor", "Refactor dispatch using immediate callers and dependencies",
            target="dispatch",
            exp="src/router.js:9:dispatch",
            ev=(
    "src/router.js:9:target src/accountHandlers.js:3:dependency "
    "src/invoiceHandlers.js:3:dependency tests/router.test.js:7:test "
    "tests/router.test.js:3:test"
),
            rng=(
    "src/router.js:4-11 src/accountHandlers.js:3-5 src/invoiceHandlers.js:3-5 "
    "src/workflow.js:4-11 tests/router.test.js:7-9 tests/router.test.js:3-5"
),
        ),
        _task(_JS, "js-refactor-run-onboarding", "refactor", "Refactor runOnboarding using immediate callers and dependencies",
            target="runOnboarding",
            exp="src/workflow.js:4:runOnboarding",
            ev=(
    "src/workflow.js:4:target src/router.js:9:dependency src/service.ts:10:dependency "
    "tests/workflow.test.ts:3:test"
),
            rng="src/workflow.js:4-7 src/router.js:4-11 src/service.ts:10-12 tests/workflow.test.ts:3-6",
        ),
        _task(_JS, "js-cross-file-create-account", "cross-file", "Trace createAccount across immediate callers and dependencies",
            target="createAccount",
            exp="src/service.ts:5:createAccount",
            ev=(
    "src/service.ts:5:target src/text.ts:1:dependency src/store.ts:3:dependency "
    "tests/service.test.ts:3:test src/accountHandlers.js:3:caller"
),
            rng=(
    "src/service.ts:5-8 src/text.ts:1-3 src/models.ts:1-7 src/store.ts:3-5 "
    "src/accountHandlers.js:3-5 tests/service.test.ts:3-5"
),
        ),
        _task(_JS, "js-cross-file-display-account", "cross-file", "Trace displayAccount across immediate callers and dependencies",
            target="displayAccount",
            exp="src/service.ts:10:displayAccount",
            ev=(
    "src/service.ts:10:target src/text.ts:1:dependency tests/service.test.ts:7:test "
    "src/workflow.js:4:caller"
),
            rng="src/service.ts:10-12 src/text.ts:1-3 src/workflow.js:4-7 tests/service.test.ts:7-9",
        ),
        _task(_JS, "js-cross-file-dispatch", "cross-file", "Trace dispatch across immediate callers and dependencies",
            target="dispatch",
            exp="src/router.js:9:dispatch",
            ev=(
    "src/router.js:9:target src/accountHandlers.js:3:dependency "
    "src/invoiceHandlers.js:3:dependency tests/router.test.js:7:test "
    "tests/router.test.js:3:test"
),
            rng=(
    "src/router.js:4-11 src/accountHandlers.js:3-5 src/invoiceHandlers.js:3-5 "
    "src/workflow.js:4-11 tests/router.test.js:7-9 tests/router.test.js:3-5"
),
        ),
        _task(_JS, "js-cross-file-run-onboarding", "cross-file", "Trace runOnboarding across immediate callers and dependencies",
            target="runOnboarding",
            exp="src/workflow.js:4:runOnboarding",
            ev=(
    "src/workflow.js:4:target src/router.js:9:dependency src/service.ts:10:dependency "
    "tests/workflow.test.ts:3:test"
),
            rng="src/workflow.js:4-7 src/router.js:4-11 src/service.ts:10-12 tests/workflow.test.ts:3-6",
        ),
        _task(_JS, "js-cross-file-account-handler", "cross-file", "Trace handleAccount across immediate callers and dependencies",
            target="handleAccount",
            exp="src/accountHandlers.js:3:handleAccount",
            ev="src/accountHandlers.js:3:target src/service.ts:5:dependency",
            rng="src/accountHandlers.js:3-5 src/service.ts:5-8 src/store.ts:3-5 src/router.js:4-11",
        ),
        _task(_JS, "js-cross-file-invoice-handler", "cross-file", "Trace handleInvoice across immediate callers and dependencies",
            target="handleInvoice",
            exp="src/invoiceHandlers.js:3:handleInvoice",
            ev="src/invoiceHandlers.js:3:target",
            rng="src/invoiceHandlers.js:3-5 src/models.ts:9-15 src/router.js:4-11",
        ),
        _task(_JS, "js-test-impact-create-account", "test-impact", "Assess one-hop test impact for createAccount",
            target="createAccount",
            exp="src/service.ts:5:createAccount",
            ev=(
    "src/service.ts:5:target tests/service.test.ts:3:test src/accountHandlers.js:3:caller "
    "src/text.ts:1:dependency src/store.ts:3:dependency"
),
            rng=(
    "src/service.ts:5-8 src/accountHandlers.js:3-5 tests/service.test.ts:3-5 "
    "tests/router.test.js:3-5 tests/workflow.test.ts:3-6 src/text.ts:1-3 src/store.ts:3-5"
),
        ),
        _task(_JS, "js-test-impact-display-account", "test-impact", "Assess one-hop test impact for displayAccount",
            target="displayAccount",
            exp="src/service.ts:10:displayAccount",
            ev=(
    "src/service.ts:10:target tests/service.test.ts:7:test src/workflow.js:4:caller "
    "src/text.ts:1:dependency"
),
            rng=(
    "src/service.ts:10-12 src/workflow.js:4-7 tests/service.test.ts:7-9 "
    "tests/workflow.test.ts:3-6 src/text.ts:1-3"
),
        ),
        _task(_JS, "js-test-impact-dispatch-account", "test-impact", "Assess one-hop test impact for dispatch on account handlers",
            target="dispatch",
            exp="src/router.js:9:dispatch",
            ev=(
    "src/router.js:9:target tests/router.test.js:3:test tests/router.test.js:7:test "
    "src/workflow.js:4:caller src/workflow.js:9:caller"
),
            rng=(
    "src/router.js:4-11 tests/router.test.js:3-9 tests/workflow.test.ts:3-10 "
    "src/workflow.js:4-7 src/workflow.js:9-11"
),
        ),
        _task(_JS, "js-test-impact-dispatch-invoice", "test-impact", "Assess one-hop test impact for dispatch on invoice handlers",
            target="dispatch",
            exp="src/router.js:9:dispatch",
            ev=(
    "src/router.js:9:target tests/router.test.js:7:test tests/router.test.js:3:test "
    "src/workflow.js:9:caller src/workflow.js:4:caller"
),
            rng=(
    "src/router.js:4-11 tests/router.test.js:3-9 tests/workflow.test.ts:3-10 "
    "src/workflow.js:9-11 src/workflow.js:4-7"
),
        ),
        _task(_JS, "js-test-impact-run-onboarding", "test-impact", "Assess one-hop test impact for runOnboarding",
            target="runOnboarding",
            exp="src/workflow.js:4:runOnboarding",
            ev=(
    "src/workflow.js:4:target tests/workflow.test.ts:3:test src/router.js:9:dependency "
    "src/service.ts:10:dependency"
),
            rng="src/workflow.js:4-7 tests/workflow.test.ts:3-6 src/router.js:9-11 src/service.ts:10-12",
        ),
        _task(_JS, "js-test-impact-run-invoice", "test-impact", "Assess one-hop test impact for runInvoice",
            target="runInvoice",
            exp="src/workflow.js:9:runInvoice",
            ev="src/workflow.js:9:target tests/workflow.test.ts:8:test src/router.js:9:dependency",
            rng="src/workflow.js:9-11 tests/workflow.test.ts:8-10 src/router.js:9-11",
        ),
    ),
    "release": (
        _task("sandbox/micrograd", "sandbox-micrograd-definition-backward", "definition", "Explain Value.backward",
            target="Value.backward",
            exp="micrograd/engine.py:54:Value.backward=method::Value.backward",
            ev="micrograd/engine.py:54:target",
            rng="micrograd/engine.py:54-70",
        ),
        _task("sandbox/micrograd", "sandbox-micrograd-definition-mul", "definition", "Explain Value.__mul__",
            target="Value.__mul__",
            exp="micrograd/engine.py:24:Value.__mul__=method::Value.__mul__",
            ev="micrograd/engine.py:24:target",
            rng="micrograd/engine.py:24-33",
        ),
        _task("sandbox/micrograd", "sandbox-micrograd-test-definition", "definition", "Explain test_sanity_check",
            target="test_sanity_check",
            exp="test/test_engine.py:4:test_sanity_check",
            ev="test/test_engine.py:4:target",
            rng="test/test_engine.py:4-26",
        ),
        _task("sandbox/micrograd", "sandbox-micrograd-insufficient-value", "definition", "Explain the Value class",
            target="Value",
            status="partial",
            rng="micrograd/engine.py:2-94",
        ),
        _task("sandbox/micrograd", "sandbox-micrograd-targetless-backward", "ambiguous", "Find backward",
            status="ambiguous",
            cands=(
    "micrograd/engine.py:54:Value.backward=method::Value.backward "
    "micrograd/engine.py:45:Value.relu=method::Value.relu"
),
            rng="micrograd/engine.py:45-70",
        ),
        _task("sandbox/micrograd", "sandbox-micrograd-ambiguous-parameters", "ambiguous", "Update parameters",
            target="parameters",
            status="ambiguous",
            cands=(
    "micrograd/nn.py:10:Module.parameters=method::Module.parameters "
    "micrograd/nn.py:24:Neuron.parameters=method::Neuron.parameters"
),
            rng="micrograd/nn.py:10-40",
        ),
        _task("sandbox/micrograd", "sandbox-micrograd-structural-backward", "structural", "Trace the flow path for Value.backward",
            target="Value.backward",
            exp="micrograd/engine.py:54:Value.backward=method::Value.backward",
            ev="micrograd/engine.py:54:target",
            rng="micrograd/engine.py:54-70",
            expected_next_tool='csegraph_graph',
        ),
        _task("sandbox/micrograd", "sandbox-micrograd-test-impact-add", "test-impact", "Assess one-hop test impact for Value.__add__",
            target="Value.__add__",
            exp="micrograd/engine.py:13:Value.__add__=method::Value.__add__",
            ev="micrograd/engine.py:13:target micrograd/engine.py:2:dependency",
            rng="micrograd/engine.py:13-22 micrograd/engine.py:2-94",
        ),
        _task("sandbox/micrograd", "sandbox-micrograd-refactor-relu", "refactor", "Refactor Value.relu using immediate callers and dependencies",
            target="Value.relu",
            exp="micrograd/engine.py:45:Value.relu=method::Value.relu",
            ev=(
    "micrograd/engine.py:45:target micrograd/engine.py:2:dependency "
    "micrograd/engine.py:5:dependency"
),
            rng="micrograd/engine.py:45-52 micrograd/engine.py:2-2 micrograd/engine.py:5-11",
        ),
        _task("sandbox/micrograd", "sandbox-micrograd-debug-backward", "debug", "Debug Value.backward using immediate callers, dependencies, and tests",
            target="Value.backward",
            exp="micrograd/engine.py:54:Value.backward=method::Value.backward",
            ev="micrograd/engine.py:54:target",
            rng="micrograd/engine.py:54-70",
        ),
        _task("sandbox/flask", "sandbox-flask-definition-route", "definition", "Explain Flask route registration",
            target="route",
            exp="src/flask/sansio/scaffold.py:336:Scaffold.route=method::Scaffold.route",
            ev="src/flask/sansio/scaffold.py:336:target",
            rng="src/flask/sansio/scaffold.py:335-365",
        ),
        _task("sandbox/flask", "sandbox-flask-definition-full-dispatch", "definition", "Explain full_dispatch_request",
            target="full_dispatch_request",
            exp="src/flask/app.py:992:Flask.full_dispatch_request=method::Flask.full_dispatch_request",
            ev="src/flask/app.py:992:target",
            rng="src/flask/app.py:992-1019",
        ),
        _task("sandbox/flask", "sandbox-flask-test-definition", "definition", "Explain test_request_dispatching",
            target="test_request_dispatching",
            exp="tests/test_basic.py:129:test_request_dispatching",
            ev="tests/test_basic.py:129:target",
            rng="tests/test_basic.py:129-149",
        ),
        _task("sandbox/flask", "sandbox-flask-targetless-add-url-rule", "ambiguous", "Find add_url_rule",
            status="ambiguous",
            cands=(
    "src/flask/sansio/blueprints.py:413:Blueprint.add_url_rule=method::Blueprint.add_url_rule "
    "src/flask/sansio/blueprints.py:87:BlueprintSetupState.add_url_rule=method::BlueprintSetupState.add_url_rule"
),
            rng="src/flask/sansio/blueprints.py:87-441",
        ),
        _task("sandbox/flask", "sandbox-flask-ambiguous-add-url-rule", "ambiguous", "Update add_url_rule",
            target="add_url_rule",
            status="ambiguous",
            cands=(
    "src/flask/sansio/app.py:604:App.add_url_rule=method::App.add_url_rule "
    "src/flask/sansio/blueprints.py:87:BlueprintSetupState.add_url_rule=method::BlueprintSetupState.add_url_rule"
),
            rng="src/flask/sansio/app.py:604-661 src/flask/sansio/blueprints.py:87-441",
        ),
        _task("sandbox/flask", "sandbox-flask-structural-full-dispatch", "structural", "Trace the flow path for full_dispatch_request",
            target="full_dispatch_request",
            exp="src/flask/app.py:992:Flask.full_dispatch_request=method::Flask.full_dispatch_request",
            ev="src/flask/app.py:992:target src/flask/app.py:966:dependency",
            rng="src/flask/app.py:992-1019 src/flask/app.py:966-990",
            expected_next_tool='csegraph_graph',
        ),
        _task("sandbox/flask", "sandbox-flask-debug-full-dispatch", "debug", "Debug full_dispatch_request using immediate callers, dependencies, and tests",
            target="full_dispatch_request",
            exp="src/flask/app.py:992:Flask.full_dispatch_request=method::Flask.full_dispatch_request",
            ev=(
    "src/flask/app.py:992:target src/flask/app.py:1566:caller src/flask/app.py:966:dependency "
    "src/flask/app.py:1021:dependency src/flask/app.py:865:dependency "
    "src/flask/app.py:1366:dependency"
),
            rng=(
    "src/flask/app.py:992-1019 src/flask/app.py:1566-1616 src/flask/app.py:966-990 "
    "src/flask/app.py:1021-1051 src/flask/app.py:865-895 src/flask/app.py:1366-1392"
),
        ),
        _task("sandbox/flask", "sandbox-flask-blueprint-add-url-rule", "cross-file", "Update Blueprint.add_url_rule and inspect registration flow",
            target="Blueprint.add_url_rule",
            exp="src/flask/sansio/blueprints.py:413:Blueprint.add_url_rule=method::Blueprint.add_url_rule",
            ev="src/flask/sansio/blueprints.py:413:target",
            rng=(
    "src/flask/sansio/blueprints.py:412-441 src/flask/sansio/blueprints.py:223-230 "
    "src/flask/sansio/scaffold.py:42-49"
),
        ),
        _task("sandbox/flask", "sandbox-flask-test-method-route", "definition", "Explain test_method_route",
            target="test_method_route",
            exp="tests/test_basic.py:56:test_method_route",
            ev="tests/test_basic.py:56:target",
            rng="tests/test_basic.py:55-64",
        ),
        _task("sandbox/flask", "sandbox-flask-insufficient-test-client", "test-impact", "Assess one-hop test impact for Flask.test_client",
            target="Flask.test_client",
            exp="src/flask/app.py:755:Flask.test_client=method::Flask.test_client",
            ev="src/flask/app.py:755:target",
            rng="src/flask/app.py:755-811",
        ),
        _task("sandbox/django", "sandbox-django-definition-render", "definition", "Explain render shortcut",
            target="render",
            exp="django/shortcuts.py:20:render",
            ev="django/shortcuts.py:20:target",
            rng="django/shortcuts.py:20-28",
        ),
        _task("sandbox/django", "sandbox-django-definition-get-object", "definition", "Explain get_object_or_404",
            target="get_object_or_404",
            exp="django/shortcuts.py:79:get_object_or_404",
            ev="django/shortcuts.py:79:target",
            rng="django/shortcuts.py:79-107",
        ),
        _task("sandbox/django", "sandbox-django-targetless-redirect", "ambiguous", "Find redirect shortcut",
            status="ambiguous",
            cands=(
    "django/contrib/contenttypes/views.py:9:shortcut "
    "django/contrib/redirects/models.py:6:Redirect=class::Redirect"
),
            rng="django/contrib/contenttypes/views.py:9-88 django/contrib/redirects/models.py:6-35",
        ),
        _task("sandbox/django", "sandbox-django-ambiguous-reverse", "ambiguous", "Update reverse",
            target="reverse",
            status="ambiguous",
            cands=(
    "django/contrib/gis/db/models/functions.py:565:Reverse=class::Reverse "
    "django/db/models/functions/text.py:260:Reverse=class::Reverse"
),
            rng=(
    "django/contrib/gis/db/models/functions.py:565-566 "
    "django/db/models/functions/text.py:260-279 django/urls/base.py:28-108"
),
        ),
        _task("sandbox/django", "sandbox-django-structural-get-object", "structural", "Trace the flow path for get_object_or_404",
            target="get_object_or_404",
            exp="django/shortcuts.py:79:get_object_or_404",
            ev="django/shortcuts.py:79:target django/shortcuts.py:66:dependency",
            rng="django/shortcuts.py:79-107 django/shortcuts.py:66-76",
            expected_next_tool='csegraph_graph',
        ),
        _task("sandbox/django", "sandbox-django-definition-http-response", "definition", "Explain HttpResponse",
            target="HttpResponse",
            exp="django/http/response.py:377:HttpResponse=class::HttpResponse",
            ev="django/http/response.py:377:target",
            rng="django/http/response.py:377-447",
        ),
        _task("sandbox/django", "sandbox-django-insufficient-url-resolver", "definition", "Trace URLResolver routing structure",
            target="URLResolver",
            status="partial",
            rng="django/urls/resolvers.py:503-769",
        ),
        _task("sandbox/django", "sandbox-django-ambiguous-redirect", "debug", "Debug redirect using immediate callers, dependencies, and tests",
            target="redirect",
            status="ambiguous",
            cands=(
    "django/contrib/redirects/models.py:6:Redirect=class::Redirect "
    "django/shortcuts.py:31:redirect"
),
            rng="django/contrib/redirects/models.py:6-35 django/shortcuts.py:31-63",
        ),
        _task("sandbox/django", "sandbox-django-test-impact-object", "test-impact", "Assess one-hop test impact for get_object_or_404",
            target="get_object_or_404",
            exp="django/shortcuts.py:79:get_object_or_404",
            ev=(
    "django/shortcuts.py:79:target django/contrib/flatpages/views.py:22:caller "
    "tests/test_utils/views.py:8:caller tests/get_object_or_404/tests.py:88:test "
    "tests/get_object_or_404/tests.py:10:test"
),
            rng=(
    "django/shortcuts.py:79-107 django/contrib/flatpages/views.py:22-45 "
    "tests/test_utils/views.py:8-10 tests/get_object_or_404/tests.py:88-114 "
    "tests/get_object_or_404/tests.py:10-86"
),
        ),
        _task("sandbox/django", "sandbox-django-insufficient-test-target", "definition", "Explain test_get_object_or_404",
            target="test_get_object_or_404",
            status="partial",
            rng="tests/get_object_or_404/tests.py:1-200",
        ),
    ),
}
# fmt: on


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
