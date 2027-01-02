"""Olostep search provider.

API: https://docs.olostep.com/features/search

``POST /v1/searches`` takes a natural-language ``query`` and returns a
deduplicated list of links (``result.links[]`` with ``url``, ``title`` and
``description``). ``limit`` accepts 1-25, so ``max_results`` is clamped to
that range. Domain filters are forwarded as ``include_domains`` /
``exclude_domains`` when the caller passes them.

A ``description`` can run to several thousand characters of page text, so
the snippet keeps its first ``SNIPPET_CHARS`` characters; ``web_fetch`` reads
the whole page when it is needed.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import requests

from ..base import BaseSearchProvider, SearchProviderError, clamp, rows_of
from ..types import SearchResult, WebSearchResponse
from . import register_provider

# The API rejects a ``limit`` outside 1-25.
MAX_LIMIT = 25
SNIPPET_CHARS = 500


@register_provider("olostep")
class OlostepProvider(BaseSearchProvider):
    """Olostep web search: ranked links with titles and descriptions."""

    description = "Web search with titles and descriptions"
    BASE_URL = "https://api.olostep.com/v1/searches"
    API_KEY_ENV_VARS = ("OLOSTEP_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        max_results: int = 5,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        timeout: int = 60,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Search Olostep.

        Args:
            query: Search query in natural language.
            max_results: Result cap, clamped to the API's 1-25 range.
            include_domains: Only return results from these domains.
            exclude_domains: Drop results from these domains.
            timeout: Request timeout in seconds.
            **kwargs: Additional options, including ``base_url``.

        Returns:
            WebSearchResponse: Standardized search response.
        """
        cap = clamp(max_results, MAX_LIMIT)
        payload: dict[str, Any] = {"query": query, "limit": cap}
        if include_domains:
            payload["include_domains"] = list(include_domains)
        if exclude_domains:
            payload["exclude_domains"] = list(exclude_domains)

        response = requests.post(
            str(kwargs.get("base_url") or self.BASE_URL),
            headers={"Accept": "application/json", "Authorization": f"Bearer {self.api_key}"},
            json=payload,
            timeout=timeout,
            **self._transport(),
        )
        data = self._read(response)
        result = data.get("result")
        links = result.get("links") if isinstance(result, dict) else None
        if not isinstance(links, list):
            raise SearchProviderError("Olostep API error: response has no result.links list")

        results = [_parse_link(link) for link in rows_of(links) if _is_http_url(link.get("url"))]
        results = results[:cap]
        metadata: dict[str, Any] = {"finish_reason": "stop"}
        if data.get("id"):
            metadata["search_id"] = data["id"]
        usage: dict[str, Any] = {}
        if data.get("credits_consumed") is not None:
            usage["credits_used"] = data["credits_consumed"]
        return self._respond(
            query,
            results,
            model="olostep-search",
            extras=[{"website": item.source} for item in results],
            usage=usage,
            metadata=metadata,
        )


def _is_http_url(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(("http://", "https://"))


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _snippet(value: Any) -> str:
    text = " ".join(_text(value).split())
    if len(text) <= SNIPPET_CHARS:
        return text
    cut = text[:SNIPPET_CHARS].rsplit(" ", 1)[0] or text[:SNIPPET_CHARS]
    return cut.rstrip(" ,.;:") + "…"


def _parse_link(link: dict[str, Any]) -> SearchResult:
    url = link["url"]
    return SearchResult(
        title=_text(link.get("title")) or url,
        url=url,
        snippet=_snippet(link.get("description")),
        source=urlsplit(url).hostname or "Olostep",
    )
