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

from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import requests

from ..base import BaseSearchProvider
from ..types import Citation, SearchResult, WebSearchResponse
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
        endpoint = str(kwargs.get("base_url") or self.BASE_URL)
        cap = max(1, min(int(max_results), MAX_LIMIT))
        payload: dict[str, Any] = {"query": query, "limit": cap}
        if include_domains:
            payload["include_domains"] = list(include_domains)
        if exclude_domains:
            payload["exclude_domains"] = list(exclude_domains)

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        request_kwargs: dict[str, Any] = {"headers": headers, "json": payload}
        if self.proxy:
            request_kwargs["proxies"] = {"http": self.proxy, "https": self.proxy}
        resp = requests.post(endpoint, timeout=timeout, **request_kwargs)
        if resp.status_code != 200:
            raise Exception(f"Olostep API error: {resp.status_code} - {resp.text[:500]}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise Exception("Olostep API error: response is not JSON") from exc
        result = data.get("result") if isinstance(data, dict) else None
        links = result.get("links") if isinstance(result, dict) else None
        if not isinstance(links, list):
            raise Exception("Olostep API error: response has no result.links list")

        search_results = [
            _parse_link(link)
            for link in links
            if isinstance(link, dict) and _is_http_url(link.get("url"))
        ][:cap]
        citations = [
            Citation(
                id=idx,
                reference=f"[{idx}]",
                url=item.url,
                title=item.title,
                snippet=item.snippet,
                source=item.source,
                website=item.source,
            )
            for idx, item in enumerate(search_results, 1)
        ]

        metadata: dict[str, Any] = {"finish_reason": "stop"}
        if data.get("id"):
            metadata["search_id"] = data["id"]
        usage: dict[str, Any] = {}
        if data.get("credits_consumed") is not None:
            usage["credits_used"] = data["credits_consumed"]

        return WebSearchResponse(
            query=query,
            answer="",
            provider="olostep",
            timestamp=datetime.now().isoformat(),
            model="olostep-search",
            citations=citations,
            search_results=search_results,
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
