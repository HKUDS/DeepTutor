"""Doubao Search Custom (豆包搜索 Custom版) provider.

API: https://open.feedcoopapi.com/search_api/web_search

This is the standalone SERP endpoint from the Volcengine "联网搜索 / 融合信息
搜索" console (API-Key access mode), distinct from the Ark Responses-API
``doubao`` provider which runs search as a built-in tool on a Doubao model.
The Custom API takes a plain query and returns SERP rows, so consolidation
supplies the answer — unlike the Ark ``doubao`` provider this one reports
``supports_answer=False``.

Documentation: https://docs.volcengine.com/docs/networked-search/networked-search
"""

from __future__ import annotations

from typing import Any

import requests

from ..base import BaseSearchProvider, SearchProviderError, clamp, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider


@register_provider("doubao_custom")
class DoubaoCustomProvider(BaseSearchProvider):
    """Doubao Search Custom (豆包搜索 Custom版) SERP provider."""

    description = "Doubao Search Custom API (豆包搜索 Custom版)"
    BASE_URL = "https://open.feedcoopapi.com/search_api/web_search"
    API_KEY_ENV_VARS = ("DOUBAO_SEARCH_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        max_results: int = 5,
        need_content: bool = False,
        time_range: str = "",
        timeout: int = 30,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Search Doubao Search Custom.

        Args:
            query: Search query. The API cuts it at 100 characters.
            max_results: Result cap. The API accepts 1-50 (default 10).
            need_content: Return only pages whose full text is available. Off
                by default: it drops every other page from the results.
            time_range: ``OneDay``/``OneWeek``/``OneMonth``/``OneYear`` or an ISO
                window (e.g. ``2026-01-01..2026-08-01``).
            timeout: Request timeout in seconds.
            **kwargs: Additional provider options.

        Returns:
            WebSearchResponse: Standardized search response.
        """
        count = clamp(max_results, 50)
        payload: dict[str, Any] = {
            "Query": query,
            "SearchType": "web",
            "Count": count,
            "Filter": {"NeedContent": bool(need_content), "NeedUrl": True},
        }
        if time_range:
            payload["TimeRange"] = time_range
        response = requests.post(
            self.BASE_URL,
            headers={"Authorization": f"Bearer {self.api_key}"},
            json=payload,
            timeout=timeout,
            allow_redirects=False,
            **self._transport(),
        )
        data = self._read(response)
        # Failures arrive as a 200 with the reason in the envelope.
        if (error := (data.get("ResponseMetadata") or {}).get("Error")) or not isinstance(
            data.get("Result"), dict
        ):
            raise SearchProviderError(
                f"Doubao Search API error: {self._failure(error, 'the response has no Result')}"
            )
        rows = rows_of(data["Result"].get("WebResults"))[:count]
        return self._respond(
            query,
            [_result(row) for row in rows],
            model="doubao-search-web",
            extras=[
                {"website": text(row.get("SiteName")), "icon": text(row.get("LogoUrl"))}
                for row in rows
            ],
            metadata={"result_count": data["Result"].get("ResultCount", len(rows))},
        )


def _result(row: dict[str, Any]) -> SearchResult:
    # ``Summary`` (500-1000 characters) is written for models; the page text wins
    # when it was asked for.
    summary, content = text(row.get("Summary")), text(row.get("Content"))
    return SearchResult(
        title=text(row.get("Title")),
        url=text(row.get("Url")),
        snippet=text(row.get("Snippet")),
        date=text(row.get("PublishTime")),
        source=text(row.get("SiteName")) or "Doubao Search",
        content=content or summary,
        score=float(row.get("RankScore") or 0.0),
        attributes={"summary": summary} if content and summary else {},
    )
