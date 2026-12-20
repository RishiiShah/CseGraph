from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, Optional, Tuple


@dataclass
class LanguageConfig:
    name: str
    extensions: Tuple[str, ...]
    lang_map: Dict[str, Any]

    class_types: FrozenSet[str]
    function_types: FrozenSet[str]
    call_types: FrozenSet[str] = frozenset({"call_expression"})
    function_boundary_types: FrozenSet[str] = frozenset()

    class_body_field: str = "body"
    class_body_type: str = ""
    class_body_types: FrozenSet[str] = frozenset()
    class_name_field: str = "name"

    declaration_wrapper_types: FrozenSet[str] = frozenset()
    decorator_wrapper_type: str = ""  # e.g. "decorated_definition" for Python

    impl_types: FrozenSet[str] = frozenset()
    impl_type_field: str = "type"
    impl_body_field: str = "body"

    method_receiver_field: str = ""
    # A file may define the same name twice and may use a type before defining it. Rust does
    # both: `impl From<A> for X` and `impl From<B> for X` each define `X.from`, and an impl
    # block can precede its struct. Repeated ids get their start line, and symbols with a
    # parent are listed after the symbols that have none, so a parent row exists first.
    repeatable_definitions: bool = False

    export_type: str = ""

    lambda_decl_types: FrozenSet[str] = frozenset()
    lambda_value_type: str = ""
    # Statements such as ``obj.name = function () {}`` that define a function by assignment,
    # and the node types that count as a function value on the right-hand side.
    assigned_function_statement: str = ""
    function_value_types: FrozenSet[str] = frozenset()
    # Index named functions declared inside other functions (`function helper() {}` and
    # `const helper = () => {}`) as symbols of their own.
    nested_functions: bool = False
    # Invocations whose arguments are an untyped token tree, such as Rust's `println!(f(x))`.
    # A name followed directly by a parenthesised group inside one counts as a call.
    macro_call_types: FrozenSet[str] = frozenset()
    # Record how each call was written (free, self, path, member) in its reference metadata.
    call_forms: bool = False
    # Constructors are symbols named `Class.<init>`, so their calls are not lost.
    constructor_types: FrozenSet[str] = frozenset()
    # Classes declared inside a class body are indexed too (Java's nested and inner classes).
    nested_classes: bool = False
    # Wrappers inside a class body whose children are members (Java's enum bodies).
    member_wrapper_types: FrozenSet[str] = frozenset()
    # Declarations that hold class nodes as children (Go's `type ( A struct{}; B int )`).
    class_wrapper_types: FrozenSet[str] = frozenset()

    heritage_type: str = ""
    heritage_types: FrozenSet[str] = frozenset()
    heritage_ident_types: FrozenSet[str] = frozenset({"identifier", "type_identifier"})
    superclass_field: str = ""
    interfaces_field: str = ""

    extra_excluded_dirs: FrozenSet[str] = frozenset()

    test_dir_prefixes: Tuple[str, ...] = ("tests/", "test/")
    test_file_suffixes: Tuple[str, ...] = ()
    test_name_prefixes: Tuple[str, ...] = ("test",)

    index_filenames: Tuple[str, ...] = ()

    extract_imports_fn: Optional[Callable] = None
    extract_doc_fn: Optional[Callable] = None
    module_name_fn: Optional[Callable] = None
    resolve_import_fn: Optional[Callable] = None
