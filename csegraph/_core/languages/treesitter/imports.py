from __future__ import annotations

import re
from typing import Dict, List, Optional

from tree_sitter import Node

from csegraph._core.languages.treesitter.nodes import source_of
from csegraph._core.languages.types import (
    ParsedImport,
)

_IMPORT_NODE_TYPES = frozenset(
    {
        "import",
        "import_statement",
        "import_from_statement",
        "import_declaration",
        "import_spec",
        "import_spec_list",
        "use_declaration",
        "preproc_include",
        "using_directive",
        "import_header",
        "namespace_use_declaration",
        "require_expression",
        "require_once_expression",
        "include_expression",
        "include_once_expression",
    }
)


def extract_import_records(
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
            source = source_of(node, lines)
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
        source = source_of(node, lines)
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
