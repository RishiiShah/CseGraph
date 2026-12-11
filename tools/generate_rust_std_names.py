"""Regenerate csegraph/_core/languages/rust_std_members.py from rustdoc's std documentation.

Two sets are written.

* RUST_STD_MEMBER_NAMES: every name a caller can write as `value.name()` on a standard type.
  Rustdoc marks each such method in the HTML it generates for `core`, `alloc`, and `std` with
  an anchor `id="method.NAME"` (or `tymethod.NAME` for a required trait method). Associated
  functions with no `self` receiver use `associatedfunction.NAME` and are not included.
* RUST_STD_FUNCTIONS: `module::name` for every free function in that documentation, from the
  `fn.NAME.html` pages inside each module directory (`panic::catch_unwind`, `mem::drop`).

A call such as `value.lock()` on an unknown receiver is not linked to a repository function
named `lock`, because the standard library defines `lock` too.

Rustdoc is the source because no source-level parser here reads all of the library: `syn` and
tree-sitter both fail on nightly-only syntax in `core` (`option.rs`, `result.rs`), which drops
`map`, `unwrap`, and `and_then`. Needs `rustup component add rust-docs`.
"""

from __future__ import annotations

import re
import subprocess
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OUTPUT = REPO_ROOT / "csegraph/_core/languages/rust_std_members.py"
CRATES = ("core", "alloc", "std")
_METHOD_ID = re.compile(r'id="(?:method|tymethod)\.([A-Za-z_][A-Za-z_0-9]*)"')


def main() -> int:
    sysroot = subprocess.run(
        ["rustc", "--print", "sysroot"], capture_output=True, text=True, check=True
    ).stdout.strip()
    version = subprocess.run(
        ["rustc", "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    html = Path(sysroot) / "share/doc/rust/html"
    if not (html / "std").is_dir():
        raise SystemExit("run `rustup component add rust-docs` first")
    names: set[str] = set()
    functions: set[str] = set()
    pages = 0
    for crate in CRATES:
        for page in (html / crate).rglob("*.html"):
            pages += 1
            names.update(_METHOD_ID.findall(page.read_text(encoding="utf-8", errors="replace")))
        for page in (html / crate).rglob("fn.*.html"):
            module = page.parent.name
            name = page.name[len("fn.") : -len(".html")]
            parts = page.relative_to(html).parts
            if any("arch" in part or part in {"intrinsics", "simd"} for part in parts):
                continue  # CPU intrinsics: tens of thousands of names nobody confuses with code
            if module.isidentifier() and name.isidentifier() and not name.startswith("_"):
                functions.add(f"{module}::{name}")
    member_body = textwrap.indent(textwrap.fill(" ".join(sorted(names)), width=96), "    ")
    function_body = textwrap.indent(textwrap.fill(" ".join(sorted(functions)), width=96), "    ")
    OUTPUT.write_text(
        '"""Names the Rust standard library defines as callable members. Generated; do not edit.\n'
        "\n"
        f"Source: rustdoc HTML for {version}, crates {', '.join(CRATES)} ({pages} pages).\n"
        "Regenerate with `python tools/generate_rust_std_names.py`.\n"
        '"""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        "# Names usable as `value.name()` on a standard type, including trait methods.\n"
        f'RUST_STD_MEMBER_NAMES = frozenset(\n    """\n{member_body}\n    """.split()\n)\n'
        "\n"
        "# Free functions in the standard library as `module::name`: `panic::catch_unwind(f)` is\n"
        "# the standard function, not a repository function that shares its name.\n"
        f'RUST_STD_FUNCTIONS = frozenset(\n    """\n{function_body}\n    """.split()\n)\n',
        encoding="utf-8",
    )
    print(f"wrote {len(names)} member names and {len(functions)} functions from {pages} pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
