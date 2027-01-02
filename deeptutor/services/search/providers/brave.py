"""Brave search provider.

API: https://api-dashboard.search.brave.com/documentation/services/web-search
"""

from __future__ import annotations

from typing import Any

import requests

from ..base import BaseSearchProvider, clamp, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider


@register_provider("brave")
class BraveProvider(BaseSearchProvider):
    """Brave web search provider."""

    description = "Brave web search API"
    BASE_URL = "https://api.search.brave.com/res/v1/web/search"
    API_KEY_ENV_VARS = ("BRAVE_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        max_results: int = 5,
        timeout: int = 20,
        **kwargs: Any,
    ) -> WebSearchResponse:
        headers = {
            "Accept": "application/json",
            "X-Subscription-Token": self.api_key,
        }
        count = clamp(max_results, 20)
        params: dict[str, str | int] = {"q": query, "count": count}
        response = requests.get(
            self.BASE_URL,
            headers=headers,
            params=params,
            timeout=timeout,
            **self._transport(),
        )
        payload = self._read(response)
        results = [
            SearchResult(
                title=text(row.get("title")),
                url=text(row.get("url")),
                snippet=text(row.get("description")),
                source="Brave",
                # ``page_age`` is a date, ``age`` is "3 weeks ago".
                date=text(row.get("page_age") or row.get("age")),
            )
            for row in rows_of((payload.get("web") or {}).get("results"))[:count]
        ]
        return self._respond(query, results, model="brave-search")
