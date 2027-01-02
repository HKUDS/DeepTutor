"""Shared result shaping for literal conversation-history search."""

from __future__ import annotations

MAX_SEARCH_QUERY_CHARS = 200
MAX_SEARCH_EXCERPT_CHARS = 320


def normalize_search_query(value: str) -> str:
    """Trim and bound a user-entered literal history query."""
    return str(value or "").strip()[:MAX_SEARCH_QUERY_CHARS]


def casefold_match_start(content: object, query: object) -> int:
    """Return the 1-based position in ``content`` of the first casefolded match, or 0.

    The position counts characters of the original text, so SUBSTR can use it.
    """
    if not isinstance(content, str) or not isinstance(query, str):
        return 0
    folded_start = content.casefold().find(query.casefold())
    if folded_start < 0:
        return 0
    folded_length = 0
    for index, char in enumerate(content):
        folded_length += len(char.casefold())
        if folded_length > folded_start:
            return index + 1
    return 0


def bounded_search_excerpt(content: str, query: str) -> str:
    """Return a short plain-text window around the first literal match."""
    text = str(content or "").strip()
    if len(text) <= MAX_SEARCH_EXCERPT_CHARS:
        return text
    position = casefold_match_start(text, query) if query else 0
    if not position:
        return text[:MAX_SEARCH_EXCERPT_CHARS]

    context_before = 96
    start = max(0, position - 1 - context_before)
    # Reserve room for ellipses before slicing so a trailing match stays intact.
    if len(text) - start <= MAX_SEARCH_EXCERPT_CHARS - 1:
        return "…" + text[-(MAX_SEARCH_EXCERPT_CHARS - 1) :]
    prefix = "…" if start else ""
    end = start + MAX_SEARCH_EXCERPT_CHARS - len(prefix) - 1
    return f"{prefix}{text[start:end]}…"


__all__ = [
    "MAX_SEARCH_EXCERPT_CHARS",
    "MAX_SEARCH_QUERY_CHARS",
    "bounded_search_excerpt",
    "casefold_match_start",
    "normalize_search_query",
]
