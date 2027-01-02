"""Azure OpenAI provider backed by the OpenAI SDK Responses API."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit
import uuid

from openai import APIStatusError, AsyncOpenAI

from deeptutor.services.llm.openai_http_client import openai_client_kwargs
from deeptutor.services.llm.provider_core.base import LLMProvider, LLMResponse
from deeptutor.services.llm.provider_core.openai_responses import (
    adapt_chat_kwargs_to_responses,
    consume_sdk_stream,
    convert_messages,
    convert_tool_choice,
    convert_tools,
    parse_response_output,
)
from deeptutor.services.llm.provider_core.openai_stream import managed_openai_stream
from deeptutor.services.llm.stream_timeout import get_stream_idle_timeout_seconds
from deeptutor.services.llm.thinking_levels import responses_effort
from deeptutor.services.provider_registry import is_openai_reasoning_model

_ENDPOINT_SUFFIXES = (
    "/chat/completions",
    "/completions",
    "/responses",
    "/embeddings",
)
_DEPLOYMENT_SEGMENT = re.compile(r"/deployments/[^/]+")


def normalize_azure_base_url(api_base: str) -> str:
    """Reduce any Azure OpenAI endpoint spelling to the ``/openai/v1`` surface.

    The portal hands out classic endpoints such as
    ``https://res.openai.azure.com/openai/deployments/<name>/chat/completions``
    (often with ``?api-version=``). Appending ``/openai/v1`` to those verbatim
    yields an unreachable path, so chat answered ``404 Resource not found``
    while the settings probe — which builds classic URLs — kept passing.
    """
    raw = (api_base or "").strip()
    if not raw:
        return raw
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = f"https://{raw}"

    parsed = urlsplit(raw)
    path = parsed.path.rstrip("/")

    stripped = True
    while stripped:
        stripped = False
        for suffix in _ENDPOINT_SUFFIXES:
            if path.endswith(suffix):
                path = path[: -len(suffix)].rstrip("/")
                stripped = True

    path = _DEPLOYMENT_SEGMENT.sub("", path).rstrip("/")
    for surface in ("/openai/v1", "/openai"):
        if path.endswith(surface):
            path = path[: -len(surface)].rstrip("/")
            break

    return urlunsplit((parsed.scheme, parsed.netloc, f"{path}/openai/v1/", "", ""))


class AzureOpenAIProvider(LLMProvider):
    """Azure OpenAI provider using the Responses API."""

    def __init__(
        self,
        api_key: str = "",
        api_base: str = "",
        default_model: str = "gpt-5.2-chat",
        extra_headers: dict[str, str] | None = None,
        api_version: str | None = None,
    ):
        super().__init__(api_key, api_base)
        self.default_model = default_model
        self.extra_headers = extra_headers or {}

        if not api_key:
            raise ValueError("Azure OpenAI api_key is required")
        if not api_base:
            raise ValueError("Azure OpenAI api_base is required")

        base_url = normalize_azure_base_url(api_base)

        # Azure authenticates API keys through ``api-key``; the SDK only sends
        # ``Authorization: Bearer``, which the service reserves for Entra tokens.
        headers = {"x-session-affinity": uuid.uuid4().hex, "api-key": api_key}
        if extra_headers:
            headers.update(extra_headers)

        # The ``/openai/v1`` surface supersedes ``?api-version=``, so a classic
        # dated version configured for the probe's URL would be rejected here.
        # Only ``preview`` is forwarded, since Azure still gates preview-only
        # Responses features behind it.
        default_query = (
            {"api-version": "preview"} if (api_version or "").strip().lower() == "preview" else None
        )

        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            default_headers=headers,
            default_query=default_query,
            max_retries=0,
            **openai_client_kwargs(),
        )

    @staticmethod
    def _supports_temperature(
        deployment_name: str,
        reasoning_effort: str | None = None,
    ) -> bool:
        if reasoning_effort and reasoning_effort.lower() != "none":
            return False
        return not is_openai_reasoning_model(deployment_name)

    def _build_body(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        model: str | None,
        max_tokens: int,
        temperature: float,
        reasoning_effort: str | None,
        tool_choice: str | dict[str, Any] | None,
    ) -> dict[str, Any]:
        deployment = model or self.default_model
        instructions, input_items = convert_messages(self._sanitize_empty_content(messages))

        body: dict[str, Any] = {
            "model": deployment,
            "instructions": instructions or None,
            "input": input_items,
            "max_output_tokens": max(1, max_tokens),
            "store": False,
            "stream": False,
        }
        if self._supports_temperature(deployment, reasoning_effort):
            body["temperature"] = temperature
        effort = responses_effort("azure_openai", deployment, reasoning_effort)
        if effort:
            body["reasoning"] = {"effort": effort}
        if effort or is_openai_reasoning_model(deployment):
            # Nothing is stored, so a tool round must send the reasoning back.
            body["include"] = ["reasoning.encrypted_content"]
        if tools:
            body["tools"] = convert_tools(tools)
            body["tool_choice"] = convert_tool_choice(tool_choice) or "auto"
        return body

    @classmethod
    def _handle_error(cls, exc: Exception) -> LLMResponse:
        status_code = (
            cls._status_code_from_exception(exc) if isinstance(exc, APIStatusError) else None
        )
        status = f"HTTP {status_code}: " if status_code is not None else ""
        response = getattr(exc, "response", None)
        body = getattr(exc, "body", None) or getattr(response, "text", None)
        body_text = str(body).strip() if body is not None else ""
        message = (
            f"Error: {status}{body_text[:500]}"
            if body_text
            else f"Error calling Azure OpenAI: {status}{exc}"
        )
        return LLMResponse(content=message, finish_reason="error")

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        **extra_kwargs: Any,
    ) -> LLMResponse:
        body = self._build_body(
            messages,
            tools,
            model,
            max_tokens,
            temperature,
            reasoning_effort,
            tool_choice,
        )
        body.update(adapt_chat_kwargs_to_responses(extra_kwargs))
        try:
            return parse_response_output(await self._client.responses.create(**body))
        except Exception as exc:
            return self._handle_error(exc)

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
        **extra_kwargs: Any,
    ) -> LLMResponse:
        body = self._build_body(
            messages,
            tools,
            model,
            max_tokens,
            temperature,
            reasoning_effort,
            tool_choice,
        )
        body.update(adapt_chat_kwargs_to_responses(extra_kwargs))
        body["stream"] = True
        idle_timeout_s = get_stream_idle_timeout_seconds()

        native_output_items: list[dict[str, Any]] = []
        native_citations: list[dict[str, Any]] = []

        def _collect_provider_event(kind: str, payload: dict[str, Any]) -> None:
            if kind == "output_item":
                native_output_items.append(payload)
            elif kind == "citation":
                native_citations.append(payload)

        try:
            stream = await self._client.responses.create(**body)

            async with managed_openai_stream(stream):

                async def _timed_stream():
                    stream_iter = stream.__aiter__()
                    while True:
                        try:
                            yield await asyncio.wait_for(
                                stream_iter.__anext__(), timeout=idle_timeout_s
                            )
                        except StopAsyncIteration:
                            break

                (
                    content,
                    tool_calls,
                    finish_reason,
                    usage,
                    reasoning_content,
                ) = await consume_sdk_stream(
                    _timed_stream(),
                    on_content_delta,
                    on_reasoning_delta=on_reasoning_delta,
                    on_provider_event=_collect_provider_event,
                )
                # Match parse_response_output: only reasoning turns need verbatim
                # message/function items replayed alongside their private state.
                if not any(item.get("type") == "reasoning" for item in native_output_items):
                    native_output_items = [
                        item
                        for item in native_output_items
                        if item.get("type") in {"web_search_call", "web_search"}
                    ]
                return LLMResponse(
                    content=content or None,
                    tool_calls=tool_calls,
                    finish_reason=finish_reason,
                    usage=usage,
                    reasoning_content=reasoning_content,
                    provider_specific_fields=(
                        {"native_output_items": native_output_items, "citations": native_citations}
                        if native_output_items or native_citations
                        else {}
                    ),
                )
        except asyncio.TimeoutError:
            return LLMResponse(
                content=f"Error calling Azure OpenAI: stream stalled for more than {idle_timeout_s} seconds",
                finish_reason="error",
            )
        except Exception as exc:
            return self._handle_error(exc)

    def get_default_model(self) -> str:
        return self.default_model
