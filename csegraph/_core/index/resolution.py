"""Import binding and call/edge resolution helpers for indexing."""

from __future__ import annotations

import builtins
import re
from collections import defaultdict
from dataclasses import dataclass
from hashlib import blake2b
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from csegraph._core.index.lookups import _LazyModuleLookup
from csegraph._core.index.repository import ProjectIndex
from csegraph._core.languages.go_std_members import GO_STD_MEMBER_NAMES
from csegraph._core.languages.java_std_members import JAVA_STD_MEMBER_NAMES
from csegraph._core.languages.rust_std_members import RUST_STD_FUNCTIONS, RUST_STD_MEMBER_NAMES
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
            "bind",
            "call",
            "catch",
            "close",
            "emit",
            "filter",
            "find",
            "forEach",
            "get",
            "has",
            "includes",
            "log",
            "map",
            "on",
            "open",
            "push",
            "read",
            "reduce",
            "run",
            "send",
            "set",
            "slice",
            "some",
            "splice",
            "start",
            "stop",
            "then",
            "toString",
            "write",
        }
    )
)


# Functions in the Rust prelude. A bare call such as `drop(x)` is the standard one.
_RUST_PRELUDE_FUNCTIONS = frozenset({"drop"})


@dataclass(frozen=True)
class _ImportBinding:
    import_name: str
    local_name: str
    imported_name: str
    qualified_name: Optional[str]
    binding_kind: str
    resolved_file_id: Optional[str]
    resolved_symbol_id: Optional[str]
    resolution_status: str
    start_line: int
    end_line: int
    source: str


@dataclass(frozen=True)
class _TargetResolution:
    target: Optional[str]
    status: str
    strategy: str
    candidates: tuple[str, ...] = ()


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


def _go_dir(file_id: str) -> str:
    """The package directory of a Go file, relative to the repository root."""
    return file_id.removeprefix("file::").rpartition("/")[0]


def _go_result_type_of(signature: str) -> str:
    """The first result type named in a Go function signature line, without ``*`` or package:
    ``Pool`` for ``func NewPool(n int) *Pool`` and for ``func New() (*pkg.Pool, error)``."""
    text = signature.strip()
    if not text.startswith("func"):
        return ""
    position = len("func")
    groups = 0
    depth = 0
    # Skip the receiver (methods), the type parameters, and the parameter list.
    index = position
    while index < len(text):
        char = text[index]
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
            if depth == 0 and char == ")":
                groups += 1
                rest = text[index + 1 :].strip()
                name_follows = bool(re.match(r"[A-Za-z_]\w*\s*[\[(]", rest))
                if not name_follows:
                    break
        index += 1
    else:
        return ""
    # The stored signature of a one-line function also holds its body: cut at the brace.
    result = re.split(r"\s*\{", text[index + 1 :], maxsplit=1)[0].strip()
    if result.startswith("("):
        result = result[1:].split(",", 1)[0].strip().rstrip(")")
        parts = result.split()
        result = parts[-1] if parts else ""
    result = result.lstrip("*").strip()
    result = re.sub(r"\[.*", "", result)
    match = re.fullmatch(r"(?:[A-Za-z_]\w*\.)?([A-Za-z_]\w*)", result)
    return match.group(1) if match else ""


def _go_call_result_type(
    marker: str,
    current_dir: str,
    symbol_by_name: Mapping[str, Sequence[str]],
    node_to_file_node: Mapping[str, str],
    node_kind_by_id: Mapping[str, str],
    signatures: Optional[Any] = None,
) -> str:
    """The declared result type of the function named by ``call:<dir>|<name>``.

    ``<dir>`` is ``.`` for a function in the caller's package. The function must be unique in
    that package. Its signature comes from ``signatures`` (the stored symbol rows), so a full
    index and a refresh agree.
    """
    if signatures is None:
        return ""
    directory, _, function = marker[len("call:") :].partition("|")
    if directory == ".":
        directory = current_dir
    candidates = [
        node_id
        for node_id in symbol_by_name.get(function, [])
        if node_kind_by_id.get(node_id) == "function"
        and _go_dir(node_to_file_node.get(node_id, "")) == directory
    ]
    if len(candidates) != 1:
        return ""
    return _go_result_type_of(str(signatures.get(candidates[0], "")))


def _resolve_go_call(
    name: str,
    references: Sequence[ParsedReference],
    owner: str,
    current_file_id: str,
    symbol_by_name: Mapping[str, Sequence[str]],
    node_to_file_node: Mapping[str, str],
    node_kind_by_id: Mapping[str, str],
    signatures: Optional[Any] = None,
) -> _TargetResolution:
    """Resolve a Go call from how it was written, not from its bare name.

    ``f()`` reaches a function in the same package (directory). ``recv.M()`` on the method's own
    receiver reaches that type's method. ``pkg.F()`` reaches a function in the package the
    import names, and nothing when the import is outside the module (``fmt.Println``).
    ``value.M()`` reads the receiver's written type (parameter, ``var``, ``x := T{}``, a field of
    the receiver); a repository type gives its method, an external type gives none. With no
    written type, a unique repository method is linked unless the standard library has an
    exported method of that name.
    """

    def go(node_ids: Sequence[str]) -> List[str]:
        return [n for n in node_ids if node_to_file_node.get(n, "").endswith(".go")]

    current_dir = _go_dir(current_file_id)
    named = sorted(set(go(symbol_by_name.get(name, []))))
    functions = [n for n in named if node_kind_by_id.get(n) == "function"]
    methods = [n for n in named if node_kind_by_id.get(n) == "method"]
    in_std = name in GO_STD_MEMBER_NAMES

    def in_type(type_name: str) -> List[str]:
        hits = sorted(set(go(symbol_by_name.get(f"{type_name}.{name}", []))))
        near = [n for n in hits if _go_dir(node_to_file_node.get(n, "")) == current_dir]
        return near or hits

    def is_repo_type(type_name: str) -> bool:
        return any(node_kind_by_id.get(n) == "class" for n in symbol_by_name.get(type_name, []))

    found: set[str] = set()
    typed = False
    for reference in references:
        form = reference.metadata.get("form", "free")
        if form == "path":
            package_dir = reference.metadata.get("package_dir", "<external>")
            if package_dir != "<external>":
                chosen = [
                    n for n in functions if _go_dir(node_to_file_node.get(n, "")) == package_dir
                ]
                if len(chosen) == 1:
                    typed = True
                    found.update(chosen)
        elif form == "self":
            hits = in_type(owner) if owner else []
            if hits:
                typed = True
                found.update(hits if len(hits) == 1 else [])
            else:  # a method promoted from an embedded type
                near = [n for n in methods if _go_dir(node_to_file_node.get(n, "")) == current_dir]
                if len(near) == 1 and not in_std:
                    found.update(near)
        elif form == "member":
            receiver = reference.metadata.get("receiver_type", "")
            if receiver.startswith("call:"):
                receiver = _go_call_result_type(
                    receiver,
                    current_dir,
                    symbol_by_name,
                    node_to_file_node,
                    node_kind_by_id,
                    signatures,
                )
                if not receiver:
                    # The result type is unknown: fall back to the untyped rule.
                    if not in_std and len(methods) == 1:
                        found.update(methods)
                    continue
            if receiver:
                base = receiver.rsplit(".", 1)[-1]
                hits = in_type(base) if is_repo_type(base) else []
                if hits:
                    typed = True
                    found.update(hits if len(hits) == 1 else [])
                elif is_repo_type(base) and len(methods) == 1 and not in_std:
                    found.update(methods)  # promoted through embedding
                # an external or builtin type: not a repository method
            elif not in_std and len(methods) == 1:
                found.update(methods)
        else:  # f(): the same package
            chosen = [n for n in functions if _go_dir(node_to_file_node.get(n, "")) == current_dir]
            if len(chosen) == 1:
                typed = True
                found.update(chosen)
    if len(found) == 1:
        target = next(iter(found))
        same_file = node_to_file_node.get(target) == current_file_id
        status = "resolved" if (typed or same_file) else "inferred"
        strategy = "go_type_method" if typed else ("same_file" if same_file else "unique_name")
        return _TargetResolution(target, status, strategy, (target,))
    if len(found) > 1:
        return _TargetResolution(None, "ambiguous", "go_call_form", tuple(sorted(found)))
    return _TargetResolution(None, "unresolved", "go_call_form", ())


def _resolve_java_call(
    name: str,
    references: Sequence[ParsedReference],
    owner: str,
    current_file_id: str,
    symbol_by_name: Mapping[str, Sequence[str]],
    node_to_file_node: Mapping[str, str],
    node_kind_by_id: Mapping[str, str],
) -> _TargetResolution:
    """Resolve a Java call from how it was written, not from its bare name.

    ``go()`` and ``this.go()`` reach the enclosing class, then an enclosing or inherited method
    in the same file, then a unique repository method, unless the JDK defines an instance method
    of that name (an inherited ``toString()``). ``Type.go()`` reaches that repository type's
    method, never a method when ``Type`` is external (``Math.max``). ``value.go()`` on an unknown
    receiver reaches a unique repository method unless the JDK defines one of that name
    (``list.add``). Overloads are not told apart without argument types, so a name with
    several overloads in the target type stays unlinked.
    """

    def java(node_ids: Sequence[str]) -> List[str]:
        return [n for n in node_ids if node_to_file_node.get(n, "").endswith(".java")]

    def in_type(type_name: str) -> List[str]:
        return sorted(set(java(symbol_by_name.get(f"{type_name}.{name}", []))))

    named = sorted(set(java(symbol_by_name.get(name, []))))
    methods = [n for n in named if node_kind_by_id.get(n) in {"method", "function"}]
    in_jdk = name in JAVA_STD_MEMBER_NAMES
    found: set[str] = set()
    typed = False
    for reference in references:
        form = reference.metadata.get("form", "free")
        qualifier = reference.metadata.get("qualifier", "")
        if form == "path":
            hits = in_type(qualifier)
            typed = typed or bool(hits)
            found.update(hits if len(hits) == 1 else [])
        elif form == "member":
            receiver = reference.metadata.get("receiver_type", "")
            if receiver:
                hits = in_type(receiver)
                if hits:
                    typed = True
                    found.update(hits if len(hits) == 1 else [])
                elif any(
                    node_kind_by_id.get(n) == "class" for n in symbol_by_name.get(receiver, [])
                ):
                    # a repository class that inherits the method from a repository parent
                    if len(methods) == 1:
                        found.update(methods)
                # an external class (`List`): the method is not a repository method
            elif not in_jdk and len(methods) == 1:
                found.update(methods)
        else:  # a bare call or `this.go()`
            hits = in_type(owner) if owner else []
            if hits:
                typed = True
                found.update(hits if len(hits) == 1 else [])
                continue
            local = [n for n in methods if node_to_file_node.get(n) == current_file_id]
            chosen = local or ([] if in_jdk else methods)
            if len(chosen) == 1:
                found.update(chosen)
    if len(found) == 1:
        target = next(iter(found))
        same_file = node_to_file_node.get(target) == current_file_id
        status = "resolved" if (typed or same_file) else "inferred"
        strategy = "java_type_method" if typed else ("same_file" if same_file else "unique_name")
        return _TargetResolution(target, status, strategy, (target,))
    if len(found) > 1:
        return _TargetResolution(None, "ambiguous", "java_call_form", tuple(sorted(found)))
    return _TargetResolution(None, "unresolved", "java_call_form", ())


def _rust_modules_of(file_id: str) -> frozenset[str]:
    """Module names a Rust file can be reached by: its own (``walk`` for ``src/walk.rs`` and
    ``src/walk/mod.rs``) and its directories, because a parent module re-exports its children
    (``time::sleep_until`` is defined in ``time/sleep.rs``)."""
    parts = file_id.removeprefix("file::").split("/")
    stem = parts[-1].removesuffix(".rs")
    names = set(parts[:-1])
    if stem not in {"mod", "lib", "main"}:
        names.add(stem)
    return frozenset(names)


def _resolve_rust_call(
    name: str,
    references: Sequence[ParsedReference],
    owner: str,
    current_file_id: str,
    symbol_by_name: Mapping[str, Sequence[str]],
    node_to_file_node: Mapping[str, str],
    node_kind_by_id: Mapping[str, str],
) -> _TargetResolution:
    """Resolve a Rust call from how it was written, not from its bare name.

    ``self.go()`` and ``Self::go()`` reach the enclosing type's method. ``Type::go()`` reaches
    a repository type's method, and never a repository function when ``Type`` is external
    (``Mutex::lock``). ``go()`` and ``module::go()`` reach a function. ``value.go()`` has an
    unknown receiver, so it reaches a unique repository method unless the standard library
    defines a member of that name (``lock``, ``from``, ``is_empty``): then it stays unlinked.
    """

    def rust(node_ids: Sequence[str]) -> List[str]:
        return [n for n in node_ids if node_to_file_node.get(n, "").endswith(".rs")]

    def of_kind(node_ids: Sequence[str], kind: str) -> List[str]:
        return [n for n in node_ids if node_kind_by_id.get(n) == kind]

    def in_type(type_name: str) -> List[str]:
        return sorted(set(rust(symbol_by_name.get(f"{type_name}.{name}", []))))

    named = sorted(set(rust(symbol_by_name.get(name, []))))
    functions = of_kind(named, "function")
    methods = of_kind(named, "method")
    found: set[str] = set()
    typed = False
    for reference in references:
        form = reference.metadata.get("form", "free")
        qualifier = reference.metadata.get("qualifier", "")
        last = re.sub(r"<.*", "", qualifier.rsplit("::", 1)[-1]).strip()
        if form == "self":
            if owner:
                hits = in_type(owner)
                typed = typed or bool(hits)
                found.update(hits if len(hits) == 1 else [])
        elif form == "path":
            if last == "Self" and owner:
                hits = in_type(owner)
                typed = typed or bool(hits)
                found.update(hits if len(hits) == 1 else [])
            elif last[:1].isupper():
                hits = in_type(last)
                typed = typed or bool(hits)
                found.update(hits if len(hits) == 1 else [])
            elif last in {"crate", "self", "super"}:
                local = [n for n in functions if node_to_file_node.get(n) == current_file_id]
                chosen = local or functions
                if len(chosen) == 1:
                    found.update(chosen)
            else:
                # `module::go()`: a function that lives in a module of that name. When no
                # repository module matches and the standard library has that function in
                # that module (`panic::catch_unwind`), the call is the standard one.
                chosen = [
                    n for n in functions if last in _rust_modules_of(node_to_file_node.get(n, ""))
                ]
                if not chosen and f"{last}::{name}" not in RUST_STD_FUNCTIONS:
                    local = [n for n in functions if node_to_file_node.get(n) == current_file_id]
                    chosen = local or functions
                if len(chosen) == 1:
                    found.update(chosen)
        elif form == "member":
            if name not in RUST_STD_MEMBER_NAMES and len(methods) == 1:
                found.update(methods)
        elif name not in _RUST_PRELUDE_FUNCTIONS:
            local = [n for n in functions if node_to_file_node.get(n) == current_file_id]
            chosen = local or functions
            if len(chosen) == 1:
                found.update(chosen)
    if len(found) == 1:
        target = next(iter(found))
        same_file = node_to_file_node.get(target) == current_file_id
        status = "resolved" if (typed or same_file) else "inferred"
        strategy = "rust_type_method" if typed else ("same_file" if same_file else "unique_name")
        return _TargetResolution(target, status, strategy, (target,))
    if len(found) > 1:
        return _TargetResolution(None, "ambiguous", "rust_call_form", tuple(sorted(found)))
    return _TargetResolution(None, "unresolved", "rust_call_form", ())


_JS_FAMILY_SUFFIXES = frozenset({".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"})


def _language_family(file_id: str) -> str:
    """Files whose code can call each other directly: Python, or JavaScript and TypeScript."""
    suffix = Path(file_id.removeprefix("file::")).suffix.lower()
    if suffix in _JS_FAMILY_SUFFIXES:
        return "js"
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
