"""Go calls resolve from how they were written and from the receiver's written type.

Each case is a false link measured against go/types
(`tools/benchmarks/semantic_lookup.py --language go`): a repository method that shares a name
with a standard library method must not collect that method's callers.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService

FILES = {
    "go.mod": "module example.com/fix\n\ngo 1.21\n",
    "pool.go": """\
package fix

type Pool struct{ n int }

func (p *Pool) Write(b []byte) (int, error) { return len(b), nil }
func (p *Pool) Grow()                       { p.helper(); helperFn() }
func (p *Pool) helper()                     {}
func (p *Pool) Threads() int                { return 1 }

func helperFn() {}
""",
    "sub/sub.go": """\
package sub

func Do() {}
""",
    "other/other.go": """\
package other

func Do() {}
""",
    "user.go": """\
package fix

import (
	"bytes"
	"example.com/fix/sub"
	"fmt"
)

type Holder struct{ pool *Pool }

func (h *Holder) UsesStd() {
	var buf bytes.Buffer
	buf.Write(nil)
	fmt.Println("x")
}

func (h *Holder) UsesRepo(p *Pool) {
	p.Write(nil)
	h.pool.Threads()
	sub.Do()
	helperFn()
	unknown().Threads()
}
""",
}


@pytest.fixture()
def edges(tmp_path: Path) -> dict[str, set[str]]:
    repo = tmp_path / "repo"
    for name, text in FILES.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT source, target FROM edges WHERE relation = 'calls'"
        ).fetchall()
    finally:
        index.close()
    result: dict[str, set[str]] = {}
    for row in rows:
        result.setdefault(str(row["source"]), set()).add(str(row["target"]))
    return result


def _calls(edges: dict[str, set[str]], source: str) -> set[str]:
    matches = [targets for key, targets in edges.items() if key.endswith(source)]
    return {t.split("::")[-1] for targets in matches for t in targets}


def test_receiver_variable_and_package_calls_reach_the_same_package(edges) -> None:
    assert {"Pool.helper", "helperFn"} <= _calls(edges, "Pool.Grow")


def test_a_std_receiver_is_not_linked_to_a_repo_method_of_the_same_name(edges) -> None:
    std_calls = _calls(edges, "Holder.UsesStd")
    assert "Pool.Write" not in std_calls, "buf.Write is bytes.Buffer.Write"
    assert not std_calls, "fmt.Println is external"


def test_a_receiver_with_a_written_type_reaches_that_types_method(edges) -> None:
    assert {"Pool.Write", "Pool.Threads"} <= _calls(edges, "Holder.UsesRepo")


def test_a_package_qualified_call_reaches_the_imported_package_only(edges) -> None:
    targets = {t for key, ts in edges.items() if key.endswith("Holder.UsesRepo") for t in ts}
    assert any("sub/sub.go" in t for t in targets)
    assert not any("other/other.go" in t for t in targets)


def test_a_bare_call_reaches_a_function_in_the_same_package(edges) -> None:
    assert "helperFn" in _calls(edges, "Holder.UsesRepo")
