"""SERP Maven search provider, known as google-browser-scraper until 2026.

Talks to a self-hosted ``serve`` endpoint, which runs each
Google query in a real browser through the user's own proxy and answers with
SerpApi-shaped JSON (``organic_results`` plus ``search_metadata``).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import requests

from ..base import BaseSearchProvider, clamp, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider

# A query is a page load in a real browser: typically 10-25 s, more when the
# server has to warm up a new browser identity first.
DEFAULT_TIMEOUT = 90


class GoogleBrowserScraperError(RuntimeError):
    """The endpoint replied, but without a usable results page."""


def _validate_base_url(base_url: str) -> str:
    normalized = base_url.strip().rstrip("/")
    try:
        parsed = urlparse(normalized if "://" in normalized else f"http://{normalized}")
        valid = parsed.scheme in {"http", "https"} and parsed.hostname
        parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise requests.exceptions.InvalidURL(
            "google-browser-scraper base_url must be a valid HTTP/HTTPS address."
        )
    return parsed.geturl().rstrip("/")


def _metadata(page: dict[str, Any]) -> dict[str, Any]:
    return page.get("search_metadata") or {}


@register_provider("google_browser_scraper")
class GoogleBrowserScraperProvider(BaseSearchProvider):
    """Google results from a self-hosted SERP Maven server."""

    description = "Self-hosted Google search in a real browser (SERP Maven)"
    API_KEY_ENV_VARS = ()

    def search(
        self,
        query: str,
        base_url: str = "",
        max_results: int = 5,
        timeout: int = DEFAULT_TIMEOUT,
        **kwargs: Any,
    ) -> WebSearchResponse:
        if not base_url:
            raise ValueError("google-browser-scraper requires base_url")
        endpoint = f"{_validate_base_url(base_url)}/search.json"
        headers = {"Accept": "application/json"}
        if self.api_key:
            # The server's optional SERPMAVEN_API_KEY; a header keeps it out of logged URLs.
            headers["Authorization"] = f"Bearer {self.api_key}"
        resp = requests.get(
            endpoint, params={"q": query}, headers=headers, timeout=timeout, **self._transport()
        )
        if resp.status_code != 200:
            # Keep the status for diagnostics, without echoing upstream bodies or keys.
            raise requests.HTTPError(
                f"google-browser-scraper returned HTTP {resp.status_code}.", response=resp
            )
        try:
            payload = resp.json()
        except ValueError as exc:
            raise GoogleBrowserScraperError(
                "google-browser-scraper did not return valid JSON."
            ) from exc
        # Several pages come back as a list of records.
        pages = rows_of(payload if isinstance(payload, list) else [payload])
        if not pages:
            raise GoogleBrowserScraperError("google-browser-scraper returned an unexpected body.")
        read = [page for page in pages if _metadata(page).get("status") == "Success"]
        meta = _metadata(pages[0])
        if not read:
            # A captcha or a blocked exit is reported, not passed off as "no results",
            # so web_search can fall through to the next provider.
            verdict = meta.get("page_verdict") or "error"
            raise GoogleBrowserScraperError(
                f"google-browser-scraper got no results page ({verdict})."
            )

        found: dict[str, SearchResult] = {}
        for row in (row for page in read for row in rows_of(page.get("organic_results"))):
            url = text(row.get("link"))
            if url.startswith(("http://", "https://")):
                found.setdefault(
                    url,
                    SearchResult(
                        title=text(row.get("title")) or url,
                        url=url,
                        snippet=text(row.get("snippet")),
                        date=text(row.get("date")),
                        source="Google",
                    ),
                )
        results = list(found.values())[: clamp(max_results, 10)]
        return self._respond(query, results, model="google")
