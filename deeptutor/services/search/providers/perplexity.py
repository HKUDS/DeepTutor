"""Perplexity search providers.

``perplexity`` answers the question itself through the Agent API, which replaced
the Sonar chat completions on 2026-09-27. ``perplexity_search`` returns plain
ranked results from the same account.

API: https://docs.perplexity.ai/api-reference/agent-post
     https://docs.perplexity.ai/api-reference/search-post
"""

from __future__ import annotations

from typing import Any

import requests

from ..base import BaseSearchProvider, SearchProviderError, clamp, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider


class _PerplexityEndpoint(BaseSearchProvider):
    API_KEY_ENV_VARS = ("PERPLEXITY_API_KEY", "SEARCH_API_KEY")

    def _post(self, payload: dict[str, Any], timeout: int, base_url: str | None) -> dict[str, Any]:
        response = requests.post(
            base_url or self.BASE_URL,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                # Identify DeepTutor traffic to the Perplexity API for attribution.
                "X-Pplx-Integration": "deeptutor",
            },
            json=payload,
            timeout=timeout,
            **self._transport(),
        )
        return self._read(response)


@register_provider("perplexity")
class PerplexityProvider(_PerplexityEndpoint):
    """Perplexity Agent: searches the web and writes the answer."""

    description = "AI-powered search with answers"
    BASE_URL = "https://api.perplexity.ai/v1/agent"

    def search(
        self,
        query: str,
        max_results: int = 5,
        effort: str = "fast",
        timeout: int = 60,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """
        Ask Perplexity's search agent.

        Args:
            query: Search query.
            max_results: Results each search of the agent may read (1-50).
            effort: ``fast``, ``low``, ``medium``, ``high`` or ``xhigh``; higher
                levels search more often and cost more.
            timeout: Request timeout in seconds.
            **kwargs: Additional options, including ``base_url``.

        Returns:
            WebSearchResponse: Standardized search response, answer included.
        """
        from deeptutor.services.llm.metrics import CallMeasurement

        payload = {
            "effort": effort,
            "input": query,
            "tools": [{"type": "web_search", "max_results": clamp(max_results, 50)}],
        }
        meter = CallMeasurement(model=f"agent-{effort}", provider="perplexity", messages=query)
        try:
            data = self._post(payload, timeout, kwargs.get("base_url"))
            if data.get("status") == "failed" or data.get("error"):
                raise SearchProviderError(f"Perplexity API error: {self._failure(data)}")
        except BaseException:
            meter.finish(status="failed")
            raise

        output = rows_of(data.get("output"))
        answer = "".join(
            text(block.get("text"))
            for item in output
            if item.get("type") == "message"
            for block in rows_of(item.get("content"))
            if block.get("type") == "output_text"
        )
        meter.usage = data.get("usage")
        meter.output_chars = len(answer)
        meter.finish()

        # The agent may search several times and find the same page again.
        sources = {
            text(row.get("url")): row
            for item in reversed(output)
            if item.get("type") == "search_results"
            for row in reversed(rows_of(item.get("results")))
        }
        results = [_result(row) for row in reversed(sources.values())]
        usage = data.get("usage") or {}
        return self._respond(
            query,
            results,
            model=text(data.get("model")) or f"agent-{effort}",
            answer=answer,
            usage={
                "prompt_tokens": usage.get("input_tokens", 0),
                "completion_tokens": usage.get("output_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
            },
            metadata={"finish_reason": text(data.get("status")) or "stop"},
        )


@register_provider("perplexity_search")
class PerplexitySearchProvider(_PerplexityEndpoint):
    """Perplexity Search API: ranked results, no written answer."""

    description = "Ranked web results from Perplexity's index"
    BASE_URL = "https://api.perplexity.ai/search"

    def search(
        self, query: str, max_results: int = 5, timeout: int = 30, **kwargs: Any
    ) -> WebSearchResponse:
        """Search Perplexity's index; ``max_results`` accepts 1-20."""
        count = clamp(max_results, 20)
        data = self._post({"query": query, "max_results": count}, timeout, kwargs.get("base_url"))
        results = [_result(row) for row in rows_of(data.get("results"))[:count]]
        return self._respond(query, results, model="perplexity-search")


def _result(row: dict[str, Any]) -> SearchResult:
    return SearchResult(
        title=text(row.get("title")),
        url=text(row.get("url")),
        snippet=text(row.get("snippet")),
        date=text(row.get("date") or row.get("last_updated")),
        source=text(row.get("source")),
    )
