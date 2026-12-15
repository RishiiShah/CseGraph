from __future__ import annotations

import re

from csegraph._core.text.query_tokenizer import query_tokenizer

from .adaptive_constants import (
    _DEBUG_WORDS,
    _EDIT_WORDS,
    _STRUCTURAL_REQUEST_WORDS,
    _STRUCTURAL_WORDS,
)
from .adaptive_ranking import _requested_context_roles


def _infer_intent(task: str, requested: str) -> str:
    if requested != "auto":
        return "debug" if requested == "test-impact" else requested
    tokens = set(query_tokenizer.tokenize(task))
    if tokens & _DEBUG_WORDS:
        return "debug"
    if tokens & _EDIT_WORDS:
        return "edit"
    if "review" in tokens or "merge" in tokens:
        return "review"
    return "understand"


def _requests_structural_context(task: str, intent: str) -> bool:
    """True when the caller asked about relationships, not just a definition."""

    if intent != "understand":
        return False
    tokens = set(query_tokenizer.tokenize(task))
    return bool(tokens & _STRUCTURAL_REQUEST_WORDS)


def _plan_mode(task: str, intent: str, target: str | None = None) -> str:
    simple = re.fullmatch(
        r"\s*(?:explain|show|describe)\s+(?:only\s+)?(?:the\s+)?(?:definition\s+of\s+)?(\S+)\s*",
        task,
        re.I,
    )
    if intent == "understand" and simple:
        name = simple.group(1)
        if (
            not _requested_context_roles(name)
            or "_" in name
            or "." in name
            or name == (target or "").rsplit("::", 1)[-1]
        ):
            return "lexical"
    tokens = set(query_tokenizer.tokenize(task))
    if intent in {"edit", "debug", "review"}:
        return "impact"
    if tokens & _STRUCTURAL_WORDS or _requested_context_roles(task):
        return "structural"
    return "lexical"
