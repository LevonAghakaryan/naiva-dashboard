"""Keyword matching for automations (creatorly-namakner-boter.md §4.2.2).

Case-insensitive, punctuation and extra spaces removed, a keyword counts only as whole word(s)
(«գին» matches «Գին՞», not «գինի»). Works for Armenian, Russian and Latin letters.
"""
from __future__ import annotations

import re
import unicodedata

_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").casefold().replace("_", " ")
    return " ".join(_NON_WORD.sub(" ", text).split())


def tokens(text: str) -> list[str]:
    return normalize(text).split()


def clean_keywords(raw: list[str]) -> list[str]:
    """Trimmed, non-empty, unique (case-insensitive), original spelling kept."""
    out, seen = [], set()
    for kw in raw:
        kw = " ".join(str(kw).split()).strip(" ,")
        key = normalize(kw)
        if key and key not in seen:
            seen.add(key)
            out.append(kw)
    return out


def contains_keyword(text: str, keyword: str) -> bool:
    words, kw = tokens(text), tokens(keyword)
    if not kw:
        return False
    n = len(kw)
    return any(words[i:i + n] == kw for i in range(len(words) - n + 1))


def matches(text: str, match_mode: str, keywords: list[str] | None) -> bool:
    if match_mode == "any":
        return True
    return any(contains_keyword(text, k) for k in keywords or [])
