from __future__ import annotations

from csegraph._core.text.tokens import code_tokenize


def test_code_tokenize_splits_camel_case():
    tokens = code_tokenize("buildReport")
    assert "build" in tokens
    assert "report" in tokens


def test_code_tokenize_drops_stop_words():
    tokens = code_tokenize("iterate the list and items")
    assert "the" not in tokens
    assert "and" not in tokens
    assert "iterate" in tokens
    assert "list" in tokens
