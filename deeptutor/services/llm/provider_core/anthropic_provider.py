"""Anthropic provider — direct SDK integration for Claude models.

Handles message format conversion (OpenAI -> Anthropic Messages API),
prompt caching, extended thinking, tool calls, and streaming.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
import re
import secrets
import string
from typing import Any

from deeptutor.services.llm.provider_core.base import (
    LLMProvider,
    LLMResponse,
    ToolCallRequest,
    last_cache_breakpoint,
)
from deeptutor.services.llm.provider_core.tool_arguments import load_tool_arguments
from deeptutor.services.llm.reasoning_params import minimax_reasoning_kwargs
from deeptutor.services.llm.stream_timeout import get_stream_idle_timeout_seconds
from deeptutor.services.llm.thinking_levels import nearest_level, vendor_levels
from deeptutor.services.llm.types import CONTEXT_LENGTH_EXCEEDED_FINISH
from deeptutor.services.provider_registry import ANTHROPIC_EFFORT_BASED_FAMILIES
from deeptutor.services.session.provider_response_state import (
    normalize_provider_response_state,
)

_ALNUM = string.ascii_letters + string.digits

# reasoning_effort values that mean "thinking off" (see reasoning_params).
_THINKING_OFF_EFFORTS: frozenset[str] = frozenset({"none", "minimal", "minimum"})


def _gen_tool_id() -> str:
    return "toolu_" + "".join(secrets.choice(_ALNUM) for _ in range(22))


DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"

# Prefix for a system message that arrives after the conversation has started.
# Anthropic has a single top-level system prompt, so such a message is sent in
# place as user text under this label.
SYSTEM_NOTE_LABEL = "[System note]"


# The API's refusal of a replayed thinking block, and the message it names.
_REJECTED_THINKING_MARKER = "Invalid `signature` in `thinking` block"
_REJECTED_THINKING_INDEX = re.compile(r"messages\.(\d+)\.content\.\d+")


class AnthropicProvider(LLMProvider):
    """LLM provider using the native Anthropic SDK for Claude models."""

    def __init__(
        self,
        api_key: str | None = None,
        api_base: str | None = None,
        default_model: str = DEFAULT_ANTHROPIC_MODEL,
        extra_headers: dict[str, str] | None = None,
        supports_prompt_caching: bool = True,
        binding: str = "anthropic",
    ):
        super().__init__(api_key, api_base)
        self.default_model = default_model
        self.extra_headers = extra_headers or {}
        self._supports_prompt_caching = supports_prompt_caching
        self._binding = binding

        from anthropic import AsyncAnthropic

        from deeptutor.services.llm.utils import sanitize_url

        client_kw: dict[str, Any] = {"max_retries": 0}
        if api_key:
            client_kw["api_key"] = api_key
        if api_base:
            # The Anthropic SDK always appends its own `/v1/...` path. A base_url
            # ending in `/v1` (as shown in Anthropic's REST docs and commonly
            # entered by users) would therefore become `/v1/v1/messages` and
            # 404 with a not_found_error. Strip a trailing `/v1` so the SDK can
            # add its own.
            base = sanitize_url(api_base).rstrip("/")
            if base.endswith("/v1"):
                base = base[: -len("/v1")]
            client_kw["base_url"] = base
        if extra_headers:
            client_kw["default_headers"] = extra_headers
        self._client = AsyncAnthropic(**client_kw)

    @staticmethod
    def _error_text(e: Exception) -> str:
        payload = (
            getattr(e, "body", None)
            or getattr(e, "doc", None)
            or getattr(getattr(e, "response", None), "text", None)
        )
        return payload if isinstance(payload, str) else str(payload) if payload is not None else ""

    @classmethod
    def _without_rejected_thinking(
        cls, kwargs: dict[str, Any], e: Exception
    ) -> dict[str, Any] | None:
        """The same request without the thinking blocks the API just refused.

        A signed thinking block is bound to everything sent before it. A turn
        that rewrites an earlier message after the block was made (a replaced
        lesson packet, a folded context checkpoint, a compacted history) sends
        a block whose signature no longer matches, and the API answers 400
        naming the first one. Every later block was signed over the same
        rewritten content, so those go too; earlier ones still verify and
        stay. Returns ``None`` when the error is something else.
        """
        text = cls._error_text(e) or str(e)
        if _REJECTED_THINKING_MARKER not in text:
            return None
        named = _REJECTED_THINKING_INDEX.search(text)
        first = int(named.group(1)) if named else 0
        messages: list[dict[str, Any]] = []
        dropped = False
        for index, msg in enumerate(kwargs.get("messages") or []):
            content = msg.get("content")
            if index >= first and msg.get("role") == "assistant" and isinstance(content, list):
                kept = [
                    block
                    for block in content
                    if not (
                        isinstance(block, dict)
                        and block.get("type") in {"thinking", "redacted_thinking"}
                    )
                ]
                if len(kept) != len(content):
                    dropped = True
                    msg = {**msg, "content": kept or [{"type": "text", "text": "(empty)"}]}
            messages.append(msg)
        return {**kwargs, "messages": messages} if dropped else None

    @classmethod
    def _handle_error(cls, e: Exception) -> LLMResponse:
        from anthropic import APIStatusError

        status_code = cls._status_code_from_exception(e) if isinstance(e, APIStatusError) else None
        # An error event inside an open stream carries the stream's own 200.
        status = f"HTTP {status_code}: " if status_code is not None and status_code >= 400 else ""
        payload_text = cls._error_text(e)
        msg = (
            f"Error: {status}{payload_text.strip()[:500]}"
            if payload_text.strip()
            else f"Error calling LLM: {status}{e}"
        )
        return LLMResponse(content=msg, finish_reason="error")

    @staticmethod
    def _strip_prefix(model: str) -> str:
        if model.startswith("anthropic/"):
            return model[len("anthropic/") :]
        return model

    # ------------------------------------------------------------------
    # Message conversion: OpenAI chat format -> Anthropic Messages API
    # ------------------------------------------------------------------

    def _convert_messages(
        self,
        messages: list[dict[str, Any]],
    ) -> tuple[str | list[dict[str, Any]], list[dict[str, Any]]]:
        """Return ``(system, anthropic_messages)``.

        Anthropic takes one top-level ``system``, so only the system messages
        that open the conversation become it. A system message further down
        (a solve checkpoint, a lesson notice, a history summary) stays where it
        is as a labelled user text block: lifting it into ``system`` would
        either replace the opening instructions or rewrite the start of every
        later request, and the model would lose where in the conversation it
        was said.
        """
        leading: list[Any] = []
        raw: list[dict[str, Any]] = []
        breakpoint_at = last_cache_breakpoint(messages)

        for index, msg in enumerate(messages):
            role = msg.get("role", "")
            content = msg.get("content")

            if role == "system":
                text = self._system_text(content)
                if not text:
                    continue
                if raw:
                    self._append_user_blocks(
                        raw, [{"type": "text", "text": f"{SYSTEM_NOTE_LABEL}\n{text}"}]
                    )
                else:
                    leading.append(content)
                continue

            if role == "tool":
                self._append_user_blocks(raw, [self._tool_result_block(msg)])
                continue

            if role == "assistant":
                raw.append({"role": "assistant", "content": self._assistant_blocks(msg)})
                continue

            if role == "user":
                blocks = self._convert_user_content(content)
                # Mark it here: merging adjacent user messages below would
                # otherwise lose where the reusable part of the request ends.
                if index == breakpoint_at and self._supports_prompt_caching:
                    if isinstance(blocks, str):
                        blocks = [{"type": "text", "text": blocks}]
                    blocks[-1] = {**blocks[-1], "cache_control": {"type": "ephemeral"}}
                raw.append({"role": "user", "content": blocks})
                continue

        system: str | list[dict[str, Any]] = ""
        if len(leading) == 1:
            system = leading[0] if isinstance(leading[0], (str, list)) else str(leading[0])
        elif leading:
            system = [
                block
                for content in leading
                for block in (
                    content
                    if isinstance(content, list)
                    else [{"type": "text", "text": str(content)}]
                )
            ]
        return system, self._merge_consecutive(raw)

    @staticmethod
    def _system_text(content: Any) -> str:
        if isinstance(content, list):
            return "\n".join(
                part["text"]
                for part in content
                if isinstance(part, dict)
                and part.get("type") == "text"
                and isinstance(part.get("text"), str)
                and part["text"]
            )
        return content if isinstance(content, str) else str(content or "")

    @staticmethod
    def _append_user_blocks(raw: list[dict[str, Any]], blocks: list[dict[str, Any]]) -> None:
        """Add *blocks* to the trailing user message, or start one.

        Anthropic requires a user message's ``tool_result`` blocks to come
        before any other content, so a tool result is placed after the leading
        results already there rather than after a system note.
        """
        if not raw or raw[-1]["role"] != "user":
            raw.append({"role": "user", "content": list(blocks)})
            return
        prev_c = raw[-1]["content"]
        if not isinstance(prev_c, list):
            prev_c = [{"type": "text", "text": prev_c or ""}]
            raw[-1]["content"] = prev_c
        for block in blocks:
            if block.get("type") == "tool_result":
                at = 0
                while at < len(prev_c) and prev_c[at].get("type") == "tool_result":
                    at += 1
                prev_c.insert(at, block)
            else:
                prev_c.append(block)

    @staticmethod
    def _tool_id(raw: Any) -> str:
        # Preserve native IDs, but encode foreign IDs without collapsing distinct
        # calls ("a|b" and "a_b"). Reserve the prefix by also encoding raw IDs
        # that start with it, so a native ID cannot collide with an encoded one.
        value = str(raw or "")
        prefix = "dt_encoded_"
        if not value or (re.fullmatch(r"[a-zA-Z0-9_-]+", value) and not value.startswith(prefix)):
            return value
        return prefix + base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")

    @staticmethod
    def _tool_result_block(msg: dict[str, Any]) -> dict[str, Any]:
        content = msg.get("content")
        block: dict[str, Any] = {
            "type": "tool_result",
            "tool_use_id": AnthropicProvider._tool_id(msg.get("tool_call_id", "")),
        }
        if isinstance(content, (str, list)):
            block["content"] = content
        else:
            block["content"] = str(content) if content else ""
        return block

    @staticmethod
    def _replayable_thinking_blocks(msg: dict[str, Any]) -> list[dict[str, Any]]:
        """The signed thinking blocks to replay for this assistant turn.

        A round still inside the current turn's working set carries them on the
        message itself. A round rebuilt from history carries them in the
        provider-private state instead, which is where they are persisted —
        so read that as the fallback, through the same validation used to
        store it.
        """
        direct = msg.get("thinking_blocks")
        if isinstance(direct, list) and direct:
            return direct
        state = normalize_provider_response_state(msg.get("_provider_response_state"))
        if state is None:
            return []
        blocks = state.get("thinking_blocks")
        return blocks if isinstance(blocks, list) else []

    @staticmethod
    def _assistant_blocks(msg: dict[str, Any]) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        content = msg.get("content")

        for tb in AnthropicProvider._replayable_thinking_blocks(msg):
            if isinstance(tb, dict) and tb.get("type") == "thinking":
                blocks.append(
                    {
                        "type": "thinking",
                        "thinking": tb.get("thinking", ""),
                        "signature": tb.get("signature", ""),
                    }
                )
            elif isinstance(tb, dict) and tb.get("type") == "redacted_thinking":
                blocks.append({"type": "redacted_thinking", "data": tb["data"]})

        if isinstance(content, str) and content:
            blocks.append({"type": "text", "text": content})
        elif isinstance(content, list):
            for item in content:
                blocks.append(
                    item if isinstance(item, dict) else {"type": "text", "text": str(item)}
                )

        for tc in msg.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            func = tc.get("function", {})
            args = func.get("arguments", "{}")
            if isinstance(args, str):
                args = load_tool_arguments(args)
            blocks.append(
                {
                    "type": "tool_use",
                    "id": AnthropicProvider._tool_id(tc.get("id")) or _gen_tool_id(),
                    "name": func.get("name", ""),
                    "input": args,
                }
            )

        return blocks or [{"type": "text", "text": ""}]

    def _convert_user_content(self, content: Any) -> Any:
        if isinstance(content, str) or content is None:
            return content or "(empty)"
        if not isinstance(content, list):
            return str(content)

        result: list[dict[str, Any]] = []
        for item in content:
            if not isinstance(item, dict):
                result.append({"type": "text", "text": str(item)})
                continue
            if item.get("type") == "image_url":
                converted = self._convert_image_block(item)
                if converted:
                    result.append(converted)
                continue
            result.append(item)
        return result or "(empty)"

    @staticmethod
    def _convert_image_block(block: dict[str, Any]) -> dict[str, Any] | None:
        url = (block.get("image_url") or {}).get("url", "")
        if not url:
            return None
        m = re.match(r"data:(image/\w+);base64,(.+)", url, re.DOTALL)
        if m:
            return {
                "type": "image",
                "source": {"type": "base64", "media_type": m.group(1), "data": m.group(2)},
            }
        return {
            "type": "image",
            "source": {"type": "url", "url": url},
        }

    @staticmethod
    def _merge_consecutive(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Anthropic requires alternating user/assistant roles."""
        merged: list[dict[str, Any]] = []
        for msg in msgs:
            if merged and merged[-1]["role"] == msg["role"]:
                prev_c = merged[-1]["content"]
                cur_c = msg["content"]
                if isinstance(prev_c, str):
                    prev_c = [{"type": "text", "text": prev_c}]
                if isinstance(cur_c, str):
                    cur_c = [{"type": "text", "text": cur_c}]
                if isinstance(cur_c, list):
                    prev_c.extend(cur_c)
                merged[-1]["content"] = prev_c
            else:
                merged.append(msg)
        return merged

    # ------------------------------------------------------------------
    # Tool definition conversion
    # ------------------------------------------------------------------

    @staticmethod
    def _convert_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        if not tools:
            return None
        result = []
        for tool in tools:
            func = tool.get("function", tool)
            entry: dict[str, Any] = {
                "name": func.get("name", ""),
                "input_schema": func.get("parameters", {"type": "object", "properties": {}}),
            }
            desc = func.get("description")
            if desc:
                entry["description"] = desc
            if "cache_control" in tool:
                entry["cache_control"] = tool["cache_control"]
            result.append(entry)
        return result

    @staticmethod
    def _convert_tool_choice(
        tool_choice: str | dict[str, Any] | None,
        thinking_enabled: bool = False,
    ) -> dict[str, Any] | None:
        if tool_choice == "none":
            return {"type": "none"}
        if thinking_enabled:
            return {"type": "auto"}
        if tool_choice is None or tool_choice == "auto":
            return {"type": "auto"}
        if tool_choice == "required":
            return {"type": "any"}
        if isinstance(tool_choice, dict):
            name = tool_choice.get("function", {}).get("name")
            if name:
                return {"type": "tool", "name": name}
        return {"type": "auto"}

    # ------------------------------------------------------------------
    # Prompt caching
    # ------------------------------------------------------------------

    @classmethod
    def _apply_cache_control(
        cls,
        system: str | list[dict[str, Any]],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> tuple[str | list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]] | None]:
        marker = {"type": "ephemeral"}
        # Anthropic rejects a request with more than 4 cache_control breakpoints.
        # Budget them across system + message + tools instead of marking each
        # section independently, which could reach 5+ once enough tools are
        # registered (system + message + 3 tool markers at 11-15 tools).
        # A caller's own breakpoint is already on its block by this point.
        budget = 4 - sum(
            "cache_control" in block
            for message in messages
            if isinstance(message.get("content"), list)
            for block in message["content"]
        )

        if isinstance(system, str) and system:
            system = [{"type": "text", "text": system, "cache_control": marker}]
            budget -= 1
        elif isinstance(system, list) and system:
            system = list(system)
            system[-1] = {**system[-1], "cache_control": marker}
            budget -= 1

        new_msgs = list(messages)
        if new_msgs:
            m = new_msgs[-1]
            c = m.get("content")
            if isinstance(c, str) and c:
                new_msgs[-1] = {
                    **m,
                    "content": [{"type": "text", "text": c, "cache_control": marker}],
                }
                budget -= 1
            elif (
                isinstance(c, list)
                and c
                and c[-1].get("type") not in {"thinking", "redacted_thinking"}
            ):
                nc = list(c)
                nc[-1] = {**nc[-1], "cache_control": marker}
                new_msgs[-1] = {**m, "content": nc}
                budget -= 1

        new_tools = tools
        if tools and budget > 0:
            new_tools = list(tools)
            for idx in cls._tool_cache_marker_indices(new_tools)[:budget]:
                new_tools[idx] = {**new_tools[idx], "cache_control": marker}

        return system, new_msgs, new_tools

    # ------------------------------------------------------------------
    # Build API kwargs
    # ------------------------------------------------------------------

    def _build_kwargs(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        model: str | None,
        max_tokens: int,
        temperature: float,
        reasoning_effort: str | None,
        tool_choice: str | dict[str, Any] | None,
        *,
        respect_output_ceiling: bool = False,
    ) -> dict[str, Any]:
        model_name = self._strip_prefix(model or self.default_model)
        system, anthropic_msgs = self._convert_messages(self._sanitize_empty_content(messages))
        anthropic_tools = self._convert_tools(tools)

        if self._supports_prompt_caching:
            system, anthropic_msgs, anthropic_tools = self._apply_cache_control(
                system,
                anthropic_msgs,
                anthropic_tools,
            )

        max_tokens = max(1, max_tokens)
        effort = (reasoning_effort or "").strip().lower()
        # An off-sentinel means "thinking off" on every family, not "an effort
        # level I don't recognise": the budget branch below treats an unknown
        # value as the default budget, so a plain `bool(reasoning_effort)`
        # turned `none` into thinking ON with 4096 tokens.
        thinking_enabled = bool(effort) and effort not in _THINKING_OFF_EFFORTS
        effort_based = any(
            family in model_name.lower() for family in ANTHROPIC_EFFORT_BASED_FAMILIES
        )

        kwargs: dict[str, Any] = {
            "model": model_name,
            "messages": anthropic_msgs,
            "max_tokens": max_tokens,
        }

        if system:
            kwargs["system"] = system

        minimax = (
            minimax_reasoning_kwargs(model_name, effort, anthropic=True)
            if reasoning_effort != ""
            and getattr(self, "_binding", "anthropic") in {"minimax", "minimax_anthropic"}
            else None
        )
        if minimax is not None:
            kwargs.update(minimax)
            thinking_enabled = minimax["thinking"]["type"] != "disabled"
        elif effort_based:
            # These families reject enabled+budget_tokens with a 400. Adaptive is
            # their only on-mode and the level goes beside it; the ones that
            # always think get their lowest level when asked to stop.
            levels = vendor_levels("anthropic", model_name)
            level = nearest_level(levels, effort)
            if level == "none":
                kwargs["thinking"] = {"type": "disabled"}
            elif effort:
                kwargs["thinking"] = {"type": "adaptive"}
                if level:
                    kwargs["output_config"] = {"effort": level}
            # Here it only decides forced tools, which the always-thinking ones refuse.
            thinking_enabled = levels[0] != "none"
        elif thinking_enabled:
            # The older families are the mirror image: they take
            # enabled+budget_tokens and reject `adaptive`, so a stored
            # `adaptive` lands on the default budget rather than a 400.
            budget_map = {"low": 1024, "medium": 4096, "high": max(8192, max_tokens)}
            budget = budget_map.get(effort, 4096)
            if respect_output_ceiling:
                # The loop reserved a combined reasoning + answer allowance.
                # Legacy thinking requires at least 1024 tokens below max_tokens.
                budget = min(budget, max_tokens - min(4096, max(256, max_tokens // 4)))
            else:
                kwargs["max_tokens"] = max(max_tokens, budget + 4096)
            thinking_enabled = budget >= 1024
            if thinking_enabled:
                kwargs["thinking"] = {"type": "enabled", "budget_tokens": budget}
                kwargs.setdefault("extra_body", {})["temperature"] = 1.0
            else:
                kwargs.setdefault("extra_body", {})["temperature"] = temperature
        else:
            kwargs.setdefault("extra_body", {})["temperature"] = temperature

        if anthropic_tools:
            kwargs["tools"] = anthropic_tools
            tc = self._convert_tool_choice(tool_choice, thinking_enabled)
            if tc:
                kwargs["tool_choice"] = tc

        if self.extra_headers:
            kwargs["extra_headers"] = self.extra_headers

        return kwargs

    # ------------------------------------------------------------------
    # Response parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_response(response: Any) -> LLMResponse:
        content_parts: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        thinking_blocks: list[dict[str, Any]] = []

        for block in response.content:
            if block.type == "text":
                content_parts.append(block.text)
            elif block.type == "tool_use":
                tool_calls.append(
                    ToolCallRequest(
                        id=block.id,
                        name=block.name,
                        arguments=block.input if isinstance(block.input, dict) else {},
                    )
                )
            elif block.type == "thinking":
                thinking_blocks.append(
                    {
                        "type": "thinking",
                        "thinking": block.thinking,
                        "signature": getattr(block, "signature", ""),
                    }
                )
            elif block.type == "redacted_thinking":
                thinking_blocks.append({"type": "redacted_thinking", "data": block.data})

        stop_map = {
            "tool_use": "tool_calls",
            "end_turn": "stop",
            "stop_sequence": "stop",
            "max_tokens": "length",
            # The *input* context filled up. This is not an output cap, so it must
            # not map to "length": callers read that as "continue the answer",
            # which would resend the same full history.
            "model_context_window_exceeded": CONTEXT_LENGTH_EXCEEDED_FINISH,
            "refusal": "content_filter",
        }
        finish_reason = stop_map.get(response.stop_reason or "", response.stop_reason or "stop")

        usage: dict[str, int] = {}
        if response.usage:
            input_tokens = response.usage.input_tokens
            cache_creation = getattr(response.usage, "cache_creation_input_tokens", 0) or 0
            cache_read = getattr(response.usage, "cache_read_input_tokens", 0) or 0
            total_prompt = input_tokens + cache_creation + cache_read
            usage = {
                "prompt_tokens": total_prompt,
                "cache_read_input_tokens": cache_read,
                "cache_creation_input_tokens": cache_creation,
                "completion_tokens": response.usage.output_tokens,
                "total_tokens": total_prompt + response.usage.output_tokens,
            }

        return LLMResponse(
            content="".join(content_parts) or None,
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage,
            # ``thinking_blocks`` keeps the signed blocks this provider needs
            # to replay; ``reasoning_content`` is the plain text every
            # provider-agnostic consumer reads, including the trace. Without
            # it a non-streaming call reported no reasoning at all.
            reasoning_content="\n".join(
                str(block.get("thinking") or "")
                for block in thinking_blocks
                if block["type"] == "thinking"
            ).strip()
            or None,
            thinking_blocks=thinking_blocks or None,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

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
        kwargs = self._build_kwargs(
            messages,
            tools,
            model,
            max_tokens,
            temperature,
            reasoning_effort,
            tool_choice,
            respect_output_ceiling=extra_kwargs.pop("respect_output_ceiling", False),
        )
        for key in (
            "deeptutor_session_id",
            "response_format",
            "seed",
            "logit_bias",
            "stream",
            "stream_options",
        ):
            extra_kwargs.pop(key, None)
        kwargs.update({k: v for k, v in extra_kwargs.items() if v is not None})
        try:
            try:
                response = await self._client.messages.create(**kwargs)
            except Exception as e:
                retry = self._without_rejected_thinking(kwargs, e)
                if retry is None:
                    raise
                response = await self._client.messages.create(**retry)
            return self._parse_response(response)
        except Exception as e:
            return self._handle_error(e)

    async def _stream_once(
        self,
        kwargs: dict[str, Any],
        idle_timeout_s: float,
        on_content_delta: Callable[[str], Awaitable[None]] | None,
        on_reasoning_delta: Callable[[str], Awaitable[None]] | None,
    ) -> LLMResponse:
        async with AsyncExitStack() as stack:
            # Only a refusal while opening the request is safe to replay.
            try:
                stream = await stack.enter_async_context(self._client.messages.stream(**kwargs))
            except Exception as exc:
                retry = self._without_rejected_thinking(kwargs, exc)
                if retry is None:
                    raise
                stream = await stack.enter_async_context(self._client.messages.stream(**retry))
            # The SDK's accumulated message can be returned after EOF
            # even if the server never finished sending it.
            stream_iter = stream.__aiter__()
            while True:
                try:
                    event = await asyncio.wait_for(
                        stream_iter.__anext__(),
                        timeout=idle_timeout_s,
                    )
                except StopAsyncIteration:
                    return LLMResponse(
                        content="Error calling LLM: Anthropic stream ended before message_stop",
                        finish_reason="error",
                    )
                if event.type == "message_stop":
                    return self._parse_response(event.message)
                if event.type != "content_block_delta":
                    continue
                delta = event.delta
                if delta.type == "text_delta" and on_content_delta and delta.text:
                    await on_content_delta(delta.text)
                elif delta.type == "thinking_delta" and on_reasoning_delta and delta.thinking:
                    await on_reasoning_delta(delta.thinking)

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
        kwargs = self._build_kwargs(
            messages,
            tools,
            model,
            max_tokens,
            temperature,
            reasoning_effort,
            tool_choice,
            respect_output_ceiling=extra_kwargs.pop("respect_output_ceiling", False),
        )
        for key in (
            "deeptutor_session_id",
            "response_format",
            "seed",
            "logit_bias",
            "stream",
            "stream_options",
        ):
            extra_kwargs.pop(key, None)
        kwargs.update({k: v for k, v in extra_kwargs.items() if v is not None})
        idle_timeout_s = get_stream_idle_timeout_seconds()
        try:
            return await self._stream_once(
                kwargs, idle_timeout_s, on_content_delta, on_reasoning_delta
            )
        except asyncio.TimeoutError:
            return LLMResponse(
                content=f"Error calling LLM: stream stalled for more than {idle_timeout_s} seconds",
                finish_reason="error",
            )
        except Exception as e:
            return self._handle_error(e)

    def get_default_model(self) -> str:
        return self.default_model
