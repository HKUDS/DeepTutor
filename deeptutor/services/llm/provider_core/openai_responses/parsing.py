"""Parse Responses API SSE streams and SDK response objects."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import json
from typing import Any, AsyncGenerator

import httpx
from loguru import logger

from deeptutor.services.llm.provider_core.base import LLMResponse, ToolCallRequest
from deeptutor.services.llm.provider_core.tool_arguments import repair_tool_arguments
from deeptutor.services.llm.usage_frame import usage_breakdown

FINISH_REASON_MAP = {
    "completed": "stop",
    "incomplete": "length",
    "failed": "error",
    "cancelled": "error",
}

# Output-item types a provider's server-side web search emits. OpenAI and
# DeepSeek name the item "web_search_call"; "web_search" is accepted
# defensively for providers that shorten it.
_WEB_SEARCH_ITEM_TYPES = {"web_search_call", "web_search"}

# Stateless Responses endpoints require selected output items to be replayed
# verbatim on the next request. DeepSeek V4 is especially strict here: when
# thinking is enabled, omitting the preceding ``reasoning`` item produces a
# 400 ("reasoning_text ... must be passed back"). Keep adjacent messages and
# function calls so their original chronology survives the compatibility
# layer as well.
_REPLAYABLE_OUTPUT_ITEM_TYPES = {
    "reasoning",
    "message",
    "function_call",
    *_WEB_SEARCH_ITEM_TYPES,
}

#: Reports a function call's arguments *as they stream*, so a caller can put a
#: partially written call on screen instead of waiting for the closing brace.
#: Called with ``(call_id, tool_name, arguments_so_far)`` — the accumulated
#: text, not the fragment, so a consumer never has to reassemble it. Purely a
#: side channel: the dispatched call is still built from the finished
#: arguments by :func:`_build_tool_call`.
ToolArgsDeltaHook = Callable[[str, str, str], Awaitable[None]]


def _dump_model(value: Any) -> Any:
    """Normalize an SDK object / dict into a plain dict."""
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    return dump(by_alias=True, exclude_none=True) if callable(dump) else vars(value)


def _citation_from_annotation(annotation: Any) -> dict[str, str] | None:
    """Extract {url, title} from a url_citation annotation, else None."""
    if not isinstance(annotation, dict):
        annotation = _dump_model(annotation)
    if not isinstance(annotation, dict):
        return None
    if annotation.get("type") not in {None, "url_citation", "url"}:
        return None
    url = str(annotation.get("url") or "").strip()
    if not url:
        return None
    return {"url": url, "title": str(annotation.get("title") or "")}


def _citations_from_content_blocks(blocks: Any) -> list[dict[str, str]]:
    """Collect url_citation annotations attached to message content blocks."""
    citations: list[dict[str, str]] = []
    for block in blocks or []:
        block = _dump_model(block)
        if not isinstance(block, dict):
            continue
        for annotation in block.get("annotations") or []:
            citation = _citation_from_annotation(annotation)
            if citation:
                citations.append(citation)
    return citations


def map_finish_reason(
    status: str | None,
    incomplete_reason: str | None = None,
) -> str:
    """Map a Responses terminal status to the chat-completions vocabulary.

    ``response.incomplete`` is not always a token-limit event: DeepSeek also
    uses it for content filtering.  The nested reason is therefore part of the
    mapping instead of treating every incomplete response as ``length``.
    """
    normalized_status = str(status or "completed").strip().lower()
    normalized_reason = str(incomplete_reason or "").strip().lower()
    if normalized_status == "incomplete":
        if normalized_reason == "content_filter":
            return "content_filter"
        return "length"
    return FINISH_REASON_MAP.get(normalized_status, "stop")


def _response_field(response: Any, key: str) -> Any:
    if isinstance(response, dict):
        return response.get(key)
    return getattr(response, key, None)


def _incomplete_reason(response: Any) -> str | None:
    details = _response_field(response, "incomplete_details")
    reason = _response_field(details, "reason")
    return str(reason) if reason is not None else None


def _response_usage(response: Any) -> dict[str, int]:
    return usage_breakdown(
        _response_field(response, "usage"),
        prompt="input_tokens",
        completion="output_tokens",
    )


@dataclass(slots=True)
class _ToolCallBuffer:
    """Arguments accumulated for one streamed Responses API function call."""

    call_id: str
    item_id: str
    name: str
    arguments: str


class _ToolCallBuffers:
    """Resolve stream events by either call ID or output-item ID.

    OpenAI-compatible providers are not consistent about which identity they
    put on argument delta events. Keeping the aliases here lets both the raw
    SSE and SDK consumers share the same correlation rules.
    """

    #: Stands in for the output-item id when a provider omits one. It is not an
    #: identity — several calls in one response can carry it — so it is never
    #: registered as a lookup key (see :meth:`add`).
    PLACEHOLDER_ITEM_ID = "fc_0"

    def __init__(self) -> None:
        self._by_identity: dict[str, _ToolCallBuffer] = {}

    def add(
        self,
        *,
        call_id: str,
        item_id: str | None,
        name: str,
        arguments: str,
    ) -> None:
        buffer = _ToolCallBuffer(call_id, item_id or self.PLACEHOLDER_ITEM_ID, name, arguments)
        self._by_identity[call_id] = buffer
        # Only a real id becomes an alias. Aliasing the placeholder would let
        # the *next* call that omits its item id resolve to this buffer and be
        # dispatched under this call's tool name, with this call's arguments.
        if item_id and item_id != self.PLACEHOLDER_ITEM_ID:
            self._by_identity[item_id] = buffer

    def get(
        self,
        *,
        call_id: str | None = None,
        item_id: str | None = None,
    ) -> _ToolCallBuffer | None:
        for identity in (call_id, item_id):
            if identity and identity in self._by_identity:
                return self._by_identity[identity]
        return None

    def append(
        self,
        value: str,
        *,
        call_id: str | None = None,
        item_id: str | None = None,
    ) -> None:
        if buffer := self.get(call_id=call_id, item_id=item_id):
            buffer.arguments += value

    def replace(
        self,
        value: str,
        *,
        call_id: str | None = None,
        item_id: str | None = None,
    ) -> None:
        # A blank arguments.done carries no replacement for the deltas.
        # An explicit "{}" still replaces them.
        if isinstance(value, str) and not value.strip():
            return
        if buffer := self.get(call_id=call_id, item_id=item_id):
            buffer.arguments = value


def _looks_truncated(arguments: Any) -> bool:
    """Whether the arguments simply stop rather than close.

    Worth separating from ordinary syntax errors: an unescaped quote inside a
    string is repaired losslessly, but arguments that were *cut off* are
    repaired into something plausible and wrong — the fragment closes as a
    shorter value, so a card silently loses the options the model had not
    written yet and the last one keeps whatever bytes followed the break. A
    model that spends its token budget on thinking hits this, and the reply
    still reads as a finished question.

    Judged by the last character, not by the decoder's message: an
    unterminated string and a stray quote mid-prose raise the same
    ``Expecting ',' delimiter``, whereas a complete object always ends in
    ``}`` however mangled its middle is.
    """
    if not isinstance(arguments, str):
        return False
    stripped = arguments.rstrip()
    return bool(stripped) and not stripped.endswith(("}", "]"))


def _parse_tool_arguments(arguments: Any, tool_name: str) -> dict[str, Any]:
    """Parse function arguments consistently across all response modes.

    Strict JSON first, then ``json_repair``. A model writing prose into an
    argument routinely leaves an unescaped quote in it (an option described
    as ``路径名"1"``), which strict parsing rejects and repair recovers
    losslessly — expected, and logged at debug. Repair keeps the LaTeX a maths
    prompt carries: ``\begin``/``\frac`` are literal backslashes to the
    model, and decoding them as JSON escapes is what left matrices and
    fractions unrenderable on the answer card (see ``tool_arguments``).

    Truncated arguments are a different story and stay at warning: repair
    still returns an object, so the call proceeds with content the model
    never finished writing. Only arguments repair cannot make an object of
    reach the tool as ``{"raw": ...}``.
    """
    if not isinstance(arguments, str):
        return _as_arguments_dict(arguments)
    try:
        return _as_arguments_dict(json.loads(arguments))
    except Exception:
        pass
    try:
        repaired: Any = repair_tool_arguments(arguments)
    except Exception:
        repaired = None
    if not isinstance(repaired, dict):
        logger.warning(
            "Could not parse tool call arguments for '{}': {}",
            tool_name,
            str(arguments)[:200],
        )
        return {"raw": arguments}
    if _looks_truncated(arguments):
        logger.warning(
            "Tool call arguments for '{}' were cut off after {} chars; the "
            "repaired call is missing whatever the model had not written yet: {}",
            tool_name,
            len(arguments) if isinstance(arguments, str) else 0,
            str(arguments)[-200:],
        )
        return repaired
    logger.debug(
        "Repaired malformed tool call arguments for '{}': {}",
        tool_name,
        str(arguments)[:200],
    )
    return repaired


def _as_arguments_dict(parsed: Any) -> dict[str, Any]:
    return parsed if isinstance(parsed, dict) else {}


async def _report_args_delta(
    hook: ToolArgsDeltaHook,
    buffers: _ToolCallBuffers,
    *,
    call_id: str | None,
    item_id: str | None,
) -> None:
    """Hand the accumulated arguments of one in-flight call to *hook*.

    Silent when the delta cannot be correlated to a buffer or the provider has
    not named the tool yet: a preview no consumer can attribute is worth less
    than the round it would interrupt.
    """
    buffer = buffers.get(call_id=call_id, item_id=item_id)
    if buffer is None or not buffer.name:
        return
    await hook(buffer.call_id, buffer.name, buffer.arguments)


def _select_final_tool_arguments(buffered: str, done_arguments: Any) -> Any:
    """Use a complete final JSON object when it extends a partial argument stream."""
    buffered_text = buffered.strip() if isinstance(buffered, str) else ""
    if not buffered_text:
        if isinstance(done_arguments, str) and not done_arguments.strip():
            return "{}"
        return done_arguments or "{}"
    if isinstance(done_arguments, str):
        done_text = done_arguments.strip()
        if (
            done_text
            and len(done_arguments) > len(buffered)
            and done_arguments.startswith(buffered)
            and done_text != buffered_text
        ):
            try:
                if isinstance(json.loads(done_arguments), dict):
                    return done_arguments
            except (ValueError, RecursionError):
                pass
    return buffered


def _build_tool_call(
    *,
    call_id: str,
    item_id: str,
    name: str,
    arguments: Any,
) -> ToolCallRequest:
    return ToolCallRequest(
        id=f"{call_id}|{item_id}",
        name=name,
        arguments=_parse_tool_arguments(arguments, name),
    )


def _response_error_detail(event: Any) -> str:
    """Extract a useful message from raw or SDK Responses error events."""

    def _field(value: Any, name: str) -> Any:
        return value.get(name) if isinstance(value, dict) else getattr(value, name, None)

    response = _field(event, "response")
    error = _field(response, "error") if response is not None else _field(event, "error")
    if error is not None:
        code = _field(error, "code")
        message = _field(error, "message")
        if code and message:
            return f"{code}: {message}"
        return str(message or error)
    return str(_field(event, "message") or event)


def _format_response_error(error: Any) -> str | None:
    """Format a Responses API error without echoing raw objects."""
    if error is None:
        return None
    if isinstance(error, str):
        return error.strip() or None
    raw_code = _response_field(error, "code")
    raw_message = _response_field(error, "message")
    code = raw_code.strip() if isinstance(raw_code, str) else ""
    message = raw_message.strip() if isinstance(raw_message, str) else ""
    if code and message:
        return f"{code}: {message}"
    return message or code or None


#: Sees every parsed SSE event before it is consumed. Called with the event
#: object; purely a side channel for a caller that only observes progress.
SseEventObserver = Callable[[dict[str, Any]], None]


async def iter_sse(
    response: httpx.Response, on_event: SseEventObserver | None = None
) -> AsyncGenerator[dict[str, Any], None]:
    """Yield parsed JSON events from a Responses API SSE stream."""
    buffer: list[str] = []

    def _flush() -> dict[str, Any] | None:
        data_lines = [line[5:].strip() for line in buffer if line.startswith("data:")]
        buffer.clear()
        if not data_lines:
            return None
        data = "\n".join(data_lines).strip()
        if not data or data == "[DONE]":
            return None
        try:
            return json.loads(data)
        except Exception:
            logger.warning("Failed to parse SSE event JSON: {}", data[:200])
            return None

    async for line in response.aiter_lines():
        if line == "":
            if buffer:
                event = _flush()
                if event is not None:
                    if on_event is not None:
                        on_event(event)
                    yield event
            continue
        buffer.append(line)

    if buffer:
        event = _flush()
        if event is not None:
            if on_event is not None:
                on_event(event)
            yield event


async def consume_sse(
    response: httpx.Response,
    on_content_delta: Callable[[str], Awaitable[None]] | None = None,
    on_provider_event: Callable[[str, dict[str, Any]], None] | None = None,
    on_tool_args_delta: ToolArgsDeltaHook | None = None,
    on_event: SseEventObserver | None = None,
) -> tuple[str, list[ToolCallRequest], str]:
    """Consume a Responses API SSE stream."""
    content = ""
    tool_calls: list[ToolCallRequest] = []
    tool_call_buffers = _ToolCallBuffers()
    finish_reason = "stop"
    terminal_received = False
    seen_web_search_items: set[str] = set()

    async for event in iter_sse(response, on_event):
        event_type = event.get("type")
        if event_type == "response.output_item.added":
            item = event.get("item") or {}
            if item.get("type") == "function_call":
                call_id = item.get("call_id")
                if not call_id:
                    continue
                tool_call_buffers.add(
                    call_id=call_id,
                    item_id=item.get("id"),
                    name=item.get("name") or "",
                    arguments=item.get("arguments") or "",
                )
        elif event_type == "response.output_text.delta":
            delta_text = event.get("delta") or ""
            content += delta_text
            if on_content_delta and delta_text:
                await on_content_delta(delta_text)
        elif event_type == "response.output_text.annotation.added":
            citation = _citation_from_annotation(event.get("annotation"))
            if citation and on_provider_event:
                on_provider_event("citation", citation)
        elif event_type == "response.function_call_arguments.delta":
            tool_call_buffers.append(
                event.get("delta") or "",
                call_id=event.get("call_id"),
                item_id=event.get("item_id"),
            )
            if on_tool_args_delta:
                await _report_args_delta(
                    on_tool_args_delta,
                    tool_call_buffers,
                    call_id=event.get("call_id"),
                    item_id=event.get("item_id"),
                )
        elif event_type == "response.function_call_arguments.done":
            tool_call_buffers.replace(
                event.get("arguments") or "",
                call_id=event.get("call_id"),
                item_id=event.get("item_id"),
            )
        elif event_type == "response.output_item.done":
            item = event.get("item") or {}
            if item.get("type") in _WEB_SEARCH_ITEM_TYPES:
                item_id = str(item.get("id") or "")
                if item_id and item_id not in seen_web_search_items:
                    seen_web_search_items.add(item_id)
                    if on_provider_event:
                        on_provider_event("output_item", dict(item))
                continue
            if item.get("type") == "function_call":
                call_id = item.get("call_id")
                if not call_id:
                    continue
                # Look up by the ids this item actually carries; the
                # placeholder is only a fallback for the id we report back.
                raw_item_id = item.get("id")
                buf = tool_call_buffers.get(call_id=call_id, item_id=raw_item_id)
                tool_calls.append(
                    _build_tool_call(
                        call_id=call_id,
                        item_id=(buf.item_id if buf else raw_item_id)
                        or _ToolCallBuffers.PLACEHOLDER_ITEM_ID,
                        name=(buf.name if buf else "") or item.get("name") or "",
                        arguments=_select_final_tool_arguments(
                            buf.arguments if buf else "",
                            item.get("arguments"),
                        ),
                    )
                )
        elif event_type in {"response.completed", "response.incomplete"}:
            terminal_received = True
            # The documented shape nests the terminal payload under
            # ``response``; a few gateways flatten it onto the event itself.
            response = event.get("response") or event
            status = _response_field(response, "status") or (
                "incomplete" if event_type == "response.incomplete" else "completed"
            )
            finish_reason = map_finish_reason(status, _incomplete_reason(response))
            usage = _response_usage(response)
            if usage and on_provider_event:
                on_provider_event("usage", usage)
        elif event_type in {"error", "response.failed"}:
            raise RuntimeError(f"Response failed: {_response_error_detail(event)[:500]}")

    if not terminal_received:
        raise RuntimeError("Responses stream ended without a terminal response event")
    return content, tool_calls, finish_reason


def parse_response_output(response: Any) -> LLMResponse:
    """Parse an SDK Response object into LLMResponse."""
    response = _dump_model(response)

    output = response.get("output") or []
    content_parts: list[str] = []
    tool_calls: list[ToolCallRequest] = []
    reasoning_content: str | None = None
    native_output_items: list[dict[str, Any]] = []
    native_citations: list[dict[str, str]] = []

    for item in output:
        item = _dump_model(item)
        if not isinstance(item, dict):
            continue

        item_type = item.get("type")
        if item_type == "message":
            native_output_items.append(dict(item))
            for block in item.get("content") or []:
                block = _dump_model(block)
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "output_text":
                    content_parts.append(block.get("text") or "")
                    native_citations.extend(_citations_from_content_blocks([block]))
        elif item_type == "reasoning":
            native_output_items.append(dict(item))
            for block in item.get("content") or []:
                block = _dump_model(block)
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "reasoning_text" and block.get("text"):
                    reasoning_content = (reasoning_content or "") + block["text"]
            for summary in item.get("summary") or []:
                summary = _dump_model(summary)
                if not isinstance(summary, dict):
                    continue
                if summary.get("type") == "summary_text" and summary.get("text"):
                    reasoning_content = (reasoning_content or "") + summary["text"]
        elif item_type in _WEB_SEARCH_ITEM_TYPES:
            # This action already ran inside the provider and accompanies a
            # terminal answer. Preserve it verbatim as provider metadata; do
            # not synthesize a local ToolCallRequest and trigger a fake second
            # agent-loop round.
            native_output_items.append(dict(item))
            native_citations.extend(_citations_from_content_blocks(item.get("results")))
        elif item_type == "function_call":
            native_output_items.append(dict(item))
            call_id = item.get("call_id") or ""
            item_id = item.get("id") or _ToolCallBuffers.PLACEHOLDER_ITEM_ID
            args_raw = item.get("arguments") or "{}"
            tool_calls.append(
                _build_tool_call(
                    call_id=call_id,
                    item_id=item_id,
                    name=item.get("name") or "",
                    arguments=args_raw,
                )
            )

    # The Responses API names its counters input_/output_tokens.
    usage = _response_usage(response)

    finish_reason = map_finish_reason(
        response.get("status"),
        _incomplete_reason(response),
    )
    if not any(item.get("type") == "reasoning" for item in native_output_items):
        # Preserve the established metadata contract for ordinary native web
        # search responses. Message/function-call items only need verbatim
        # replay when they accompany provider-private reasoning state.
        native_output_items = [
            item for item in native_output_items if item.get("type") in _WEB_SEARCH_ITEM_TYPES
        ]
    provider_specific_fields: dict[str, Any] = {}
    if native_output_items or native_citations:
        provider_specific_fields = {
            "native_output_items": native_output_items,
            "citations": native_citations,
        }
    content = "".join(content_parts) or None
    status = str(response.get("status") or "").strip().lower()
    if status == "failed" and content is None:
        error_detail = _format_response_error(response.get("error"))
        if error_detail:
            content = f"Response failed: {error_detail[:500]}"

    return LLMResponse(
        content=content,
        tool_calls=tool_calls,
        finish_reason=finish_reason,
        usage=usage,
        reasoning_content=reasoning_content if isinstance(reasoning_content, str) else None,
        provider_specific_fields=provider_specific_fields,
    )


async def consume_sdk_stream(
    stream: Any,
    on_content_delta: Callable[[str], Awaitable[None]] | None = None,
    on_reasoning_delta: Callable[[str], Awaitable[None]] | None = None,
    on_provider_event: Callable[[str, dict[str, Any]], None] | None = None,
    on_tool_args_delta: ToolArgsDeltaHook | None = None,
) -> tuple[str, list[ToolCallRequest], str, dict[str, int], str | None]:
    """Consume an SDK async stream from client.responses.create(stream=True)."""
    content = ""
    tool_calls: list[ToolCallRequest] = []
    tool_call_buffers = _ToolCallBuffers()
    finish_reason = "stop"
    terminal_received = False
    usage: dict[str, int] = {}
    reasoning_content: str | None = None
    seen_web_search_items: set[str] = set()
    seen_citations: set[tuple[str, str]] = set()

    async for event in stream:
        event_type = getattr(event, "type", None)
        if event_type == "response.output_item.added":
            item = getattr(event, "item", None)
            if item and getattr(item, "type", None) == "function_call":
                call_id = getattr(item, "call_id", None)
                if not call_id:
                    continue
                tool_call_buffers.add(
                    call_id=call_id,
                    item_id=getattr(item, "id", None),
                    name=getattr(item, "name", None) or "",
                    arguments=getattr(item, "arguments", None) or "",
                )
        elif event_type == "response.output_text.delta":
            delta_text = getattr(event, "delta", "") or ""
            content += delta_text
            if on_content_delta and delta_text:
                await on_content_delta(delta_text)
        elif event_type == "response.output_text.annotation.added":
            citation = _citation_from_annotation(getattr(event, "annotation", None))
            if citation:
                seen_citations.add((citation["url"], citation["title"]))
                if on_provider_event:
                    on_provider_event("citation", citation)
        elif event_type == "response.function_call_arguments.delta":
            tool_call_buffers.append(
                getattr(event, "delta", "") or "",
                call_id=getattr(event, "call_id", None),
                item_id=getattr(event, "item_id", None),
            )
            if on_tool_args_delta:
                await _report_args_delta(
                    on_tool_args_delta,
                    tool_call_buffers,
                    call_id=getattr(event, "call_id", None),
                    item_id=getattr(event, "item_id", None),
                )
        elif event_type == "response.function_call_arguments.done":
            tool_call_buffers.replace(
                getattr(event, "arguments", "") or "",
                call_id=getattr(event, "call_id", None),
                item_id=getattr(event, "item_id", None),
            )
        elif event_type == "response.output_item.done":
            item = getattr(event, "item", None)
            item_dict = _dump_model(item) if item is not None else None
            call_id = getattr(item, "call_id", None)
            if call_id and getattr(item, "type", None) == "function_call":
                raw_item_id = getattr(item, "id", None)
                buf = tool_call_buffers.get(call_id=call_id, item_id=raw_item_id)
                done_arguments = getattr(item, "arguments", None)
                arguments = _select_final_tool_arguments(
                    buf.arguments if buf else "", done_arguments
                )
                # Reasoning turns replay the native item instead of the parsed tool call.
                # Keep the replayed arguments aligned with the dispatched call on a copy.
                if isinstance(item_dict, dict) and isinstance(arguments, str):
                    item_dict = {**item_dict, "arguments": arguments}
                tool_calls.append(
                    _build_tool_call(
                        call_id=call_id,
                        item_id=(buf.item_id if buf else raw_item_id)
                        or _ToolCallBuffers.PLACEHOLDER_ITEM_ID,
                        name=(buf.name if buf else "") or getattr(item, "name", None) or "",
                        arguments=arguments,
                    )
                )
            if (
                isinstance(item_dict, dict)
                and item_dict.get("type") in _REPLAYABLE_OUTPUT_ITEM_TYPES
                and on_provider_event
            ):
                on_provider_event("output_item", dict(item_dict))
            if isinstance(item_dict, dict) and item_dict.get("type") in _WEB_SEARCH_ITEM_TYPES:
                item_id = str(item_dict.get("id") or "")
                if item_id and item_id not in seen_web_search_items:
                    seen_web_search_items.add(item_id)
                continue
        elif event_type in {
            "response.reasoning_summary_text.delta",
            "response.reasoning_text.delta",
        }:
            delta_text = getattr(event, "delta", "") or ""
            reasoning_content = (reasoning_content or "") + delta_text
            if on_reasoning_delta and delta_text:
                await on_reasoning_delta(delta_text)
        elif event_type in {"response.completed", "response.incomplete"}:
            if getattr(event, "recovered", False):
                from deeptutor.services.llm.exceptions import LLMOperationPaused

                recovered = parse_response_output(getattr(event, "response"))
                final_content = recovered.content or ""
                final_reasoning = recovered.reasoning_content or ""
                final_calls = {call.id: call for call in recovered.tool_calls}
                if (
                    not final_content.startswith(content)
                    or not final_reasoning.startswith(reasoning_content or "")
                    or any(final_calls.get(call.id) != call for call in tool_calls)
                ):
                    raise LLMOperationPaused("retrieved output does not match the observed prefix")
                items = _response_field(getattr(event, "response"), "output") or []
                raw_calls = {
                    _response_field(item, "call_id"): item
                    for item in items
                    if _response_field(item, "type") == "function_call"
                }
                for buf in tool_call_buffers._by_identity.values():
                    item = raw_calls.get(buf.call_id)
                    if (
                        item is None
                        or _response_field(item, "name") != buf.name
                        or not str(_response_field(item, "arguments") or "").startswith(
                            buf.arguments
                        )
                    ):
                        raise LLMOperationPaused("retrieved tool identity or arguments changed")
                if on_content_delta and final_content[len(content) :]:
                    await on_content_delta(final_content[len(content) :])
                if on_reasoning_delta and final_reasoning[len(reasoning_content or "") :]:
                    await on_reasoning_delta(final_reasoning[len(reasoning_content or "") :])
                content, reasoning_content, tool_calls = (
                    final_content,
                    final_reasoning or None,
                    recovered.tool_calls,
                )
                if on_provider_event:
                    for item in items:
                        payload = _dump_model(item)
                        if (
                            isinstance(payload, dict)
                            and payload.get("type") in _REPLAYABLE_OUTPUT_ITEM_TYPES
                        ):
                            on_provider_event("output_item", payload)
                    for citation in recovered.provider_specific_fields.get("citations") or []:
                        citation_key = (citation["url"], citation["title"])
                        if citation_key not in seen_citations:
                            seen_citations.add(citation_key)
                            on_provider_event("citation", citation)
            terminal_received = True
            response = getattr(event, "response", None) or event
            status = _response_field(response, "status")
            usage_obj = _response_field(response, "usage")
            if status is None and event_type == "response.incomplete":
                status = "incomplete"
            finish_reason = map_finish_reason(status, _incomplete_reason(response))
            usage = (
                usage_breakdown(
                    usage_obj,
                    prompt="input_tokens",
                    completion="output_tokens",
                )
                or usage
            )
            if usage and on_provider_event:
                on_provider_event("usage", usage)
        elif event_type in {"error", "response.failed"}:
            raise RuntimeError(f"Response failed: {_response_error_detail(event)[:500]}")

    if not terminal_received:
        raise RuntimeError("Responses stream ended without a terminal response event")
    return content, tool_calls, finish_reason, usage, reasoning_content
