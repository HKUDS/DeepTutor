"""DuckDuckGo search provider (zero config)."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from ..base import BaseSearchProvider, clamp, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider


@register_provider("duckduckgo")
class DuckDuckGoProvider(BaseSearchProvider):
    """DuckDuckGo provider using `ddgs`."""

    description = "DuckDuckGo search (no API key required)"
    API_KEY_ENV_VARS = ()

    def search(
        self,
        query: str,
        max_results: int = 5,
        timeout: int = 20,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Search DuckDuckGo, or the other free engines while it refuses.

        This is the search that works without any setup, and DuckDuckGo often
        turns automated clients away, so one refusal must not leave none.
        """
        from ddgs import DDGS

        count = clamp(max_results, 10)
        ddgs = DDGS(proxy=self.proxy, timeout=timeout)
        engine = "duckduckgo"
        try:
            rows = rows_of(list(ddgs.text(query, max_results=count, backend=engine) or []))
        except Exception as exc:
            self.logger.info("DuckDuckGo refused the search (%s); trying other engines", exc)
            engine = "auto"
            rows = rows_of(list(ddgs.text(query, max_results=count, backend=engine) or []))
        results = [
            SearchResult(
                title=text(row.get("title")),
                url=text(row.get("href")),
                snippet=text(row.get("body")),
                source="DuckDuckGo" if engine == "duckduckgo" else _site(text(row.get("href"))),
            )
            for row in rows[:count]
        ]
        return self._respond(
            query,
            results,
            model="duckduckgo",
            metadata={"finish_reason": "stop", "engine": engine},
        )


def _site(url: str) -> str:
    return urlsplit(url).hostname or "" if url.startswith(("http://", "https://")) else ""
