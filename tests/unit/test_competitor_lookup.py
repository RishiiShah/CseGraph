from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import tiktoken

from tools.benchmarks.competitor_lookup import (
    Answer,
    CseGraph,
    Runner,
    Target,
    classify_ambiguity,
    ground_truth,
    main,
    parse_graphify_explain,
    percentile,
    same_answer,
    score,
)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "core.py").write_text(
        "class Runner:\n"
        "    def isolated_filesystem(self):\n"
        "        return 1\n"
        "\n"
        "def render_page(x):\n"
        "    return x\n"
        "\n"
        "def unused_helper():\n"
        "    return 2\n"
        "\n"
        "def update(x):\n"
        "    return x\n"
        "\n"
        "def shared_name():\n"
        "    return 3\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "other.py").write_text(
        "def shared_name():\n    return 4\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "use.py").write_text(
        "from pkg.core import Runner, render_page, shared_name\n"
        "\n"
        "def work():\n"
        "    Runner().isolated_filesystem()\n"
        "    shared_name()\n"
        "    return render_page(1)\n",
        encoding="utf-8",
    )
    (repo / "untracked.py").write_text("def render_page():\n    pass\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "pkg"], cwd=repo, check=True)
    return repo


def test_ground_truth_uses_tracked_unique_called_functions(tmp_path: Path) -> None:
    truth = ground_truth(_repo(tmp_path), per_repo=10)
    assert truth.files == 3
    by_name = {target.name: target for target in truth.targets}
    assert set(by_name) == {"isolated_filesystem", "render_page"}
    assert by_name["isolated_filesystem"].qualified == "Runner.isolated_filesystem"
    assert by_name["render_page"].callers == ("pkg/use.py",)
    assert by_name["render_page"].line == 5


def test_ground_truth_lists_names_defined_more_than_once(tmp_path: Path) -> None:
    truth = ground_truth(_repo(tmp_path), per_repo=10)
    assert truth.ambiguous == ("shared_name",)


def test_ground_truth_caps_targets_per_repo(tmp_path: Path) -> None:
    truth = ground_truth(_repo(tmp_path), per_repo=1)
    assert len(truth.targets) == 1


def test_score_counts_definition_recall_and_precision() -> None:
    target = Target("f", "f", "a.py", 10, ("b.py", "c.py"))
    result = score(
        target,
        Answer("a.py", 11, {"b.py", "d.py"}, raw="x"),
        tiktoken.get_encoding("o200k_base"),
    )
    assert result["definition_ok"] is True
    assert result["recall"] == 0.5
    assert result["precision"] == 0.5


def test_parse_graphify_explain_reads_source_and_callers() -> None:
    text = (
        "Node: get_auth_from_url()\n"
        "  Source:    src/requests/utils.py L1070\n"
        "Connections (3):\n"
        "  <-- sessions.py [imports] [EXTRACTED] src/requests/sessions.py:L48\n"
        "  <-- .prepare_auth() [calls] [EXTRACTED] src/requests/models.py:L679\n"
        "  <-- test_x() [calls] [EXTRACTED] tests/test_utils.py:L473\n"
    )
    answer = parse_graphify_explain(text)
    assert (answer.path, answer.line) == ("src/requests/utils.py", 1070)
    assert answer.callers == {"src/requests/models.py", "tests/test_utils.py"}


def test_classify_ambiguity_separates_reported_silent_and_missing() -> None:
    assert classify_ambiguity(Answer(None, None, ambiguous=True)) == "reported"
    assert classify_ambiguity(Answer(None, None, definitions=3)) == "reported"
    assert classify_ambiguity(Answer("a.py", 4)) == "silent"
    assert classify_ambiguity(Answer(None, None)) == "missing"


def test_same_answer_compares_definition_and_callers_not_raw_text() -> None:
    a = Answer("a.py", 3, {"b.py", "c.py"}, raw="one", seconds=0.1)
    b = Answer("a.py", 3, {"c.py", "b.py"}, raw="two", seconds=9.0)
    assert same_answer(a, b)
    assert not same_answer(a, Answer("a.py", 3, {"b.py"}))
    assert not same_answer(a, Answer("a.py", 4, {"b.py", "c.py"}))


def test_percentile_interpolates_and_handles_edges() -> None:
    values = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert percentile(values, 50) == 3.0
    assert percentile(values, 0) == 1.0
    assert percentile(values, 100) == 5.0
    assert percentile(values, 95) == pytest.approx(4.8)
    assert percentile([7.0], 99) == 7.0
    assert percentile([], 50) == 0.0


def test_main_rejects_repositories_outside_sandbox(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="sandbox"):
        main(["--repos", "csegraph", "--output", str(tmp_path / "out.json")])


def _typescript_path() -> str | None:
    node = shutil.which("node")
    if not node:
        return None
    probe = subprocess.run(
        [node, "-e", "require('typescript')"], capture_output=True, text=True, check=False
    )
    return "" if probe.returncode == 0 else None


@pytest.mark.skipif(_typescript_path() is None, reason="node with typescript is not installed")
def test_javascript_ground_truth_finds_functions_methods_and_callers(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "lib.ts").write_text(
        "export function renderWidget(x: number): number { return x; }\n"
        "export class Store {\n"
        "  loadRecords(): number[] { return []; }\n"
        "}\n"
        "export const buildIndex = () => 1;\n"
        "function duplicated() {}\n",
        encoding="utf-8",
    )
    (repo / "src" / "other.js").write_text("function duplicated() {}\n", encoding="utf-8")
    (repo / "src" / "use.ts").write_text(
        "import { renderWidget, Store, buildIndex } from './lib';\n"
        "export function work() {\n"
        "  const store = new Store();\n"
        "  store.loadRecords();\n"
        "  buildIndex();\n"
        "  duplicated();\n"
        "  return renderWidget(1);\n"
        "}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "src"], cwd=repo, check=True)
    truth = ground_truth(repo, per_repo=10, language="js")
    by_name = {target.name: target for target in truth.targets}
    assert set(by_name) >= {"renderWidget", "loadRecords", "buildIndex"}
    assert by_name["renderWidget"].callers == ("src/use.ts",)
    assert by_name["loadRecords"].qualified == "Store.loadRecords"
    assert "duplicated" in truth.ambiguous


@pytest.mark.skipif(_typescript_path() is None, reason="node with typescript is not installed")
def test_javascript_ground_truth_survives_names_on_object_prototype(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "proto.js").write_text(
        "function safeHelper() { return 1; }\n"
        "function main(obj) {\n"
        "  obj.constructor();\n"
        "  obj.toString();\n"
        "  obj.hasOwnProperty('x');\n"
        "  obj.__proto__();\n"
        "  return safeHelper();\n"
        "}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "proto.js"], cwd=repo, check=True)
    truth = ground_truth(repo, per_repo=10, language="js")
    assert [target.name for target in truth.targets] == ["safeHelper"]


def _fake_csegraph(tmp_path: Path, stdout: str, stderr: str, code: int) -> str:
    script = tmp_path / "fake_csegraph"
    script.write_text(
        f"#!/bin/sh\nprintf '%s' '{stdout}'\nprintf '%s' '{stderr}' >&2\nexit {code}\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return str(script)


def _csegraph_answer(tmp_path: Path, stdout: str, stderr: str, code: int) -> Answer:
    import os

    runner = Runner({"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
    tool = CseGraph(_fake_csegraph(tmp_path, stdout, stderr, code), runner)
    return tool.query(tmp_path, "head")


def test_csegraph_adapter_reads_ambiguity_from_stderr(tmp_path: Path) -> None:
    error = '{"error": "Node head is ambiguous: 2+ symbols match (a.py:1, b.py:2)."}'
    answer = _csegraph_answer(tmp_path, "", error, 1)
    assert answer.ambiguous is True
    assert classify_ambiguity(answer) == "reported"


def test_csegraph_adapter_reads_ambiguity_from_stdout_too(tmp_path: Path) -> None:
    error = '{"error": "Node head is ambiguous: 2+ symbols match"}'
    assert _csegraph_answer(tmp_path, error, "", 0).ambiguous is True


def test_csegraph_adapter_does_not_call_other_errors_ambiguous(tmp_path: Path) -> None:
    error = '{"error": "Node head did not match any indexed file or symbol."}'
    answer = _csegraph_answer(tmp_path, "", error, 1)
    assert answer.ambiguous is False
    assert classify_ambiguity(answer) == "missing"


def test_runner_kills_a_process_that_exceeds_the_memory_cap(tmp_path: Path) -> None:
    import os
    import sys
    import time

    runner = Runner({"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, memory_cap_mb=150)
    code = "import time; data = bytearray(600 * 1024 * 1024); time.sleep(60)"
    started = time.perf_counter()
    rc, _, err, seconds, _ = runner.run([sys.executable, "-c", code], tmp_path, timeout=60)
    assert rc == 137
    assert "memory cap" in err
    assert time.perf_counter() - started < 30


def test_runner_lets_a_process_under_the_cap_finish(tmp_path: Path) -> None:
    import os
    import sys

    runner = Runner({"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, memory_cap_mb=2000)
    rc, out, _, _, _ = runner.run([sys.executable, "-c", "print('ok')"], tmp_path, timeout=60)
    assert (rc, out.strip()) == (0, "ok")


def test_ground_truth_records_the_decorator_start_of_a_definition(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "m.py").write_text(
        "def decorate(**kw):\n"
        "    return lambda f: f\n"
        "\n"
        "\n"
        "@decorate(\n"
        "    first=1,\n"
        "    second=2,\n"
        "    third=3,\n"
        ")\n"
        "def decorated_target(x):\n"
        "    return x\n"
        "\n"
        "\n"
        "def caller():\n"
        "    return decorated_target(1)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "m.py"], cwd=repo, check=True)
    target = next(t for t in ground_truth(repo, 10).targets if t.name == "decorated_target")
    assert (target.start_line, target.line) == (5, 10)


def _decorated_target() -> Target:
    return Target("decorated_target", "decorated_target", "m.py", 10, ("u.py",), start_line=5)


def test_score_accepts_a_definition_reported_at_the_decorator(tmp_path: Path) -> None:
    encoding = tiktoken.get_encoding("o200k_base")
    for line in (5, 10):
        result = score(_decorated_target(), Answer("m.py", line, {"u.py"}, raw=""), encoding)
        assert result["definition_ok"] is True, line


def test_score_still_rejects_a_line_outside_the_definition(tmp_path: Path) -> None:
    encoding = tiktoken.get_encoding("o200k_base")
    for line in (1, 20, None):
        result = score(_decorated_target(), Answer("m.py", line, {"u.py"}, raw=""), encoding)
        assert result["definition_ok"] is False, line
    wrong_path = score(_decorated_target(), Answer("other.py", 10, {"u.py"}), encoding)
    assert wrong_path["definition_ok"] is False


@pytest.mark.skipif(_typescript_path() is None, reason="node with typescript is not installed")
def test_javascript_ground_truth_skips_every_declaration_file(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "real.js").write_text(
        "function realFunctionName() { return 1; }\nfunction caller() { return realFunctionName(); }\n",
        encoding="utf-8",
    )
    for name in ("types.d.ts", "types.d.cts", "types.d.mts"):
        (repo / name).write_text(
            f"declare function declaredOnly_{name[:-3].replace('.', '_')}(): void;\n",
            encoding="utf-8",
        )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    truth = ground_truth(repo, per_repo=10, language="js")
    assert truth.files == 1
    assert [target.name for target in truth.targets] == ["realFunctionName"]


def test_runner_peak_memory_counts_every_process_in_the_group(tmp_path: Path) -> None:
    """`time` reports only the largest process; a tool with worker processes uses the sum."""
    import os
    import re
    import sys

    script = tmp_path / "workers.py"
    script.write_text(
        "import multiprocessing as m, time\n"
        "def work(_):\n"
        "    block = bytearray(60 * 2**20)\n"
        "    time.sleep(1.5)\n"
        "    return len(block)\n"
        "if __name__ == '__main__':\n"
        "    with m.Pool(3) as pool:\n"
        "        print(sum(pool.map(work, range(3))))\n",
        encoding="utf-8",
    )
    runner = Runner({"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path)})
    code, _, err, _, peak = runner.run([sys.executable, str(script)], tmp_path, 60)
    assert code == 0
    single = re.search(r"(\d+)\s+maximum resident", err)
    if single:  # macOS `time -l`
        assert peak > 2 * int(single.group(1))
    assert peak >= 3 * 60 * 2**20
