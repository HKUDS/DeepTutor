"""Kagi search provider.

API: https://kagi.com/api/docs/openapi/search/search
"""

from __future__ import annotations

from typing import Any

from ..base import text
from ..json_api import JsonSearchProvider
from ..types import SearchResult
from . import register_provider


@register_provider("kagi")
class KagiProvider(JsonSearchProvider):
    """Kagi's ad-free web search."""

    description = "Ad-free web search"
    BASE_URL = "https://kagi.com/api/v1/search"
    API_KEY_ENV_VARS = ("KAGI_API_KEY", "SEARCH_API_KEY")

    def _body(self, query: str, count: int, options: dict[str, Any]) -> dict[str, Any]:
        return {"query": query, "limit": count}

    def _rows(self, data: dict[str, Any]) -> Any:
        return (data.get("data") or {}).get("search")

    def _result(self, row: dict[str, Any]) -> SearchResult:
        return SearchResult(
            title=text(row.get("title")),
            url=text(row.get("url")),
            snippet=text(row.get("snippet")),
            date=text(row.get("time")),
        )
