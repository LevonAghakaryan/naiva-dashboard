"""Keyword matching for automations (creatorly-namakner-boter.md §4.2.2).

Case-insensitive, punctuation and extra spaces removed, a keyword counts as whole word(s) — plus its
word forms: «արժեք» also matches «արժեքը», «արժեքներ», «արժեքից»…, «цена» → «цены», «price» → «prices».
Forms are recognised only by known endings, so «գին» never matches «գինի» (wine). Keywords of up to
3 letters accept only the article endings (ը/ն) for the same reason. Phrases («ինչ արժե») work word by word.
Armenian, Russian and Latin letters.
"""
from __future__ import annotations

import re
import unicodedata

_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)

# Armenian: articles, cases, plural (+ cases), possessive ս/դ
_HY = ("ը", "ն", "ս", "դ", "ի", "ին", "ից", "ով", "ում", "ու", "ուց", "ով", "իս", "իդ", "ով", "ինը",
       "եր", "ներ", "երը", "ները", "երն", "ներն", "երի", "ների", "երին", "ներին", "երից", "ներից",
       "երով", "ներով", "երում", "ներում", "երս", "ներս", "երդ", "ներդ")
_HY_SHORT = ("ը", "ն")
# Russian noun endings (added to the stem; a final vowel of the keyword may be replaced)
_RU = ("а", "я", "у", "ю", "ы", "и", "е", "о", "ой", "ей", "ом", "ем", "ам", "ям", "ами", "ями", "ах", "ях", "ов", "ев")
_RU_VOWELS = "аяыоеиуюь"
_EN = ("s", "es", "'s")
_HY_LETTERS = re.compile(r"[ա-և]")
_RU_LETTERS = re.compile(r"[а-яё]")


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


def word_matches(word: str, kw: str) -> bool:
    """`word` is `kw` itself or one of its forms (known ending)."""
    if word == kw:
        return True
    if not word.startswith(kw) and not (_RU_LETTERS.search(kw) and kw[-1] in _RU_VOWELS
                                        and len(kw) > 3 and word.startswith(kw[:-1])):
        return False
    if _HY_LETTERS.search(kw):
        endings = _HY_SHORT if len(kw) <= 3 else _HY
        return word[len(kw):] in endings
    if _RU_LETTERS.search(kw):
        if len(kw) <= 3:
            return False
        stem = kw[:-1] if kw[-1] in _RU_VOWELS else kw
        return word.startswith(stem) and word[len(stem):] in _RU
    return len(kw) > 3 and word[len(kw):] in _EN


def contains_keyword(text: str, keyword: str) -> bool:
    words, kw = tokens(text), tokens(keyword)
    if not kw:
        return False
    n = len(kw)
    return any(all(word_matches(words[i + j], kw[j]) for j in range(n)) for i in range(len(words) - n + 1))


def matches(text: str, match_mode: str, keywords: list[str] | None) -> bool:
    if match_mode == "any":
        return True
    return any(contains_keyword(text, k) for k in keywords or [])
