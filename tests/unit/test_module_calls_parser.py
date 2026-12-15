"""The parser collects calls that sit outside every function and class."""

from __future__ import annotations

from pathlib import Path

import pytest

from csegraph._core.index.cache import _deserialize, _serialize
from csegraph._core.languages.registry import registry


def _parse(tmp_path: Path, name: str, text: str):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return registry.for_extension(path.suffix).parse(path, tmp_path)


PYTHON = """\
import os

top_level()

def function():
    inside_function()

    def nested():
        inside_nested()

class Klass:
    in_class_body()

    def method(self):
        inside_method()

@decorator_call("x")
def decorated():
    inside_decorated()

if __name__ == "__main__":
    in_main_block()
    obj.attribute_call(1)

try:
    in_try()
finally:
    in_finally()

with open("f") as handle:
    in_with()
"""


def test_python_collects_only_calls_outside_functions_and_classes(tmp_path: Path) -> None:
    parsed = _parse(tmp_path, "m.py", PYTHON)
    names = {reference.name for reference in parsed.module_calls}
    assert names >= {
        "top_level",
        "in_main_block",
        "attribute_call",
        "in_try",
        "in_finally",
        "in_with",
        "open",
    }
    assert names.isdisjoint(
        {
            "inside_function",
            "inside_nested",
            "in_class_body",
            "inside_method",
            "decorator_call",
            "inside_decorated",
        }
    )


def test_module_call_references_record_lines_and_source(tmp_path: Path) -> None:
    parsed = _parse(tmp_path, "m.py", PYTHON)
    top = next(reference for reference in parsed.module_calls if reference.name == "top_level")
    assert (top.kind, top.start_line, top.source) == ("calls", 3, "top_level()")


def test_file_without_top_level_calls_has_none(tmp_path: Path) -> None:
    parsed = _parse(tmp_path, "m.py", "def only():\n    return helper()\n")
    assert parsed.module_calls == []


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        (
            "m.js",
            "import { a } from './a.js';\n"
            "startup();\n"
            "const value = compute();\n"
            "const arrow = () => { inArrow(); };\n"
            "function declared() { inDeclared(); }\n"
            "class K { method() { inMethod(); } }\n"
            "app.listen(3000);\n",
            {"startup", "compute", "listen"},
        ),
        (
            "m.ts",
            "export function f(): number { return inside(); }\nbootstrap();\n",
            {"bootstrap"},
        ),
    ],
    ids=["javascript", "typescript"],
)
def test_js_ts_collect_top_level_calls_but_not_function_bodies(
    tmp_path: Path, name: str, text: str, expected: set[str]
) -> None:
    parsed = _parse(tmp_path, name, text)
    assert {reference.name for reference in parsed.module_calls} == expected


def test_module_calls_survive_the_parse_cache_round_trip(tmp_path: Path) -> None:
    parsed = _parse(tmp_path, "m.py", PYTHON)
    restored = _deserialize(_serialize(parsed))
    assert [(r.name, r.start_line, r.source) for r in restored.module_calls] == [
        (r.name, r.start_line, r.source) for r in parsed.module_calls
    ]
    assert restored.module_calls
    assert type(restored.module_calls[0]).__name__ == "ParsedReference"
