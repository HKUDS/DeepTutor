"""You.com web search provider."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import requests

from ..base import BaseSearchProvider, clamp, rows_of
from ..types import SearchResult, WebSearchResponse
from . import register_provider


@register_provider("you")
class YouComProvider(BaseSearchProvider):
    """Authenticated You.com Search API results."""

    description = "You.com web search results"
    BASE_URL = "https://ydc-index.io/v1"
    API_KEY_ENV_VARS = ("YDC_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        max_results: int = 5,
        timeout: int = 30,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Search You.com and return its web rows as citations."""
        if not self.api_key:
            raise ValueError("You.com requires an API key in Settings > Catalog > Search.")
        root = str(kwargs.get("base_url") or self.BASE_URL).rstrip("/")
        count = clamp(max_results, 100)
        response = requests.post(
            f"{root}/search",
            headers={
                "Accept": "application/json",
                "User-Agent": "deeptutor youdotcom-integration/hkuds-deeptutor",
                "X-API-Key": self.api_key,
            },
            json={"query": query, "count": count},
            timeout=timeout,
            **self._transport(),
        )
        payload = self._read(response)
        rows = rows_of((payload.get("results") or {}).get("web"))[:count]
        reported = payload.get("metadata") or {}
        return self._respond(
            query,
            [_parse_row(row) for row in rows],
            model="you-web-search",
            metadata={
                "finish_reason": "stop",
                **{key: reported[key] for key in ("search_uuid", "latency") if key in reported},
            },
        )


def _parse_row(row: dict[str, Any]) -> SearchResult:
    url = str(row.get("url", ""))
    snippets = row.get("snippets")
    passages = [str(item) for item in snippets if item] if isinstance(snippets, list) else []
    snippet = "\n".join(passages) or str(row.get("description") or "")
    host = urlsplit(url).hostname if url.startswith(("http://", "https://")) else ""
    return SearchResult(
        title=str(row.get("title", "") or ""),
        url=url,
        snippet=snippet,
        date=str(row.get("page_age", "") or ""),
        source=host or "You.com",
    )
