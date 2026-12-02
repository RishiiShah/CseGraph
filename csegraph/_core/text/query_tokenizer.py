"""Query-side tokenizer.

Currently identical to the Python source tokenizer; held separately so
query-side and source-side can diverge in future without touching call sites.
"""

from __future__ import annotations

import re
from typing import List

from csegraph._core.text.tokens import code_tokenize

# Plain relationship questions carry no "callers"/"dependencies" term, so
# retrieval treated them as definition lookups. Direction is in word order:
# "what calls X" asks for callers, "what does X call" for dependencies.
# ponytail: English phrase regexes; extend when other phrasings show up.
_CALLER_QUESTION = re.compile(
    r"\b(?:who|what)\s+(?:calls|invokes|uses)\b"
    r"|\bwhich\s+\w+\s+(?:call|calls|invoke|invokes|use|uses)\b"
    r"|(?<!what is )\bcalled\s+(?:by|from)\b"
    r"|\bwhere\b.*\b(?:called|invoked|used)\b"
    r"|\b(?:usages?|uses)\s+of\b",
    re.IGNORECASE,
)
_DEPENDENCY_QUESTION = re.compile(
    r"\b(?:what|which)(?:\s+\w+)?\s+(?:does|do|did)\s+[\w.]+\s+(?:call|use|invoke|depend\s+on)\b"
    r"|\bwhat\s+is\s+called\s+(?:by|from|in)\b",
    re.IGNORECASE,
)


class QueryTokenizer:
    def tokenize(self, text: str) -> List[str]:
        tokens = code_tokenize(text)
        if _CALLER_QUESTION.search(text):
            tokens.append("callers")
        if _DEPENDENCY_QUESTION.search(text):
            tokens.append("dependencies")
        return tokens


query_tokenizer = QueryTokenizer()
