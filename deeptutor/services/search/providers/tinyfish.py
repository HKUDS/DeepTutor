"""TinyFish search provider.

API: https://docs.tinyfish.ai/search-api

``GET /?query=`` returns one page of ranked results (about ten) with title,
URL, snippet and, when known, a date. There is no count parameter, so the
result cap is applied client-side, like SpecStream and Aliyun IQS.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import requests

from ..base import BaseSearchProvider
from ..types import Citation, SearchResult, WebSearchResponse
from . import register_provider

# The API rejects longer queries.
MAX_QUERY_CHARS = 2000


@register_provider("tinyfish")
class TinyFishProvider(BaseSearchProvider):
    """TinyFish ranked web search results."""

    description = "TinyFish ranked web search results"
    BASE_URL = "https://api.search.tinyfish.ai"
    API_KEY_ENV_VARS = ("TINYFISH_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        max_results: int = 5,
        timeout: int = 30,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Search TinyFish and return its ranked rows as citations."""
        if not self.api_key:
            raise ValueError("TinyFish requires an API key in Settings > Catalog > Search.")
        endpoint = str(kwargs.get("base_url") or self.BASE_URL)
        headers = {
            "Accept": "application/json",
            "X-API-Key": self.api_key,
            "X-TF-Client-Name": "deeptutor",
        }
        params = {"query": query[:MAX_QUERY_CHARS]}
        # A redirect would resend the key header to another host.
        request_kwargs: dict[str, Any] = {
            "headers": headers,
            "params": params,
            "allow_redirects": False,
        }
        if self.proxy:
            request_kwargs["proxies"] = {"http": self.proxy, "https": self.proxy}

        resp = requests.get(endpoint, timeout=timeout, **request_kwargs)
        if resp.status_code != 200:
            raise Exception(f"TinyFish API error: {resp.status_code} - {resp.text[:500]}")
        try:
            payload = resp.json()
        except ValueError as exc:
            raise Exception("TinyFish API error: response is not JSON") from exc
        rows = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise Exception("TinyFish API error: response has no results list")

        cap = max(1, int(max_results))
        search_results = [
            _parse_row(row)
            for row in rows
            if isinstance(row, dict) and _is_http_url(row.get("url"))
        ][:cap]
        citations = [
            Citation(
                id=idx,
                reference=f"[{idx}]",
                url=result.url,
                title=result.title,
                snippet=result.snippet,
                date=result.date,
                source=result.source,
            )
            for idx, result in enumerate(search_results, 1)
        ]
        metadata: dict[str, Any] = {"finish_reason": "stop"}
        if payload.get("total_results") is not None:
            metadata["total_results"] = payload["total_results"]

        return WebSearchResponse(
            query=query,
            answer="",
            provider="tinyfish",
            timestamp=datetime.now().isoformat(),
            model="tinyfish-search",
            citations=citations,
            search_results=search_results,
            metadata=metadata,
        )


def _is_http_url(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(("http://", "https://"))


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _parse_row(row: dict[str, Any]) -> SearchResult:
    url = row["url"]
    return SearchResult(
        title=_text(row.get("title")) or url,
        url=url,
        snippet=_text(row.get("snippet")),
        date=_text(row.get("date")),
        source=_text(row.get("site_name")) or urlsplit(url).hostname or "TinyFish",
    )
