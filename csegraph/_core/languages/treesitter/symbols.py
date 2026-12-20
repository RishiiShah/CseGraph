from __future__ import annotations

import re
from typing import Dict, List, Optional

from tree_sitter import Node

from csegraph._core.core.ids import symbol_node_id
from csegraph._core.languages.base import sha256_text
from csegraph._core.languages.treesitter.calls import CallMixin
from csegraph._core.languages.treesitter.nodes import (
    name_of,
    node_text,
    qualified_method_name,
    signature_from_node,
    symbol_source,
    type_name,
)
from csegraph._core.languages.types import ParsedReference, ParsedSymbol


def extract_line_doc(node: Node, lines: List[str], prefixes: tuple[str, ...]) -> str:
    """Collect contiguous preceding comment lines matching ``prefixes``."""
    start = node.start_point[0]
    if start == 0:
        return ""
    doc_lines: List[str] = []
    i = start - 1
    while i >= 0:
        stripped = lines[i].strip() if i < len(lines) else ""
        if not stripped.startswith(prefixes):
            break
        for prefix in prefixes:
            if stripped.startswith(prefix):
                doc_lines.append(stripped[len(prefix) :].lstrip())
                break
        i -= 1
    doc_lines.reverse()
    return "\n".join(doc_lines).strip()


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
            doc_lines.append(line)
            if line.startswith(("/**", "/*")):
                break
            i -= 1
        doc_lines.reverse()
        text = "\n".join(doc_lines)
        if text.startswith("/**"):
            text = text[3:]
        elif text.startswith("/*"):
            text = text[2:]
        if text.endswith("*/"):
            text = text[:-2]
        text = text.strip()
        cleaned: List[str] = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("* "):
                line = line[2:]
            elif line == "*":
                line = ""
            cleaned.append(line)
        return "\n".join(cleaned).strip()
    return extract_line_doc(node, lines, ("///", "//!"))


def _test_references(call_refs: List[ParsedReference]) -> List[ParsedReference]:
    return [
        ParsedReference(
            kind="test",
            name=ref.name,
            start_line=ref.start_line,
            end_line=ref.end_line,
            source=ref.source,
            metadata={**ref.metadata, "via": "call"},
        )
        for ref in call_refs
    ]


class SymbolMixin(CallMixin):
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
                if child.type in {
                    "block",
                    "suite",
                    "preproc_ifdef",
                    "preproc_if",
                    "preproc_else",
                    "preproc_elif",
                    "declaration_list",
                }:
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
        name = name_of(node, cfg.class_name_field)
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
        source = symbol_source(effective_node, lines)
        base_refs = self._extract_base_references(node, lines)
        call_refs = self._extract_call_references(node, lines)
        decorator_refs = self._extract_decorator_references(effective_node, node, lines)
        bases = sorted({ref.name for ref in base_refs})
        calls = sorted({ref.name for ref in call_refs})
        decorators = sorted({ref.name for ref in decorator_refs})
        kind = "class"

        decl_kind = node.child_by_field_name("declaration_kind")
        if decl_kind is not None and node_text(decl_kind) == "extension" and name in class_map:
            class_id = class_map[name]
        else:
            class_symbol = ParsedSymbol(
                node_id=symbol_node_id(rel_path, kind, name),
                kind=kind,
                name=name,
                file_path=rel_path,
                start_line=start_line,
                end_line=end_line,
                signature=signature_from_node(node, lines),
                docstring=self._extract_doc(node, lines),
                source=source,
                source_hash=sha256_text(source),
                calls=calls,
                bases=bases,
                decorators=decorators,
                references=call_refs + base_refs + decorator_refs,
            )
            symbols.append(class_symbol)
            class_id = class_symbol.node_id
            class_map[name] = class_id

        body = node.child_by_field_name(cfg.class_body_field)
        if not body and (cfg.class_body_type or cfg.class_body_types):
            body_types = cfg.class_body_types | (
                {cfg.class_body_type} if cfg.class_body_type else set()
            )
            for child in node.children:
                if child.type in body_types:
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
                        parent_class_id=class_id,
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
                                parent_class_id=class_id,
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
        name = name_of(node, cfg.class_name_field)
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
        source = symbol_source(effective_node, lines)

        if not parent_class_id and not class_name:
            qualified = qualified_method_name(node)
            if qualified is not None:
                class_name, name = qualified
                parent_class_id = (class_map or {}).get(class_name)
            elif node.type == "function_declaration":
                name_node = node.child_by_field_name(cfg.class_name_field)
                for child in node.named_children:
                    if child == name_node:
                        break
                    if child.type == "user_type":
                        ext_type = type_name(child)
                        if ext_type:
                            class_name = ext_type
                            parent_class_id = (class_map or {}).get(ext_type)
                        break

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
        test_refs = _test_references(call_refs) if is_test else []

        symbols.append(
            ParsedSymbol(
                node_id=symbol_node_id(rel_path, kind, display_name),
                kind=kind,
                name=display_name,
                file_path=rel_path,
                start_line=start_line,
                end_line=end_line,
                signature=signature_from_node(node, lines),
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
            name = name_of(child)
            if not name:
                continue
            value = child.child_by_field_name("value")
            if not value or not (
                value.type == cfg.lambda_value_type or value.type in cfg.function_value_types
            ):
                continue
            start_line = child.start_point[0] + 1
            end_line = child.end_point[0] + 1
            source = symbol_source(child, lines)
            call_refs = self._extract_call_references(value, lines, include_nested=True)
            self._walk_call_references(
                value.child_by_field_name("parameters"), lines, call_refs, True
            )
            calls = sorted({ref.name for ref in call_refs})
            is_test = file_is_test and any(name.startswith(p) for p in cfg.test_name_prefixes)
            test_refs = _test_references(call_refs) if is_test else []

            symbols.append(
                ParsedSymbol(
                    node_id=symbol_node_id(rel_path, "function", name),
                    kind="function",
                    name=name,
                    file_path=rel_path,
                    start_line=start_line,
                    end_line=end_line,
                    signature=signature_from_node(child, lines),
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
        name = re.sub(r"\s+", "", node_text(left))
        if not name or len(name) > 200:
            return
        source = symbol_source(statement, lines)
        call_refs = self._extract_call_references(value, lines, include_nested=True)
        self._walk_call_references(value.child_by_field_name("parameters"), lines, call_refs, True)
        cfg = self._config
        is_test = file_is_test and any(name.startswith(p) for p in cfg.test_name_prefixes)
        test_refs = _test_references(call_refs) if is_test else []
        symbols.append(
            ParsedSymbol(
                node_id=symbol_node_id(rel_path, "function", name),
                kind="function",
                name=name,
                file_path=rel_path,
                start_line=statement.start_point[0] + 1,
                end_line=statement.end_point[0] + 1,
                signature=signature_from_node(statement, lines),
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
        impl_name = type_name(type_node) if type_node else ""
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

    def _extract_doc(self, node: Node, lines: List[str]) -> str:
        if self._config.extract_doc_fn:
            return self._config.extract_doc_fn(node, lines)
        return _extract_jsdoc(node, lines)

    def _receiver_type_name(self, receiver: Node) -> str:
        for child in receiver.children:
            if child.type == "parameter_declaration":
                type_node = child.child_by_field_name("type")
                if type_node:
                    if type_node.type == "pointer_type":
                        for inner in type_node.children:
                            if inner.type == "type_identifier":
                                return node_text(inner)
                            if inner.type == "generic_type":
                                return type_name(inner)
                    elif type_node.type == "generic_type":
                        return type_name(type_node)
                    elif type_node.type == "type_identifier":
                        return node_text(type_node)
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
