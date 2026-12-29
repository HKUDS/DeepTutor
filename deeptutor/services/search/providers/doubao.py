"""Doubao (豆包 / Volcengine Ark) search provider.

API: https://ark.cn-beijing.volces.com/api/v3/responses

On Ark, web search exists only as a built-in ``web_search`` tool on the Responses
API; the standalone search product is ``doubao_custom``. So a query here runs through a Doubao
model that searches, reads, and writes the answer itself, which is why this
provider reports ``supports_answer`` and skips consolidation.

Its ``sources`` knob is the real differentiator: besides the open web it can
read ByteDance-owned corpora (Toutiao news, Douyin, Moji weather) that no other
provider indexes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import requests

from ..base import BaseSearchProvider, SearchProviderError, clamp
from ..types import Citation, SearchResult, WebSearchResponse
from . import register_provider

_SOURCES = ("search_engine", "toutiao", "douyin", "moji", "doubao")
# Ark pins model ids to a dated release; override via the `model` kwarg.
_DEFAULT_MODEL = "doubao-seed-2-0-lite-260428"


@register_provider("doubao")
class DoubaoProvider(BaseSearchProvider):
    """Doubao web search provider (Volcengine Ark Responses API)."""

    description = "Doubao AI search with answers (豆包)"
    BASE_URL = "https://ark.cn-beijing.volces.com/api/v3/responses"
    API_KEY_ENV_VARS = ("ARK_API_KEY", "DOUBAO_API_KEY", "SEARCH_API_KEY")

    def search(
        self,
        query: str,
        max_results: int = 5,
        model: str = _DEFAULT_MODEL,
        sources: list[str] | None = None,
        max_keyword: int | None = None,
        timeout: int = 60,
        **kwargs: Any,
    ) -> WebSearchResponse:
        """Search via Doubao's web_search tool.

        Args:
            query: Search query.
            max_results: Passed as the tool's ``limit``.
            model: Ark model id. Ids carry a dated suffix and are retired over
                time, so this is overridable.
            sources: Corpora to search; any of ``search_engine``, ``toutiao``,
                ``douyin``, ``moji``, or ``doubao`` on its own. Defaults to
                ``["search_engine"]``.
            max_keyword: Cap on keywords the model expands the query into.
            timeout: Request timeout in seconds. Higher than the SERP providers
                because a model reads the pages before answering.
            **kwargs: Additional options, including ``base_url``.

        Returns:
            WebSearchResponse: Standardized search response, answer included.
        """
        selected = list(sources or ["search_engine"])
        for source in selected:
            if source not in _SOURCES:
                raise ValueError(f"Doubao source must be one of {list(_SOURCES)}, got {source!r}.")

        if "doubao" in selected and len(selected) > 1:
            raise ValueError("Doubao source 'doubao' cannot be combined with other sources.")

        endpoint = str(kwargs.get("base_url") or self.BASE_URL)
        tool: dict[str, Any] = {"type": "web_search", "sources": selected}
        # The ``doubao`` corpus decides for itself how much it reads.
        if selected != ["doubao"]:
            tool["limit"] = clamp(max_results, 50)
            if max_keyword is not None:
                tool["max_keyword"] = clamp(max_keyword, 50)
        payload = {"model": model, "input": query, "tools": [tool]}

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        request_kwargs: dict[str, Any] = {"headers": headers, "json": payload}
        if self.proxy:
            request_kwargs["proxies"] = {"http": self.proxy, "https": self.proxy}
        from deeptutor.services.llm.metrics import CallMeasurement

        meter = CallMeasurement(model=model, provider="doubao", messages=query)
        try:
            resp = requests.post(endpoint, timeout=timeout, **request_kwargs)
            data = self._read(resp)
            if data.get("error") or data.get("status") == "failed":
                raise SearchProviderError(f"Doubao API error: {self._failure(data)}")
        except BaseException:
            meter.finish(status="failed")
            raise
        meter.usage = data.get("usage")
        # Non-streaming responses provide no TTFT; only estimate tokens if usage is absent.
        meter.output_chars = sum(
            len(str(block.get("text") or ""))
            for item in data.get("output") or []
            for block in item.get("content") or []
        )
        meter.finish()

        # Walk output[] -> message -> content[] -> output_text, collecting the
        # answer text and the url_citation annotations hanging off it.
        answer_parts: list[str] = []
        annotations: list[dict[str, Any]] = []
        for item in data.get("output") or []:
            if item.get("type") != "message":
                continue
            for block in item.get("content") or []:
                if block.get("type") != "output_text":
                    continue
                if block.get("text"):
                    answer_parts.append(str(block["text"]))
                for annotation in block.get("annotations") or []:
                    if annotation.get("type") == "url_citation":
                        annotations.append(annotation)

        # The model decides whether to search. An answer from its memory is not a
        # search result, so let the caller try another provider.
        searched = any(item.get("type") == "web_search_call" for item in data.get("output") or [])
        if answer_parts and not searched and not annotations:
            raise SearchProviderError("Doubao answered without searching the web.")

        citations: list[Citation] = []
        search_results: list[SearchResult] = []
        seen: set[str] = set()
        for annotation in annotations:
            url = str(annotation.get("url", "") or "")
            # The same source can be cited from several sentences.
            if not url or url in seen:
                continue
            seen.add(url)
            idx = len(citations) + 1
            title = str(annotation.get("title", "") or "")
            summary = str(annotation.get("summary", "") or "")
            site_name = str(annotation.get("site_name", "") or "")
            date = str(annotation.get("publish_time", "") or "")
            search_results.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=summary,
                    date=date,
                    source=site_name or "Doubao",
                )
            )
            citations.append(
                Citation(
                    id=idx,
                    reference=f"[{idx}]",
                    url=url,
                    title=title,
                    snippet=summary,
                    date=date,
                    source=site_name or "Doubao",
                    icon=str(annotation.get("logo_url", "") or ""),
                    website=site_name,
                )
            )

        usage = data.get("usage") or {}
        return WebSearchResponse(
            query=query,
            answer="".join(answer_parts),
            provider="doubao",
            timestamp=datetime.now().isoformat(),
            model=str(data.get("model") or model),
            citations=citations,
            search_results=search_results,
            usage={
                "prompt_tokens": usage.get("input_tokens", 0),
                "completion_tokens": usage.get("output_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
            },
            metadata={"finish_reason": data.get("status") or "stop"},
        )
