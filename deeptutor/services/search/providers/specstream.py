"""SpecStream search provider.

API: https://specstream.ai/docs/search-api

SpecStream answers a question from the live web: a confirmed ``answer`` for
fact questions, ``rows`` for every value found, and ``sources`` for the pages
read in rank order.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import requests

from ..base import BaseSearchProvider, clamp, rows_of, text
from ..types import Citation, SearchResult, WebSearchResponse
from . import register_provider


@register_provider("specstream")
class SpecStreamProvider(BaseSearchProvider):
    """SpecStream answer-first web search provider."""

    description = "Answer-first live web search"
    BASE_URL = "https://api.specstream.ai/v1/web-search"
    API_KEY_ENV_VARS = ("SPECSTREAM_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        max_results: int = 5,
        timeout: int = 30,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Search SpecStream.

        Args:
            query: Search query in everyday words (1-2,000 chars).
            max_results: Result cap (1-100). Billing counts every ten started.
            timeout: Request timeout in seconds.
            **kwargs: Additional options, including ``base_url``.

        Returns:
            WebSearchResponse: Standardized search response.
        """
        endpoint = str(kwargs.get("base_url") or self.BASE_URL)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        cap = clamp(max_results, 100)
        params = {"q": query, "num": cap}
        request_kwargs: dict[str, Any] = {"headers": headers, "params": params}
        if self.proxy:
            request_kwargs["proxies"] = {"http": self.proxy, "https": self.proxy}
        resp = requests.get(endpoint, timeout=timeout, **request_kwargs)
        data = self._read(resp).get("data") or {}
        # The answer is written only when two sites print the value (or the
        # vote rates it likelier than not); rows keep every candidate found.
        answer = str((data.get("answer") or {}).get("value") or "")
        rows = rows_of(data.get("rows"))
        sources = rows_of(data.get("sources"))[:cap]
        if not answer and data.get("kind") == "list":
            answer = _list_answer(rows)

        citations: list[Citation] = []
        search_results: list[SearchResult] = []
        for idx, src in enumerate(sources, 1):
            title = str(src.get("title", "") or "")
            url = str(src.get("url", "") or "")
            snippet = text(src.get("snippet"))
            excerpt = text(src.get("excerpt"))
            site = str(src.get("site", "") or "")
            date = text(src.get("published") or src.get("published_at"))
            search_results.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    date=date,
                    source=site or "SpecStream",
                    content=excerpt,
                )
            )
            citations.append(
                Citation(
                    id=idx,
                    reference=f"[{idx}]",
                    url=url,
                    title=title,
                    snippet=snippet,
                    date=date,
                    source=site or "SpecStream",
                    content=excerpt,
                    website=site,
                )
            )

        metadata: dict[str, Any] = {"finish_reason": "stop", "kind": str(data.get("kind") or "")}
        if data.get("request_id"):
            metadata["request_id"] = data["request_id"]
        if data.get("took_ms") is not None:
            metadata["took_ms"] = data["took_ms"]
        # On a list request the rows are the results the query asked for;
        # nothing else in the standard response shape carries them.
        if rows:
            metadata["rows"] = [
                {
                    "name": row.get("name", ""),
                    "page": row.get("page", ""),
                    "probability": row.get("probability"),
                    **{key: row[key] for key in ("snippet", "fields", "sources") if row.get(key)},
                }
                for row in rows
            ]

        return WebSearchResponse(
            query=query,
            answer=answer,
            provider="specstream",
            timestamp=datetime.now().isoformat(),
            model="specstream-web-search",
            citations=citations,
            search_results=search_results,
            metadata=metadata,
        )


def _list_answer(rows: list[dict[str, Any]]) -> str:
    """The items a list question asked for; the API has no prose for these."""
    lines = []
    for row in rows:
        fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
        details = "; ".join(f"{key}: {value}" for key, value in fields.items() if value)
        note = details or text(row.get("snippet"))
        page = f" ({row['page']})" if row.get("page") else ""
        lines.append(f"- {text(row.get('name'))}{f' — {note}' if note else ''}{page}")
    return "\n".join(lines)
