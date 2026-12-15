from __future__ import annotations

import ast
import re
import textwrap

from csegraph._core.text.source_reader import read_source_lines


def _literal_references_in_file(
    root_dir: str,
    rel_path: str,
    language: str,
) -> list[tuple[str, str, str, int, bool]]:
    """Literal dispatch and registration references in one file, parsed once.

    Each entry is (name, relation, evidence, line, bare). ``bare`` marks a plain
    identifier, which can name a function or class but never a method.
    """

    try:
        source = (
            read_source_lines(root_dir, rel_path, 1, 10_000, max_chars=262_144)
            if root_dir
            else None
        )
    except OverflowError:
        return []
    if not source:
        return []

    references: list[tuple[str, str, str, int, bool]] = []
    if language.lower() == "python":
        try:
            tree = ast.parse(textwrap.dedent(source))
        except (SyntaxError, ValueError):
            return []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Call):
                call = node.func
                if (
                    isinstance(call.func, ast.Name)
                    and call.func.id == "getattr"
                    and len(call.args) >= 2
                    and isinstance(call.args[1], ast.Constant)
                    and isinstance(call.args[1].value, str)
                ):
                    references.append(
                        (
                            call.args[1].value,
                            "dispatches",
                            f'getattr(..., "{call.args[1].value}")',
                            node.lineno,
                            False,
                        )
                    )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Subscript):
                literal_key = _literal_string(node.func.slice)
                if literal_key:
                    references.append(
                        (
                            literal_key,
                            "dispatches",
                            f'...["{literal_key}"](...)',
                            node.lineno,
                            False,
                        )
                    )
            if isinstance(node, ast.Dict):
                for dict_key, dict_value in zip(node.keys, node.values, strict=True):
                    if not (isinstance(dict_key, ast.Constant) and isinstance(dict_key.value, str)):
                        continue
                    symbol_name = _ast_symbol_name(dict_value)
                    if symbol_name:
                        references.append(
                            (
                                symbol_name,
                                "registers",
                                dict_key.value,
                                dict_value.lineno,
                                isinstance(dict_value, ast.Name),
                            )
                        )
    else:
        for body in re.finditer(
            r"(?:const|let|var)\s+\w+\s*=\s*\{(.*?)\}\s*;",
            source,
            flags=re.DOTALL,
        ):
            for entry in re.finditer(
                r"([A-Za-z_$][\w$]*)\s*:\s*([A-Za-z_$][\w$]*)",
                body.group(1),
            ):
                line = source.count("\n", 0, body.start(1) + entry.start()) + 1
                references.append((entry.group(2), "registers", entry.group(1), line, True))
    return references


def _ast_symbol_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _literal_string(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _reference_terminal_name(name: str) -> str:
    return name.rsplit(".", 1)[-1].strip()
