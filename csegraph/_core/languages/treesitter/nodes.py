from __future__ import annotations

import re
import threading
from typing import Dict, List, Optional

from tree_sitter import Language, Node, Parser

from csegraph._core.languages.types import ParsedReference

_THREAD_PARSERS = threading.local()


def parser_for(lang: Language) -> Parser:
    cache: Dict[int, Parser] | None = getattr(_THREAD_PARSERS, "parsers", None)
    if cache is None:
        cache = {}
        _THREAD_PARSERS.parsers = cache
    key = id(lang)
    parser = cache.get(key)
    if parser is None:
        parser = Parser(lang)
        cache[key] = parser
    return parser


def node_text(node: Node) -> str:
    return node.text.decode("utf-8") if node.text else ""


def type_name(node: Node) -> str:
    """The bare name of a type: ``Foo`` for ``Foo<T>``, ``&Foo``, and ``module::Foo``."""
    for _ in range(8):
        if node.type == "generic_type":
            inner = node.child_by_field_name("type")
        elif node.type == "scoped_type_identifier":
            inner = node.child_by_field_name("name")
        elif node.type in {"reference_type", "pointer_type"}:
            inner = node.child_by_field_name("type")
        elif node.type == "user_type":
            inner = next((c for c in node.named_children if c.type != "type_arguments"), None)
        else:
            break
        if inner is None:
            break
        node = inner
    return node_text(node)


def _innermost_declarator(node: Node) -> Optional[Node]:
    decl = node.child_by_field_name("declarator")
    while decl is not None:
        inner = decl.child_by_field_name("declarator")
        if inner is None:
            return decl
        decl = inner
    return None


def qualified_method_name(node: Node) -> Optional[tuple[str, str]]:
    """Return ``(class_name, method_name)`` for an out-of-class ``Class::method`` declarator."""
    decl = _innermost_declarator(node)
    if decl is not None and decl.type == "qualified_identifier":
        scope = decl.child_by_field_name("scope")
        qname = decl.child_by_field_name("name")
        if scope is not None and qname is not None:
            cls = node_text(scope).rsplit("::", 1)[-1]
            method = node_text(qname)
            if cls and method:
                return cls, method
    return None


def name_of(node: Node, field: str = "name") -> str:
    name_node = node.child_by_field_name(field)
    if name_node:
        return node_text(name_node)
    decl = _innermost_declarator(node)
    if decl is not None:
        if decl.type == "qualified_identifier":
            qname = decl.child_by_field_name("name")
            if qname is not None:
                return node_text(qname)
        return node_text(decl)
    return ""


_MAX_SIGNATURE_CHARS = 300

ITEM_KEYWORD = re.compile(rb"\b(fn|impl|struct|enum|trait|mod)\b")


def _byte_col_to_char(line: str, byte_col: int) -> int:
    if byte_col <= 0:
        return 0
    if line.isascii():
        return min(byte_col, len(line))
    return len(line.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))


def signature_from_node(node: Node, lines: List[str]) -> str:
    start = node.start_point[0]
    if start < len(lines):
        first = lines[start]
        if len(first) > _MAX_SIGNATURE_CHARS:
            # A minified bundle puts every function on one line: start at this node's own
            # column, stop at its body, and cap the length.
            first = first[_byte_col_to_char(first, node.start_point[1]) :]
            body = first.find("{")
            if 0 < body:
                first = first[:body]
            first = first[:_MAX_SIGNATURE_CHARS]
        first = first.strip()
        if first.endswith("{"):
            first = first[:-1].strip()
        return first
    return ""


def source_of(node: Node, lines: List[str]) -> str:
    start = node.start_point[0]
    end = node.end_point[0]
    return "\n".join(lines[start : end + 1])


# Whole-line slices keep indentation and the signature line. They are wrong for code that
# shares one very long line (a minified bundle), where every symbol would otherwise store
# the entire line and memory would grow with symbols x line length.
_SHARED_LINE_SLICE_CHARS = 20_000

_SHARED_LINE_RATIO = 4


def symbol_source(node: Node, lines: List[str]) -> str:
    """Source stored for a symbol: its whole lines, or its own text on a shared long line."""
    text = source_of(node, lines)
    if len(text) > _SHARED_LINE_SLICE_CHARS:
        exact = exact_source_of(node, lines)
        if len(exact) * _SHARED_LINE_RATIO < len(text):
            return exact
    return text


def exact_source_of(node: Node, lines: List[str]) -> str:
    start_row, start_col = node.start_point
    end_row, end_col = node.end_point
    if start_row >= len(lines):
        return ""
    if start_row == end_row:
        line = lines[start_row]
        return line[_byte_col_to_char(line, start_col) : _byte_col_to_char(line, end_col)]
    selected = lines[start_row : min(end_row + 1, len(lines))]
    if not selected:
        return ""
    selected[0] = selected[0][_byte_col_to_char(selected[0], start_col) :]
    if end_row < len(lines):
        selected[-1] = selected[-1][: _byte_col_to_char(selected[-1], end_col)]
    return "\n".join(selected)


def reference_from_node(
    *,
    kind: str,
    name: str,
    node: Node,
    lines: List[str],
    metadata: Optional[Dict[str, str]] = None,
) -> ParsedReference:
    return ParsedReference(
        kind=kind,
        name=name,
        start_line=node.start_point[0] + 1,
        end_line=node.end_point[0] + 1,
        source=exact_source_of(node, lines),
        metadata=dict(metadata or {}),
    )
