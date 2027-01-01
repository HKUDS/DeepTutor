"""Exa search provider.

API: https://exa.ai/docs/reference/search
"""

from __future__ import annotations

from typing import Any

from ..base import text
from ..json_api import JsonSearchProvider
from ..types import SearchResult
from . import register_provider


@register_provider("exa")
class ExaProvider(JsonSearchProvider):
    """Semantic web search that returns the passages matching the query."""

    description = "Semantic web search with matching passages"
    BASE_URL = "https://api.exa.ai/search"
    API_KEY_ENV_VARS = ("EXA_API_KEY", "SEARCH_API_KEY")
    MAX_RESULTS = 100

    def _auth(self) -> dict[str, str]:
        return {"x-api-key": self.api_key}

    def _body(self, query: str, count: int, options: dict[str, Any]) -> dict[str, Any]:
        return {"query": query, "numResults": count, "contents": {"highlights": True}}

    def _rows(self, data: dict[str, Any]) -> Any:
        return data.get("results")

    def _result(self, row: dict[str, Any]) -> SearchResult:
        passages = [str(item) for item in row.get("highlights") or [] if item]
        return SearchResult(
            title=text(row.get("title")),
            url=text(row.get("url")),
            snippet="\n".join(passages),
            date=text(row.get("publishedDate")),
            content=text(row.get("text")),
            attributes={"author": row["author"]} if row.get("author") else {},
        )
