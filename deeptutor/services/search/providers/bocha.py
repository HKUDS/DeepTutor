"""Bocha (博查) search provider.

API: https://docs.bocha.cn/api-reference/web-search

Bocha is a China-hosted search engine built for AI applications. Unlike the
``/v1/ai-search`` sibling endpoint, ``/v1/web-search`` returns plain SERP rows
with no model-written answer, so consolidation still supplies the answer.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import requests

from ..base import BaseSearchProvider, SearchProviderError, clamp, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider

_FRESHNESS = ("noLimit", "oneDay", "oneWeek", "oneMonth", "oneYear")


def _valid_freshness(value: str) -> bool:
    """A named window, a day, or two days in order."""
    if value in _FRESHNESS:
        return True
    try:
        days = [date.fromisoformat(day) for day in value.split("..")]
    except ValueError:
        return False
    return len(days) <= 2 and days == sorted(days)


@register_provider("bocha")
class BochaProvider(BaseSearchProvider):
    """Bocha web search provider."""

    description = "China-hosted SERP for AI apps (博查)"
    BASE_URL = "https://api.bocha.cn/v1/web-search"
    API_KEY_ENV_VARS = ("BOCHA_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        max_results: int = 5,
        freshness: str = "noLimit",
        summary: bool = True,
        timeout: int = 30,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Search Bocha.

        Args:
            query: Search query.
            max_results: Result cap. Bocha's own ``count`` accepts 1-50.
            freshness: Time window. One of ``noLimit``/``oneDay``/``oneWeek``/
                ``oneMonth``/``oneYear``, a ``YYYY-MM-DD`` day or a
                ``YYYY-MM-DD..YYYY-MM-DD`` range.
            summary: Ask for the long-form ``summary`` field per result. Left on
                because the short ``snippet`` alone is thin context for a model.
            timeout: Request timeout in seconds.
            **kwargs: Additional options, including ``base_url``.

        Returns:
            WebSearchResponse: Standardized search response.
        """
        if not _valid_freshness(freshness):
            raise ValueError(
                f"Bocha freshness must be a date range or one of {list(_FRESHNESS)}, "
                f"got {freshness!r}."
            )
        count = clamp(max_results, 50)
        response = requests.post(
            str(kwargs.get("base_url") or self.BASE_URL),
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"query": query, "summary": summary, "freshness": freshness, "count": count},
            timeout=timeout,
            **self._transport(),
        )
        data = self._read(response)
        if str(data.get("code")) != "200":
            raise SearchProviderError(
                f"Bocha API error: {data.get('code')} - {self._failure(data)}"
            )
        rows = rows_of(((data.get("data") or {}).get("webPages") or {}).get("value"))[:count]
        results = [
            SearchResult(
                title=text(row.get("name")),
                url=text(row.get("url")),
                snippet=text(row.get("snippet")),
                date=text(row.get("datePublished")),
                source=text(row.get("siteName")) or "Bocha",
                # The longer extract, not the whole page.
                content=text(row.get("summary")),
            )
            for row in rows
        ]
        return self._respond(
            query,
            results,
            model="bocha-web-search",
            extras=[
                {"icon": text(row.get("siteIcon")), "website": text(row.get("siteName"))}
                for row in rows
            ],
        )
