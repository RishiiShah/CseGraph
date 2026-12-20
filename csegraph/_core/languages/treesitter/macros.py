from __future__ import annotations

from typing import Dict, List, Optional

from tree_sitter import Node

from csegraph._core.languages.treesitter.config import LanguageConfig
from csegraph._core.languages.treesitter.nodes import (
    ITEM_KEYWORD,
    node_text,
    parser_for,
    reference_from_node,
)
from csegraph._core.languages.types import ParsedReference


def _token_call_form(tokens: List[Node], index: int) -> Dict[str, str]:
    """The form of a call written as macro tokens: the tokens before the name say which."""
    previous = tokens[index - 1] if index else None
    if previous is not None and previous.type == ".":
        owner = tokens[index - 2] if index >= 2 else None
        if (
            owner is not None
            and owner.type in {"self", "identifier"}
            and node_text(owner) == "self"
        ):
            return {"form": "self"}
        return {"form": "member"}
    if previous is not None and previous.type == "::":
        qualifier = tokens[index - 2] if index >= 2 else None
        return {"form": "path", "qualifier": node_text(qualifier) if qualifier else ""}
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


class MacroMixin:
    _config: LanguageConfig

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
        if not ITEM_KEYWORD.search(inner):
            return None
        row, column = tree.start_point
        masked = b"\n" * row + b" " * (column + 1) + inner
        language = next(iter(self._config.lang_map.values()))
        parsed = parser_for(language).parse(masked)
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
                        reference_from_node(
                            kind="calls",
                            name=node_text(child),
                            node=child,
                            lines=lines,
                            metadata=metadata,
                        )
                    )
