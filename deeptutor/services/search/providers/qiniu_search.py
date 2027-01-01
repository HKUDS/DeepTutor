"""Qiniu Cloud web search (七牛云全网搜索) provider.

API: https://developer.qiniu.com/products/aitokenapi/1-web-search-api
"""

from __future__ import annotations

from typing import Any

from ..base import text
from ..json_api import JsonSearchProvider
from ..types import SearchResult
from . import register_provider


@register_provider("qiniu_search")
class QiniuSearchProvider(JsonSearchProvider):
    """Qiniu's web search endpoint."""

    description = "Qiniu Cloud web search (七牛云全网搜索)"
    BASE_URL = "https://api.qnaigc.com/v1/search/web"
    API_KEY_ENV_VARS = ("QINIU_SEARCH_API_KEY", "SEARCH_API_KEY")
    MAX_RESULTS = 50
    OPTIONS = ("time_filter",)

    def _body(self, query: str, count: int, options: dict[str, Any]) -> dict[str, Any]:
        return {"query": query, "search_type": "web", "max_results": count, **options}

    def _rows(self, data: dict[str, Any]) -> Any:
        return (data.get("data") or {}).get("results")

    def _result(self, row: dict[str, Any]) -> SearchResult:
        return SearchResult(
            title=text(row.get("title")),
            url=text(row.get("url")),
            snippet=text(row.get("content")),
            date=text(row.get("date")),
            source=text(row.get("website")),
        )

    def _extra(self, row: dict[str, Any]) -> dict[str, Any]:
        return {"website": text(row.get("website"))}
