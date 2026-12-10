"""Clone the pinned open-source repositories used to measure each added language.

Each repository is checked out at an exact commit under `sandbox/`, never inside the code
CseGraph indexes for itself. The benchmarks (`tools/benchmarks/competitor_lookup.py` and
`tools/benchmarks/semantic_lookup.py`) read them from there.

Run: python tools/bootstrap_language_corpora.py --language rust
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Corpus:
    path: str  # directory under sandbox/
    url: str
    commit: str
    license: str


CORPORA: dict[str, tuple[Corpus, ...]] = {
    "rust": (
        Corpus(
            "rs_fd",
            "https://github.com/sharkdp/fd.git",
            "5c8c8050820e7d52294023dacbf1b93b8be119ca",
            "MIT OR Apache-2.0",
        ),
        Corpus(
            "rs_bat",
            "https://github.com/sharkdp/bat.git",
            "51f0085f39eb9898a4ff6b1a1ed05749cff7761f",
            "MIT OR Apache-2.0",
        ),
        Corpus(
            "rs_ripgrep",
            "https://github.com/BurntSushi/ripgrep.git",
            "3e85c6c148fdce38a99ceeb9d2780dc7b03b4a4f",
            "MIT OR Unlicense",
        ),
        Corpus(
            "rs_serde_json",
            "https://github.com/serde-rs/json.git",
            "fb0e0849a5f39efdf2847519d762fd130ec9f290",
            "MIT OR Apache-2.0",
        ),
        Corpus(
            "rs_regex",
            "https://github.com/rust-lang/regex.git",
            "fde4946d4a3cb367338a21493ec91ec7106a12b4",
            "MIT OR Apache-2.0",
        ),
        Corpus(
            "rs_tokio",
            "https://github.com/tokio-rs/tokio.git",
            "b1ad42971fd0ea99fbb189127131d7a38d7dd0d5",
            "MIT",
        ),
    ),
}


def _git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def bootstrap(language: str, destination: Path) -> list[dict[str, str]]:
    report = []
    for corpus in CORPORA[language]:
        target = destination / corpus.path
        if not target.is_dir():
            target.parent.mkdir(parents=True, exist_ok=True)
            _git("clone", "--filter=blob:none", "--no-checkout", corpus.url, str(target))
        if _git("rev-parse", "HEAD", cwd=target) != corpus.commit:
            _git("fetch", "--depth=1", "origin", corpus.commit, cwd=target)
            _git("checkout", "--detach", corpus.commit, cwd=target)
        observed = _git("rev-parse", "HEAD", cwd=target)
        report.append(
            {
                "path": corpus.path,
                "commit": observed,
                "status": "ok" if observed == corpus.commit else "mismatch",
            }
        )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--language", choices=sorted(CORPORA), required=True)
    parser.add_argument("--destination", type=Path, default=REPO_ROOT / "sandbox")
    args = parser.parse_args(argv)
    if args.destination.resolve() == REPO_ROOT:
        raise SystemExit("the destination must not be the CseGraph repository itself")
    report = bootstrap(args.language, args.destination)
    for row in report:
        print(f"{row['status']:8} {row['path']:16} {row['commit']}")
    return 0 if all(row["status"] == "ok" for row in report) else 1


if __name__ == "__main__":
    sys.exit(main())
