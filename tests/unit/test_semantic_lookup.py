"""The semantic benchmark's own logic: LSIF conversion, sampling, and scoring."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tools.benchmarks.competitor_lookup import ground_truth
from tools.benchmarks.rust_semantic_truth import semantic_analysis
from tools.benchmarks.semantic_lookup import Target, sample, summarize

SOURCE = """\
pub fn helper() {}
pub fn caller() { helper(); let f = helper; }
"""


def _lsif(root: Path) -> list[dict]:
    """A minimal rust-analyzer-shaped LSIF: `helper` defined once, called once, used once."""
    uri = (root / "src" / "lib.rs").as_uri()
    other = (root / "src" / "other.rs").as_uri()
    second = SOURCE.split("\n")[1]
    call = second.index("helper()")
    value = second.index("= helper;") + 2

    def rng(identifier: int, line: int, start: int) -> dict:
        return {
            "id": identifier,
            "type": "vertex",
            "label": "range",
            "start": {"line": line, "character": start},
            "end": {"line": line, "character": start + len("helper")},
        }

    return [
        {"id": 1, "type": "vertex", "label": "document", "uri": uri},
        {"id": 2, "type": "vertex", "label": "document", "uri": other},
        rng(3, 0, SOURCE.index("helper")),
        rng(4, 1, call),
        rng(5, 1, value),
        {"id": 6, "type": "vertex", "label": "resultSet"},
        {"id": 7, "type": "vertex", "label": "referenceResult"},
        {"id": 8, "type": "edge", "label": "contains", "outV": 1, "inVs": [3, 4, 5]},
        {"id": 9, "type": "edge", "label": "textDocument/references", "outV": 6, "inV": 7},
        {
            "id": 10,
            "type": "edge",
            "label": "item",
            "outV": 7,
            "inVs": [3],
            "property": "definitions",
            "document": 1,
        },
        {
            "id": 11,
            "type": "edge",
            "label": "item",
            "outV": 7,
            "inVs": [4, 5],
            "property": "references",
            "document": 1,
        },
    ]


def test_lsif_conversion_counts_calls_and_not_value_uses(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "src" / "other.rs").write_text("", encoding="utf-8")
    lsif = tmp_path / "t.lsif"
    lsif.write_text("\n".join(json.dumps(r) for r in _lsif(tmp_path)), encoding="utf-8")
    definitions, analysed = semantic_analysis(lsif, tmp_path)
    assert [(d.name, d.path, d.line) for d in definitions] == [("helper", "src/lib.rs", 1)]
    assert definitions[0].callers == {"src/lib.rs"}
    assert definitions[0].call_sites == 1, "`let f = helper` is a reference, not a call"
    assert analysed == {"src/lib.rs", "src/other.rs"}


def _target(name: str, callers: set[str], name_callers: set[str]) -> Target:
    return Target(name, f"{name}.rs", 1, frozenset(callers), frozenset(name_callers))


def test_a_target_is_exposed_when_name_matching_would_add_a_caller() -> None:
    assert _target("lock", {"a.rs"}, {"a.rs", "b.rs"}).exposed
    assert not _target("run", {"a.rs"}, {"a.rs"}).exposed


def test_sample_takes_half_exposed_half_clean_evenly() -> None:
    targets = [_target(f"e{i}", {"a"}, {"a", "b"}) for i in range(40)] + [
        _target(f"c{i}", {"a"}, {"a"}) for i in range(40)
    ]
    chosen = sample(targets, 10)
    assert len(chosen) == 10
    assert sum(t.exposed for t in chosen) == 5
    assert len({t.name for t in chosen}) == 10


def test_summarize_counts_false_links_and_misses() -> None:
    rows = [
        {
            "definition_ok": True,
            "expected": 2,
            "found": 3,
            "true_positive": 2,
            "false_links": ["x"],
            "ambiguous": False,
            "unverifiable": [],
        },
        {
            "definition_ok": True,
            "expected": 0,
            "found": 1,
            "true_positive": 0,
            "false_links": ["y"],
            "ambiguous": False,
            "unverifiable": ["z"],
        },
        {
            "definition_ok": False,
            "expected": 5,
            "found": 0,
            "true_positive": 0,
            "false_links": [],
            "ambiguous": True,
            "unverifiable": [],
        },
    ]
    result = summarize(rows)
    assert result["definition_rate"] == pytest.approx(0.667, abs=0.001)
    assert result["micro_precision"] == pytest.approx(0.5)
    assert result["micro_recall"] == pytest.approx(1.0)
    assert result["targets_with_a_false_link"] == 2
    assert result["no_caller_targets_given_callers"] == 1
    assert result["ambiguous_answers"] == 1
    assert result["unverifiable_callers"] == 1


@pytest.mark.skipif(shutil.which("cargo") is None, reason="cargo is not installed")
def test_rust_name_truth_from_syn(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.rs").write_text(
        "struct Pool;\n"
        "impl Pool {\n"
        "    #[inline]\n"
        "    pub fn grow(&self) {}\n"
        "}\n"
        "fn helper() {}\n"
        "fn recursive(n: u32) { recursive(n); }\n"
        'fn run(p: &Pool) { p.grow(); helper(); println!("{}", helper()); }\n',
        encoding="utf-8",
    )
    (repo / "b.rs").write_text("fn other() { helper(); }\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    truth = ground_truth(repo, 50, "rust")
    by_name = {target.name: target for target in truth.targets}
    assert by_name["helper"].callers == ("a.rs", "b.rs")
    assert by_name["grow"].callers == ("a.rs",)
    assert by_name["grow"].start_line == 3, "the attribute line starts the definition"
    assert "recursive" not in by_name, "a call to the enclosing function's own name is ignored"


@pytest.mark.skipif(shutil.which("go") is None, reason="go is not installed")
def test_go_truth_separates_a_std_method_from_a_repo_method(tmp_path: Path) -> None:
    from tools.benchmarks.competitor_lookup import go_truth_data

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "go.mod").write_text("module example.com/fix\n\ngo 1.21\n", encoding="utf-8")
    (repo / "a.go").write_text(
        "package fix\n\n"
        'import "bytes"\n\n'
        "type Pool struct{}\n\n"
        "func (p *Pool) Write(b []byte) {}\n"
        "func (p *Pool) Grow() { p.Grow() }\n"
        "func Run(p *Pool) {\n"
        "\tvar buf bytes.Buffer\n"
        "\tbuf.Write(nil)\n"
        "\tp.Write(nil)\n"
        "\tp.Grow()\n"
        "}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    data = go_truth_data(repo)
    resolved = {(name, caller): count for _, _, name, caller, count in data["resolved"]}
    assert resolved[("Write", "a.go")] == 1, "buf.Write is bytes.Buffer.Write"
    assert resolved[("Grow", "a.go")] == 1, "the recursive call is not counted"
    assert data["calls"]["Write"] == ["a.go"], "the name-based truth cannot tell them apart"
    assert data["analysed"] == ["a.go"]


def test_evaluate_scores_any_tools_answers_and_sets_aside_unjudgeable_callers() -> None:
    from tools.benchmarks.competitor_lookup import Answer
    from tools.benchmarks.semantic_lookup import evaluate

    targets = [
        Target("run", "a.rs", 1, frozenset({"b.rs"}), frozenset({"b.rs"}), frozenset({"c.rs"})),
        Target("lock", "a.rs", 5, frozenset(), frozenset({"d.rs"})),
    ]
    answers = {
        "run": Answer("a.rs", 1, {"b.rs", "c.rs", "z.rs"}),
        "lock": Answer("a.rs", 5, {"d.rs"}),
    }
    rows = {
        row["name"]: row
        for row in evaluate(answers, targets, analysed={"a.rs", "b.rs", "c.rs", "d.rs"})
    }
    assert rows["run"]["true_positive"] == 1
    assert rows["run"]["unverifiable"] == ["c.rs", "z.rs"], (
        "an unresolved call and an unanalysed file"
    )
    assert rows["run"]["false_links"] == []
    assert rows["lock"]["false_links"] == ["d.rs"], "a name match the type checker rejects"
    missing = evaluate({}, targets[:1])
    assert missing[0]["definition_ok"] is False, "a tool with no answer finds nothing"
