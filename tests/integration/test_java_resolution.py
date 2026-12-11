"""Java calls resolve from how they were written and from the receiver's declared type.

Each case is a false link measured against javac's type-resolved truth
(`tools/benchmarks/semantic_lookup.py --language java`): a repository method that shares a name
with a JDK method must not collect that JDK method's callers.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService

POOL = """\
package p;

public class Pool {
    public int size() { return 1; }
    public void add(String s) {}
    public int threads() { return 2; }
    public int run() { return helper() + this.fresh(); }
    int helper() { return 1; }
    int fresh() { return 2; }
    public static Pool make() { return new Pool(); }
}
"""

USER = """\
package p;

import java.util.List;

class User {
    private Pool pool = Pool.make();

    void usesJdk(List<String> names, StringBuilder sb) {
        names.add("x");
        sb.size();
        Math.max(1, 2);
    }

    void usesRepo(Pool p) {
        p.threads();
        pool.threads();
        new Pool().threads();
        Pool.make();
        unknownReceiver().threads();
    }
}
"""


@pytest.fixture()
def edges(tmp_path: Path) -> dict[str, set[str]]:
    repo = tmp_path / "repo" / "p"
    repo.mkdir(parents=True)
    (repo / "Pool.java").write_text(POOL, encoding="utf-8")
    (repo / "User.java").write_text(USER, encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(tmp_path / "repo")
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT source, target FROM edges WHERE relation = 'calls'"
        ).fetchall()
    finally:
        index.close()
    result: dict[str, set[str]] = {}
    for row in rows:
        result.setdefault(str(row["source"]).split("::")[-1], set()).add(
            str(row["target"]).split("::")[-1]
        )
    return result


def test_bare_and_this_calls_reach_the_enclosing_class(edges) -> None:
    assert {"Pool.helper", "Pool.fresh"} <= edges["Pool.run"]


def test_a_jdk_receiver_is_not_linked_to_a_repo_method_of_the_same_name(edges) -> None:
    jdk_calls = edges.get("User.usesJdk", set())
    assert "Pool.add" not in jdk_calls, "names.add is List.add"
    assert "Pool.size" not in jdk_calls, "sb.size is not Pool.size"


def test_a_static_call_on_an_external_type_is_not_linked(edges) -> None:
    assert "Pool.make" not in edges.get("User.usesJdk", set())


def test_a_receiver_with_a_written_type_reaches_that_types_method(edges) -> None:
    assert "Pool.threads" in edges["User.usesRepo"]
    assert "Pool.make" in edges["User.usesRepo"], "Pool.make() names the type"


def test_the_field_initializer_call_belongs_to_the_class(edges) -> None:
    assert "Pool.make" in edges["User"]
