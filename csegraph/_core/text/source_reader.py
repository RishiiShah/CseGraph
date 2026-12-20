"""Shared utility for reading source code line ranges from files."""

from __future__ import annotations

from pathlib import Path
from typing import Optional


def read_source_lines(
    repo_root: str,
    file_path: str,
    start_line: int,
    end_line: int,
    *,
    max_chars: int | None = None,
) -> Optional[str]:
    """Read lines [start_line, end_line] (1-based, inclusive) from a file.

    Returns None if the file doesn't exist or can't be read.
    Raises ValueError if the resolved path escapes repo_root.
    """
    root = Path(repo_root).resolve()
    resolved = (root / file_path).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"Path escapes repo root: {file_path!r} resolves to {resolved}")
    if not resolved.is_file():
        return None
    if max_chars is not None and max_chars < 1:
        raise ValueError("max_chars must be positive")
    lines: list[str] = []
    size = 0
    try:
        with open(resolved, encoding="utf-8", newline="") as fh:
            for number in range(1, max(0, end_line) + 1):
                if number < max(1, start_line):
                    if not fh.readline():
                        break
                    continue
                line = fh.readline(max_chars + 1 if max_chars is not None else -1)
                if not line:
                    break
                if max_chars is not None and len(line) > max_chars:
                    raise OverflowError("source line exceeds max_chars")
                size += len(line)
                if max_chars is not None and size > max_chars:
                    raise OverflowError("source range exceeds max_chars")
                lines.append(line)
    except (OSError, UnicodeDecodeError):
        return None
    return "".join(lines)
