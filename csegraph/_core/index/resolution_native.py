"""Call-target resolution for Go, Java and Rust, which carry call-form metadata."""

from __future__ import annotations

import re
from typing import Any, List, Mapping, Optional, Sequence

from csegraph._core.index.resolution_types import _TargetResolution
from csegraph._core.languages.go_std_members import GO_STD_MEMBER_NAMES
from csegraph._core.languages.java_std_members import JAVA_STD_MEMBER_NAMES
from csegraph._core.languages.rust_std_members import RUST_STD_FUNCTIONS, RUST_STD_MEMBER_NAMES
from csegraph._core.languages.types import ParsedReference

# Functions in the Rust prelude. A bare call such as `drop(x)` is the standard one.
_RUST_PRELUDE_FUNCTIONS = frozenset({"drop"})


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
