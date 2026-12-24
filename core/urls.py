"""Same-site redirect targets (?next=), so a link can't send a user to another site after login."""
from __future__ import annotations

from urllib.parse import quote, urlsplit

DEFAULT_NEXT = "/home"


def safe_next(url: str | None, default: str = DEFAULT_NEXT) -> str:
    """Only a path on this site. Refused: other hosts ("//evil", "https://evil"), backslashes (browsers read
    "/\\evil" as "//evil"), and any control or space character (browsers drop tab/newline, so "/\\t/evil"
    would become "//evil")."""
    if not url or len(url) > 2048 or not url.startswith("/") or url.startswith("//"):
        return default
    if "\\" in url or any(ord(c) < 0x21 or ord(c) == 0x7F for c in url):
        return default
    parts = urlsplit(url)
    if parts.scheme or parts.netloc:
        return default
    return url


def quote_next(url: str) -> str:
    """For putting a path into another URL's query (?next=…)."""
    return quote(url, safe="/")
