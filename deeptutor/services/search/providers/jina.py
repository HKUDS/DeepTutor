"""
Jina Reader Search Provider

API Docs: https://jina.ai/reader
Search Endpoint: https://s.jina.ai/?q={query}

Features:
- Web search with SERP results
- Returns clean, LLM-friendly page text
- Image captioning support
"""

from typing import Any

import requests

from ..base import BaseSearchProvider, clamp, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider


@register_provider("jina")
class JinaProvider(BaseSearchProvider):
    """Jina Reader search provider"""

    description = "SERP with content extraction"
    API_KEY_ENV_VARS = ("JINA_API_KEY", "SEARCH_API_KEY")
    BASE_URL = "https://s.jina.ai/"

    def search(
        self,
        query: str,
        enrich: bool = True,
        max_results: int | None = None,
        timeout: int = 60,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """
        Perform web search using Jina Reader API.

        Args:
            query: Search query.
            enrich: If True, fetch full content + images. If False, basic SERP only.
            max_results: Result cap (1-20). Also applied to the response, since
                every extra result brings its full page text along.
            timeout: Request timeout in seconds.
            **kwargs: Additional options.

        Returns:
            WebSearchResponse: Standardized search response.
        """
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if enrich:
            headers["X-Engine"] = "direct"
            headers["X-Timeout"] = str(clamp(timeout, 180))
            headers["X-With-Images-Summary"] = "true"
        else:
            headers["X-Respond-With"] = "no-content"

        params: dict[str, Any] = {"q": query}
        if max_results is not None:
            params["num"] = clamp(max_results, 20)
        response = requests.get(
            self.BASE_URL, headers=headers, params=params, timeout=timeout, **self._transport()
        )
        data = self._read(response)
        returned = rows_of(data.get("data"))
        results = [
            SearchResult(
                title=text(row.get("title")),
                url=text(row.get("url")),
                snippet=text(row.get("description")),
                date=text(row.get("publishedTime") or row.get("date")),
                content=text(row.get("content")),
                attributes={
                    key: row[key]
                    for key in ("images", "publishedTime", "metadata", "external")
                    if row.get(key)
                },
            )
            for row in returned[: params.get("num")]
        ]

        reported = ((data.get("meta") or {}).get("usage") or {}).get("tokens")
        tokens = reported or sum((row.get("usage") or {}).get("tokens") or 0 for row in returned)
        return self._respond(
            query,
            results,
            model="jina-reader",
            usage={"total_tokens": tokens} if tokens else {},
            metadata={
                "finish_reason": "stop",
                "code": data.get("code", 200),
                "status": data.get("status", 20000),
            },
        )
