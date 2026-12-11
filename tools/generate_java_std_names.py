"""Regenerate csegraph/_core/languages/java_std_members.py from the running JDK.

The names are every public or protected instance method declared by a class in the chosen
`java.*` modules (`tools/benchmarks/java_ground_truth/JdkMembers.java`, by reflection). The
default is `java.base`: `java.desktop` (Swing, AWT) alone adds 5,698 names that almost never
meet repository code, and every extra name blocks a legitimate link. A call such as
`value.get()` on an unknown receiver may reach any of them, so it is not linked to a repository
method that shares the name.

Needs `java` on PATH.
"""

from __future__ import annotations

import argparse
import subprocess
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE = REPO_ROOT / "tools/benchmarks/java_ground_truth/JdkMembers.java"
OUTPUT = REPO_ROOT / "csegraph/_core/languages/java_std_members.py"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--modules", nargs="*", default=["java.base"])
    args = parser.parse_args(argv)
    version = subprocess.run(
        ["java", "-version"], capture_output=True, text=True, check=True
    ).stderr.splitlines()[0]
    result = subprocess.run(
        ["java", str(SOURCE), *args.modules],
        capture_output=True,
        text=True,
        check=True,
        timeout=600,
    )
    names = sorted({line for line in result.stdout.split() if line.isidentifier()})
    body = textwrap.indent(textwrap.fill(" ".join(names), width=96), "    ")
    OUTPUT.write_text(
        '"""Names the Java SE API defines as instance methods. Generated; do not edit.\n'
        "\n"
        f"Source: {version}, public and protected instance methods of {', '.join(args.modules)}.\n"
        "Regenerate with `python tools/generate_java_std_names.py`.\n"
        '"""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        f'JAVA_STD_MEMBER_NAMES = frozenset(\n    """\n{body}\n    """.split()\n)\n',
        encoding="utf-8",
    )
    print(f"wrote {len(names)} names")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
