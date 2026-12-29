"""Parallel search provider.

API: https://docs.parallel.ai/api-reference/search/web
"""

from __future__ import annotations

from typing import Any

from ..base import text
from ..json_api import JsonSearchProvider
from ..types import SearchResult
from . import register_provider


@register_provider("parallel")
class ParallelProvider(JsonSearchProvider):
    """Web search that returns long excerpts from each page."""

    description = "Web search with long page excerpts"
    BASE_URL = "https://api.parallel.ai/v1/search"
    API_KEY_ENV_VARS = ("PARALLEL_API_KEY", "SEARCH_API_KEY")
    OPTIONS = ("mode",)

    def _auth(self) -> dict[str, str]:
        return {"x-api-key": self.api_key}

    def _body(self, query: str, count: int, options: dict[str, Any]) -> dict[str, Any]:
        return {
            "search_queries": [query],
            "mode": options.get("mode", "fast"),
            "advanced_settings": {"max_results": count},
        }

    def _rows(self, data: dict[str, Any]) -> Any:
        return data.get("results")

    def _result(self, row: dict[str, Any]) -> SearchResult:
        excerpts = [str(item) for item in row.get("excerpts") or [] if item]
        return SearchResult(
            title=text(row.get("title")),
            url=text(row.get("url")),
            snippet=excerpts[0] if excerpts else "",
            date=text(row.get("publish_date")),
            content="\n".join(excerpts) if len(excerpts) > 1 else "",
        )
