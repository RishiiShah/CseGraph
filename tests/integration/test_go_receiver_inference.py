"""Go receivers whose type the source states indirectly still reach the right method.

Measured against go/types on six repositories, these forms were most of the Go callers
CseGraph missed and codegraph found: `x := NewT()` (33%), a package-level `var` (16% in the same
file), and `x := v.(*T)` (11%). Each is resolved from what the source writes, never by guessing
from the bare method name, so a method named like a standard library method (`Close`, `Get`) is
still linked only when the type says so.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService

FILES = {
    "go.mod": "module example.com/fix\n\ngo 1.21\n",
    "sub/sub.go": (
        "package sub\n\n"
        "type Thing struct{}\n\n"
        "func (t *Thing) Close() error { return nil }\n\n"
        "func NewThing() *Thing { return &Thing{} }\n"
    ),
    "pool.go": (
        "package fix\n\n"
        "type Pool struct{}\n\n"
        "func (p *Pool) Get() int { return 1 }\n\n"
        "func NewPool() *Pool { return &Pool{} }\n\n"
        "func NewPair() (*Pool, error) { return &Pool{}, nil }\n"
    ),
    "use.go": (
        "package fix\n\n"
        "import (\n"
        '\t"bytes"\n'
        '\t"example.com/fix/sub"\n'
        ")\n\n"
        "var shared = NewPool()\n\n"
        "type Holder struct { pool *Pool }\n\n"
        "func FromConstructor() int { p := NewPool(); return p.Get() }\n\n"
        "func FromPair() int { p, _ := NewPair(); return p.Get() }\n\n"
        "func FromOtherPackage() error { t := sub.NewThing(); return t.Close() }\n\n"
        "func FromAssertion(v interface{}) int { p := v.(*Pool); return p.Get() }\n\n"
        "func FromCommaOk(v interface{}) error { t, _ := v.(*sub.Thing); return t.Close() }\n\n"
        "func FromPackageVar() int { return shared.Get() }\n\n"
        "func FromVarInit() int { var p = NewPool(); return p.Get() }\n\n"
        "func FromChainedCall() int { return NewPool().Get() }\n\n"
        "func FromOtherPkgChain() error { return sub.NewThing().Close() }\n\n"
        "func FromNewBuiltin() int { p := new(Pool); return p.Get() }\n\n"
        "func FromFieldAccess(h *Holder) int { return h.pool.Get() }\n\n"
        "func StdBuffer() int { var b bytes.Buffer; return b.Len() }\n\n"
        "func StdReader(v interface{}) error { r := v.(interface{ Close() error }); return r.Close() }\n"
    ),
}


@pytest.fixture()
def calls(tmp_path: Path) -> dict[str, set[str]]:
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
        result.setdefault(str(row["source"]).split("::")[-1], set()).add(
            str(row["target"]).split("::")[-1]
        )
    return result


@pytest.mark.parametrize(
    ("caller", "method"),
    [
        ("FromConstructor", "Pool.Get"),
        ("FromPair", "Pool.Get"),
        ("FromOtherPackage", "Thing.Close"),
        ("FromAssertion", "Pool.Get"),
        ("FromCommaOk", "Thing.Close"),
        ("FromPackageVar", "Pool.Get"),
        ("FromVarInit", "Pool.Get"),
        ("FromChainedCall", "Pool.Get"),
        ("FromOtherPkgChain", "Thing.Close"),
        ("FromNewBuiltin", "Pool.Get"),
        ("FromFieldAccess", "Pool.Get"),
    ],
)
def test_receiver_type_from_the_source_reaches_the_method(calls, caller: str, method: str) -> None:
    assert method in calls.get(caller, set())


def test_a_std_receiver_is_still_not_linked(calls) -> None:
    assert "Thing.Close" not in calls.get("StdReader", set()), "an interface assertion is not Thing"
    assert not calls.get("StdBuffer"), "bytes.Buffer is external"


def test_a_refresh_of_the_caller_alone_resolves_the_same_way(tmp_path: Path) -> None:
    """The constructor's file is not re-parsed; its result type comes from the stored index."""
    from csegraph._core.index.services import RefreshService

    repo = tmp_path / "repo"
    for name, text in FILES.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)

    def edges() -> set[tuple[str, str]]:
        index = ProjectIndex(db_path)
        try:
            rows = index.conn.execute(
                "SELECT source, target FROM edges WHERE relation = 'calls'"
            ).fetchall()
        finally:
            index.close()
        return {(str(row["source"]), str(row["target"])) for row in rows}

    before = edges()
    use = repo / "use.go"
    use.write_text(use.read_text(encoding="utf-8") + "\n// touched\n", encoding="utf-8")
    RefreshService(db_path).refresh(changed_paths=[use])
    assert edges() == before
    assert (
        "symbol::use.go::function::FromConstructor",
        "symbol::pool.go::method::Pool.Get",
    ) in before
