from __future__ import annotations

import re
from contextvars import ContextVar
from pathlib import Path
from typing import Callable, Dict, FrozenSet, List, Optional, Set

from tree_sitter import Node, Parser

from csegraph._core.core.ids import symbol_node_id
from csegraph._core.languages.base import BaseParser, sha256_text, to_repo_relative
from csegraph._core.languages.treesitter.config import LanguageConfig
from csegraph._core.languages.types import (
    ParsedFile,
    ParsedImport,
    ParsedReference,
    ParsedSymbol,
)

_IMPORT_NODE_TYPES = frozenset(
    {
        "import_statement",
        "import_from_statement",
        "import_declaration",
        "import_spec",
        "import_spec_list",
        "use_declaration",
        "preproc_include",
        "using_directive",
        "import_header",
    }
)


def _node_text(node: Node) -> str:
    return node.text.decode("utf-8") if node.text else ""


def _type_name(node: Node) -> str:
    """The bare name of a type: ``Foo`` for ``Foo<T>``, ``&Foo``, and ``module::Foo``."""
    for _ in range(8):
        if node.type == "generic_type":
            inner = node.child_by_field_name("type")
        elif node.type == "scoped_type_identifier":
            inner = node.child_by_field_name("name")
        elif node.type in {"reference_type", "pointer_type"}:
            inner = node.child_by_field_name("type")
        else:
            break
        if inner is None:
            break
        node = inner
    return _node_text(node)


def _name_of(node: Node, field: str = "name") -> str:
    name_node = node.child_by_field_name(field)
    if name_node:
        return _node_text(name_node)
    decl = node.child_by_field_name("declarator")
    if decl:
        inner = decl.child_by_field_name("declarator")
        if inner:
            return _node_text(inner)
        return _node_text(decl)
    return ""


_MAX_SIGNATURE_CHARS = 300
_ITEM_KEYWORD = re.compile(rb"\b(fn|impl|struct|enum|trait|mod)\b")


def _signature_from_node(node: Node, lines: List[str]) -> str:
    start = node.start_point[0]
    if start < len(lines):
        first = lines[start]
        if len(first) > _MAX_SIGNATURE_CHARS:
            # A minified bundle puts every function on one line: start at this node's own
            # column, stop at its body, and cap the length.
            first = first[node.start_point[1] :]
            body = first.find("{")
            if 0 < body:
                first = first[:body]
            first = first[:_MAX_SIGNATURE_CHARS]
        first = first.strip()
        if first.endswith("{"):
            first = first[:-1].strip()
        return first
    return ""


def _source_of(node: Node, lines: List[str]) -> str:
    start = node.start_point[0]
    end = node.end_point[0]
    return "\n".join(lines[start : end + 1])


# Whole-line slices keep indentation and the signature line. They are wrong for code that
# shares one very long line (a minified bundle), where every symbol would otherwise store
# the entire line and memory would grow with symbols x line length.
_SHARED_LINE_SLICE_CHARS = 20_000
_SHARED_LINE_RATIO = 4


def _symbol_source(node: Node, lines: List[str]) -> str:
    """Source stored for a symbol: its whole lines, or its own text on a shared long line."""
    text = _source_of(node, lines)
    if len(text) > _SHARED_LINE_SLICE_CHARS:
        exact = _exact_source_of(node, lines)
        if len(exact) * _SHARED_LINE_RATIO < len(text):
            return exact
    return text


def _exact_source_of(node: Node, lines: List[str]) -> str:
    start_row, start_col = node.start_point
    end_row, end_col = node.end_point
    if start_row >= len(lines):
        return ""
    if start_row == end_row:
        return lines[start_row][start_col:end_col]
    selected = lines[start_row : min(end_row + 1, len(lines))]
    if not selected:
        return ""
    selected[0] = selected[0][start_col:]
    if end_row < len(lines):
        selected[-1] = selected[-1][:end_col]
    return "\n".join(selected)


def _java_type_name(node: Optional[Node]) -> str:
    """The bare class name in a declared type: ``List`` for ``List<String>``; empty for ``var``,
    primitives, and arrays, which carry no repository class."""
    for _ in range(6):
        if node is None:
            return ""
        if node.type == "type_identifier":
            text = _node_text(node)
            return "" if text == "var" else text
        if node.type == "generic_type":
            node = next((c for c in node.children if c.is_named), None)
        elif node.type == "scoped_type_identifier":
            names = [c for c in node.children if c.type == "type_identifier"]
            node = names[-1] if names else None
        else:
            return ""
    return ""


def _java_receiver_type(call: Node, receiver: Node) -> str:
    """The class of a call's receiver when the source states it: ``new Foo()``, ``(Foo) x``,
    a parameter, local variable, or field with a written type, or ``this.field``."""
    if receiver.type == "object_creation_expression":
        return _java_type_name(receiver.child_by_field_name("type"))
    if receiver.type == "parenthesized_expression":
        inner = next((c for c in receiver.children if c.is_named), None)
        if inner is not None and inner.type == "cast_expression":
            return _java_type_name(inner.child_by_field_name("type"))
        return ""
    if receiver.type == "identifier":
        return _java_declared_type(call, _node_text(receiver))
    if receiver.type == "field_access":
        owner = receiver.child_by_field_name("object")
        field = receiver.child_by_field_name("field")
        if owner is not None and owner.type == "this" and field is not None:
            return _java_declared_type(call, _node_text(field), fields_only=True)
    return ""


def _java_declared_type(call: Node, name: str, *, fields_only: bool = False) -> str:
    """The declared type of ``name`` visible at ``call``: the nearest earlier local, a
    parameter, or a field of an enclosing class."""
    scope = call.parent
    while scope is not None:
        kind = scope.type
        if not fields_only:
            if kind in {"method_declaration", "constructor_declaration"}:
                parameters = scope.child_by_field_name("parameters")
                for parameter in parameters.children if parameters is not None else []:
                    if parameter.type in {"formal_parameter", "spread_parameter"}:
                        declared = parameter.child_by_field_name("name")
                        if declared is not None and _node_text(declared) == name:
                            return _java_type_name(parameter.child_by_field_name("type"))
            if kind == "enhanced_for_statement":
                declared = scope.child_by_field_name("name")
                if declared is not None and _node_text(declared) == name:
                    return _java_type_name(scope.child_by_field_name("type"))
            if kind == "catch_clause":
                for catch in scope.children:
                    if catch.type == "catch_formal_parameter":
                        declared = catch.child_by_field_name("name")
                        if declared is not None and _node_text(declared) == name:
                            types = [c for c in catch.children if c.type == "catch_type"]
                            first = next((c for c in types[0].children if c.is_named), None)
                            return _java_type_name(first)
            if kind in {"block", "switch_block", "switch_block_statement_group", "for_statement"}:
                for statement in reversed(scope.children):
                    if statement.start_byte >= call.start_byte:
                        continue
                    if statement.type == "local_variable_declaration":
                        for declarator in statement.children:
                            if declarator.type != "variable_declarator":
                                continue
                            declared = declarator.child_by_field_name("name")
                            if declared is not None and _node_text(declared) == name:
                                written = _java_type_name(statement.child_by_field_name("type"))
                                if written:
                                    return written
                                value = declarator.child_by_field_name("value")
                                if value is not None and value.type == "object_creation_expression":
                                    return _java_type_name(value.child_by_field_name("type"))
                                return ""
        if kind == "class_body":
            for member in scope.children:
                if member.type != "field_declaration":
                    continue
                for declarator in member.children:
                    if declarator.type != "variable_declarator":
                        continue
                    declared = declarator.child_by_field_name("name")
                    if declared is not None and _node_text(declared) == name:
                        return _java_type_name(member.child_by_field_name("type"))
        scope = scope.parent
    return ""


# The Go module the file being parsed belongs to: (module path, module directory relative to the
# repository root). Held in a context variable so it needs no state on the shared parser.
_GO_MODULE: ContextVar[Optional[tuple[str, str]]] = ContextVar("_GO_MODULE", default=None)
_GO_MODULE_LINE = re.compile(r"^\s*module\s+(\S+)", re.MULTILINE)


def _go_module_for(path: Path, root_dir: Path) -> Optional[tuple[str, str]]:
    """The nearest go.mod at or above the file, up to the repository root."""
    directory = path.parent
    root = root_dir.resolve()
    while True:
        candidate = directory / "go.mod"
        if candidate.is_file():
            match = _GO_MODULE_LINE.search(candidate.read_text(encoding="utf-8", errors="replace"))
            if match:
                try:
                    relative = directory.resolve().relative_to(root).as_posix()
                except ValueError:
                    return None
                return match.group(1).strip('"'), "" if relative == "." else relative
            return None
        if directory.resolve() == root or directory.parent == directory:
            return None
        directory = directory.parent


def _go_imports(node: Node) -> Dict[str, str]:
    """Local package name to import path, from the file's import declarations."""
    root = node
    while root.parent is not None:
        root = root.parent
    imports: Dict[str, str] = {}
    stack = [child for child in root.children if child.type == "import_declaration"]
    while stack:
        current = stack.pop()
        for child in current.children:
            if child.type == "import_spec":
                path_node = child.child_by_field_name("path")
                if path_node is None:
                    continue
                import_path = _node_text(path_node).strip('"`')
                alias = child.child_by_field_name("name")
                if alias is not None:
                    local = _node_text(alias)
                else:
                    parts = [part for part in import_path.split("/") if part]
                    local = parts[-1] if parts else ""
                    if re.fullmatch(r"v\d+", local) and len(parts) > 1:
                        local = parts[-2]
                    local = re.sub(r"\.v\d+$", "", local)
                if local and local not in {"_", "."}:
                    imports[local] = import_path
            elif child.type == "import_spec_list":
                stack.append(child)
    return imports


def _go_receiver(node: Node) -> tuple[str, str]:
    """(variable, type name) of the receiver of the method that encloses ``node``."""
    scope = node.parent
    while scope is not None:
        if scope.type == "method_declaration":
            receiver = scope.child_by_field_name("receiver")
            for declaration in receiver.children if receiver is not None else []:
                if declaration.type != "parameter_declaration":
                    continue
                name = declaration.child_by_field_name("name")
                return (
                    _node_text(name) if name is not None else "",
                    _go_type_name(declaration.child_by_field_name("type"), {}),
                )
            return "", ""
        scope = scope.parent
    return "", ""


def _go_type_name(node: Optional[Node], imports: Dict[str, str]) -> str:
    """The named type in a written Go type: ``T`` for ``*T`` and ``T[int]``. A type from another
    package is ``pkg.T``; slices, maps, channels and function types carry no methods."""
    for _ in range(6):
        if node is None:
            return ""
        if node.type == "type_identifier":
            return _node_text(node)
        if node.type == "pointer_type":
            node = next((c for c in node.children if c.is_named), None)
        elif node.type == "generic_type":
            node = node.child_by_field_name("type")
        elif node.type == "qualified_type":
            package = node.child_by_field_name("package")
            name = node.child_by_field_name("name")
            if package is None or name is None:
                return ""
            return f"{_node_text(package)}.{_node_text(name)}"
        else:
            return ""
    return ""


def _go_package_dir(import_path: str) -> str:
    """The repository directory of an import inside this module, else ``<external>``."""
    module = _GO_MODULE.get()
    if module is None:
        return "<external>"
    module_path, module_dir = module
    if import_path != module_path and not import_path.startswith(module_path + "/"):
        return "<external>"
    inner = import_path[len(module_path) :].strip("/")
    return "/".join(part for part in (module_dir, inner) if part)


def _go_value_type(value: Optional[Node], imports: Dict[str, str]) -> str:
    """The type of an initializer when the source states it.

    ``T{...}`` and ``&T{...}`` give ``T``; ``v.(*T)`` gives ``T``. A call gives a marker the
    resolver turns into the called function's declared result type:
    ``call:.|New`` for ``New()`` in the same package and ``call:<dir>|New`` for ``pkg.New()``
    when ``pkg`` is a package of this module. Anything else, including method calls, gives "".
    """
    if value is not None and value.type == "unary_expression":
        value = value.child_by_field_name("operand")
    if value is None:
        return ""
    if value.type == "composite_literal":
        return _go_type_name(value.child_by_field_name("type"), imports)
    if value.type == "type_assertion_expression":
        return _go_type_name(value.child_by_field_name("type"), imports)
    if value.type == "call_expression":
        function = value.child_by_field_name("function")
        if function is not None and function.type == "identifier":
            return f"call:.|{_node_text(function)}"
        if function is not None and function.type == "selector_expression":
            operand = function.child_by_field_name("operand")
            field = function.child_by_field_name("field")
            if operand is not None and field is not None and operand.type == "identifier":
                package = _node_text(operand)
                if package in imports:
                    directory = _go_package_dir(imports[package])
                    if directory != "<external>":
                        return f"call:{directory}|{_node_text(field)}"
    return ""


def _go_spec_type(spec: Node, name: str, imports: Dict[str, str]) -> Optional[str]:
    """For a ``var`` spec that declares ``name``: its written type, else its value's type.
    None when the spec does not declare ``name``."""
    names = [_node_text(c) for c in spec.children if c.type == "identifier"]
    if name not in names:
        return None
    written = _go_type_name(spec.child_by_field_name("type"), imports)
    if written:
        return written
    values = spec.child_by_field_name("value")
    if values is None:
        return ""
    items = [c for c in values.children if c.is_named]
    position = names.index(name)
    return _go_value_type(items[position], imports) if position < len(items) else ""


def _go_var_type(declaration: Node, name: str, imports: Dict[str, str]) -> Optional[str]:
    for spec in declaration.children:
        specs = [spec] if spec.type == "var_spec" else spec.children
        for inner in specs:
            if inner.type == "var_spec":
                found = _go_spec_type(inner, name, imports)
                if found is not None:
                    return found
    return None


def _go_declared_type(call: Node, name: str, imports: Dict[str, str]) -> str:
    """The type of variable ``name`` at ``call`` when the source states it: a parameter, a
    ``var`` with a type or a typed initializer, ``name := T{...}``, ``name := v.(*T)``,
    ``name := f()`` (resolved later from ``f``'s result type), or a package-level ``var`` in
    this file."""
    scope = call.parent
    root = call
    while scope is not None:
        root = scope
        if scope.type in {"function_declaration", "method_declaration", "func_literal"}:
            parameters = scope.child_by_field_name("parameters")
            for declaration in parameters.children if parameters is not None else []:
                if declaration.type not in {
                    "parameter_declaration",
                    "variadic_parameter_declaration",
                }:
                    continue
                names = [_node_text(c) for c in declaration.children if c.type == "identifier"]
                if name in names:
                    return _go_type_name(declaration.child_by_field_name("type"), imports)
        if scope.type in {"statement_list", "block"}:
            for statement in reversed(scope.children):
                if statement.start_byte >= call.start_byte:
                    continue
                if statement.type == "var_declaration":
                    found = _go_var_type(statement, name, imports)
                    if found is not None:
                        return found
                elif statement.type == "short_var_declaration":
                    left = statement.child_by_field_name("left")
                    right = statement.child_by_field_name("right")
                    if left is None or right is None:
                        continue
                    names = [_node_text(c) for c in left.children if c.type == "identifier"]
                    if name not in names:
                        continue
                    values = [c for c in right.children if c.is_named]
                    position = names.index(name)
                    if len(values) == len(names):
                        return _go_value_type(values[position], imports)
                    # `x, err := f()` and `x, ok := v.(*T)`: the first name takes the first result.
                    if position == 0 and len(values) == 1:
                        return _go_value_type(values[0], imports)
                    return ""
        scope = scope.parent
    for declaration in root.children:
        if declaration.type == "var_declaration":
            found = _go_var_type(declaration, name, imports)
            if found is not None:
                return found
    return ""


def _go_field_type(node: Node, owner: str, field: str, imports: Dict[str, str]) -> str:
    """The written type of ``field`` in struct ``owner``, when it is declared in this file."""
    root = node
    while root.parent is not None:
        root = root.parent
    stack = list(root.children)
    while stack:
        current = stack.pop()
        if current.type == "type_declaration":
            stack.extend(current.children)
        elif current.type == "type_spec":
            name = current.child_by_field_name("name")
            body = current.child_by_field_name("type")
            if name is None or _node_text(name) != owner or body is None:
                continue
            for part in body.children:
                for declaration in part.children:
                    if declaration.type != "field_declaration":
                        continue
                    names = [
                        _node_text(c) for c in declaration.children if c.type == "field_identifier"
                    ]
                    if field in names:
                        return _go_type_name(declaration.child_by_field_name("type"), imports)
    return ""


def _go_call_form(node: Node, function: Node) -> Dict[str, str]:
    """The form of a Go call: ``free`` (``f()``), ``self`` (the receiver variable), ``path`` (a
    call through an imported package), or ``member`` (any other receiver)."""
    operand = function.child_by_field_name("operand")
    if operand is None:
        return {"form": "member"}
    imports = _go_imports(node)
    receiver_name, receiver_type = _go_receiver(node)
    if operand.type == "identifier":
        text = _node_text(operand)
        if receiver_name and text == receiver_name:
            return {"form": "self"}
        if text in imports:
            return {
                "form": "path",
                "qualifier": text,
                "package_dir": _go_package_dir(imports[text]),
            }
        declared = _go_declared_type(node, text, imports)
        return {"form": "member", "receiver_type": declared} if declared else {"form": "member"}
    if operand.type == "selector_expression" and receiver_name:
        base = operand.child_by_field_name("operand")
        field = operand.child_by_field_name("field")
        if base is not None and field is not None and _node_text(base) == receiver_name:
            declared = _go_field_type(node, receiver_type, _node_text(field), imports)
            if declared:
                return {"form": "member", "receiver_type": declared}
    if operand.type in {"composite_literal", "unary_expression", "parenthesized_expression"}:
        value: Optional[Node] = operand
        while value is not None and value.type in {"unary_expression", "parenthesized_expression"}:
            unwrapped = value.child_by_field_name("operand")
            value = unwrapped or next((c for c in value.children if c.is_named), None)
        if value is not None and value.type == "composite_literal":
            declared = _go_type_name(value.child_by_field_name("type"), imports)
            if declared:
                return {"form": "member", "receiver_type": declared}
    return {"form": "member"}


def _call_form(node: Node) -> Dict[str, str]:
    """How a call was written: ``form`` is free, self, path, or member.

    ``foo(x)`` is free. ``self.foo(x)`` is self. ``Type::foo(x)`` and ``a::b::foo(x)`` are
    path, with the text before the last ``::`` as ``qualifier``. ``value.foo(x)`` is member.
    """
    if node.type == "method_invocation":
        receiver = node.child_by_field_name("object")
        if receiver is None:
            return {"form": "free"}
        if receiver.type in {"this", "super"}:
            return {"form": "self"}
        text = _node_text(receiver)
        last = text.rsplit(".", 1)[-1]
        typed_receivers = {
            "identifier",
            "type_identifier",
            "field_access",
            "scoped_type_identifier",
        }
        if receiver.type in typed_receivers and last[:1].isupper():
            return {"form": "path", "qualifier": last}
        declared = _java_receiver_type(node, receiver)
        return {"form": "member", "receiver_type": declared} if declared else {"form": "member"}
    function = node.child_by_field_name("function")
    while function is not None and function.type == "generic_function":
        function = function.child_by_field_name("function")
    if function is None:
        return {}
    if function.type == "selector_expression":
        return _go_call_form(node, function)
    if function.type == "field_expression":
        value = function.child_by_field_name("value")
        if value is not None and value.type == "self":
            return {"form": "self"}
        return {"form": "member"}
    if function.type == "scoped_identifier":
        path = function.child_by_field_name("path")
        return {"form": "path", "qualifier": _node_text(path) if path is not None else ""}
    return {"form": "free"}


def _token_call_form(tokens: List[Node], index: int) -> Dict[str, str]:
    """The form of a call written as macro tokens: the tokens before the name say which."""
    previous = tokens[index - 1] if index else None
    if previous is not None and previous.type == ".":
        owner = tokens[index - 2] if index >= 2 else None
        if (
            owner is not None
            and owner.type in {"self", "identifier"}
            and _node_text(owner) == "self"
        ):
            return {"form": "self"}
        return {"form": "member"}
    if previous is not None and previous.type == "::":
        qualifier = tokens[index - 2] if index >= 2 else None
        return {"form": "path", "qualifier": _node_text(qualifier) if qualifier else ""}
    return {"form": "free"}


def _contains_error_node(root: Node) -> bool:
    """True when the tree holds a real syntax error; a MISSING placeholder does not count."""
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "ERROR":
            return True
        stack.extend(node.children)
    return False


def _reference_from_node(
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
        source=_exact_source_of(node, lines),
        metadata=dict(metadata or {}),
    )


def _find_first_error(node: Node) -> Optional[Node]:
    if node.type == "ERROR":
        return node
    for child in node.children:
        found = _find_first_error(child)
        if found:
            return found
    return None


def _extract_import_records(
    root: Node,
    lines: List[str],
    import_names: List[str],
) -> List[ParsedImport]:
    if not import_names:
        return []
    candidates: List[Node] = []
    _collect_import_nodes(root, candidates)
    used: set[tuple[str, int, int]] = set()
    records: List[ParsedImport] = []
    taken: set[tuple[int, int]] = set()
    for name in import_names:
        # Prefer a statement no earlier name claimed, so repeated imports of one module
        # (`from m import a` / `from m import b`) keep distinct records.
        unclaimed = [c for c in candidates if (c.start_byte, c.end_byte) not in taken]
        node = _match_import_node(name, unclaimed, lines)
        if node is not None:
            taken.add((node.start_byte, node.end_byte))
            start_line = node.start_point[0] + 1
            end_line = node.end_point[0] + 1
            source = _source_of(node, lines)
        else:
            start_line, end_line, source = _fallback_import_line(name, lines)
        key = (name, start_line, end_line)
        if key in used:
            continue
        used.add(key)
        records.append(
            ParsedImport(
                name=name,
                start_line=start_line,
                end_line=end_line,
                source=source,
                metadata=_import_metadata(name, source),
            )
        )
    return records


def _import_metadata(name: str, source: str) -> Dict[str, object]:
    metadata: Dict[str, object] = {
        "imported_name": name.rsplit(".", 1)[-1].rsplit("/", 1)[-1],
        "module": name,
    }
    stripped = " ".join(source.strip().split())
    if not stripped:
        return metadata
    metadata["type_only"] = bool(
        stripped.startswith("import type ") or " import type " in f" {stripped} "
    )
    require_match = re.match(
        r"(?:const|let|var)\s+([A-Za-z0-9_$]+)\s*=\s*require\(['\"]([^'\"]+)['\"]\)",
        stripped,
    )
    if require_match:
        local_name = require_match.group(1)
        module_name = require_match.group(2)
        metadata.update(
            {
                "style": "require",
                "module": module_name,
                "imported_name": module_name.rsplit("/", 1)[-1],
                "local_name": local_name,
                "imports": [{"name": module_name, "local": local_name}],
                "aliases": {local_name: module_name},
            }
        )
        return metadata
    from_match = re.match(r"from\s+([A-Za-z0-9_\\.]+)\s+import\s+(.+)", stripped)
    if from_match:
        module_name = from_match.group(1)
        metadata["style"] = "from"
        metadata["module"] = module_name
        imported = name.rsplit(".", 1)[-1]
        py_imports: List[Dict[str, str]] = []
        py_aliases: Dict[str, str] = {}
        for part in _split_import_parts(from_match.group(2)):
            item, alias = _split_alias(part, alias_words=("as",))
            local_name = alias or item.rsplit(".", 1)[-1]
            qualified = f"{module_name}.{item}" if module_name else item
            py_imports.append({"name": item, "local": local_name, "qualified": qualified})
            if local_name != qualified:
                py_aliases[local_name] = qualified
            if item == imported or item == name:
                metadata["imported_name"] = item
                metadata["local_name"] = local_name
        metadata["imports"] = py_imports
        if py_aliases:
            metadata["aliases"] = py_aliases
        return metadata
    import_match = re.match(r"import\s+(.+?)\s+from\s+['\"]([^'\"]+)['\"]", stripped)
    if import_match:
        metadata["style"] = "es"
        metadata["module"] = import_match.group(2)
        spec = import_match.group(1).removeprefix("type ").strip()
        es_imports: List[Dict[str, object]] = []
        es_aliases: Dict[str, str] = {}
        named_spec = spec
        if spec.startswith("* as "):
            local_name = spec.removeprefix("* as ").strip()
            metadata["namespace"] = local_name
            es_imports.append({"name": "*", "local": local_name})
            es_aliases[local_name] = "*"
            named_spec = ""
        elif not spec.startswith("{"):
            default_name = spec.split(",", 1)[0].strip()
            if default_name:
                metadata["default"] = default_name
                es_imports.append({"name": "default", "local": default_name})
            named_spec = spec.split(",", 1)[1].strip() if "," in spec else ""
        if "{" in named_spec and "}" in named_spec:
            named_spec = named_spec[named_spec.find("{") + 1 : named_spec.rfind("}")]
        for part in _split_import_parts(named_spec.strip("{}")):
            item = part.removeprefix("type ").strip()
            item, alias = _split_alias(item, alias_words=("as",))
            if not item:
                continue
            local_name = alias or item
            es_imports.append(
                {
                    "name": item,
                    "local": local_name,
                    "type_only": part.lstrip().startswith("type "),
                }
            )
            if local_name != item:
                es_aliases[local_name] = item
            if item == metadata["imported_name"] or item == name:
                metadata["imported_name"] = item
                metadata["local_name"] = local_name
        metadata["imports"] = es_imports
        if es_aliases:
            metadata["aliases"] = es_aliases
        return metadata
    simple_import_match = re.match(r"import\s+(.+)", stripped)
    if simple_import_match:
        simple_imports: List[Dict[str, str]] = []
        simple_aliases: Dict[str, str] = {}
        for part in _split_import_parts(simple_import_match.group(1)):
            item, alias = _split_alias(part, alias_words=("as",))
            local_name = alias or item.split(".", 1)[0]
            simple_imports.append({"name": item, "local": local_name})
            if local_name != item:
                simple_aliases[local_name] = item
            if item == name:
                metadata["imported_name"] = item.rsplit(".", 1)[-1]
                metadata["local_name"] = local_name
                metadata["module"] = item
        metadata["style"] = "import"
        metadata["imports"] = simple_imports
        if simple_aliases:
            metadata["aliases"] = simple_aliases
        return metadata
    alias_match = re.match(r"import\s+([A-Za-z0-9_\\.]+)\s+as\s+([A-Za-z0-9_]+)", stripped)
    if alias_match:
        metadata["imported_name"] = alias_match.group(1).rsplit(".", 1)[-1]
        metadata["local_name"] = alias_match.group(2)
        metadata["module"] = alias_match.group(1)
    return metadata


def _split_import_parts(raw: str) -> List[str]:
    cleaned = raw.replace("(", "").replace(")", "")
    return [part.strip() for part in cleaned.split(",") if part.strip()]


def _split_alias(part: str, *, alias_words: tuple[str, ...]) -> tuple[str, str]:
    for word in alias_words:
        marker = f" {word} "
        if marker in part:
            left, right = part.split(marker, 1)
            return left.strip(), right.strip()
    if ":" in part:
        left, right = part.split(":", 1)
        return left.strip(), right.strip()
    return part.strip(), ""


def _collect_import_nodes(node: Node, result: List[Node]) -> None:
    if node.type in _IMPORT_NODE_TYPES:
        result.append(node)
    for child in node.children:
        _collect_import_nodes(child, result)


def _match_import_node(name: str, candidates: List[Node], lines: List[str]) -> Optional[Node]:
    needles = {
        name,
        name.rsplit(".", 1)[-1],
        name.rsplit("/", 1)[-1],
        name.strip("\"'`"),
    }
    needles = {needle for needle in needles if needle}
    for node in candidates:
        source = _source_of(node, lines)
        if any(needle in source for needle in needles):
            return node
    return candidates[0] if len(candidates) == 1 else None


def _fallback_import_line(name: str, lines: List[str]) -> tuple[int, int, str]:
    needles = (
        name,
        name.rsplit(".", 1)[-1],
        name.rsplit("/", 1)[-1],
    )
    for index, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        if any(needle and needle in stripped for needle in needles) and (
            "import" in stripped
            or "require" in stripped
            or stripped.startswith("use ")
            or stripped.startswith("#include")
            or stripped.startswith("using ")
        ):
            return index, index, line
    return 1, 1, ""


def _extract_jsdoc(node: Node, lines: List[str]) -> str:
    start = node.start_point[0]
    if start == 0:
        return ""
    prev_line = lines[start - 1].strip() if start - 1 < len(lines) else ""
    if prev_line.endswith("*/"):
        doc_lines: List[str] = []
        i = start - 1
        while i >= 0:
            line = lines[i].strip()
            doc_lines.insert(0, line)
            if line.startswith("/**") or line.startswith("/*"):
                break
            i -= 1
        text = "\n".join(doc_lines)
        text = text.lstrip("/*").rstrip("*/").strip()
        cleaned: List[str] = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("* "):
                line = line[2:]
            elif line == "*":
                line = ""
            cleaned.append(line)
        return "\n".join(cleaned).strip()
    return ""


class TreeSitterParser(BaseParser):
    def __init__(self, config: LanguageConfig) -> None:
        self._config = config
        self.language = config.name
        self.extensions = config.extensions

    @property
    def config(self) -> LanguageConfig:
        return self._config

    @property
    def extra_excluded_dirs(self) -> FrozenSet[str]:
        return self._config.extra_excluded_dirs

    def parse(self, path: Path, root_dir: Path) -> ParsedFile:
        rel_path = to_repo_relative(path, root_dir)
        stat = path.stat()
        source = path.read_text(encoding="utf-8")
        parsed = ParsedFile(
            rel_path=rel_path,
            abs_path=str(path.resolve()),
            sha256=sha256_text(source),
            mtime=stat.st_mtime,
            size=stat.st_size,
            language=self._config.name,
        )

        if self._config.name == "go":
            _GO_MODULE.set(_go_module_for(path, root_dir))
        suffix = path.suffix
        lang = self._config.lang_map.get(suffix)
        if lang is None:
            lang = next(iter(self._config.lang_map.values()))
        parser = Parser(lang)
        tree = parser.parse(source.encode("utf-8"))
        if tree.root_node.has_error:
            error_node = _find_first_error(tree.root_node)
            if error_node and error_node.type == "ERROR" and tree.root_node.child_count <= 1:
                parsed.parse_status = "error"
                line = error_node.start_point[0] + 1
                parsed.parse_error = f"Syntax error at line {line}"
                return parsed

        lines = source.splitlines()
        file_is_test = self._file_is_test(rel_path)

        if self._config.extract_imports_fn:
            parsed.imports = self._config.extract_imports_fn(tree.root_node)
            parsed.import_records = _extract_import_records(
                tree.root_node,
                lines,
                parsed.imports,
            )
        self._extract_symbols(
            tree.root_node,
            rel_path,
            lines,
            parsed.symbols,
            file_is_test,
        )
        parsed.module_calls = self._extract_module_calls(tree.root_node, lines)
        return parsed

    def module_name_from_relpath(self, rel_path: str) -> Optional[str]:
        if self._config.module_name_fn:
            return self._config.module_name_fn(rel_path)
        for ext in self._config.extensions:
            if rel_path.endswith(ext):
                return rel_path[: -len(ext)].replace("/", ".")
        return rel_path.replace("/", ".")

    def resolve_local_import(
        self,
        import_name: str,
        module_to_file_id: Dict[str, str],
        current_module: Optional[str],
    ) -> Optional[str]:
        if self._config.resolve_import_fn:
            return self._config.resolve_import_fn(
                import_name,
                module_to_file_id,
                current_module,
            )
        return None

    def _file_is_test(self, rel_path: str) -> bool:
        name = Path(rel_path).stem
        for prefix in self._config.test_dir_prefixes:
            if rel_path.startswith(prefix):
                return True
        for pattern in ("/__tests__/", "/__test__/"):
            if pattern in rel_path:
                return True
        for suffix in self._config.test_file_suffixes:
            if name.endswith(suffix):
                return True
        if name.startswith("test_"):
            return True
        return False

    def _extract_symbols(
        self,
        root: Node,
        rel_path: str,
        lines: List[str],
        symbols: List[ParsedSymbol],
        file_is_test: bool,
        parent_class_id: Optional[str] = None,
        class_name: Optional[str] = None,
        class_map: Optional[Dict[str, str]] = None,
    ) -> None:
        cfg = self._config
        top_level = class_map is None
        if class_map is None:
            class_map = {}

        for child in root.children:
            if child.type in cfg.class_types:
                self._extract_class(
                    child,
                    rel_path,
                    lines,
                    symbols,
                    file_is_test,
                    class_map,
                )
            elif child.type in cfg.function_types:
                self._extract_function(
                    child,
                    rel_path,
                    lines,
                    symbols,
                    file_is_test,
                    parent_class_id,
                    class_name,
                    class_map,
                )
            elif child.type in cfg.class_wrapper_types:
                for spec in child.children:
                    if spec.type in cfg.class_types:
                        self._extract_class(spec, rel_path, lines, symbols, file_is_test, class_map)
            elif cfg.export_type and child.type == cfg.export_type:
                self._extract_symbols(
                    child,
                    rel_path,
                    lines,
                    symbols,
                    file_is_test,
                    parent_class_id,
                    class_name,
                    class_map,
                )
            elif child.type in cfg.declaration_wrapper_types:
                if child.type in {"block", "suite"}:
                    self._extract_symbols(
                        child,
                        rel_path,
                        lines,
                        symbols,
                        file_is_test,
                        parent_class_id,
                        class_name,
                        class_map,
                    )
                    continue
                targets: list[Node] = []
                for field in ("body", "consequence", "alternative", "handler"):
                    target = child.child_by_field_name(field)
                    if target is not None:
                        targets.append(target)
                targets.extend(
                    nested
                    for nested in child.children
                    if nested.type
                    in {
                        "block",
                        "suite",
                        "except_clause",
                        "else_clause",
                        "finally_clause",
                    }
                    and nested not in targets
                )
                for target in targets:
                    self._extract_symbols(
                        target,
                        rel_path,
                        lines,
                        symbols,
                        file_is_test,
                        parent_class_id,
                        class_name,
                        class_map,
                    )
            elif self._assigned_function(child) is not None:
                self._extract_assigned_function(
                    child,
                    rel_path,
                    lines,
                    symbols,
                    file_is_test,
                )
            elif child.type in cfg.lambda_decl_types:
                self._extract_arrow_functions(
                    child,
                    rel_path,
                    lines,
                    symbols,
                    file_is_test,
                )
                if cfg.nested_functions:
                    self._walk_non_function_declarators(
                        child, rel_path, lines, symbols, file_is_test
                    )
            elif child.type in cfg.impl_types:
                self._extract_impl_block(
                    child,
                    rel_path,
                    lines,
                    symbols,
                    file_is_test,
                    class_map,
                )
            elif cfg.decorator_wrapper_type and child.type == cfg.decorator_wrapper_type:
                self._extract_symbols(
                    child,
                    rel_path,
                    lines,
                    symbols,
                    file_is_test,
                    parent_class_id,
                    class_name,
                    class_map,
                )
            elif child.type in cfg.macro_call_types:
                inner = self._reparse_macro_items(child)
                if inner is not None:
                    self._extract_symbols(
                        inner,
                        rel_path,
                        lines,
                        symbols,
                        file_is_test,
                        parent_class_id,
                        class_name,
                        class_map,
                    )
            elif cfg.nested_functions:
                self._walk_nested_functions(child, rel_path, lines, symbols, file_is_test)

        if top_level:
            self._fixup_methods(symbols, class_map)
            if cfg.nested_functions or cfg.repeatable_definitions:
                self._separate_duplicate_ids(symbols)
            if cfg.repeatable_definitions:
                symbols.sort(key=lambda symbol: symbol.parent_symbol_id is not None)

    def _extract_class(
        self,
        node: Node,
        rel_path: str,
        lines: List[str],
        symbols: List[ParsedSymbol],
        file_is_test: bool,
        class_map: Dict[str, str],
    ) -> None:
        cfg = self._config
        name = _name_of(node, cfg.class_name_field)
        if not name:
            return
        effective_node = node
        if (
            cfg.decorator_wrapper_type
            and node.parent
            and node.parent.type == cfg.decorator_wrapper_type
        ):
            effective_node = node.parent
        start_line = effective_node.start_point[0] + 1
        end_line = effective_node.end_point[0] + 1
        source = _symbol_source(effective_node, lines)
        base_refs = self._extract_base_references(node, lines)
        call_refs = self._extract_call_references(node, lines)
        decorator_refs = self._extract_decorator_references(effective_node, node, lines)
        bases = sorted({ref.name for ref in base_refs})
        calls = sorted({ref.name for ref in call_refs})
        decorators = sorted({ref.name for ref in decorator_refs})
        kind = "class"

        class_symbol = ParsedSymbol(
            node_id=symbol_node_id(rel_path, kind, name),
            kind=kind,
            name=name,
            file_path=rel_path,
            start_line=start_line,
            end_line=end_line,
            signature=_signature_from_node(node, lines),
            docstring=self._extract_doc(node, lines),
            source=source,
            source_hash=sha256_text(source),
            calls=calls,
            bases=bases,
            decorators=decorators,
            references=call_refs + base_refs + decorator_refs,
        )
        symbols.append(class_symbol)
        class_map[name] = class_symbol.node_id

        body = node.child_by_field_name(cfg.class_body_field)
        if not body and cfg.class_body_type:
            for child in node.children:
                if child.type == cfg.class_body_type:
                    body = child
                    break
        if body:
            members = list(body.children)
            for wrapper in [c for c in members if c.type in cfg.member_wrapper_types]:
                members.extend(wrapper.children)
            # An enum constant may carry its own class body: `A { int weight() { ... } }`.
            for constant in [c for c in members if c.type == "enum_constant"]:
                members.extend(
                    member
                    for part in constant.children
                    if part.type == "class_body"
                    for member in part.children
                )
            for child in members:
                if child.type in cfg.function_types or child.type in cfg.constructor_types:
                    self._extract_function(
                        child,
                        rel_path,
                        lines,
                        symbols,
                        file_is_test,
                        parent_class_id=class_symbol.node_id,
                        class_name=name,
                    )
                elif cfg.nested_classes and child.type in cfg.class_types:
                    self._extract_class(child, rel_path, lines, symbols, file_is_test, class_map)
                elif cfg.decorator_wrapper_type and child.type == cfg.decorator_wrapper_type:
                    for inner in child.children:
                        if inner.type in cfg.function_types:
                            self._extract_function(
                                inner,
                                rel_path,
                                lines,
                                symbols,
                                file_is_test,
                                parent_class_id=class_symbol.node_id,
                                class_name=name,
                            )

    def _extract_function(
        self,
        node: Node,
        rel_path: str,
        lines: List[str],
        symbols: List[ParsedSymbol],
        file_is_test: bool,
        parent_class_id: Optional[str] = None,
        class_name: Optional[str] = None,
        class_map: Optional[Dict[str, str]] = None,
    ) -> None:
        cfg = self._config
        name = _name_of(node, cfg.class_name_field)
        if node.type in cfg.constructor_types:
            name = "<init>"
        if not name:
            self._extract_nested_functions(node, rel_path, lines, symbols, file_is_test)
            return
        effective_node = node
        if (
            cfg.decorator_wrapper_type
            and node.parent
            and node.parent.type == cfg.decorator_wrapper_type
        ):
            effective_node = node.parent
        start_line = effective_node.start_point[0] + 1
        end_line = effective_node.end_point[0] + 1
        source = _symbol_source(effective_node, lines)

        if cfg.method_receiver_field and not parent_class_id:
            receiver = node.child_by_field_name(cfg.method_receiver_field)
            if receiver:
                recv_type = self._receiver_type_name(receiver)
                if recv_type:
                    parent_class_id = (class_map or {}).get(recv_type)
                    class_name = recv_type

        if parent_class_id or class_name:
            kind = "method"
            display_name = f"{class_name}.{name}" if class_name else name
        else:
            kind = "function"
            display_name = name

        call_refs = self._extract_call_references(
            node, lines, include_nested=True
        ) + self._extract_definition_time_calls(node, effective_node, lines)
        decorator_refs = self._extract_decorator_references(effective_node, node, lines)
        calls = sorted({ref.name for ref in call_refs})
        decorators = sorted({ref.name for ref in decorator_refs})
        is_test = (
            file_is_test
            and kind in {"function", "method"}
            and any(name.startswith(p) for p in cfg.test_name_prefixes)
        )
        test_refs = [
            ParsedReference(
                kind="test",
                name=ref.name,
                start_line=ref.start_line,
                end_line=ref.end_line,
                source=ref.source,
                metadata={**ref.metadata, "via": "call"},
            )
            for ref in call_refs
            if is_test
        ]

        symbols.append(
            ParsedSymbol(
                node_id=symbol_node_id(rel_path, kind, display_name),
                kind=kind,
                name=display_name,
                file_path=rel_path,
                start_line=start_line,
                end_line=end_line,
                signature=_signature_from_node(node, lines),
                docstring=self._extract_doc(node, lines),
                source=source,
                source_hash=sha256_text(source),
                parent_symbol_id=parent_class_id,
                calls=calls,
                decorators=decorators,
                references=call_refs + decorator_refs + test_refs,
                is_test=is_test,
            )
        )
        self._extract_nested_functions(node, rel_path, lines, symbols, file_is_test)

    def _extract_arrow_functions(
        self,
        node: Node,
        rel_path: str,
        lines: List[str],
        symbols: List[ParsedSymbol],
        file_is_test: bool,
    ) -> None:
        cfg = self._config
        for child in node.children:
            if child.type != "variable_declarator":
                continue
            name = _name_of(child)
            if not name:
                continue
            value = child.child_by_field_name("value")
            if not value or not (
                value.type == cfg.lambda_value_type or value.type in cfg.function_value_types
            ):
                continue
            start_line = child.start_point[0] + 1
            end_line = child.end_point[0] + 1
            source = _symbol_source(child, lines)
            call_refs = self._extract_call_references(value, lines, include_nested=True)
            self._walk_call_references(
                value.child_by_field_name("parameters"), lines, call_refs, True
            )
            calls = sorted({ref.name for ref in call_refs})
            is_test = file_is_test and any(name.startswith(p) for p in cfg.test_name_prefixes)
            test_refs = [
                ParsedReference(
                    kind="test",
                    name=ref.name,
                    start_line=ref.start_line,
                    end_line=ref.end_line,
                    source=ref.source,
                    metadata={**ref.metadata, "via": "call"},
                )
                for ref in call_refs
                if is_test
            ]

            symbols.append(
                ParsedSymbol(
                    node_id=symbol_node_id(rel_path, "function", name),
                    kind="function",
                    name=name,
                    file_path=rel_path,
                    start_line=start_line,
                    end_line=end_line,
                    signature=_signature_from_node(child, lines),
                    docstring="",
                    source=source,
                    source_hash=sha256_text(source),
                    calls=calls,
                    references=call_refs + test_refs,
                    is_test=is_test,
                )
            )
            self._extract_nested_functions(value, rel_path, lines, symbols, file_is_test)

    def _extract_assigned_function(
        self,
        statement: Node,
        rel_path: str,
        lines: List[str],
        symbols: List[ParsedSymbol],
        file_is_test: bool,
    ) -> None:
        """Index ``obj.name = function () {}``, ``exports.x = ...``, ``X.prototype.m = ...``."""
        assigned = self._assigned_function(statement)
        if assigned is None:
            return
        left, value = assigned
        name = re.sub(r"\s+", "", _node_text(left))
        if not name or len(name) > 200:
            return
        source = _symbol_source(statement, lines)
        call_refs = self._extract_call_references(value, lines, include_nested=True)
        self._walk_call_references(value.child_by_field_name("parameters"), lines, call_refs, True)
        cfg = self._config
        is_test = file_is_test and any(name.startswith(p) for p in cfg.test_name_prefixes)
        test_refs = [
            ParsedReference(
                kind="test",
                name=ref.name,
                start_line=ref.start_line,
                end_line=ref.end_line,
                source=ref.source,
                metadata={**ref.metadata, "via": "call"},
            )
            for ref in call_refs
            if is_test
        ]
        symbols.append(
            ParsedSymbol(
                node_id=symbol_node_id(rel_path, "function", name),
                kind="function",
                name=name,
                file_path=rel_path,
                start_line=statement.start_point[0] + 1,
                end_line=statement.end_point[0] + 1,
                signature=_signature_from_node(statement, lines),
                docstring="",
                source=source,
                source_hash=sha256_text(source),
                calls=sorted({ref.name for ref in call_refs}),
                references=call_refs + test_refs,
                is_test=is_test,
            )
        )
        self._extract_nested_functions(value, rel_path, lines, symbols, file_is_test)

    def _extract_nested_functions(
        self,
        owner: Node,
        rel_path: str,
        lines: List[str],
        symbols: List[ParsedSymbol],
        file_is_test: bool,
    ) -> None:
        """Index named functions declared inside ``owner`` at any depth.

        Each nested function becomes a symbol with its own calls. The enclosing function
        keeps those calls too, so a caller of a helper is still found through its enclosing
        function. A nested function emits its own nested functions, so the walk stops at it.
        Classes are not entered.
        """
        if not self._config.nested_functions:
            return
        self._walk_nested_functions(owner, rel_path, lines, symbols, file_is_test)

    def _walk_nested_functions(
        self,
        node: Node,
        rel_path: str,
        lines: List[str],
        symbols: List[ParsedSymbol],
        file_is_test: bool,
    ) -> None:
        cfg = self._config
        for child in node.children:
            if child.type in cfg.class_types or child.type == "method_definition":
                continue
            if child.type in cfg.function_types:
                self._extract_function(child, rel_path, lines, symbols, file_is_test)
            elif child.type in cfg.lambda_decl_types:
                self._extract_arrow_functions(child, rel_path, lines, symbols, file_is_test)
                self._walk_non_function_declarators(child, rel_path, lines, symbols, file_is_test)
            elif self._assigned_function(child) is not None:
                self._extract_assigned_function(child, rel_path, lines, symbols, file_is_test)
            else:
                self._walk_nested_functions(child, rel_path, lines, symbols, file_is_test)

    def _walk_non_function_declarators(
        self,
        declaration: Node,
        rel_path: str,
        lines: List[str],
        symbols: List[ParsedSymbol],
        file_is_test: bool,
    ) -> None:
        """Look for nested functions in ``const x = call(() => { function h() {} })``."""
        for declarator in declaration.children:
            if declarator.type == "variable_declarator" and not self._function_declarator(
                declarator
            ):
                self._walk_nested_functions(declarator, rel_path, lines, symbols, file_is_test)

    def _separate_duplicate_ids(self, symbols: List[ParsedSymbol]) -> None:
        """Give a repeated node id its start line, so neither symbol overwrites the other."""
        seen: set[str] = set()
        for symbol in symbols:
            if symbol.node_id in seen:
                symbol.node_id = f"{symbol.node_id}@{symbol.start_line}"
            seen.add(symbol.node_id)

    def _extract_impl_block(
        self,
        node: Node,
        rel_path: str,
        lines: List[str],
        symbols: List[ParsedSymbol],
        file_is_test: bool,
        class_map: Dict[str, str],
    ) -> None:
        cfg = self._config
        type_node = node.child_by_field_name(cfg.impl_type_field)
        impl_name = _type_name(type_node) if type_node else ""
        if not impl_name:
            return
        parent_id = class_map.get(impl_name)
        body = node.child_by_field_name(cfg.impl_body_field)
        if body:
            for child in body.children:
                if child.type in cfg.function_types:
                    self._extract_function(
                        child,
                        rel_path,
                        lines,
                        symbols,
                        file_is_test,
                        parent_class_id=parent_id,
                        class_name=impl_name,
                    )

    def _extract_base_references(self, node: Node, lines: List[str]) -> List[ParsedReference]:
        cfg = self._config
        refs: List[ParsedReference] = []
        seen: set[tuple[str, int, int]] = set()

        def collect(candidate: Optional[Node]) -> None:
            if candidate is None:
                return
            if candidate.type in cfg.heritage_ident_types:
                name = _node_text(candidate)
                key = (name, candidate.start_point[0], candidate.end_point[0])
                if name and key not in seen:
                    seen.add(key)
                    refs.append(
                        _reference_from_node(
                            kind="inherits",
                            name=name,
                            node=candidate,
                            lines=lines,
                        )
                    )
                return
            for child in candidate.children:
                collect(child)

        if cfg.superclass_field:
            collect(node.child_by_field_name(cfg.superclass_field))
        if cfg.interfaces_field:
            collect(node.child_by_field_name(cfg.interfaces_field))
        if cfg.heritage_type:
            for child in node.children:
                if child.type == cfg.heritage_type:
                    collect(child)
        return refs

    def _collect_ident_names(self, node: Node, names: Set[str]) -> None:
        cfg = self._config
        if node.type in cfg.heritage_ident_types:
            names.add(_node_text(node))
        for child in node.children:
            self._collect_ident_names(child, names)

    def _extract_call_references(
        self,
        node: Node,
        lines: List[str],
        *,
        include_nested: bool = False,
    ) -> List[ParsedReference]:
        refs: List[ParsedReference] = []
        body = node.child_by_field_name("body")
        self._walk_call_references(body if body else node, lines, refs, include_nested)
        return refs

    def _extract_module_calls(self, root: Node, lines: List[str]) -> List[ParsedReference]:
        """Calls outside every function and class: the file's own top-level statements.

        Function and class bodies belong to their symbols, and a decorated definition's
        decorator calls belong to the decorated function, so none of them are walked here.
        """
        cfg = self._config
        stop = cfg.function_boundary_types | cfg.function_types | cfg.class_types
        if cfg.decorator_wrapper_type:
            stop = stop | {cfg.decorator_wrapper_type}
        refs: List[ParsedReference] = []
        self._walk_call_references(root, lines, refs, False, stop, self._owned_by_a_symbol)
        return refs

    def _owned_by_a_symbol(self, node: Node) -> bool:
        """A top-level statement whose function became a symbol, so its calls are the symbol's."""
        return self._assigned_function(node) is not None or self._function_declarator(node)

    def _function_declarator(self, node: Node) -> bool:
        if node.type != "variable_declarator" or not _name_of(node):
            return False
        value = node.child_by_field_name("value")
        return value is not None and value.type in self._config.function_value_types

    def _assigned_function(self, statement: Node) -> Optional[tuple[Node, Node]]:
        """``(left, function)`` for ``a.b = function () {}`` or ``a.b = () => {}``, else None."""
        cfg = self._config
        if not cfg.assigned_function_statement or statement.type != cfg.assigned_function_statement:
            return None
        assignment = next(
            (c for c in statement.children if c.type == "assignment_expression"), None
        )
        if assignment is None:
            return None
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or right is None:
            return None
        if left.type != "member_expression" or right.type not in cfg.function_value_types:
            return None
        return left, right

    def _extract_definition_time_calls(
        self,
        node: Node,
        effective_node: Node,
        lines: List[str],
    ) -> List[ParsedReference]:
        """Calls that run when a function is defined: decorators, defaults, annotations."""
        refs: List[ParsedReference] = []
        for child in effective_node.children:
            if child.type == "decorator":
                self._walk_call_references(child, lines, refs, True)
        self._walk_call_references(node.child_by_field_name("parameters"), lines, refs, True)
        return refs

    def _walk_call_references(
        self,
        node: Optional[Node],
        lines: List[str],
        refs: List[ParsedReference],
        include_nested: bool = False,
        boundaries: Optional[FrozenSet[str]] = None,
        skip: Optional[Callable[[Node], bool]] = None,
    ) -> None:
        """Collect call references under node.

        Nested function definitions are skipped unless include_nested is set. A
        function symbol sets it, because nested functions are not symbols and their
        calls belong to the enclosing function. A class does not, so it never absorbs
        the calls of its methods.
        """
        if node is None:
            return
        cfg = self._config
        if node.type in cfg.macro_call_types:
            for child in node.children:
                if child.type == "token_tree":
                    self._scan_macro_tokens(child, lines, refs)
            return
        if node.type in cfg.call_types:
            name_node = self._call_name_node(node)
            if name_node:
                name = _node_text(name_node)
                if name:
                    metadata = {"name_node_type": name_node.type}
                    if cfg.call_forms:
                        metadata.update(_call_form(node))
                    refs.append(
                        _reference_from_node(
                            kind="calls",
                            name=name,
                            node=node,
                            lines=lines,
                            metadata=metadata,
                        )
                    )
            else:
                type_node = node.child_by_field_name("type")
                if type_node:
                    name = _node_text(type_node)
                    if name:
                        refs.append(
                            _reference_from_node(
                                kind="calls",
                                name=name,
                                node=node,
                                lines=lines,
                                metadata={"name_node_type": type_node.type},
                            )
                        )
        stop = boundaries if boundaries is not None else cfg.function_boundary_types
        for child in node.children:
            if skip is not None and skip(child):
                continue
            if include_nested or child.type not in stop:
                self._walk_call_references(child, lines, refs, include_nested, boundaries, skip)

    def _reparse_macro_items(self, macro: Node) -> Optional[Node]:
        """Parse the body of an item macro as source code, keeping every line and column.

        ``cfg_time! { pub fn enable_time() {} }`` and ``generate! { impl Trailer { ... } }``
        define real items, but the grammar exposes the body as flat tokens. The body is parsed
        again with blank space before it, so each node keeps its position in the file. A body
        that does not parse cleanly, or that holds no item keyword, is left alone.
        """
        tree = next((child for child in macro.children if child.type == "token_tree"), None)
        if tree is None or tree.text is None or len(tree.text) < 3:
            return None
        inner = tree.text[1:-1]
        if not _ITEM_KEYWORD.search(inner):
            return None
        row, column = tree.start_point
        masked = b"\n" * row + b" " * (column + 1) + inner
        language = next(iter(self._config.lang_map.values()))
        parsed = Parser(language).parse(masked)
        if _contains_error_node(parsed.root_node):
            return None
        return parsed.root_node

    def _scan_macro_tokens(self, tree: Node, lines: List[str], refs: List[ParsedReference]) -> None:
        """Calls inside a macro's argument tokens: a name directly followed by ``( ... )``.

        A macro argument is not parsed as an expression, so ``println!("{}", f(x))`` holds the
        tokens ``f`` and ``(x)`` and no call node. A nested macro (``name!(...)``) has a ``!``
        between them, and ``fn name(...)`` is a definition, so neither counts.
        """
        children = tree.children
        for index, child in enumerate(children):
            if child.type == "token_tree":
                self._scan_macro_tokens(child, lines, refs)
            elif child.type == "identifier" and index + 1 < len(children):
                following = children[index + 1]
                before = children[index - 1].type if index else ""
                if (
                    following.type == "token_tree"
                    and following.text is not None
                    and following.text.startswith(b"(")
                    and before != "fn"
                ):
                    metadata = {"name_node_type": "identifier", "via": "macro"}
                    if self._config.call_forms:
                        metadata.update(_token_call_form(children, index))
                    refs.append(
                        _reference_from_node(
                            kind="calls",
                            name=_node_text(child),
                            node=child,
                            lines=lines,
                            metadata=metadata,
                        )
                    )

    def _call_name_node(self, node: Node) -> Optional[Node]:
        fn = node.child_by_field_name("function")
        if not fn:
            fn = node.child_by_field_name("name")
        if not fn:
            return None
        if fn.type == "generic_function":
            inner = fn.child_by_field_name("function")
            if inner is None:
                return None
            fn = inner
        if fn.type == "identifier":
            return fn
        if fn.type == "member_expression":
            return fn.child_by_field_name("property")
        if fn.type == "field_access":
            return fn.child_by_field_name("field")
        if fn.type == "field_expression":
            return fn.child_by_field_name("field")
        if fn.type == "scoped_identifier":
            return fn.child_by_field_name("name")
        if fn.type == "selector_expression":
            return fn.child_by_field_name("field")
        if fn.type == "attribute":
            return fn.child_by_field_name("attribute")
        return None

    def _extract_doc(self, node: Node, lines: List[str]) -> str:
        if self._config.extract_doc_fn:
            return self._config.extract_doc_fn(node, lines)
        return _extract_jsdoc(node, lines)

    def _extract_decorator_references(
        self,
        effective_node: Node,
        node: Node,
        lines: List[str],
    ) -> List[ParsedReference]:
        """Extract decorator occurrence records when the symbol is wrapped."""
        decorators: List[ParsedReference] = []
        for child in effective_node.children:
            if child.type == "decorator":
                text = _node_text(child).lstrip("@").split("(")[0].strip()
                if text:
                    decorators.append(
                        _reference_from_node(
                            kind="decorates",
                            name=text,
                            node=child,
                            lines=lines,
                        )
                    )
        return sorted(decorators, key=lambda ref: (ref.start_line, ref.name))

    def _receiver_type_name(self, receiver: Node) -> str:
        for child in receiver.children:
            if child.type == "parameter_declaration":
                type_node = child.child_by_field_name("type")
                if type_node:
                    if type_node.type == "pointer_type":
                        for inner in type_node.children:
                            if inner.type == "type_identifier":
                                return _node_text(inner)
                            if inner.type == "generic_type":
                                return _type_name(inner)
                    elif type_node.type == "generic_type":
                        return _type_name(type_node)
                    elif type_node.type == "type_identifier":
                        return _node_text(type_node)
        return ""

    def _fixup_methods(
        self,
        symbols: List[ParsedSymbol],
        class_map: Dict[str, str],
    ) -> None:
        for sym in symbols:
            if sym.kind == "method" and not sym.parent_symbol_id:
                class_name = sym.name.split(".")[0] if "." in sym.name else None
                if class_name and class_name in class_map:
                    sym.parent_symbol_id = class_map[class_name]
