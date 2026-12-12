"""Text Responses for a locally authorized ChatGPT plan."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

import httpx

from deeptutor.services.chatgpt_plan_context import PlanError, request_allowed
from deeptutor.services.llm.exceptions import LLMChatGPTPlanLoginRequired, LLMChatGPTPlanUsageLimit
from deeptutor.services.llm.provider_core.base import LLMProvider, LLMResponse
from deeptutor.services.llm.provider_core.openai_responses.parsing import iter_sse

_MESSAGES = {
    "desktop_required": "ChatGPT plan is available in Open DeepTutor Desktop.",
    "interactive_request_required": "Use ChatGPT Plan in Desktop chat or run a language-model test in Settings.",
    "access_renewed": "The ChatGPT connection was refreshed. Try again.",
    "request_account_changed": "The active ChatGPT account changed. Send the request again to use the new account.",
    "sharing_required": "Enable ChatGPT plan usage in Providers to send messages.",
    "subscription_sharing_user_not_eligible": "This ChatGPT account or workspace cannot use plan sharing.",
    "subscription_sharing_usage_unavailable": "ChatGPT plan usage is temporarily unavailable. Try again later.",
    "unsupported_request": "Use a new text chat with the ChatGPT plan provider. This preview handles text messages only.",
    "incomplete_response": "ChatGPT did not complete the response. Try again.",
    "search_unavailable": "ChatGPT Plan web search is unavailable. Check your account, model and Search settings.",
    "search_sources_rejected": "The web search response did not contain usable citations under the configured source policy.",
}


def _input(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for message in messages:
        role = message.get("role")
        content = message.get("content")
        if role not in {"user", "assistant", "developer", "system"} or message.get("tool_calls"):
            raise PlanError("unsupported_request")
        if isinstance(content, list) and all(
            isinstance(item, dict)
            and item.get("type") in {"text", "input_text"}
            and isinstance(item.get("text"), str)
            for item in content
        ):
            content = "\n".join(item["text"] for item in content)
        if not isinstance(content, str):
            raise PlanError("unsupported_request")
        if content:
            result.append({"role": "developer" if role == "system" else role, "content": content})
    return result


def _web_search_tool(tools: list[dict[str, Any]] | None) -> bool:
    return bool(
        tools
        and len(tools) == 1
        and tools[0].get("type") == "function"
        and (tools[0].get("function") or {}).get("name") == "web_search"
    )


def render_search_answer(result: dict[str, Any], text: str) -> tuple[str, list[dict[str, str]]]:
    """Keep clickable inline references only when all returned sources pass policy."""
    from deeptutor.services.search import _get_source_filter_settings
    from deeptutor.services.search.source_filter import filter_web_search_response
    from deeptutor.services.search.types import Citation, WebSearchResponse

    blocks: list[dict[str, Any]] = []
    searched = False
    for item in result.get("output") or []:
        if not isinstance(item, dict):
            continue
        searched |= item.get("type") == "web_search_call"
        if item.get("type") == "message":
            blocks.extend(
                block
                for block in item.get("content") or []
                if isinstance(block, dict)
                and block.get("type") == "output_text"
                and isinstance(block.get("text"), str)
            )
    # A server may emit citations even if it omits the search-call item.
    searched = searched or any(block.get("annotations") for block in blocks)
    if not searched:
        return text, []
    # Positions are relative to each output text block, not to the entire SSE stream.
    if "".join(block["text"] for block in blocks) != text:
        raise PlanError("search_sources_rejected")
    citations: list[Citation] = []
    markers: list[list[tuple[int, int]]] = []
    for block in blocks:
        positions = []
        for annotation in block.get("annotations") or []:
            if not isinstance(annotation, dict) or annotation.get("type") != "url_citation":
                continue
            url, title = annotation.get("url"), annotation.get("title")
            end = annotation.get("end_index")
            start = annotation.get("start_index")
            if (
                not isinstance(url, str)
                or not isinstance(start, int)
                or not isinstance(end, int)
                or not 0 <= start < end <= len(block["text"])
            ):
                raise PlanError("search_sources_rejected")
            index = len(citations) + 1
            citations.append(Citation(index, f"[{index}]", url.strip(), str(title or "")))
            positions.append((end, index))
        markers.append(positions)
    if not citations:
        raise PlanError("search_sources_rejected")
    policy = _get_source_filter_settings()
    # Even with optional source filtering disabled, never create an unsafe link.
    if not policy.get("enabled", True):
        policy = {"enabled": True, "content_filtering": False}
    filtered = filter_web_search_response(
        WebSearchResponse(
            query="", answer=text, provider="openai_chatgpt_plan", citations=citations
        ),
        **policy,
    )
    if len(filtered.citations) != len(citations):
        raise PlanError("search_sources_rejected")
    rendered = []
    for block, positions in zip(blocks, markers, strict=True):
        value = block["text"]
        for end, index in sorted(positions, reverse=True):
            url = quote(citations[index - 1].url, safe=":/?#[]@!$&'*+,;=%")
            value = value[:end] + f" [Source {index}]({url})" + value[end:]
        rendered.append(value)
    return "".join(rendered), [{"url": c.url, "title": c.title} for c in citations]


class ChatGPTPlanProvider(LLMProvider):
    def __init__(self, default_model: str):
        super().__init__()
        self.default_model = default_model

    def get_default_model(self) -> str:
        return self.default_model

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        return await self.chat_stream(
            messages, tools, model, max_tokens, temperature, reasoning_effort, tool_choice, **kwargs
        )

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        on_content_delta: Callable[[str], Awaitable[None]] | None = None,
        on_reasoning_delta: Callable[[str], Awaitable[None]] | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        if not request_allowed.get():
            return LLMResponse(
                content=_MESSAGES["interactive_request_required"], finish_reason="error"
            )
        from deeptutor.services.chatgpt_plan import (
            RESOURCE,
            get_session,
            response_error_code,
        )

        try:
            search = _web_search_tool(tools)
            if tools and not search:
                raise PlanError("unsupported_request")
            # The plan endpoint accepts a narrower request than the shared provider interface.
            body: dict[str, Any] = {
                "model": model or self.default_model,
                "input": _input(messages),
                "store": False,
                "stream": True,
            }
            session = get_session()
            if search:
                from deeptutor.services.config import resolve_search_runtime_config
                from deeptutor.services.search import _get_web_search_config

                if (
                    not session.web_search_enabled()
                    or not _get_web_search_config().get("enabled", True)
                    or resolve_search_runtime_config().requested_provider == "none"
                ):
                    raise PlanError("search_unavailable")
                body["tools"] = [{"type": "web_search"}]
            token = await session.access_token()
            async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
                async with client.stream(
                    "POST",
                    f"{RESOURCE}/responses",
                    json=body,
                    headers={"Authorization": f"Bearer {token}"},
                ) as response:
                    if response.status_code != 200:
                        await response.aread()
                        try:
                            code = response_error_code(response.json())
                        except ValueError:
                            code = ""
                        if response.status_code == 401:
                            await session.rejected_access_token(token)
                        raise PlanError(code)
                    deltas: list[str] = []
                    completed_items: dict[int, dict[str, Any]] = {}
                    search_observed = False
                    async for event in iter_sse(response):
                        kind = event.get("type")
                        if search and kind == "response.output_item.done":
                            item, index = event.get("item"), event.get("output_index")
                            if isinstance(item, dict) and type(index) is int and index >= 0:
                                completed_items[index] = item
                        if search and (
                            (
                                kind in {"response.output_item.added", "response.output_item.done"}
                                and isinstance(event.get("item"), dict)
                                and event["item"].get("type") == "web_search_call"
                            )
                            or kind == "response.output_text.annotation.added"
                        ):
                            search_observed = True
                        if kind == "response.output_text.delta" and isinstance(
                            event.get("delta"), str
                        ):
                            delta = event["delta"]
                            deltas.append(delta)
                            # A searched answer is released only after citations and source policy pass.
                            if on_content_delta and not search:
                                await on_content_delta(delta)
                        elif kind == "response.completed":
                            result = event.get("response") or {}
                            if not deltas or result.get("status", "completed") != "completed":
                                raise PlanError("incomplete_response")
                            usage = result.get("usage") or {}
                            content = "".join(deltas)
                            citations: list[dict[str, str]] = []
                            if search:
                                # Some streamed plan responses omit output from their terminal
                                # event. The finalized output items carry the cited text.
                                if not result.get("output") and completed_items:
                                    result = {
                                        **result,
                                        "output": [
                                            completed_items[i] for i in sorted(completed_items)
                                        ],
                                    }
                                content, citations = await asyncio.to_thread(
                                    render_search_answer, result, content
                                )
                                if search_observed and not citations:
                                    raise PlanError("search_sources_rejected")
                                if on_content_delta:
                                    await on_content_delta(content)
                            return LLMResponse(
                                content=content,
                                provider_specific_fields={"citations": citations}
                                if citations
                                else {},
                                usage={
                                    "prompt_tokens": usage.get("input_tokens", 0),
                                    "completion_tokens": usage.get("output_tokens", 0),
                                    "total_tokens": usage.get("total_tokens", 0),
                                },
                            )
                        elif kind in {"response.failed", "response.incomplete", "error"}:
                            code = response_error_code(event.get("response") or event)
                            if code == "subscription_sharing_invalid_user":
                                await session.rejected_access_token(token)
                            raise PlanError(code or "incomplete_response")
                    raise PlanError("incomplete_response")
        except (PlanError, ValueError, httpx.HTTPError, OSError) as exc:
            code = exc.code if isinstance(exc, PlanError) else ""
            if code == "login_required":
                raise LLMChatGPTPlanLoginRequired(
                    "Reconnect your ChatGPT account in Providers."
                ) from None
            if code == "subscription_sharing_usage_limit_exceeded":
                raise LLMChatGPTPlanUsageLimit("ChatGPT plan usage is unavailable.") from None
            return LLMResponse(
                content=_MESSAGES.get(
                    code,
                    "The ChatGPT plan request failed. Try again or check your connection in Providers.",
                ),
                finish_reason="error",
            )
