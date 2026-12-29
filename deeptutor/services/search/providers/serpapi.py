"""SerpApi search provider (Google results).

API: https://serpapi.com/search-api

SerpApi takes the key only as a query parameter, so nothing that quotes the
request URL may leave this module unredacted.
"""

from __future__ import annotations

from typing import Any

import requests

from ..base import BaseSearchProvider, SearchProviderError, clamp, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider

# Google serves ten results a page and ignores a requested count.
_PAGE_SIZE = 10


@register_provider("serpapi")
class SerpApiProvider(BaseSearchProvider):
    """Google results through SerpApi."""

    description = "Google results through SerpApi"
    BASE_URL = "https://serpapi.com/search.json"
    API_KEY_ENV_VARS = ("SERPAPI_API_KEY", "SEARCH_API_KEY")

    def search(
        self, query: str, max_results: int = 5, timeout: int = 60, **kwargs: Any
    ) -> WebSearchResponse:
        """Search Google.

        Args:
            query: Search query.
            max_results: Result cap, at most one page of ten.
            timeout: Request timeout in seconds.
            **kwargs: ``base_url``, and Google's ``gl`` (country) and ``hl`` (language).

        Returns:
            WebSearchResponse: Standardized search response.
        """
        params = {"engine": "google", "q": query, "api_key": self.api_key}
        params |= {key: str(kwargs[key]) for key in ("gl", "hl") if kwargs.get(key)}
        try:
            response = requests.get(
                str(kwargs.get("base_url") or self.BASE_URL),
                params=params,
                timeout=timeout,
                **self._transport(),
            )
        except requests.RequestException as exc:
            # The original message and traceback spell out the URL, key included.
            raise type(exc)(f"SerpApi request failed: {type(exc).__name__}") from None
        data = self._read(response)
        # An empty search is a success that explains itself in ``error``.
        if (data.get("search_metadata") or {}).get("status") != "Success":
            raise SearchProviderError(f"SerpApi API error: {self._failure(data)}")
        results = [
            SearchResult(
                title=text(row.get("title")),
                url=text(row.get("link")),
                snippet=text(row.get("snippet")),
                date=text(row.get("date")),
                source=text(row.get("source")) or "Google",
            )
            for row in rows_of(data.get("organic_results"))[: clamp(max_results, _PAGE_SIZE)]
        ]
        return self._respond(query, results, model="google")
