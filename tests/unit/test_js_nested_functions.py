"""Named functions declared inside other JavaScript and TypeScript functions are symbols.

Helpers such as ``function onFinished() {}`` or ``const done = () => {}`` inside a function
are definitions a caller can ask for. They get their own calls, and the enclosing function
keeps those calls too, so finding callers through the enclosing function still works.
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
def test_nested_function_declaration_and_arrow_are_symbols(tmp_path: Path, suffix: str) -> None:
    text = (
        "function outer() {\n"
        "  function helper() { return leaf(); }\n"
        "  const arrow = () => helper();\n"
        "  return arrow();\n"
        "}\n"
    )
    symbols = _symbols(_parse(tmp_path, f"m{suffix}", text))
    assert set(symbols) == {"outer", "helper", "arrow"}
    assert symbols["helper"].calls == ["leaf"]
    assert symbols["arrow"].calls == ["helper"]
    assert {"leaf", "helper", "arrow"} <= set(symbols["outer"].calls)


def test_function_nested_two_levels_and_inside_a_callback(tmp_path: Path) -> None:
    text = (
        "function outer() {\n"
        "  register(() => {\n"
        "    function inCallback() { return 1; }\n"
        "    function middle() { function deepest() { return 2; } return deepest(); }\n"
        "  });\n"
        "}\n"
    )
    assert set(_symbols(_parse(tmp_path, "m.js", text))) == {
        "outer",
        "inCallback",
        "middle",
        "deepest",
    }


def test_nested_function_in_a_class_method_and_in_a_top_level_callback(tmp_path: Path) -> None:
    text = (
        "class K {\n"
        "  method() { function inMethod() { return 1; } return inMethod(); }\n"
        "}\n"
        "app.get('/', function (req, res) { function inRoute() { return 2; } });\n"
        "export default cond && function () { function inDefault() { return 3; } };\n"
        "const made = build(() => { function inInitializer() { return 4; } });\n"
    )
    names = set(_symbols(_parse(tmp_path, "m.js", text)))
    assert {"inMethod", "inRoute", "inDefault", "inInitializer"} <= names


def test_generator_function_is_a_symbol(tmp_path: Path) -> None:
    text = "export const readBytes = async function* (it) { yield it; };\nfunction* gen() {}\n"
    assert {"readBytes", "gen"} <= set(_symbols(_parse(tmp_path, "m.js", text)))


def test_same_name_in_one_file_keeps_both_symbols(tmp_path: Path) -> None:
    text = (
        "function a() { function helper() { return 1; } }\n"
        "function b() { function helper() { return 2; } }\n"
    )
    parsed = _parse(tmp_path, "m.js", text)
    helpers = [symbol for symbol in parsed.symbols if symbol.name == "helper"]
    assert len(helpers) == 2
    assert len({symbol.node_id for symbol in parsed.symbols}) == len(parsed.symbols)


def test_calls_inside_a_nested_function_are_not_module_calls(tmp_path: Path) -> None:
    text = "function outer() {\n  function inner() { deep(); }\n}\ntop();\n"
    parsed = _parse(tmp_path, "m.js", text)
    assert {reference.name for reference in parsed.module_calls} == {"top"}


def test_python_nested_functions_stay_out_of_the_symbol_table(tmp_path: Path) -> None:
    text = "def outer():\n    def inner():\n        pass\n    inner()\n"
    assert set(_symbols(_parse(tmp_path, "m.py", text))) == {"outer"}
