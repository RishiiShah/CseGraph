from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Iterable, List

import pytest

from csegraph._core.languages.registry import LanguageRegistry, UnsupportedLanguageError


class FakeTokenizer:
    def tokenize(self, text: str) -> List[str]:
        return text.split()


class FakeParser:
    language = "fake"
    extensions = (".fake",)
    excluded_dirs = frozenset()

    def parse(self, path: Path, root: Path) -> object:
        raise NotImplementedError

    def iter_files(self, root: Path) -> Iterable[Path]:
        return []

    def excludes_rel_path(self, rel_path: str) -> bool:
        if not self.excluded_dirs:
            return False
        dirs = PurePosixPath(rel_path).parts[:-1]
        return any(part in self.excluded_dirs for part in dirs)


class FakePythonParser(FakeParser):
    language = "fake_python"
    extensions = (".py",)


class FakeCSharpParser(FakeParser):
    language = "fake_csharp"
    extensions = (".cs",)
    excluded_dirs = frozenset({"packages"})


def test_register_and_dispatch_by_extension():
    reg = LanguageRegistry()
    parser = FakeParser()
    tokenizer = FakeTokenizer()
    reg.register(parser, tokenizer)
    result = reg.for_extension(".fake")
    assert result is parser


def test_unknown_extension_and_language_raise():
    reg = LanguageRegistry()
    with pytest.raises(UnsupportedLanguageError):
        reg.for_extension(".unknown")
    with pytest.raises(UnsupportedLanguageError):
        reg.tokenizer_for("unknown")


@pytest.mark.parametrize(
    ("extension", "language"),
    [
        (".py", "python"),
        (".ts", "typescript"),
        (".tsx", "typescript"),
        (".c", "c"),
        (".h", "c"),
        (".cpp", "cpp"),
        (".hpp", "cpp"),
        (".cs", "csharp"),
        (".rb", "ruby"),
        (".php", "php"),
        (".kt", "kotlin"),
        (".kts", "kotlin"),
        (".swift", "swift"),
    ],
)
def test_builtin_parsers_and_tokenizers_registered_on_import(extension, language):
    from csegraph._core.languages import registry
    from csegraph._core.languages.base import DefaultTokenizer, Parser
    from csegraph._core.languages.treesitter.parser import TreeSitterParser

    parser = registry.for_extension(extension)
    assert isinstance(parser, TreeSitterParser)
    assert isinstance(parser, Parser)
    assert parser.language == language
    assert isinstance(registry.tokenizer_for(language), DefaultTokenizer)


def test_iter_files_yields_parser_path_pairs(tmp_path):
    from csegraph._core.languages import registry

    (tmp_path / "a.py").write_text("x = 1")
    (tmp_path / "b.txt").write_text("not python")
    pairs = list(registry.iter_files(tmp_path))
    paths = [p for _, p in pairs]
    assert any(p.name == "a.py" for p in paths)
    assert all(p.name != "b.txt" for p in paths)


def test_parser_specific_excluded_dirs_do_not_prune_other_languages(tmp_path):
    reg = LanguageRegistry()
    python_parser = FakePythonParser()
    csharp_parser = FakeCSharpParser()
    reg.register(python_parser, FakeTokenizer())
    reg.register(csharp_parser, FakeTokenizer())

    package_dir = tmp_path / "packages" / "app"
    package_dir.mkdir(parents=True)
    (package_dir / "main.py").write_text("x = 1", encoding="utf-8")
    (package_dir / "Program.cs").write_text("class Program {}", encoding="utf-8")

    pairs = list(reg.iter_files(tmp_path))

    assert (python_parser, package_dir / "main.py") in pairs
    assert (csharp_parser, package_dir / "Program.cs") not in pairs


def test_language_factories_are_the_supported_languages():
    from csegraph._core.languages.treesitter import languages

    names = [factory().name for factory in languages.LANGUAGE_FACTORIES]

    assert names == [
        "python",
        "typescript",
        "rust",
        "java",
        "go",
        "c",
        "cpp",
        "csharp",
        "ruby",
        "php",
        "kotlin",
        "swift",
    ]
