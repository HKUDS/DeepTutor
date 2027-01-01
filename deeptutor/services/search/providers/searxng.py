"""SearXNG search provider."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import requests

from ..base import BaseSearchProvider, clamp, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider


class SearxngResponseError(ValueError):
    """The endpoint replied, but not with the SearXNG JSON search schema."""


def _validate_base_url(base_url: str) -> str:
    normalized = base_url.strip().rstrip("/")
    try:
        parsed = urlparse(normalized if "://" in normalized else f"http://{normalized}")
        valid = parsed.scheme in {"http", "https"} and parsed.hostname
        parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise requests.exceptions.InvalidURL("SearXNG base_url must be a valid HTTP/HTTPS address.")
    return parsed.geturl().rstrip("/")


@register_provider("searxng")
class SearxngProvider(BaseSearchProvider):
    """SearXNG provider."""

    description = "Self-hosted SearXNG endpoint"
    API_KEY_ENV_VARS = ()

    def search(
        self,
        query: str,
        base_url: str = "",
        max_results: int = 5,
        timeout: int = 20,
        **kwargs: Any,
    ) -> WebSearchResponse:
        if not base_url:
            raise ValueError("SearXNG requires base_url")
        endpoint = f"{_validate_base_url(base_url)}/search"
        params = {
            "q": query,
            "format": "json",
        }
        resp = requests.get(endpoint, params=params, timeout=timeout, **self._transport())
        if resp.status_code != 200:
            # Keep the status for diagnostics, without echoing upstream bodies or keys.
            raise requests.HTTPError(
                f"SearXNG API returned HTTP {resp.status_code}.", response=resp
            )
        try:
            payload = resp.json()
        except ValueError as exc:
            raise SearxngResponseError("SearXNG search did not return valid JSON.") from exc
        rows = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise SearxngResponseError("SearXNG JSON response is missing a valid results list.")
        results = [
            SearchResult(
                title=text(row.get("title")),
                url=text(row.get("url")),
                snippet=text(row.get("content")),
                date=text(row.get("publishedDate")),
                source=text(row.get("engine")) or "SearXNG",
                score=float(row.get("score") or 0.0),
            )
            for row in rows[: clamp(max_results, 10)]
        ]
        return self._respond(query, results, model="searxng")
