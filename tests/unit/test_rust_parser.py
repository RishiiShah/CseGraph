"""Rust files are parsed into functions, methods, types, and call references."""

from __future__ import annotations

from pathlib import Path

from csegraph._core.languages.registry import registry


def _parse(tmp_path: Path, text: str, name: str = "m.rs"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return registry.for_extension(".rs").parse(path, tmp_path)


def _symbols(parsed) -> dict[str, object]:
    return {symbol.name: symbol for symbol in parsed.symbols}


def test_functions_methods_and_types(tmp_path: Path) -> None:
    text = (
        "pub struct Widget { n: u32 }\n"
        "trait Shape { fn area(&self) -> f64; fn describe(&self) -> String { String::new() } }\n"
        "impl Widget {\n"
        "    pub fn new() -> Self { Widget { n: 0 } }\n"
        "    fn grow(&mut self) { self.n += 1; }\n"
        "}\n"
        "fn helper() {}\n"
    )
    symbols = _symbols(_parse(tmp_path, text))
    assert symbols["Widget"].kind == "class"
    assert symbols["Shape"].kind == "class"
    assert symbols["Widget.new"].kind == "method"
    assert symbols["Widget.grow"].kind == "method"
    assert symbols["Shape.describe"].kind == "method"
    assert symbols["helper"].kind == "function"
    assert "Shape.area" not in symbols, "a trait method with no body is not a definition"


def test_generic_and_trait_impls_name_the_bare_type(tmp_path: Path) -> None:
    text = (
        "struct Foo<T>(T);\n"
        "impl<T> Foo<T> { fn get(&self) {} }\n"
        "impl std::fmt::Display for Foo<u8> { fn fmt(&self) {} }\n"
    )
    assert {"Foo.get", "Foo.fmt"} <= set(_symbols(_parse(tmp_path, text)))


def test_impl_before_its_struct_still_has_the_struct_as_parent(tmp_path: Path) -> None:
    parsed = _parse(tmp_path, "impl Late { fn go(&self) {} }\nstruct Late;\n")
    ids = [symbol.node_id for symbol in parsed.symbols]
    assert ids.index("symbol::m.rs::class::Late") < ids.index("symbol::m.rs::method::Late.go")


def test_the_same_method_in_two_trait_impls_keeps_both(tmp_path: Path) -> None:
    text = (
        "struct X;\n"
        "impl From<u8> for X { fn from(v: u8) -> X { X } }\n"
        "impl From<u16> for X { fn from(v: u16) -> X { X } }\n"
    )
    parsed = _parse(tmp_path, text)
    froms = [symbol for symbol in parsed.symbols if symbol.name == "X.from"]
    assert len(froms) == 2
    assert len({symbol.node_id for symbol in parsed.symbols}) == len(parsed.symbols)


def test_functions_in_modules_and_nested_functions(tmp_path: Path) -> None:
    text = (
        "mod inner { pub fn in_mod() {} }\n"
        "fn outer() {\n"
        "    fn nested() { leaf(); }\n"
        "    nested();\n"
        "}\n"
    )
    symbols = _symbols(_parse(tmp_path, text))
    assert {"in_mod", "outer", "nested"} <= set(symbols)
    assert symbols["nested"].calls == ["leaf"]
    assert {"nested", "leaf"} <= set(symbols["outer"].calls)


def test_calls_inside_macro_arguments_are_calls(tmp_path: Path) -> None:
    text = (
        "fn run() {\n"
        '    println!("{}", normalize(2));\n'
        "    assert_eq!(bump(1), 2);\n"
        "    let v = vec![Input::ordinary_file(&p)];\n"
        "    let n = outer!(inner!(deep(1)));\n"
        "}\n"
    )
    calls = set(_symbols(_parse(tmp_path, text))["run"].calls)
    assert {"normalize", "bump", "ordinary_file", "deep"} <= calls
    assert "inner" not in calls, "a nested macro is not a function call"


def test_call_forms_are_recorded(tmp_path: Path) -> None:
    text = (
        "impl W { fn a(&self) {\n"
        "    self.go(); Self::mk(); Vec::new(); crate::m::free(); x.lock(); plain(1);\n"
        "    foo::<T>(2);\n"
        "} }\n"
    )
    references = {
        ref.name: ref.metadata for ref in _symbols(_parse(tmp_path, text))["W.a"].references
    }
    assert references["go"]["form"] == "self"
    assert references["mk"] == {**references["mk"], "form": "path", "qualifier": "Self"}
    assert references["new"]["qualifier"] == "Vec"
    assert references["free"]["qualifier"] == "crate::m"
    assert references["lock"]["form"] == "member"
    assert references["plain"]["form"] == "free"
    assert references["foo"]["form"] == "free", "a turbofish call is still a free call"


def test_macro_call_forms(tmp_path: Path) -> None:
    text = 'fn run() { println!("{}", a.lock(), Vec::new(), plain(1), self.go()); }\n'
    references = {
        ref.name: ref.metadata for ref in _symbols(_parse(tmp_path, text))["run"].references
    }
    assert references["lock"]["form"] == "member"
    assert references["new"] == {**references["new"], "form": "path", "qualifier": "Vec"}
    assert references["plain"]["form"] == "free"
    assert references["go"]["form"] == "self"


def test_items_defined_inside_item_macros_keep_their_lines(tmp_path: Path) -> None:
    text = (
        "cfg_time! {\n"
        "    pub fn enable_time(&mut self) -> &mut Self {\n"
        "        helper_one();\n"
        "    }\n"
        "}\n"
        "generate! {\n"
        "    impl<> Trailer {\n"
        "        pub fn addr_of(self: NonNull<Self>) { deep(); }\n"
        "    }\n"
        "}\n"
        "macro_rules! ignored { () => { fn not_real() {} } }\n"
    )
    symbols = _symbols(_parse(tmp_path, text))
    assert (symbols["enable_time"].start_line, symbols["enable_time"].end_line) == (2, 4)
    assert symbols["enable_time"].calls == ["helper_one"]
    assert symbols["Trailer.addr_of"].start_line == 8
    assert "not_real" not in symbols


def test_syntax_error_file_is_reported_not_raised(tmp_path: Path) -> None:
    parsed = _parse(tmp_path, "fn broken( {{{{\n")
    assert parsed.rel_path == "m.rs"


def test_cargo_target_directory_is_not_indexed() -> None:
    parser = registry.for_extension(".rs")
    assert "target" in parser.extra_excluded_dirs
