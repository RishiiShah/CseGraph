"""Rust calls resolve from how they were written, not from their bare name.

Each case comes from a false link measured against rust-analyzer's type-resolved truth
(`tools/benchmarks/semantic_lookup.py`): a repository function that shares a name with a
standard library member or an external type must not collect that library's callers.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.graph.queries import GraphQueryService
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService

LIB = """\
pub struct Pool { n: u32 }

impl Pool {
    pub fn new() -> Pool { Pool { n: 0 } }
    pub fn lock(&self) -> u32 { self.n }
    pub fn helper(&self) -> u32 { self.n }
    pub fn threads(&self) -> u32 { self.n }
    pub fn run(&self) -> u32 { self.helper() + Self::fresh() }
    fn fresh() -> u32 { 1 }
}

pub fn catch_unwind() {}
pub fn drop() {}
pub fn shout() {}

pub mod util {
    pub fn tidy() {}
}
"""

USER = """\
use std::panic;
use std::sync::Mutex;

fn uses_std(m: &Mutex<u8>, v: Vec<u8>) {
    let guard = m.lock();
    let fresh_vec = Vec::new();
    let r = panic::catch_unwind(|| ());
    drop(guard);
}

fn uses_repo(pool: &Pool) {
    pool.threads();
    shout();
    util::tidy();
    let _ = Pool::new();
}
"""


def _edges(tmp_path: Path) -> dict[str, set[str]]:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "lib.rs").write_text(LIB, encoding="utf-8")
    (repo / "src" / "user.rs").write_text(USER, encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT source, target, confidence_tier FROM edges WHERE relation = 'calls'"
        ).fetchall()
    finally:
        index.close()
    edges: dict[str, set[str]] = {}
    for row in rows:
        edges.setdefault(str(row["source"]).split("::")[-1], set()).add(
            str(row["target"]).split("::")[-1]
        )
    return edges


@pytest.fixture()
def edges(tmp_path: Path) -> dict[str, set[str]]:
    return _edges(tmp_path)


def test_self_and_self_type_calls_reach_the_enclosing_type(edges) -> None:
    assert {"Pool.helper", "Pool.fresh"} <= edges["Pool.run"]


def test_a_member_call_named_like_a_std_method_is_not_linked(edges) -> None:
    assert "Pool.lock" not in edges.get("uses_std", set())


def test_a_path_call_on_an_external_type_is_not_linked(edges) -> None:
    assert "Pool.new" not in edges.get("uses_std", set())


def test_a_std_module_path_call_is_not_linked_to_a_repo_function(edges) -> None:
    assert "catch_unwind" not in edges.get("uses_std", set())


def test_the_prelude_drop_is_not_linked(edges) -> None:
    assert "drop" not in edges.get("uses_std", set())


def test_a_unique_repo_method_is_still_linked_when_std_has_no_such_name(edges) -> None:
    assert "Pool.threads" in edges["uses_repo"]


def test_free_calls_and_module_path_calls_to_repo_functions_are_linked(edges) -> None:
    assert {"shout", "tidy"} <= edges["uses_repo"]


def test_a_path_call_on_a_repo_type_reaches_its_method(edges) -> None:
    assert "Pool.new" in edges["uses_repo"]


def test_lookup_prefers_the_exact_case_name(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.rs").write_text("pub fn batch() {}\n", encoding="utf-8")
    (repo / "b.rs").write_text("pub struct Batch;\n", encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    service = GraphQueryService(db_path)
    assert service.neighborhood("batch").target.endswith("function::batch")
    assert service.neighborhood("Batch").target.endswith("class::Batch")


def test_lookup_falls_back_to_a_case_insensitive_match(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.rs").write_text("pub fn batch() {}\n", encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    assert GraphQueryService(db_path).neighborhood("BATCH").target.endswith("function::batch")
