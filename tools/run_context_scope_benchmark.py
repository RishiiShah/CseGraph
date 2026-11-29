"""CLI benchmark of both context contracts against frozen task-specific scope."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from csegraph._core.retrieval.token_budget import count_payload_tokens
from tools.benchmarks.scope_corpus import ADDITIONAL_SPECS, SPECS, TASKS
from tools.benchmarks.scope_metrics import evaluate_scope, expected_scope


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="benchmark_results/context_scope.json")
    parser.add_argument("--budget", type=int, default=2000)
    parser.add_argument("--source-mode", choices=("auto", "always", "never"), default="auto")
    parser.add_argument("--fail-on-gates", action="store_true")
    args = parser.parse_args()
    sandbox = ROOT / "sandbox"
    sandbox.mkdir(exist_ok=True)
    results = []
    command = [sys.executable, "-m", "csegraph._cli.main"]
    with tempfile.TemporaryDirectory(prefix="scope-benchmark-", dir=sandbox) as temporary:
        for spec in SPECS + ADDITIONAL_SPECS:
            repo = Path(temporary) / spec["name"]
            repo.mkdir()
            for name, source in spec["sources"].items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8", newline="\n")
            for git_args in (["init", "-q"], ["add", "."]):
                subprocess.run(["git", *git_args], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                [*command, "index", str(repo), "--json"], check=True, capture_output=True
            )
            requests = [(query, task, "auto", "frozen") for query, task in TASKS.items()]
            requests += [
                ("dependencies", "Update focus and inspect its dependencies", "auto", "natural"),
                ("callers", "Debug focus and inspect its callers", "auto", "natural"),
                ("tests", "Update focus and verify its test behavior", "test-impact", "natural"),
            ]
            for query, task, task_kind, variant in requests:
                for contract in ("symbol", "file"):
                    proc = subprocess.run(
                        [
                            *command,
                            "context",
                            task,
                            "--repo",
                            str(repo),
                            "--target",
                            "focus",
                            "--contract",
                            contract,
                            "--token-budget",
                            str(args.budget),
                            "--source-mode",
                            args.source_mode,
                            "--task-kind",
                            task_kind,
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                        timeout=120,
                    )
                    payload = json.loads(proc.stdout)
                    expected = expected_scope(spec, query)
                    if variant == "natural" and query == "dependencies":
                        expected += expected_scope(spec, "tests")[1:]
                    metrics = evaluate_scope(payload, expected)
                    metrics["tokens"] = count_payload_tokens(payload, "o200k_base")
                    metrics["within_budget"] = metrics["tokens"] <= args.budget
                    metrics["source_required"] = args.source_mode == "always" or (
                        contract == "file" and args.source_mode == "auto"
                    )
                    if metrics["source_required"]:
                        metrics["complete"] &= metrics["source_evidence_recall"] == 1.0
                    results.append(
                        {
                            "repo": spec["name"],
                            "query": query,
                            "variant": variant,
                            "task": task,
                            "task_kind": task_kind,
                            "contract": contract,
                            "metrics": metrics,
                            "payload": payload,
                        }
                    )
            print(f"Measured {spec['name']}", flush=True)
    gates = {
        "both_contracts_complete": all(item["metrics"]["complete"] for item in results),
        "within_budget": all(item["metrics"]["within_budget"] for item in results),
        "omissions_reported": all(item["metrics"]["omissions_reported"] for item in results),
        "requested_bodies_present": all(
            not item["metrics"]["source_required"]
            or item["metrics"]["source_evidence_recall"] == 1.0
            for item in results
        ),
    }
    report = {
        "schema_version": "csegraph-context-scope-report-v1",
        "fixture_digest": hashlib.sha256(json.dumps(SPECS, sort_keys=True).encode()).hexdigest(),
        "additional_fixture_digest": hashlib.sha256(
            json.dumps(ADDITIONAL_SPECS, sort_keys=True).encode()
        ).hexdigest(),
        "budget": args.budget,
        "source_mode": args.source_mode,
        "gates": gates,
        "passed": all(gates.values()),
        "results": results,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"cases": len(results), "gates": gates, "report": str(output)}))
    return int(args.fail_on_gates and not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
