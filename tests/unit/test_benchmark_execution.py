from __future__ import annotations

import sys
from dataclasses import replace

from tools.benchmarks.execution import execute_benchmark_task
from tools.benchmarks.models import AdaptiveBenchmarkTask


def test_agent_execution_requires_correctness_checks_and_a_patch(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    command = (sys.executable, "-c", "pass")
    task = AdaptiveBenchmarkTask(
        id="test",
        repo="fixture",
        commit="0" * 40,
        category="debug",
        task="Fix value",
        execution_mode="agent",
        agent_command=command,
    )
    assert execute_benchmark_task(task, tmp_path).status == "invalid_task"
    task = replace(task, test_command=command, hidden_checks=(command,))
    assert execute_benchmark_task(task, tmp_path).status == "failed"


def test_agent_execution_detects_edits_to_existing_files_and_isolates_each_run(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    task = AdaptiveBenchmarkTask(
        id="test",
        repo="fixture",
        commit="0" * 40,
        category="debug",
        task="Fix value",
        execution_mode="agent",
        permitted_files=("app.py",),
        agent_command=(
            sys.executable,
            "-c",
            "from pathlib import Path; p=Path('app.py'); assert p.read_text()=='VALUE = 1\\n'; p.write_text('VALUE = 2\\n')",
        ),
        test_command=(
            sys.executable,
            "-c",
            "from pathlib import Path; assert Path('app.py').read_text()=='VALUE = 2\\n'",
        ),
        hidden_checks=((sys.executable, "-c", "pass"),),
    )
    for _ in range(2):
        result = execute_benchmark_task(task, tmp_path)
        assert result.status == "passed"
        assert result.changed_files == ("app.py",)
        assert (tmp_path / "app.py").read_text() == "VALUE = 1\n"
    task = replace(task, permitted_files=())
    result = execute_benchmark_task(task, tmp_path)
    assert result.status == "failed"
    assert not result.permitted_files_ok
