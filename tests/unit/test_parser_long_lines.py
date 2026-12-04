"""Symbols that share one very long line must not each store the whole line.

A minified bundle puts thousands of functions on a single line. Slicing a symbol's source
by whole lines gave every one of them the entire line, so memory grew with symbols x line
length and indexing a 500 KB file used more than 3 GB.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.languages.registry import registry


def _parse(tmp_path: Path, name: str, text: str):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return registry.for_extension(path.suffix).parse(path, tmp_path)


def test_minified_javascript_symbols_store_only_their_own_text(tmp_path: Path) -> None:
    text = "".join(f"function m{i}(a){{return a+{i}}};" for i in range(3000))
    parsed = _parse(tmp_path, "minified.js", text)
    assert len(parsed.symbols) == 3000
    assert max(len(symbol.source) for symbol in parsed.symbols) < 100
    assert parsed.symbols[7].source == "function m7(a){return a+7}"


def test_total_symbol_source_stays_linear_in_file_size(tmp_path: Path) -> None:
    text = "".join(f"function m{i}(a){{return a+{i}}};" for i in range(3000))
    parsed = _parse(tmp_path, "minified.js", text)
    assert sum(len(symbol.source) for symbol in parsed.symbols) < 3 * len(text)


def test_one_line_python_functions_do_not_each_store_the_whole_line(tmp_path: Path) -> None:
    text = "class C:\n    " + "; ".join(f"x{i} = {i}" for i in range(4000)) + "\n"
    text += "def solo():\n    return 1\n"
    parsed = _parse(tmp_path, "wide.py", text)
    solo = next(symbol for symbol in parsed.symbols if symbol.name == "solo")
    assert solo.source == "def solo():\n    return 1"


@pytest.mark.parametrize("suffix", [".py", ".ts"])
def test_ordinary_multiline_symbols_keep_whole_line_source(tmp_path: Path, suffix: str) -> None:
    if suffix == ".py":
        text = "class Box:\n    def open(self):\n        return 1\n"
        parsed = _parse(tmp_path, "box.py", text)
        method = next(symbol for symbol in parsed.symbols if symbol.name.endswith("open"))
        assert method.source == "    def open(self):\n        return 1"
    else:
        text = "class Box {\n  open(): number {\n    return 1;\n  }\n}\n"
        parsed = _parse(tmp_path, "box.ts", text)
        method = next(symbol for symbol in parsed.symbols if symbol.name.endswith("open"))
        assert method.source == "  open(): number {\n    return 1;\n  }"


def test_minified_javascript_signatures_are_each_symbols_own_header(tmp_path: Path) -> None:
    text = "".join(f"function m{i}(a){{return a+{i}}};" for i in range(3000))
    parsed = _parse(tmp_path, "minified.js", text)
    assert max(len(symbol.signature or "") for symbol in parsed.symbols) < 100
    assert parsed.symbols[5].signature == "function m5(a)"


def test_total_signature_text_stays_linear_in_file_size(tmp_path: Path) -> None:
    text = "".join(f"function m{i}(a){{return a+{i}}};" for i in range(3000))
    parsed = _parse(tmp_path, "minified.js", text)
    assert sum(len(symbol.signature or "") for symbol in parsed.symbols) < len(text)


def test_ordinary_signatures_are_unchanged(tmp_path: Path) -> None:
    parsed = _parse(
        tmp_path, "a.ts", "export function greet(name: string): string {\n  return name;\n}\n"
    )
    assert parsed.symbols[0].signature == "export function greet(name: string): string"
    parsed = _parse(tmp_path, "b.py", "def greet(name):\n    return name\n")
    assert parsed.symbols[0].signature == "def greet(name):"


def test_very_long_single_line_signature_is_capped(tmp_path: Path) -> None:
    arguments = ", ".join(f"argument_{i}" for i in range(400))
    parsed = _parse(tmp_path, "long.py", f"def wide({arguments}):\n    return 1\n")
    assert len(parsed.symbols[0].signature or "") <= 400
