import pytest

from csegraph._core.text.source_reader import read_source_lines


@pytest.mark.parametrize(
    ("content", "start", "end", "expected"),
    [
        (b"line1\nline2\nline3\nline4\n", 2, 3, "line2\nline3\n"),
        (b"only_line\n", 1, 1, "only_line\n"),
        (b"line1\r\nline2\r\nline3\r\n", 1, 2, "line1\r\nline2\r\n"),
        (b"def foo():   \n    pass\n", 1, 2, "def foo():   \n    pass\n"),
    ],
    ids=["range", "single-line", "preserves-crlf", "preserves-trailing-whitespace"],
)
def test_reads_exact_line_range(tmp_path, content, start, end, expected):
    (tmp_path / "test.py").write_bytes(content)
    assert read_source_lines(str(tmp_path), "test.py", start, end) == expected


def test_returns_none_for_missing_file(tmp_path):
    result = read_source_lines(str(tmp_path), "missing.py", 1, 1)
    assert result is None


def test_path_escape_raises_valueerror(tmp_path):
    with pytest.raises(ValueError, match="escapes repo root"):
        read_source_lines(str(tmp_path), "../../../etc/passwd", 1, 1)


def test_source_limit_rejects_large_lines_and_ranges(tmp_path):
    (tmp_path / "large.py").write_text("x" * 200 + "\n", newline="\n")
    with pytest.raises(OverflowError):
        read_source_lines(str(tmp_path), "large.py", 1, 1, max_chars=100)
    (tmp_path / "large.py").write_text("x" * 60 + "\n" + "y" * 60 + "\n", newline="\n")
    with pytest.raises(OverflowError):
        read_source_lines(str(tmp_path), "large.py", 1, 2, max_chars=100)
    assert read_source_lines(str(tmp_path), "large.py", 2, 2, max_chars=100) == "y" * 60 + "\n"
