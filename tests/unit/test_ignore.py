import subprocess

import pytest

from csegraph._core.ignore import IgnoreFilter, load_ignore_filter


def _filter(lines):
    return IgnoreFilter.from_lines(lines)


def _git(repo, *args):
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def test_explicit_includes_keep_only_safe_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".csegraphinclude").write_text("*\n")
    (repo / "safe.py").write_text("pass\n")
    (repo / ".env").write_text("secret")
    (repo / "large.py").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    (repo / "nested").mkdir()
    (repo / "nested" / "valid.py").write_text("pass\n")

    includes = load_ignore_filter(repo)

    assert includes.is_explicitly_included("safe.py")
    assert includes.is_explicitly_included("nested/valid.py")
    assert not includes.is_explicitly_included(".env")
    assert not includes.is_explicitly_included("large.py")


def test_explicit_includes_reject_symlinks(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".csegraphinclude").write_text("*.py\n")
    (repo / "safe.py").write_text("pass\n")
    (tmp_path / "outside.py").write_text("pass\n")
    try:
        (repo / "local_link.py").symlink_to(repo / "safe.py")
        (repo / "outside_link.py").symlink_to(tmp_path / "outside.py")
    except OSError:
        pytest.skip("symlink creation is unavailable")

    includes = load_ignore_filter(repo)

    assert includes.is_explicitly_included("safe.py")
    assert not includes.is_explicitly_included("local_link.py")
    assert not includes.is_explicitly_included("outside_link.py")


# (lines, [(path, is_dir, expected_ignored), ...])
_PATTERN_CASES = {
    "blank-lines": (["", "  ", "*.py"], [("foo.py", False, True)]),
    "comments": (["# a comment", "*.py"], [("foo.py", False, True)]),
    "star-extension": (
        ["*.generated.py"],
        [
            ("models.generated.py", False, True),
            ("sub/models.generated.py", False, True),
            ("models.py", False, False),
        ],
    ),
    "star-basename": (
        ["*.txt"],
        [
            ("readme.txt", False, True),
            ("docs/readme.txt", False, True),
            ("readme.py", False, False),
        ],
    ),
    "exact-name": (
        ["setup.py"],
        [
            ("setup.py", False, True),
            ("sub/setup.py", False, True),
            ("my_setup.py", False, False),
        ],
    ),
    "trailing-slash-dirs-only": (
        ["data/"],
        [
            ("data", True, True),
            ("data", False, False),
            ("sub/data", True, True),
        ],
    ),
    "leading-slash-dir": (
        ["/data/"],
        [("data", True, True), ("sub/data", True, False)],
    ),
    "leading-slash-file": (
        ["/config.py"],
        [("config.py", False, True), ("sub/config.py", False, False)],
    ),
    "inner-slash-anchors": (
        ["docs/*.txt"],
        [("docs/readme.txt", False, True), ("sub/docs/readme.txt", False, False)],
    ),
    "negation-overrides": (
        ["*.py", "!important.py"],
        [
            ("foo.py", False, True),
            ("important.py", False, False),
            ("sub/important.py", False, False),
        ],
    ),
    "negation-without-prior-match": (
        ["!*.py"],
        [("foo.py", False, False), ("foo.txt", False, False)],
    ),
    "negation-then-re-ignore": (
        ["*.log", "!important.log", "really_*.log"],
        [
            ("app.log", False, True),
            ("important.log", False, False),
            ("really_important.log", False, True),
        ],
    ),
    "empty-filter": (
        [],
        [("anything.py", False, False), ("dir", True, False)],
    ),
}


@pytest.mark.parametrize("lines, checks", list(_PATTERN_CASES.values()), ids=list(_PATTERN_CASES))
def test_pattern_semantics(lines, checks):
    f = _filter(lines)
    for path, is_dir, expected in checks:
        assert f.is_ignored(path, is_dir=is_dir) is expected, (lines, path, is_dir)


def test_loaded_csegraphignore_applies_rules(tmp_path):
    (tmp_path / ".csegraphignore").write_text("*.log\ndata/\n", encoding="utf-8")

    f = load_ignore_filter(tmp_path)

    assert f.is_ignored("app.log")
    assert f.is_ignored("data", is_dir=True)
    assert not f.is_ignored("app.py")


def test_missing_csegraphignore_ignores_nothing(tmp_path):
    f = load_ignore_filter(tmp_path)
    assert not f.is_ignored("anything.py")


class TestGitAwareFilter:
    def test_gitignore_excludes_untracked_files(self, tmp_path):
        _git(tmp_path, "init")
        (tmp_path / ".gitignore").write_text("generated.py\ndata/\n", encoding="utf-8")
        (tmp_path / "app.py").write_text("def app():\n    pass\n", encoding="utf-8")
        (tmp_path / "generated.py").write_text("def generated():\n    pass\n", encoding="utf-8")
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "seed.py").write_text("def seed():\n    pass\n", encoding="utf-8")
        _git(tmp_path, "add", ".gitignore", "app.py")

        f = load_ignore_filter(tmp_path)

        assert not f.is_ignored("app.py")
        assert f.is_ignored("generated.py")
        assert f.is_ignored("data", is_dir=True)
        assert f.is_ignored("data/seed.py")

    def test_tracked_gitignored_file_is_not_ignored_by_gitignore(self, tmp_path):
        _git(tmp_path, "init")
        (tmp_path / ".gitignore").write_text("*.py\n", encoding="utf-8")
        (tmp_path / "tracked.py").write_text("def tracked():\n    pass\n", encoding="utf-8")
        (tmp_path / "untracked.py").write_text("def untracked():\n    pass\n", encoding="utf-8")
        _git(tmp_path, "add", ".gitignore")
        _git(tmp_path, "add", "-f", "tracked.py")

        f = load_ignore_filter(tmp_path)

        assert not f.is_ignored("tracked.py")
        assert f.is_ignored("untracked.py")

    def test_csegraphignore_overrides_gitignore_for_untracked_file(self, tmp_path):
        _git(tmp_path, "init")
        (tmp_path / ".gitignore").write_text("*.py\n", encoding="utf-8")
        (tmp_path / ".csegraphignore").write_text("!keep.py\n", encoding="utf-8")
        (tmp_path / "keep.py").write_text("def keep():\n    pass\n", encoding="utf-8")
        (tmp_path / "drop.py").write_text("def drop():\n    pass\n", encoding="utf-8")
        _git(tmp_path, "add", ".gitignore", ".csegraphignore")

        f = load_ignore_filter(tmp_path)

        assert not f.is_ignored("keep.py")
        assert f.is_ignored("drop.py")

    def test_csegraphignore_excludes_tracked_file(self, tmp_path):
        _git(tmp_path, "init")
        (tmp_path / ".gitignore").write_text("*.py\n", encoding="utf-8")
        (tmp_path / ".csegraphignore").write_text("tracked.py\n", encoding="utf-8")
        (tmp_path / "tracked.py").write_text("def tracked():\n    pass\n", encoding="utf-8")
        _git(tmp_path, "add", ".gitignore", ".csegraphignore")
        _git(tmp_path, "add", "-f", "tracked.py")

        f = load_ignore_filter(tmp_path)

        assert f.is_ignored("tracked.py")

    def test_should_descend_into_gitignored_dir_with_tracked_descendant(self, tmp_path):
        _git(tmp_path, "init")
        (tmp_path / ".gitignore").write_text("data/\n", encoding="utf-8")
        data = tmp_path / "data"
        data.mkdir()
        (data / "tracked.py").write_text("def tracked():\n    pass\n", encoding="utf-8")
        (data / "untracked.py").write_text("def untracked():\n    pass\n", encoding="utf-8")
        _git(tmp_path, "add", ".gitignore")
        _git(tmp_path, "add", "-f", "data/tracked.py")

        f = load_ignore_filter(tmp_path)

        assert f.should_descend("data")
        assert not f.is_ignored("data/tracked.py")
        assert f.is_ignored("data/untracked.py")

    def test_csegraphignored_dir_blocks_tracked_descendant_without_negation(self, tmp_path):
        _git(tmp_path, "init")
        (tmp_path / ".csegraphignore").write_text("data/\n", encoding="utf-8")
        data = tmp_path / "data"
        data.mkdir()
        (data / "tracked.py").write_text("def tracked():\n    pass\n", encoding="utf-8")
        _git(tmp_path, "add", ".csegraphignore", "data/tracked.py")

        f = load_ignore_filter(tmp_path)

        assert not f.should_descend("data")
        assert f.is_ignored("data/tracked.py")


def test_anchored_star_does_not_cross_directories():
    f = IgnoreFilter.from_lines(["tests/*.py"])
    assert f.is_ignored("tests/a.py")
    assert not f.is_ignored("tests/a/b.py")
