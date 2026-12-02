from copy import deepcopy

from tools.benchmarks.scope_metrics import evaluate_scope

EXPECTED = [{"symbol": "focus", "role": "target", "path": "core.py", "lines": [1, 2]}]


def test_file_source_beyond_required_range_is_penalized():
    payload = {
        "status": "ready",
        "target": {"name": "focus", "path": "core.py", "lines": [1, 2]},
        "files": [
            {"path": "core.py", "code": "def focus():\n    pass\n\ndef noise():\n    pass\n"}
        ],
    }
    result = evaluate_scope(payload, EXPECTED)
    assert result["entity_precision"] == 1.0
    assert result["unnecessary_source_lines"] == 3
    assert result["source_span_precision"] == 2 / 5
    assert not result["complete"]


def test_compacted_signature_is_not_counted_as_complete_body():
    payload = {"status": "ready", "slices": [{**EXPECTED[0], "code": "def focus():\n"}]}
    result = evaluate_scope(payload, EXPECTED)
    assert result["evidence_recall"] == 1.0
    assert result["source_evidence_recall"] == 0.0


def test_missing_evidence_must_have_nonready_status_and_omissions():
    payload = {"status": "ready", "slices": []}
    assert not evaluate_scope(payload, EXPECTED)["omissions_reported"]
    payload.update(status="partial", missing=[{"kind": "slice_limit", "omitted": 1}])
    assert evaluate_scope(payload, EXPECTED)["omissions_reported"]
    assert not evaluate_scope(payload, EXPECTED)["complete"]


def test_duplicate_target_body_is_counted_once_for_coverage_but_fails_minimality():
    target = {
        "name": "focus",
        "path": "core.py",
        "lines": [1, 2],
        "code": "def focus():\n    pass\n",
    }
    payload = {"status": "ready", "target": target, "files": []}
    assert evaluate_scope(payload, EXPECTED)["complete"]
    duplicated = deepcopy(payload)
    duplicated["files"] = [{"path": "core.py", "ranges": [[1, 2]], "code": target["code"]}]
    result = evaluate_scope(duplicated, EXPECTED)
    assert result["duplicate_source_lines"] == 2
    assert not result["complete"]
