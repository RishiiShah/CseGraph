"""Calls are attributed to the symbol whose code contains them.

Nested functions are not symbols, so their calls belong to the enclosing symbol.
Decorator calls and calls in parameter defaults or annotations run when the
decorated function is defined, so they belong to that function too.
"""

from __future__ import annotations

from pathlib import Path

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService

LIB = """\
def helper_nested():
    return 1


def helper_decorator(arg):
    def wrap(fn):
        return fn

    return wrap


def helper_default():
    return 2


def helper_annotation(x):
    return x


def helper_class_body():
    return 3


def helper_method():
    return 4


def plain_decorator(fn):
    return fn
"""

USE = """\
from lib import (
    helper_annotation,
    helper_class_body,
    helper_decorator,
    helper_default,
    helper_method,
    helper_nested,
    plain_decorator,
)


def outer():
    def inner():
        return helper_nested()

    return inner


@helper_decorator("x")
def decorated():
    return 0


@plain_decorator
def plainly_decorated():
    return 0


def with_default(value=helper_default()):
    return value


def with_annotation(value: helper_annotation(int) = 0):
    return value


class Holder:
    attribute = helper_class_body()

    def method(self):
        return helper_method()
"""


def _calls(tmp_path: Path) -> set[tuple[str, str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.py").write_text(LIB, encoding="utf-8")
    (repo / "use.py").write_text(USE, encoding="utf-8")
    db_path = str(tmp_path / "index.db")
    IndexService(db_path).index(repo)
    index = ProjectIndex(db_path)
    try:
        rows = index.conn.execute(
            "SELECT source, target FROM edges WHERE relation = 'calls'"
        ).fetchall()
    finally:
        index.close()
    return {(str(row["source"]), str(row["target"])) for row in rows}


def _sym(path: str, kind: str, name: str) -> str:
    return f"symbol::{path}::{kind}::{name}"


def test_call_inside_nested_function_belongs_to_enclosing_function(tmp_path: Path) -> None:
    calls = _calls(tmp_path)
    assert (
        _sym("use.py", "function", "outer"),
        _sym("lib.py", "function", "helper_nested"),
    ) in calls


def test_decorator_call_belongs_to_decorated_function(tmp_path: Path) -> None:
    calls = _calls(tmp_path)
    assert (
        _sym("use.py", "function", "decorated"),
        _sym("lib.py", "function", "helper_decorator"),
    ) in calls


def test_bare_decorator_is_not_a_call(tmp_path: Path) -> None:
    calls = _calls(tmp_path)
    assert (
        _sym("use.py", "function", "plainly_decorated"),
        _sym("lib.py", "function", "plain_decorator"),
    ) not in calls


def test_call_in_parameter_default_belongs_to_function(tmp_path: Path) -> None:
    calls = _calls(tmp_path)
    assert (
        _sym("use.py", "function", "with_default"),
        _sym("lib.py", "function", "helper_default"),
    ) in calls


def test_call_in_parameter_annotation_belongs_to_function(tmp_path: Path) -> None:
    calls = _calls(tmp_path)
    assert (
        _sym("use.py", "function", "with_annotation"),
        _sym("lib.py", "function", "helper_annotation"),
    ) in calls


def test_method_calls_stay_with_the_method_not_the_class(tmp_path: Path) -> None:
    calls = _calls(tmp_path)
    method_call = (
        _sym("use.py", "method", "Holder.method"),
        _sym("lib.py", "function", "helper_method"),
    )
    assert method_call in calls
    assert (
        _sym("use.py", "class", "Holder"),
        _sym("lib.py", "function", "helper_method"),
    ) not in calls
    assert (
        _sym("use.py", "class", "Holder"),
        _sym("lib.py", "function", "helper_class_body"),
    ) in calls
