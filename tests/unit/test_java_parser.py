"""Java files are parsed into classes, methods, constructors, and call references."""

from __future__ import annotations

from pathlib import Path

from csegraph._core.languages.registry import registry

SOURCE = """\
package p;

public class C {
    private int n = compute();
    static { boot(); }

    public C() { this(1); init(); }
    C(int x) { super(); init(); }

    public void add(String s) { helper(s); }
    public void add(int i) { this.helper("i"); }
    void helper(String s) {}
    void init() {}
    static int compute() { return 1; }
    static void boot() {}

    enum Mode {
        A { int weight() { return 1; } }, B;
        int weight() { return ordinal(); }
    }

    class Inner {
        void go() { helper("x"); C.compute(); Math.max(1, 2); }
    }

    static class Nested { void run() { new Object() { void anon() { boot(); } }; } }

    interface Shape { double area(); default String d() { return "d"; } }

    record Pt(int x) { int twice() { return x * 2; } }
}
"""

RECEIVERS = """\
class Foo { void ask() {} }
class Bar {
    private Foo field;
    void run(Foo param, java.util.List<String> names) {
        Foo local = new Foo();
        var inferred = new Foo();
        param.ask(); local.ask(); inferred.ask(); field.ask(); this.field.ask();
        names.add("x"); new Foo().ask(); ((Foo) other()).ask();
        for (Foo each : list()) { each.ask(); }
        unknown().ask(); Math.max(1, 2); this.self(); free();
    }
}
"""


def _parse(tmp_path: Path, text: str, name: str = "C.java"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return registry.for_extension(".java").parse(path, tmp_path)


def _by_name(parsed) -> dict[str, list[object]]:
    grouped: dict[str, list[object]] = {}
    for symbol in parsed.symbols:
        grouped.setdefault(symbol.name, []).append(symbol)
    return grouped


def test_classes_methods_constructors_and_nested_types(tmp_path: Path) -> None:
    symbols = _by_name(_parse(tmp_path, SOURCE))
    for name in ("C", "Mode", "Inner", "Nested", "Shape", "Pt"):
        assert symbols[name][0].kind == "class"
    for name in ("C.helper", "Mode.weight", "Inner.go", "Nested.run", "Pt.twice"):
        assert symbols[name][0].kind == "method"
    assert "Shape.area" in symbols, "an abstract interface method is a declaration"
    assert "anon" in symbols, "a method of an anonymous class is a symbol"


def test_overloads_and_constructors_are_separate_symbols(tmp_path: Path) -> None:
    parsed = _parse(tmp_path, SOURCE)
    symbols = _by_name(parsed)
    assert len(symbols["C.add"]) == 2
    assert len(symbols["C.<init>"]) == 2
    assert len({symbol.node_id for symbol in parsed.symbols}) == len(parsed.symbols)


def test_enum_constant_bodies_are_indexed(tmp_path: Path) -> None:
    assert len(_by_name(_parse(tmp_path, SOURCE))["Mode.weight"]) == 2


def test_class_level_and_constructor_calls_are_kept(tmp_path: Path) -> None:
    symbols = _by_name(_parse(tmp_path, SOURCE))
    assert {"boot", "compute"} <= set(symbols["C"][0].calls)
    assert all("init" in constructor.calls for constructor in symbols["C.<init>"])
    assert "this" not in symbols["C.<init>"][0].calls, "this(...) is a constructor call"


def test_call_forms_and_receiver_types(tmp_path: Path) -> None:
    run = _by_name(_parse(tmp_path, RECEIVERS, "Bar.java"))["Bar.run"][0]
    asks = [ref.metadata for ref in run.references if ref.name == "ask"]
    assert [m.get("receiver_type") for m in asks] == ["Foo"] * 8 + [None]
    names = next(ref.metadata for ref in run.references if ref.name == "add")
    assert names["receiver_type"] == "List"
    forms = {ref.name: ref.metadata for ref in run.references}
    assert forms["max"]["form"] == "path"
    assert forms["max"]["qualifier"] == "Math"
    assert forms["self"]["form"] == "self"
    assert forms["free"]["form"] == "free"


def test_build_directories_are_not_indexed() -> None:
    assert {"target", "build"} <= registry.for_extension(".java").extra_excluded_dirs
