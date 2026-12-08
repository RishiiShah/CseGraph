"""JavaScript functions defined by assignment are symbols.

Much JavaScript, especially CommonJS such as Express, defines functions as
``res.send = function send() {}``, ``exports.compile = function () {}``, or
``View.prototype.lookup = function lookup() {}``. They are definitions like any other, and
the calls inside them belong to them, not to the file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.languages.registry import registry


def _parse(tmp_path: Path, name: str, text: str):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return registry.for_extension(path.suffix).parse(path, tmp_path)


def _symbols(parsed) -> dict[str, object]:
    return {symbol.name: symbol for symbol in parsed.symbols}


@pytest.mark.parametrize("suffix", [".js", ".ts"])
def test_member_assignment_of_a_function_expression_is_a_symbol(
    tmp_path: Path, suffix: str
) -> None:
    parsed = _parse(tmp_path, f"req{suffix}", "req.accepts = function () { return helper(); };\n")
    symbol = _symbols(parsed)["req.accepts"]
    assert (symbol.kind, symbol.start_line, symbol.end_line) == ("function", 1, 1)
    assert symbol.calls == ["helper"]
    assert symbol.signature.startswith("req.accepts = function")


def test_named_function_expression_and_exports_are_symbols(tmp_path: Path) -> None:
    text = (
        "exports.compileETag = function compileETag(val) { return build(val); };\n"
        "module.exports.other = function (a) { return a; };\n"
    )
    names = set(_symbols(_parse(tmp_path, "utils.js", text)))
    assert names == {"exports.compileETag", "module.exports.other"}


def test_prototype_and_chained_member_assignments_are_symbols(tmp_path: Path) -> None:
    text = (
        "View.prototype.lookup = function lookup(name) { return find(name); };\n"
        "app.response.message = (msg) => { return format(msg); };\n"
    )
    symbols = _symbols(_parse(tmp_path, "view.js", text))
    assert set(symbols) == {"View.prototype.lookup", "app.response.message"}
    assert symbols["app.response.message"].calls == ["format"]


def test_assignments_that_are_not_functions_are_not_symbols(tmp_path: Path) -> None:
    text = "a.b = 5;\nmodule.exports = { x: 1 };\nvalue = function () {};\nobj.cb = other;\n"
    assert _parse(tmp_path, "m.js", text).symbols == []


def test_const_bound_function_expression_is_a_symbol(tmp_path: Path) -> None:
    text = "const build = function named(x) { return inner(x); };\nconst arrow = (y) => y;\n"
    symbols = _symbols(_parse(tmp_path, "m.js", text))
    assert set(symbols) == {"build", "arrow"}
    assert symbols["build"].calls == ["inner"]


def test_calls_in_an_assigned_function_are_not_also_module_level(tmp_path: Path) -> None:
    text = (
        "setup();\n"
        "res.send = function () { inside(); };\n"
        "const make = function () { insideConst(); };\n"
        "app.get('/', function (req, res) { inCallback(); });\n"
    )
    parsed = _parse(tmp_path, "app.js", text)
    names = {reference.name for reference in parsed.module_calls}
    assert {"setup", "get", "inCallback"} <= names
    assert names.isdisjoint({"inside", "insideConst"})


def test_calls_in_a_nested_function_belong_to_the_arrow_symbol(tmp_path: Path) -> None:
    text = "const outer = () => {\n  function inner() { deep(); }\n  top();\n};\n"
    symbols = _symbols(_parse(tmp_path, "m.js", text))
    assert set(symbols["outer"].calls) == {"deep", "top"}


def test_assignment_inside_a_function_body_is_a_symbol(tmp_path: Path) -> None:
    text = "function setup() {\n  local.handler = function () { return 1; };\n}\n"
    assert set(_symbols(_parse(tmp_path, "m.js", text))) == {"setup", "local.handler"}
