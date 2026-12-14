"""When `graph` is cut at its edge limit, the queried node's own edges are kept first.

The neighbourhood query keeps at most 200 edges among the nodes it collects, and those nodes'
edges to each other used to compete with the target's own: on cobra, `AddCommand` lost callers
that were in the index because edges between its neighbours sorted ahead of them.
"""

from __future__ import annotations

from pathlib import Path

from csegraph._core.graph import queries
from csegraph._core.graph.queries import GraphQueryService
from csegraph._core.index.services import IndexService


def test_the_targets_callers_survive_the_edge_limit(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    # 8 callers of `target`, and each caller also calls every other caller (56 edges between
    # neighbours). Caller names sort before the target so their edges come first by name.
    callers = [f"aaa_{n}" for n in range(8)]
    lines = ["def target():\n    return 1\n"]
    for name in callers:
        others = "".join(f"    {other}()\n" for other in callers if other != name)
        lines.append(f"def {name}():\n    target()\n{others}")
    (repo / "m.py").write_text("\n".join(lines), encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    monkeypatch.setattr(queries, "_MAX_GRAPH_EDGES", 10)
    result = GraphQueryService(db_path).neighborhood("target")
    callers_found = {
        edge.source.split("::")[-1]
        for edge in result.edges
        if edge.target == result.target and edge.relation == "calls"
    }
    assert result.truncated
    assert callers_found == set(callers)
