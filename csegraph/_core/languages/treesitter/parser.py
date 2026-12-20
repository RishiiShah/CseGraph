from __future__ import annotations

from pathlib import Path
from typing import Dict, FrozenSet, Optional

from tree_sitter import Node

from csegraph._core.languages.base import BaseParser, sha256_text, to_repo_relative
from csegraph._core.languages.treesitter.config import LanguageConfig
from csegraph._core.languages.treesitter.go import GO_MODULE, go_module_for
from csegraph._core.languages.treesitter.imports import extract_import_records
from csegraph._core.languages.treesitter.nodes import parser_for
from csegraph._core.languages.treesitter.symbols import SymbolMixin
from csegraph._core.languages.types import ParsedFile


def _find_first_error(node: Node) -> Optional[Node]:
    if node.type == "ERROR":
        return node
    for child in node.children:
        found = _find_first_error(child)
        if found:
            return found
    return None


class TreeSitterParser(SymbolMixin, BaseParser):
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

        go_token = (
            GO_MODULE.set(go_module_for(path, root_dir)) if self._config.name == "go" else None
        )
        try:
            suffix = path.suffix
            lang = self._config.lang_map.get(suffix)
            if lang is None:
                lang = next(iter(self._config.lang_map.values()))
            parser = parser_for(lang)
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
                parsed.import_records = extract_import_records(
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
        finally:
            if go_token is not None:
                GO_MODULE.reset(go_token)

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
