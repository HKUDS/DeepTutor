"""
Tavily Search Provider

API Docs: https://docs.tavily.com/documentation/api-reference/endpoint/search

Features:
- Research-focused search with relevance scoring
- Optional LLM-generated answers (include_answer=true)
- Full raw content extraction (include_raw_content=true)
- Topic filtering (general, news, finance)
- Time range filtering (day, week, month, year)
- Domain include/exclude lists
"""

from typing import Any

import requests

from ..base import BaseSearchProvider, clamp, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider


@register_provider("tavily")
class TavilyProvider(BaseSearchProvider):
    """Tavily research-focused search provider"""

    description = "Research-focused search"
    BASE_URL = "https://api.tavily.com/search"
    API_KEY_ENV_VARS = ("TAVILY_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        search_depth: str = "basic",  # basic, advanced, fast, ultra-fast
        topic: str = "general",  # general, news, finance
        max_results: int = 10,
        include_answer: bool = True,  # Get LLM-generated answer
        include_raw_content: bool = False,  # Get full page content
        include_images: bool = False,
        time_range: str | None = None,  # day, week, month, year
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        timeout: int = 60,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """
        Perform research-focused search using Tavily API.

        Args:
            query: Search query.
            search_depth: Search depth - "basic" (faster) or "advanced" (more thorough).
            topic: Topic category - "general", "news", or "finance".
            max_results: Maximum number of results (1-20).
            include_answer: Include LLM-generated answer.
            include_raw_content: Include full raw content of pages.
            include_images: Include images in results.
            time_range: Keep pages from the last "day", "week", "month" or "year".
            include_domains: List of domains to include.
            exclude_domains: List of domains to exclude.
            timeout: Request timeout in seconds.
            **kwargs: Additional options.

        Returns:
            WebSearchResponse: Standardized search response.
        """
        payload: dict[str, Any] = {
            "query": query,
            "search_depth": search_depth,
            "topic": topic,
            "max_results": clamp(max_results, 20),
            "include_answer": include_answer,
            "include_raw_content": include_raw_content,
            "include_images": include_images,
            "include_published_date": True,
        }
        if time_range:
            payload["time_range"] = time_range
        if include_domains:
            payload["include_domains"] = include_domains
        if exclude_domains:
            payload["exclude_domains"] = exclude_domains

        response = requests.post(
            self.BASE_URL,
            headers={"Authorization": f"Bearer {self.api_key}"},
            json=payload,
            timeout=timeout,
            **self._transport(),
        )
        data = self._read(response)
        results = [
            SearchResult(
                title=text(row.get("title")),
                url=text(row.get("url")),
                snippet=text(row.get("content")),
                date=text(row.get("published_date")),
                source=text(row.get("source")),
                content=text(row.get("raw_content")),
                score=float(row.get("score") or 0.0),
            )
            for row in rows_of(data.get("results"))
        ]
        metadata: dict[str, Any] = {
            "finish_reason": "stop",
            "search_depth": search_depth,
            "topic": topic,
        }
        for key in ("images", "response_time"):
            if data.get(key):
                metadata[key] = data[key]
        return self._respond(
            query,
            results,
            model=f"tavily-{search_depth}",
            answer=text(data.get("answer")),
            metadata=metadata,
        )
