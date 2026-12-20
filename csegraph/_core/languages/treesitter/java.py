from __future__ import annotations

from typing import Optional

from tree_sitter import Node

from csegraph._core.languages.treesitter.nodes import node_text


def _java_type_name(node: Optional[Node]) -> str:
    """The bare class name in a declared type: ``List`` for ``List<String>``; empty for ``var``,
    primitives, and arrays, which carry no repository class."""
    for _ in range(6):
        if node is None:
            return ""
        if node.type == "type_identifier":
            text = node_text(node)
            return "" if text == "var" else text
        if node.type == "generic_type":
            node = next((c for c in node.children if c.is_named), None)
        elif node.type == "scoped_type_identifier":
            names = [c for c in node.children if c.type == "type_identifier"]
            node = names[-1] if names else None
        else:
            return ""
    return ""


def java_receiver_type(call: Node, receiver: Node) -> str:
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
        return _java_declared_type(call, node_text(receiver))
    if receiver.type == "field_access":
        owner = receiver.child_by_field_name("object")
        field = receiver.child_by_field_name("field")
        if owner is not None and owner.type == "this" and field is not None:
            return _java_declared_type(call, node_text(field), fields_only=True)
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
                        if declared is not None and node_text(declared) == name:
                            return _java_type_name(parameter.child_by_field_name("type"))
            if kind == "enhanced_for_statement":
                declared = scope.child_by_field_name("name")
                if declared is not None and node_text(declared) == name:
                    return _java_type_name(scope.child_by_field_name("type"))
            if kind == "catch_clause":
                for catch in scope.children:
                    if catch.type == "catch_formal_parameter":
                        declared = catch.child_by_field_name("name")
                        if declared is not None and node_text(declared) == name:
                            types = [c for c in catch.children if c.type == "catch_type"]
                            if not types:
                                return ""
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
                            if declared is not None and node_text(declared) == name:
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
                    if declared is not None and node_text(declared) == name:
                        return _java_type_name(member.child_by_field_name("type"))
        scope = scope.parent
    return ""
