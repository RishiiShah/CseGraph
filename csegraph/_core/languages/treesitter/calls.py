from __future__ import annotations

from typing import Callable, Dict, FrozenSet, List, Optional

from tree_sitter import Node

from csegraph._core.languages.treesitter.config import LanguageConfig
from csegraph._core.languages.treesitter.go import go_call_form
from csegraph._core.languages.treesitter.java import java_receiver_type
from csegraph._core.languages.treesitter.macros import MacroMixin
from csegraph._core.languages.treesitter.nodes import name_of, node_text, reference_from_node
from csegraph._core.languages.types import ParsedReference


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
        text = node_text(receiver)
        last = text.rsplit(".", 1)[-1]
        typed_receivers = {
            "identifier",
            "type_identifier",
            "field_access",
            "scoped_type_identifier",
        }
        if receiver.type in typed_receivers and last[:1].isupper():
            return {"form": "path", "qualifier": last}
        declared = java_receiver_type(node, receiver)
        return {"form": "member", "receiver_type": declared} if declared else {"form": "member"}
    function = node.child_by_field_name("function")
    while function is not None and function.type == "generic_function":
        function = function.child_by_field_name("function")
    if function is None:
        return {}
    if function.type == "selector_expression":
        return go_call_form(node, function)
    if function.type == "field_expression":
        value = function.child_by_field_name("value")
        if value is not None and value.type == "self":
            return {"form": "self"}
        return {"form": "member"}
    if function.type == "scoped_identifier":
        path = function.child_by_field_name("path")
        return {"form": "path", "qualifier": node_text(path) if path is not None else ""}
    return {"form": "free"}


class CallMixin(MacroMixin):
    _config: LanguageConfig

    def _extract_base_references(self, node: Node, lines: List[str]) -> List[ParsedReference]:
        cfg = self._config
        refs: List[ParsedReference] = []
        seen: set[tuple[str, int, int]] = set()

        def collect(candidate: Optional[Node]) -> None:
            if candidate is None:
                return
            if candidate.type in cfg.heritage_ident_types:
                name = node_text(candidate)
                key = (name, candidate.start_point[0], candidate.end_point[0])
                if name and key not in seen:
                    seen.add(key)
                    refs.append(
                        reference_from_node(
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
        heritage_types = cfg.heritage_types | ({cfg.heritage_type} if cfg.heritage_type else set())
        if heritage_types:
            for child in node.children:
                if child.type in heritage_types:
                    collect(child)
        return refs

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
        if node.type != "variable_declarator" or not name_of(node):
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
                name = node_text(name_node)
                if name:
                    metadata = {"name_node_type": name_node.type}
                    if cfg.call_forms:
                        metadata.update(_call_form(node))
                    refs.append(
                        reference_from_node(
                            kind="calls",
                            name=name,
                            node=node,
                            lines=lines,
                            metadata=metadata,
                        )
                    )
            else:
                type_node = node.child_by_field_name("type")
                if type_node is None and node.type == "object_creation_expression":
                    type_node = next(
                        (c for c in node.named_children if c.type in {"name", "qualified_name"}),
                        None,
                    )
                if type_node:
                    if type_node.type == "qualified_name":
                        type_node = type_node.child_by_field_name("name") or type_node
                    name = node_text(type_node)
                    if name:
                        refs.append(
                            reference_from_node(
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

    def _call_name_node(self, node: Node) -> Optional[Node]:
        fn = node.child_by_field_name("function")
        if not fn:
            fn = node.child_by_field_name("name")
        if not fn:
            fn = node.child_by_field_name("method")
        if not fn and node.type == "call_expression" and node.named_children:
            fn = node.named_children[0]
        if not fn:
            return None
        if fn.type == "generic_function":
            inner = fn.child_by_field_name("function")
            if inner is None:
                return None
            fn = inner
        if fn.type in {"identifier", "name", "simple_identifier", "constant"}:
            return fn
        if fn.type in {"member_expression", "member_access_expression"}:
            return fn.child_by_field_name("property") or fn.child_by_field_name("name")
        if fn.type == "field_access":
            return fn.child_by_field_name("field")
        if fn.type == "field_expression":
            return fn.child_by_field_name("field")
        if fn.type in {"scoped_identifier", "qualified_identifier", "qualified_name"}:
            return fn.child_by_field_name("name") or fn
        if fn.type == "selector_expression":
            return fn.child_by_field_name("field")
        if fn.type == "attribute":
            return fn.child_by_field_name("attribute")
        if fn.type == "navigation_expression":
            suffix = fn.child_by_field_name("suffix")
            if suffix is not None:
                return suffix.child_by_field_name("suffix") or suffix
            for child in reversed(fn.named_children):
                if child.type in {"identifier", "simple_identifier"}:
                    return child
        return None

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
                text = node_text(child).lstrip("@").split("(")[0].strip()
                if text:
                    decorators.append(
                        reference_from_node(
                            kind="decorates",
                            name=text,
                            node=child,
                            lines=lines,
                        )
                    )
        return sorted(decorators, key=lambda ref: (ref.start_line, ref.name))
