from __future__ import annotations

import re
from contextvars import ContextVar
from pathlib import Path
from typing import Dict, Optional

from tree_sitter import Node

from csegraph._core.languages.treesitter.nodes import node_text

# The Go module the file being parsed belongs to: (module path, module directory relative to the
# repository root). Held in a context variable so it needs no state on the shared parser.
GO_MODULE: ContextVar[Optional[tuple[str, str]]] = ContextVar("GO_MODULE", default=None)

_GO_MODULE_LINE = re.compile(r"^\s*module\s+(\S+)", re.MULTILINE)


def go_module_for(path: Path, root_dir: Path) -> Optional[tuple[str, str]]:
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
                import_path = node_text(path_node).strip('"`')
                alias = child.child_by_field_name("name")
                if alias is not None:
                    local = node_text(alias)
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
                    node_text(name) if name is not None else "",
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
            return node_text(node)
        if node.type == "pointer_type":
            node = next((c for c in node.children if c.is_named), None)
        elif node.type == "generic_type":
            node = node.child_by_field_name("type")
        elif node.type == "qualified_type":
            package = node.child_by_field_name("package")
            name = node.child_by_field_name("name")
            if package is None or name is None:
                return ""
            return f"{node_text(package)}.{node_text(name)}"
        else:
            return ""
    return ""


def _go_package_dir(import_path: str) -> str:
    """The repository directory of an import inside this module, else ``<external>``."""
    module = GO_MODULE.get()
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
            fn_name = node_text(function)
            if fn_name == "new":
                args = value.child_by_field_name("arguments")
                if args is not None:
                    first = next((c for c in args.children if c.is_named), None)
                    new_type = _go_type_name(first, imports)
                    if new_type:
                        return new_type
            return f"call:.|{fn_name}"
        if function is not None and function.type == "selector_expression":
            operand = function.child_by_field_name("operand")
            field = function.child_by_field_name("field")
            if operand is not None and field is not None and operand.type == "identifier":
                package = node_text(operand)
                if package in imports:
                    directory = _go_package_dir(imports[package])
                    if directory != "<external>":
                        return f"call:{directory}|{node_text(field)}"
    return ""


def _go_spec_type(spec: Node, name: str, imports: Dict[str, str]) -> Optional[str]:
    """For a ``var`` spec that declares ``name``: its written type, else its value's type.
    None when the spec does not declare ``name``."""
    names = [node_text(c) for c in spec.children if c.type == "identifier"]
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
                names = [node_text(c) for c in declaration.children if c.type == "identifier"]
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
                    names = [node_text(c) for c in left.children if c.type == "identifier"]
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
            if name is None or node_text(name) != owner or body is None:
                continue
            for part in body.children:
                for declaration in part.children:
                    if declaration.type != "field_declaration":
                        continue
                    names = [
                        node_text(c) for c in declaration.children if c.type == "field_identifier"
                    ]
                    if field in names:
                        return _go_type_name(declaration.child_by_field_name("type"), imports)
    return ""


def go_call_form(node: Node, function: Node) -> Dict[str, str]:
    """The form of a Go call: ``free`` (``f()``), ``self`` (the receiver variable), ``path`` (a
    call through an imported package), or ``member`` (any other receiver)."""
    operand = function.child_by_field_name("operand")
    if operand is None:
        return {"form": "member"}
    imports = _go_imports(node)
    receiver_name, receiver_type = _go_receiver(node)
    if operand.type == "identifier":
        text = node_text(operand)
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
    if operand.type == "call_expression":
        declared = _go_value_type(operand, imports)
        if declared:
            return {"form": "member", "receiver_type": declared}
    if operand.type == "selector_expression":
        base = operand.child_by_field_name("operand")
        field = operand.child_by_field_name("field")
        if base is not None and field is not None and base.type == "identifier":
            base_name = node_text(base)
            if receiver_name and base_name == receiver_name:
                base_type = receiver_type
            else:
                base_type = _go_declared_type(node, base_name, imports)
            if base_type and not base_type.startswith("call:"):
                declared = _go_field_type(
                    node, base_type.rsplit(".", 1)[-1], node_text(field), imports
                )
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
