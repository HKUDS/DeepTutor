"""Valyu search provider.

API: https://docs.valyu.ai/api-reference/endpoint/search
"""

from __future__ import annotations

from typing import Any

from ..base import text
from ..json_api import JsonSearchProvider
from ..types import SearchResult
from . import register_provider


@register_provider("valyu")
class ValyuProvider(JsonSearchProvider):
    """Valyu's web index, with the text of each page."""

    description = "Web search with page text"
    BASE_URL = "https://api.valyu.ai/v1/search"
    API_KEY_ENV_VARS = ("VALYU_API_KEY", "SEARCH_API_KEY")

    def _auth(self) -> dict[str, str]:
        return {"X-API-Key": self.api_key}

    def _body(self, query: str, count: int, options: dict[str, Any]) -> dict[str, Any]:
        # Without a type, Valyu mixes in licensed sources that are billed apart.
        return {"query": query, "search_type": "web", "max_num_results": count}

    def _rows(self, data: dict[str, Any]) -> Any:
        return data.get("results")

    def _result(self, row: dict[str, Any]) -> SearchResult:
        return SearchResult(
            title=text(row.get("title")),
            url=text(row.get("url")),
            snippet=text(row.get("description")),
            date=text(row.get("publication_date")),
            content=text(row.get("content")),
            score=float(row.get("relevance_score") or 0.0),
        )
