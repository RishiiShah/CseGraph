"""Type-resolved Rust ground truth from rust-analyzer's LSIF output.

`rust-analyzer lsif DIR` resolves every identifier with the real compiler front end: a call
to `x.lock()` is linked to `Mutex::lock`, not to a repository function that happens to be
named `lock`. This module turns that graph into, for each function definition, the files
that really call it.

The name-based truth in `rust_ground_truth` (syn) cannot tell those two apart. This one can,
so it is the reference for caller precision.

A reference counts as a call when the identifier is directly followed by `(` or by a
turbofish and `(`. A reference in an import, a type position, or a function pointer does not.
Definitions are the identifiers directly after `fn`.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

_CALL_AFTER = re.compile(r"\s*(::\s*<[^()]*>\s*)?\(")
_FN_BEFORE = re.compile(r"\bfn\s+$")


@dataclass
class SemanticDef:
    name: str
    path: str
    line: int
    callers: set[str] = field(default_factory=set)
    call_sites: int = 0


def run_lsif(repo: Path, output: Path, timeout: int = 3600) -> None:
    """Write rust-analyzer's LSIF for `repo` (a copy: it may create a target directory)."""
    with output.open("wb") as handle:
        proc = subprocess.run(
            ["rustup", "run", "stable", "rust-analyzer", "lsif", str(repo)],
            stdout=handle,
            stderr=subprocess.PIPE,
            check=False,
            timeout=timeout,
        )
    if proc.returncode != 0:
        lines = [
            line
            for line in proc.stderr.decode("utf-8", "replace").splitlines()
            if "enclosing definition with no name" not in line
        ]
        raise RuntimeError(f"rust-analyzer lsif failed for {repo}: {' | '.join(lines[-6:])}")


def _records(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def semantic_definitions(lsif: Path, repo: Path) -> list[SemanticDef]:
    """Function definitions with the files that call them, resolved by rust-analyzer."""
    return semantic_analysis(lsif, repo)[0]


def semantic_analysis(lsif: Path, repo: Path) -> tuple[list[SemanticDef], set[str]]:
    """Definitions, and the repository paths of every file rust-analyzer analysed.

    A file under an inactive `cfg` (Windows-only code on a Mac) has no document, so a call
    in it can be neither confirmed nor denied.
    """
    root = repo.resolve()
    documents: dict[int, str] = {}
    ranges: dict[int, tuple[int, int, int, int]] = {}
    range_doc: dict[int, int] = {}
    next_of: dict[int, int] = {}
    ref_result_of: dict[int, int] = {}
    items: dict[int, list[tuple[str, list[int]]]] = {}
    for record in _records(lsif):
        label = record.get("label")
        if record["type"] == "vertex":
            if label == "document":
                documents[record["id"]] = unquote(urlparse(record["uri"]).path)
            elif label == "range":
                start, end = record["start"], record["end"]
                ranges[record["id"]] = (
                    start["line"],
                    start["character"],
                    end["line"],
                    end["character"],
                )
            continue
        if label == "contains":
            for target in record["inVs"]:
                range_doc[target] = record["outV"]
        elif label == "next":
            next_of[record["outV"]] = record["inV"]
        elif label == "textDocument/references":
            ref_result_of[record["outV"]] = record["inV"]
        elif label == "item":
            kind = record.get("property", "")
            items.setdefault(record["outV"], []).append((kind, record["inVs"]))

    sources: dict[int, list[str]] = {}

    def rel_path(doc: int) -> str | None:
        try:
            return str(Path(documents[doc]).resolve().relative_to(root))
        except (KeyError, ValueError):
            return None

    def lines_of(doc: int) -> list[str]:
        if doc not in sources:
            try:
                sources[doc] = Path(documents[doc]).read_text(encoding="utf-8").split("\n")
            except (OSError, UnicodeDecodeError):
                sources[doc] = []
        return sources[doc]

    def identifier(rng: int) -> tuple[str, str] | None:
        """(text, text before it on its line) for a single-line range."""
        doc = range_doc.get(rng)
        if doc is None or rng not in ranges:
            return None
        sl, sc, el, ec = ranges[rng]
        text = lines_of(doc)
        if sl != el or sl >= len(text):
            return None
        row = text[sl]
        if "\t" in row or not row.isascii():
            return None
        return row[sc:ec], row[:sc]

    def follows_with_call(rng: int) -> bool:
        doc = range_doc[rng]
        _, _, el, ec = ranges[rng]
        text = lines_of(doc)
        if el >= len(text):
            return False
        tail = text[el][ec:] + "\n" + "\n".join(text[el + 1 : el + 3])
        return _CALL_AFTER.match(tail) is not None

    definitions: list[SemanticDef] = []
    result_to_ranges = {rid: kinds for rid, kinds in items.items()}
    for ref_result in ref_result_of.values():
        kinds = result_to_ranges.get(ref_result, [])
        defs = [rng for kind, ids in kinds if kind == "definitions" for rng in ids]
        refs = [rng for kind, ids in kinds if kind == "references" for rng in ids]
        if len(defs) != 1:
            continue
        found = identifier(defs[0])
        if found is None or not _FN_BEFORE.search(found[1]):
            continue
        name, _ = found
        def_doc = range_doc[defs[0]]
        path = rel_path(def_doc)
        if path is None:
            continue
        entry = SemanticDef(name=name, path=path, line=ranges[defs[0]][0] + 1)
        for rng in refs:
            if rng == defs[0] or rng not in range_doc or not follows_with_call(rng):
                continue
            caller = rel_path(range_doc[rng])
            if caller is not None:
                entry.callers.add(caller)
                entry.call_sites += 1
        definitions.append(entry)
    analysed = {p for doc in documents if (p := rel_path(doc)) is not None}
    return definitions, analysed


def semantic_truth(repo_copy: Path, work: Path) -> tuple[list[SemanticDef], set[str]]:
    lsif = work / "truth.lsif"
    run_lsif(repo_copy, lsif)
    return semantic_analysis(lsif, repo_copy)
