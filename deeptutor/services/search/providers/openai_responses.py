"""OpenAI web search through the Responses API.

A model searches the live web with OpenAI's built-in ``web_search`` tool and
writes the answer itself; each page it relied on comes back as a
``url_citation`` annotation on that message. So one call returns the answer and
its sources together, billed to an API key. That is what sets it apart from the
search the Codex sign-in carries, which runs on a ChatGPT plan.

API: https://platform.openai.com/docs/guides/tools-web-search
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

import requests

from ..base import BaseSearchProvider, SearchProviderError, rows_of, text
from ..types import SearchResult, WebSearchResponse
from . import register_provider

# Model ids are retired over the years. The request's ``model``, or the
# ``engine`` saved on the Search profile, names another one.
DEFAULT_SEARCH_MODEL = "gpt-6-luna"

# A citation marker inside the answer text reads ``cite``, then the reference
# it points at, each wrapped in one of two private-use characters (U+E200
# before, U+E201 after). The reference is opaque, and nothing renders it.
_MARKER = re.compile("\ue200[^\ue200\ue201]*\ue201[^\ue200\ue201]*\ue201")

_CITATION_TYPES = {None, "url_citation", "url"}
_SEARCH_CALL_TYPES = {"web_search_call", "web_search"}


def _url(annotation: dict[str, Any]) -> str:
    return text(annotation.get("url")).strip()


def _site(url: str) -> str:
    return urlparse(url).netloc or "OpenAI"


_STOPPED_SHORT = {"failed", "cancelled", "incomplete"}


def _stopped_short(data: dict[str, Any]) -> str:
    """Why a 200 still holds no usable answer, or ``""`` when it holds one."""
    if data.get("error"):
        return "error"
    status = text(data.get("status"))
    if status not in _STOPPED_SHORT:
        return ""
    details = data.get("incomplete_details")
    return (text(details.get("reason")) if isinstance(details, dict) else "") or status


@register_provider("openai_responses")
class OpenAIResponsesSearchProvider(BaseSearchProvider):
    """OpenAI model that searches the web and writes the answer."""

    description = "Web search and a written answer from an OpenAI model"
    BASE_URL = "https://api.openai.com/v1/responses"
    API_KEY_ENV_VARS = ("OPENAI_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        max_results: int = 5,
        model: str | None = None,
        search_engine: str | None = None,
        timeout: int = 60,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Ask an OpenAI model to search the web and answer.

        Args:
            query: Search query in everyday words.
            max_results: Accepted for the shared call shape. OpenAI's tool has
                no result count: the model decides how many pages to read.
            model: OpenAI model id for this call.
            search_engine: The ``engine`` saved on the Search profile, which
                names the model for this provider; used when ``model`` is not
                given.
            timeout: Request timeout in seconds. Higher than the SERP providers
                because a model reads the pages before answering.
            **kwargs: Additional options, including ``base_url``.

        Returns:
            WebSearchResponse: Standardized search response, answer included.
        """
        model = model or search_engine or DEFAULT_SEARCH_MODEL
        request_kwargs: dict[str, Any] = {
            "headers": {"Authorization": f"Bearer {self.api_key}"},
            "json": {"model": model, "input": query, "tools": [{"type": "web_search"}]},
        }
        if self.proxy:
            request_kwargs["proxies"] = {"http": self.proxy, "https": self.proxy}

        from deeptutor.services.llm.metrics import CallMeasurement

        meter = CallMeasurement(model=model, provider=self.name, messages=query)
        try:
            response = requests.post(
                str(kwargs.get("base_url") or self.BASE_URL), timeout=timeout, **request_kwargs
            )
            data = self._read(response)
            if stopped := _stopped_short(data):
                reason = self._failure(data) if data.get("error") else stopped
                raise SearchProviderError(f"{self.display_name} API error: {reason}")
        except BaseException:
            meter.finish(status="failed")
            raise

        # Walk output[] -> message -> content[] -> output_text. The answer is
        # the text of those blocks; the sources are the url_citation
        # annotations hanging off them, in the order they were cited.
        output = rows_of(data.get("output"))
        blocks = [
            (
                text(block.get("text")),
                [
                    annotation
                    for annotation in rows_of(block.get("annotations"))
                    if annotation.get("type") in _CITATION_TYPES
                ],
            )
            for item in output
            if item.get("type") == "message"
            for block in rows_of(item.get("content"))
            if block.get("type") == "output_text"
        ]
        annotations = [annotation for _, found in blocks for annotation in found]
        searched = any(item.get("type") in _SEARCH_CALL_TYPES for item in output)

        meter.usage = data.get("usage")
        meter.output_chars = sum(len(block_text) for block_text, _ in blocks)
        meter.finish()

        results: list[SearchResult] = []
        number_of: dict[str, int] = {}
        for annotation in annotations:
            url = _url(annotation)
            # The same page is often cited from several sentences.
            if not url or url in number_of:
                continue
            number_of[url] = len(results) + 1
            results.append(
                SearchResult(
                    title=text(annotation.get("title")), url=url, snippet="", source=_site(url)
                )
            )

        parts: list[str] = []
        for block_text, found in blocks:
            numbers = [number_of.get(_url(annotation)) for annotation in found]
            if len(_MARKER.findall(block_text)) == len(found) and None not in numbers:
                # One marker per annotation, both in reading order: each marker
                # becomes the number of the page it cites.
                parts.append(_MARKER.sub(lambda _match: f"[{numbers.pop(0)}]", block_text))
            else:
                # Several pages behind one marker, or none behind any: the
                # order no longer says which marker means which page.
                parts.append(_MARKER.sub("", block_text))
        answer = "".join(parts).replace("\ue200", "").replace("\ue201", "").strip()

        # The model decides whether to search. An answer from its memory is
        # not a search result, so let the caller try another provider.
        if not answer:
            raise SearchProviderError(
                f"{self.display_name} API error: the model returned no answer"
            )
        if not searched and not annotations:
            raise SearchProviderError(f"{self.display_name} answered without searching the web.")

        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        return self._respond(
            query,
            results,
            model=text(data.get("model")) or model,
            answer=answer,
            usage={
                "prompt_tokens": usage.get("input_tokens", 0),
                "completion_tokens": usage.get("output_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
            },
        )
