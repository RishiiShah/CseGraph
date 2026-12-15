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


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Pool.run", {"Pool.helper", "Pool.fresh"}),
        ("uses_repo", {"Pool.threads"}),
        ("uses_repo", {"shout", "tidy"}),
        ("uses_repo", {"Pool.new"}),
    ],
    ids=[
        "self-and-Self-calls",
        "unique-repo-method",
        "free-and-module-path-calls",
        "repo-type-path",
    ],
)
def test_calls_are_linked(edges, source, expected) -> None:
    assert expected <= edges[source]


@pytest.mark.parametrize(
    "forbidden",
    ["Pool.lock", "Pool.new", "catch_unwind", "drop"],
    ids=["std-method-name", "external-type-path", "std-module-path", "prelude-drop"],
)
def test_std_and_external_calls_are_not_linked_to_repo_symbols(edges, forbidden) -> None:
    assert forbidden not in edges.get("uses_std", set())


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
