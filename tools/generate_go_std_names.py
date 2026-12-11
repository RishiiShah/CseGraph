"""Regenerate csegraph/_core/languages/go_std_members.py from the Go standard library.

The names are every exported method of a type in the standard library, concrete or interface,
promoted methods included (`tools/benchmarks/go_ground_truth --std-members`, which type-checks
`std` with go/types). A call such as `value.Close()` on an unknown receiver may reach any of
them, so it is not linked to a repository method that shares the name.

Needs `go` on PATH.
"""

from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TRUTH_DIR = REPO_ROOT / "tools/benchmarks/go_ground_truth"
BINARY = TRUTH_DIR / "bin" / "go_ground_truth"
OUTPUT = REPO_ROOT / "csegraph/_core/languages/go_std_members.py"


def main() -> int:
    subprocess.run(["go", "build", "-o", str(BINARY), "."], cwd=TRUTH_DIR, check=True)
    version = subprocess.run(
        ["go", "version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    result = subprocess.run(
        [str(BINARY), "--std-members"], capture_output=True, text=True, check=True, timeout=900
    )
    names = sorted({line for line in result.stdout.split() if line.isidentifier()})
    body = textwrap.indent(textwrap.fill(" ".join(names), width=96), "    ")
    OUTPUT.write_text(
        '"""Names the Go standard library defines as exported methods. Generated; do not edit.\n'
        "\n"
        f"Source: {version}, every exported type in `std`, methods of T and *T.\n"
        "Regenerate with `python tools/generate_go_std_names.py`.\n"
        '"""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        f'GO_STD_MEMBER_NAMES = frozenset(\n    """\n{body}\n    """.split()\n)\n',
        encoding="utf-8",
    )
    print(f"wrote {len(names)} names")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
