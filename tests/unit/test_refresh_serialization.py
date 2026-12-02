from __future__ import annotations

from copy import deepcopy

import pytest

from csegraph._core.core.models import ContextResponse, ContextSlice, ContextStatus, RefreshResult
from csegraph._core.core.serializer import to_dict
from csegraph._core.retrieval.token_budget import count_payload_tokens


@pytest.mark.parametrize("budget", [256, 512, 1600])
def test_refresh_serialization_bounds_entire_response_without_changing_result(budget):
    paths = [f"package/module_{i}.py" for i in range(2000)]
    result = RefreshResult(
        files_indexed=2000,
        symbols_indexed=4000,
        edges_indexed=6000,
        changed_files=paths,
        impacted_files=paths,
        changed_symbols=[f"symbol::{path}::function::run" for path in paths],
        unchanged_files=["unchanged.py"] * 2000,
        parse_errors={"bad.py": "large parse error " * 2000},
        warnings=["warning " * 2000],
        timings_ms={"parse": 1.25},
        token_budget=budget,
        context=ContextResponse(
            schema_version="csegraph-context-v5",
            status=ContextStatus.READY,
            slices=[
                ContextSlice(
                    path="app.py",
                    lines=[1, 2],
                    symbol="run",
                    role="changed",
                    code="def run():\n    return 1\n",
                )
            ],
        ),
    )
    original = deepcopy(result)

    payload = to_dict(result)

    assert count_payload_tokens(payload, "o200k_base") <= budget
    assert payload["files_indexed"] == 2000
    assert payload["symbols_indexed"] == 4000
    assert payload["edges_indexed"] == 6000
    assert payload["context"]["slices"][0]["code"] == "def run():\n    return 1\n"
    for field in ("changed_files", "impacted_files", "changed_symbols", "unchanged_files"):
        assert len(payload.get(field, [])) + payload["omitted"].get(field, 0) == 2000
    assert len(payload.get("parse_errors", {})) + payload["omitted"].get("parse_errors", 0) == 1
    assert "token_budget" not in payload
    assert result == original


def test_refresh_serialization_reports_source_that_cannot_fit():
    result = RefreshResult(
        files_indexed=1,
        symbols_indexed=1,
        edges_indexed=0,
        token_budget=256,
        context=ContextResponse(
            schema_version="csegraph-context-v5",
            status=ContextStatus.READY,
            slices=[
                ContextSlice(
                    path="app.py",
                    lines=[1, 2000],
                    symbol="large",
                    role="changed",
                    code="source " * 10000,
                )
            ],
        ),
    )

    payload = to_dict(result)

    assert count_payload_tokens(payload, "o200k_base") <= 256
    assert payload["context"]["status"] == "insufficient"
    assert payload["context"]["slices"] == []
    assert payload["omitted"]["context.slices"] == 1
    assert len(result.context.slices) == 1


@pytest.mark.parametrize("budget", [256, 512, 800])
@pytest.mark.parametrize("removed_form", ["code", "outline", "reference"])
def test_refresh_file_context_metadata_tracks_trimmed_entries(budget, removed_form):
    files = []
    references = []
    if removed_form == "reference":
        references = ["small.py changed 0", "large.py " + "reference " * budget]
    else:
        large_entry = {"path": "large.py", "form": removed_form}
        if removed_form == "code":
            large_entry["code"] = "source " * budget
        else:
            large_entry["outline"] = [
                {
                    "kind": "function",
                    "name": "large",
                    "lines": [1, 2],
                    "signature": "source " * budget,
                }
            ]
        files = [
            {"path": "small.py", "form": "outline", "outline": []},
            large_entry,
        ]
    file_context = {
        "schema_version": "csegraph-context-v6",
        "status": "ready",
        "files": files,
        "references": references,
        "forms": {
            "code": sum(item["form"] == "code" for item in files),
            "outline": sum(item["form"] == "outline" for item in files),
            "reference": len(references),
        },
        "tokens": count_payload_tokens({"files": files, "references": references}, "o200k_base"),
    }
    result = RefreshResult(
        files_indexed=1,
        symbols_indexed=1,
        edges_indexed=0,
        token_budget=budget,
        file_context=file_context,
    )
    original = deepcopy(result)

    payload = to_dict(result)

    assert count_payload_tokens(payload, "o200k_base") <= budget
    context = payload["file_context"]
    assert context["status"] == "partial"
    assert context["forms"] == {
        "code": sum(item["form"] == "code" for item in context["files"]),
        "outline": sum(item["form"] == "outline" for item in context["files"]),
        "reference": len(context["references"]),
    }
    assert context["tokens"] == count_payload_tokens(
        {"files": context["files"], "references": context["references"]}, "o200k_base"
    )
    for key in ("files", "references"):
        assert len(context[key]) + payload["omitted"].get(f"file_context.{key}", 0) == len(
            file_context[key]
        )
    assert result == original


def test_refresh_serialization_keeps_compact_impacted_files_ahead_of_extra_slices():
    result = RefreshResult(
        files_indexed=1,
        symbols_indexed=4,
        edges_indexed=3,
        changed_files=["app.py"],
        impacted_files=["app.py", "caller_a.py", "caller_b.py"],
        token_budget=256,
        context=ContextResponse(
            schema_version="csegraph-context-v5",
            status=ContextStatus.READY,
            slices=[
                ContextSlice(
                    path="app.py",
                    lines=[1, 2],
                    symbol="primary",
                    role="changed",
                    code="def primary():\n    return 1\n",
                ),
                ContextSlice(
                    path="app.py",
                    lines=[10, 400],
                    symbol="extra_oversized",
                    role="changed",
                    code="def extra_oversized():\n" + "    x = 1\n" * 120,
                ),
            ],
        ),
    )

    payload = to_dict(result)

    assert count_payload_tokens(payload, "o200k_base") <= 256
    assert payload["impacted_files"] == ["app.py", "caller_a.py", "caller_b.py"]
    assert payload["context"]["slices"][0]["symbol"] == "primary"
    assert payload["omitted"]["context.slices"] == 1
