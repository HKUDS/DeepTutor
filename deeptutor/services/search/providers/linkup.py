"""Linkup search provider.

API: https://docs.linkup.so/pages/documentation/endpoints/search/reference
"""

from __future__ import annotations

from typing import Any

from ..base import rows_of, text
from ..json_api import JsonSearchProvider
from ..types import SearchResult
from . import register_provider


@register_provider("linkup")
class LinkupProvider(JsonSearchProvider):
    """Web search for AI apps; ``depth`` trades speed for thoroughness."""

    description = "Web search for AI apps"
    BASE_URL = "https://api.linkup.so/v1/search"
    API_KEY_ENV_VARS = ("LINKUP_API_KEY", "SEARCH_API_KEY")
    OPTIONS = ("depth",)

    def _body(self, query: str, count: int, options: dict[str, Any]) -> dict[str, Any]:
        return {
            "q": query,
            "depth": options.get("depth", "fast"),
            "outputType": "searchResults",
            "maxResults": count,
        }

    def _rows(self, data: dict[str, Any]) -> Any:
        # Image rows have no text to read.
        return [row for row in rows_of(data.get("results")) if row.get("type", "text") == "text"]

    def _result(self, row: dict[str, Any]) -> SearchResult:
        return SearchResult(
            title=text(row.get("name")),
            url=text(row.get("url")),
            snippet=text(row.get("content")),
            date=text(row.get("publishedAt")),
        )
