"""Shared result shaping for literal conversation-history search."""

from __future__ import annotations

import re

MAX_SEARCH_QUERY_CHARS = 200
MAX_SEARCH_EXCERPT_CHARS = 320


def normalize_search_query(value: str) -> str:
    """Trim and bound a user-entered literal history query."""
    return str(value or "").strip()[:MAX_SEARCH_QUERY_CHARS]


def bounded_search_excerpt(content: str, query: str) -> str:
    """Return a short plain-text window around the first literal match."""
    text = str(content or "").strip()
    if len(text) <= MAX_SEARCH_EXCERPT_CHARS:
        return text
    match = re.search(re.escape(query), text, flags=re.IGNORECASE) if query else None
    if match is None:
        return text[:MAX_SEARCH_EXCERPT_CHARS]

    context_before = 96
    start = max(0, match.start() - context_before)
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
    "normalize_search_query",
]
