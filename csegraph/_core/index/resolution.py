"""Import binding and call/edge resolution helpers for indexing."""

from __future__ import annotations

import builtins
import re
from collections import defaultdict
from hashlib import blake2b
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from csegraph._core.index.lookups import _LazyModuleLookup
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.resolution_native import (
    _resolve_go_call,
    _resolve_java_call,
    _resolve_rust_call,
)
from csegraph._core.index.resolution_types import _ImportBinding, _TargetResolution
from csegraph._core.languages.types import ParsedFile, ParsedImport, ParsedReference, ParsedSymbol
from csegraph._core.text.compression import compact_json

_EXTRACTED = "EXTRACTED"
# Candidates stored per call occurrence. Readers act only on a single candidate and skip any
# list of two or more, so two entries say everything a reader uses. The full list (hundreds of
# ids for a name such as `fit`, repeated on every call) was 82% of the scikit-learn index.
_STORED_CANDIDATES = 2
_INFERRED = "INFERRED"
_INFERRED_CONFIDENCE = 0.6
# Member names shared by built-in Python and JavaScript types. A call such as
# ``data.get()`` usually targets one of these, not the single repo method named ``get``.
_COMMON_MEMBER_NAMES = (
    frozenset(
        name for kind in (dict, list, str, set, bytes, tuple, int, float) for name in dir(kind)
    )
    | frozenset(dir(builtins))
    | frozenset(
        {
            "apply",
            "also",
            "begin",
            "bind",
            "c_str",
            "call",
            "catch",
            "clone",
            "close",
            "compareTo",
            "contains",
            "Dispose",
            "each",
            "emit",
            "emplace_back",
            "empty",
            "end",
            "Equals",
            "equals",
            "filter",
            "find",
            "first",
            "forEach",
            "get",
            "GetHashCode",
            "has",
            "hashCode",
            "includes",
            "isEmpty",
            "last",
            "length",
            "let",
            "log",
            "map",
            "on",
            "open",
            "push",
            "push_back",
            "puts",
            "read",
            "reduce",
            "run",
            "send",
            "set",
            "size",
            "slice",
            "some",
            "splice",
            "start",
            "stop",
            "then",
            "to_a",
            "to_h",
            "to_i",
            "to_s",
            "ToString",
            "toString",
            "unwrap",
            "WriteLine",
            "write",
        }
    )
)


def _normalized_import_records(parsed: ParsedFile) -> List[ParsedImport]:
    if parsed.import_records:
        return parsed.import_records
    return [
        ParsedImport(
            name=name,
            start_line=1,
            end_line=1,
            source="",
        )
        for name in parsed.imports
    ]


def _import_bindings_for(
    import_record: ParsedImport,
    resolved_file_id: Optional[str],
    symbol_by_name: Mapping[str, Sequence[str]],
    node_to_file_node: Mapping[str, str],
) -> List[_ImportBinding]:
    metadata = import_record.metadata
    raw_bindings = metadata.get("imports")
    binding_specs: List[Dict[str, object]] = []
    if isinstance(raw_bindings, list):
        binding_specs.extend(item for item in raw_bindings if isinstance(item, dict))

    if not binding_specs:
        imported_name = str(
            metadata.get("imported_name") or _symbol_name_from_import_target(import_record.name)
        )
        local_name = str(metadata.get("local_name") or imported_name)
        binding_specs.append(
            {
                "name": imported_name,
                "local": local_name,
                "qualified": metadata.get("module") or import_record.name,
            }
        )

    bindings: List[_ImportBinding] = []
    for spec in binding_specs:
        imported_name = str(spec.get("name") or metadata.get("imported_name") or "")
        local_name = str(spec.get("local") or imported_name)
        qualified_name = spec.get("qualified")
        if not isinstance(qualified_name, str):
            module = metadata.get("module")
            if isinstance(module, str) and imported_name not in {"", "*", "default"}:
                qualified_name = f"{module}.{imported_name}"
            elif isinstance(module, str):
                qualified_name = module
            else:
                qualified_name = None

        if imported_name == "*" or metadata.get("namespace") == local_name:
            binding_kind = "namespace"
        elif imported_name == "default":
            binding_kind = "default"
        elif metadata.get("style") in {"import", "require"}:
            binding_kind = "module"
        else:
            binding_kind = "named"

        candidates = _candidates_in_file(
            imported_name,
            resolved_file_id,
            symbol_by_name,
            node_to_file_node,
        )
        if len(candidates) == 1:
            resolved_symbol_id = candidates[0]
            status = "resolved"
        elif len(candidates) > 1:
            resolved_symbol_id = None
            status = "ambiguous"
        elif resolved_file_id:
            resolved_symbol_id = None
            status = "file_resolved"
        else:
            resolved_symbol_id = None
            status = "external"

        bindings.append(
            _ImportBinding(
                import_name=import_record.name,
                local_name=local_name,
                imported_name=imported_name,
                qualified_name=qualified_name,
                binding_kind=binding_kind,
                resolved_file_id=resolved_file_id,
                resolved_symbol_id=resolved_symbol_id,
                resolution_status=status,
                start_line=import_record.start_line,
                end_line=import_record.end_line,
                source=import_record.source,
            )
        )
    return bindings


def _symbol_name_from_import_target(target: str) -> str:
    return target.rsplit(".", 1)[-1].rsplit("/", 1)[-1]


def _references_for(
    symbol: ParsedSymbol,
    kind: str,
    name: str,
) -> List[ParsedReference]:
    matches = [
        reference
        for reference in symbol.references
        if reference.kind == kind and reference.name == name
    ]
    if matches:
        return matches
    return [
        ParsedReference(
            kind=kind,
            name=name,
            start_line=symbol.start_line,
            end_line=symbol.end_line,
            source="",
        )
    ]


def _test_references_for(symbol: ParsedSymbol, name: str) -> List[ParsedReference]:
    matches = [
        reference
        for reference in symbol.references
        if reference.kind in {"test", "calls"} and reference.name == name
    ]
    if matches:
        return matches
    return [
        ParsedReference(
            kind="test",
            name=name,
            start_line=symbol.start_line,
            end_line=symbol.end_line,
            source="",
        )
    ]


def _edge_occurrence(
    source: str,
    target: Optional[str],
    relation: str,
    source_file_id: str,
    enclosing_symbol_id: Optional[str],
    name: str,
    start_line: int,
    end_line: int,
    source_text: str,
    resolution: _TargetResolution,
) -> tuple:
    return (
        source,
        target,
        relation,
        source_file_id,
        enclosing_symbol_id,
        name,
        start_line,
        end_line,
        source_text,
        resolution.status,
        resolution.strategy,
        compact_json(list(resolution.candidates[:_STORED_CANDIDATES])),
    )


def _with_occurrence_keys(rows: Sequence[tuple]) -> List[tuple]:
    ordinals: Dict[tuple, int] = defaultdict(int)
    keyed: List[tuple] = []
    for row in rows:
        location = (row[3], row[4], row[2], row[5], row[6], row[7], row[8])
        ordinal = ordinals[location]
        ordinals[location] += 1
        raw = "\x1f".join("" if value is None else str(value) for value in (*location, ordinal))
        key = blake2b(raw.encode("utf-8"), digest_size=16).digest()
        keyed.append((key, *row))
    return keyed


def _module_to_file_id(index: ProjectIndex) -> Dict[str, str]:
    return _LazyModuleLookup(index)


def _qualified_call_name(
    name: str,
    references: Sequence[ParsedReference],
    bindings_by_local: Mapping[str, Sequence[_ImportBinding]],
) -> str:
    """``module.member`` when every call site is written through one imported module."""
    matches = [
        re.match(r"\s*([A-Za-z_]\w*\.[A-Za-z_]\w*)\s*\(", reference.source)
        for reference in references
    ]
    receivers = {match.group(1) for match in matches if match}
    if not (matches and all(matches) and len(receivers) == 1):
        return name
    receiver = next(iter(receivers))
    bindings = bindings_by_local.get(receiver.split(".", 1)[0], [])
    if any(binding.binding_kind in {"module", "namespace"} for binding in bindings):
        return receiver
    return name


def _resolve_call_target(
    symbol: str,
    current_file_id: str,
    symbol_by_name: Dict[str, List[str]],
    node_to_file_node: Dict[str, str],
    node_kind_by_id: Dict[str, str],
    bindings_by_local: Dict[str, List[_ImportBinding]],
    references: Sequence[ParsedReference] = (),
    owner: str = "",
    signatures: Optional[Any] = None,
) -> _TargetResolution:
    if current_file_id.endswith(".go") and any("form" in r.metadata for r in references):
        return _resolve_go_call(
            symbol,
            references,
            owner,
            current_file_id,
            symbol_by_name,
            node_to_file_node,
            node_kind_by_id,
            signatures,
        )
    if current_file_id.endswith(".java") and any("form" in r.metadata for r in references):
        return _resolve_java_call(
            symbol,
            references,
            owner,
            current_file_id,
            symbol_by_name,
            node_to_file_node,
            node_kind_by_id,
        )
    if current_file_id.endswith(".rs") and any("form" in r.metadata for r in references):
        return _resolve_rust_call(
            symbol,
            references,
            owner,
            current_file_id,
            symbol_by_name,
            node_to_file_node,
            node_kind_by_id,
        )
    candidates = sorted(set(symbol_by_name.get(symbol, [])))
    local = tuple(
        node_id for node_id in candidates if node_to_file_node.get(node_id) == current_file_id
    )
    if len(local) == 1:
        return _TargetResolution(local[0], "resolved", "same_file", local)
    if len(local) > 1:
        return _TargetResolution(None, "ambiguous", "same_file", local)

    bound_candidates: List[str] = []
    for binding in bindings_by_local.get(symbol, []):
        if binding.resolved_symbol_id:
            bound_candidates.append(binding.resolved_symbol_id)
            continue
        bound_candidates.extend(
            _candidates_in_file(
                binding.imported_name,
                binding.resolved_file_id,
                symbol_by_name,
                node_to_file_node,
            )
        )
    bound = tuple(sorted(set(bound_candidates)))
    if len(bound) == 1:
        return _TargetResolution(bound[0], "resolved", "explicit_import", bound)
    if len(bound) > 1:
        return _TargetResolution(None, "ambiguous", "explicit_import", bound)

    namespace, separator, member = symbol.partition(".")
    if separator and "." not in member:
        members = tuple(
            sorted(
                {
                    node_id
                    for binding in bindings_by_local.get(namespace, [])
                    if binding.binding_kind in {"module", "namespace"}
                    for node_id in _candidates_in_file(
                        member, binding.resolved_file_id, symbol_by_name, node_to_file_node
                    )
                }
            )
        )
        if members:
            return _TargetResolution(
                members[0] if len(members) == 1 else None,
                "resolved" if len(members) == 1 else "ambiguous",
                "module_member",
                members,
            )

    unique = _unique_member_target(symbol, symbol_by_name, current_file_id, node_to_file_node)
    if unique is not None:
        return unique
    status = "ambiguous" if len(candidates) > 1 else "unresolved"
    return _TargetResolution(None, status, "unbound_name", tuple(candidates))


_JS_FAMILY_SUFFIXES = frozenset({".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"})
_C_CPP_FAMILY_SUFFIXES = frozenset({".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx"})
_KOTLIN_FAMILY_SUFFIXES = frozenset({".kt", ".kts"})


def _language_family(file_id: str) -> str:
    """Files whose code can call each other directly."""
    suffix = Path(file_id.removeprefix("file::")).suffix.lower()
    if suffix in _JS_FAMILY_SUFFIXES:
        return "js"
    if suffix in _C_CPP_FAMILY_SUFFIXES:
        return "c_cpp"
    if suffix in _KOTLIN_FAMILY_SUFFIXES:
        return "kotlin"
    return "py" if suffix in {".py", ".pyi"} else suffix


def _unique_member_target(
    symbol: str,
    symbol_by_name: Mapping[str, Sequence[str]],
    current_file_id: str,
    node_to_file_node: Mapping[str, str],
) -> Optional[_TargetResolution]:
    """Infer a call target when its member name has exactly one definition in the repo.

    Covers receiver calls (``runner.isolated_filesystem()``) and module attributes that
    reach a definition through a re-export (``pkg.style()``). Common container and
    string method names are skipped because they usually belong to external objects.
    """
    member = symbol.rsplit(".", 1)[-1]
    if not member or member.startswith("__") or member in _COMMON_MEMBER_NAMES:
        return None
    family = _language_family(current_file_id)
    candidates = tuple(
        sorted(
            node_id
            for node_id in set(symbol_by_name.get(member, []))
            if _language_family(node_to_file_node.get(node_id, "")) == family
        )
    )
    if len(candidates) != 1:
        return None
    return _TargetResolution(candidates[0], "inferred", "unique_name", candidates)


def _candidates_in_file(
    symbol: str,
    file_id: Optional[str],
    symbol_by_name: Mapping[str, Sequence[str]],
    node_to_file_node: Mapping[str, str],
) -> List[str]:
    if not file_id or symbol in {"", "*", "default"}:
        return []
    return sorted(
        {
            node_id
            for node_id in symbol_by_name.get(symbol, [])
            if node_to_file_node.get(node_id) == file_id
        }
    )


def _resolved_edge(
    source: str,
    target: str,
    relation: str,
    resolution: _TargetResolution,
) -> tuple:
    """Edge row whose tier records whether the target was inferred from a unique name."""
    if resolution.status == "inferred":
        return _edge(source, target, relation, _INFERRED_CONFIDENCE, _INFERRED)
    return _edge(source, target, relation)


def _edge(
    source: str,
    target: str,
    relation: str,
    confidence: float = 1.0,
    confidence_tier: str = _EXTRACTED,
) -> tuple:
    return (
        source,
        target,
        relation,
        confidence,
        confidence_tier,
    )
