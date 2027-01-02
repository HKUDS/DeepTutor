"""Build budgeted conversation history for unified chat sessions."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import os
import re
from typing import Any, Awaitable, Callable

from deeptutor.agents.base_agent import BaseAgent
from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.core.trace import build_trace_metadata, merge_trace_metadata, new_call_id
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.context_window import (
    coerce_positive_int,
    resolve_effective_context_window,
)
from deeptutor.services.llm.image_replay import deduplicate_user_images
from deeptutor.services.llm.types import CONTEXT_LENGTH_EXCEEDED_FINISH, StreamOutcome
from deeptutor.services.prompt import get_prompt_manager
from deeptutor.services.prompt.language import language_label

from .answer_attachments import is_answer, read_answers, with_answers
from .ask_user_trace import (
    extract_ask_user_clarification_blocks,
    extract_ask_user_clarifications,
)
from .model_history import (
    SUMMARY_SNAPSHOT_NAME,
    has_model_turn,
    history_groups,
    matches_model_route,
    model_route,
    model_turn,
    replay_history,
    summary_snapshot,
    with_current_summary_only,
)
from .protocol import SessionStoreProtocol
from .provider_response_state import normalize_provider_response_state
from .token_encoding import estimate_text, get_local_encoding

logger = logging.getLogger(__name__)

#: When the summarizer's output lands within this fraction of its hard token
#: cap, assume the provider cut it mid-sentence and trim the partial tail.
TRUNCATION_GUARD_RATIO = 0.95

# Ratio-only budgets become impractical for models with very large context
# windows: a 1M-token window would otherwise reserve hundreds of thousands of
# tokens for chat history and ask the summarizer for a six-figure response.
# Keep the rolling-summary strategy, but bound its history plan, summary
# output, and raw-rebuild eligibility threshold. The summary ceiling is also
# constrained by the active generation limit when that setting is lower.
MAX_HISTORY_PLAN_TOKENS = 131_072
MAX_SUMMARY_OUTPUT_TOKENS = 16_384
MAX_RAW_REBUILD_TOKENS = 131_072

logger = logging.getLogger(__name__)


# Planning allowance per image, not provider-reported usage. Counting encoded
# image bytes as text can exhaust the entire history budget on one screenshot.
# Reserve nonzero headroom for vision while keeping it independent of PNG/JPEG
# compression and URL length. Apply request projection before counting so only
# images retained in the request consume this allowance; references remain text.
IMAGE_CONTEXT_TOKEN_ESTIMATE = 4096


# The summarizer's scratchpad has to be removed defensively: a custom
# OpenAI-compatible route can emit the model's reasoning inline instead of on a
# separate reasoning channel, and the observed output *began* with the drafting
# monologue under an unclosed tag. ``clean_thinking_tags`` removes an unclosed
# block through end of text, which here would have discarded the entire
# summary, so the tag is only trusted when it is closed.
_CLOSED_THINK_RE = re.compile(
    r"<\s*think(?:ing)?\b[^>]*>.*?<\s*/\s*think(?:ing)?\s*>", re.DOTALL | re.IGNORECASE
)
_OPEN_THINK_RE = re.compile(r"^<\s*think(?:ing)?\b[^>]*>", re.IGNORECASE | re.DOTALL)
_SUMMARY_SECTION_RE = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]")
_MIN_SALVAGED_CHARS = 200


def sanitize_summary(text: str) -> str:
    """Drop a leaked reasoning scratchpad without ever losing the summary.

    A summary is replayed on every later turn until the next compaction, so
    scratchpad that leaks into it is paid for on every request — and, because
    the scratchpad is written first, it also eats the summarizer's generation
    budget and truncates the real content.
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    cleaned = _CLOSED_THINK_RE.sub("", raw).strip()
    match = _OPEN_THINK_RE.match(cleaned)
    if match is None:
        return cleaned
    body = cleaned[match.end() :]
    # The tag was never closed: cut at the first heading the summarizer was
    # told to emit, and accept the cut only when a real body survives it.
    section = _SUMMARY_SECTION_RE.search(body)
    if section is not None and len(body) - section.start() >= _MIN_SALVAGED_CHARS:
        return body[section.start() :].strip()
    # Unstructured output: drop the marker itself rather than the content.
    return _OPEN_THINK_RE.sub("", cleaned).replace("</think>", "").strip() or raw


def count_tokens(text: str) -> int:
    """Estimate token count with a locally verified tiktoken when available.

    The encoding comes from :func:`token_encoding.get_local_encoding`, which
    never starts a download, never blocks, and only ever hands back a
    ``cl100k_base`` built from locally hash-verified ranks (acquired in the
    background): while that is pending, or with a cold, disabled or corrupt
    cache, this uses the offline text estimate instead of letting
    ``get_encoding`` hang the event loop on a no-timeout CDN fetch (#2522).
    """
    if not text:
        return 0
    encoding = get_local_encoding()
    if encoding is None:
        return estimate_text(text)
    try:
        return len(encoding.encode(text))
    except Exception:
        return estimate_text(text)


def _count_model_context_tokens(value: Any, *, counter: Callable[[str], int] | None = None) -> int:
    """Measure a temporary accounting view; never alter the replay payload.

    Keep all text, tool arguments/results and provider replay state in the
    existing serialized-text estimate. Only recognized multimodal image blocks
    use a separate allowance; their encoded bytes/URLs are not language tokens.
    This is a context-planning heuristic, not an exact vision billing counter.
    """
    image_count = 0

    def accounting_view(item: Any) -> Any:
        nonlocal image_count
        if isinstance(item, dict):
            kind = item.get("type")
            is_image = (
                (kind == "image_url" and "image_url" in item)
                or (kind == "input_image" and ("image_url" in item or "file_id" in item))
                or (kind == "image" and "source" in item)
            )
            if is_image:
                image_count += 1
                return {"type": "image"}
            return {key: accounting_view(child) for key, child in item.items()}
        if isinstance(item, list):
            return [accounting_view(child) for child in item]
        return item

    serialized = json.dumps(accounting_view(value), ensure_ascii=False)
    return (counter or count_tokens)(serialized) + image_count * IMAGE_CONTEXT_TOKEN_ESTIMATE


def _count_projected_model_tokens(replay: list[dict[str, Any]]) -> int:
    projected = deduplicate_user_images(replay)
    for message in projected:
        # Chat Completions sends one reasoning field. The store can also keep
        # the same text in private state so the provider can restore it.
        reasoning = message.get("reasoning_content")
        state = message.get("_provider_response_state")
        if (
            message.get("role") == "assistant"
            and isinstance(reasoning, str)
            and isinstance(state, dict)
            and reasoning == state.get("reasoning_content")
        ):
            del message["reasoning_content"]
    projected_tokens = _count_model_context_tokens(projected)
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug(
            "History budget: raw_replay_tokens=%d projected_replay_tokens=%d",
            _count_model_context_tokens(replay),
            projected_tokens,
        )
    return projected_tokens


def _replay_tokens_with_summary(replay: list[dict[str, Any]], summary: str) -> int:
    tokens = _count_projected_model_tokens(replay)
    # The answer loop only appends a summary snapshot if its revision changed.
    pending = summary_snapshot(summary)
    if pending is not None:
        previous = next(
            (
                m.get("content")
                for m in reversed(replay)
                if m.get("_context_snapshot") == SUMMARY_SNAPSHOT_NAME
            ),
            None,
        )
        if previous != pending["content"]:
            tokens += _count_model_context_tokens(pending)
    return tokens


def _fit_tool_arguments(replay: list[dict[str, Any]], summary: str, budget: int) -> int | None:
    """Omit the fewest large argument payloads on the detached replay that can fit."""
    marker = '{"_omitted":"Earlier tool arguments omitted to fit the context window."}'
    marker_tokens = count_tokens(json.dumps(marker))
    candidates = []
    for message in replay:
        calls = message.get("tool_calls") or []
        state = message.get("_provider_response_state")
        # Native Responses items and Gemini thought signatures refer to the
        # original tool round. Keep every call in such a round together.
        if (isinstance(state, dict) and state.get("responses_output_items")) or any(
            call.get("extra_content") for call in calls
        ):
            continue
        for call in calls:
            function = call["function"]
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                savings = count_tokens(json.dumps(arguments, ensure_ascii=False)) - marker_tokens
                if savings > 0:
                    candidates.append((savings, function, arguments))

    if not candidates:
        return None
    candidates.sort(key=lambda entry: entry[0], reverse=True)

    def measure(omitted: int) -> int:
        for index, (_, function, original) in enumerate(candidates):
            function["arguments"] = marker if index < omitted else original
        return _replay_tokens_with_summary(replay, summary)

    # Measure the complete request, including the summary. Binary search bounds
    # the number of full tokenizations for exchanges with many tool calls.
    low, high = 1, len(candidates)
    while low < high:
        middle = (low + high) // 2
        if measure(middle) <= budget:
            high = middle
        else:
            low = middle + 1
    return measure(low)


def trim_incomplete_tail(text: str) -> str:
    """Drop the trailing partial line from output that hit a hard token cap.

    A summary cut mid-sentence would otherwise be persisted as-is; losing the
    last line is cheaper than carrying a corrupted entry forward.
    """
    lines = text.rstrip().split("\n")
    if len(lines) > 1:
        return "\n".join(lines[:-1]).rstrip()
    return text.rstrip()


def _history_content(message: dict[str, Any]) -> str:
    """Restore inline answers when replay falls back to the stored user text."""
    content = str(message.get("content", "") or "")
    if message.get("role") != "user":
        return content

    # Context rows omit the attachment column but retain the original request.
    attachments = message.get("attachments")
    if not attachments:
        metadata = message.get("metadata")
        snapshot = metadata.get("request_snapshot") if isinstance(metadata, dict) else None
        attachments = snapshot.get("attachments") if isinstance(snapshot, dict) else None
    if not isinstance(attachments, list):
        return content
    # read_answers normalizes records in place. Keep the saved request intact.
    cards = [item.copy() for item in attachments if isinstance(item, dict) and is_answer(item)]
    return with_answers(content, read_answers(cards))


def expand_message_context(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand one stored row into its true assistant/user chronology."""
    role = str(message.get("role", "user"))
    content = _history_content(message)
    blocks = extract_ask_user_clarification_blocks(message)
    if role != "assistant" or not blocks:
        return [{"role": role, "content": content}] if content.strip() else []

    expanded: list[dict[str, str]] = []
    cursor = 0
    for raw_offset, clarification in blocks:
        offset = min(len(content), max(cursor, raw_offset))
        prefix = content[cursor:offset]
        if prefix.strip():
            expanded.append({"role": "assistant", "content": prefix})
        expanded.append({"role": "user", "content": clarification})
        cursor = offset
    suffix = content[cursor:]
    if suffix.strip():
        expanded.append({"role": "assistant", "content": suffix})
    return expanded


def format_messages_as_transcript(messages: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    role_map = {
        "user": "User",
        "assistant": "Assistant",
        "system": "System",
    }
    for item in messages:
        for expanded in expand_message_context(item):
            content = expanded["content"].strip()
            role = role_map.get(expanded["role"], "User")
            lines.append(f"{role}: {content}")
    return "\n\n".join(lines)


def build_history_text(history: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for item in history:
        role = str(item.get("role", "user"))
        content = str(item.get("content", "") or "").strip()
        if not content:
            continue
        if role == "system":
            lines.append(f"Conversation summary:\n{content}")
        elif role == "assistant":
            lines.append(f"Assistant: {content}")
        else:
            lines.append(f"User: {content}")
    return "\n\n".join(lines)


def _provider_response_state_tokens(message: dict[str, Any]) -> int:
    metadata = message.get("metadata")
    state = normalize_provider_response_state(
        metadata.get("provider_response_state") if isinstance(metadata, dict) else None
    )
    if state is None:
        return 0
    try:
        serialized = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        serialized = str(state)
    return count_tokens(serialized)


@dataclass
class ContextBuildResult:
    conversation_history: list[dict[str, Any]]
    conversation_summary: str
    context_text: str
    events: list[StreamEvent]
    token_count: int
    budget: int
    model_history: list[dict[str, Any]] | None = None
    previous_model_turn: dict[str, Any] | None = None
    history_sources: dict[str, str] = field(default_factory=dict)


class _ContextSummaryAgent(BaseAgent):
    """Small helper agent for compressing older conversation turns."""

    def __init__(self, language: str = "en") -> None:
        super().__init__(
            module_name="chat",
            agent_name="context_summary_agent",
            language=language,
        )

    async def process(self, *_args, **_kwargs) -> dict[str, Any]:
        raise NotImplementedError


class HistoryBudgetExceeded(ValueError):
    """Retained history cannot fit without cutting a complete exchange."""

    error_code = "history_budget_exceeded"
    retryable = False

    def __init__(self, token_count: int, budget: int) -> None:
        self.token_count = token_count
        self.budget = budget
        super().__init__(
            f"Retained conversation history exceeds its budget ({token_count} estimated tokens "
            f"for a {budget}-token plan). Start a new conversation or shorten the oversized "
            "earlier exchange. Stored messages have been preserved."
        )


def without_current_message(
    messages: list[dict[str, Any]], current_message_id: int | str | None
) -> list[dict[str, Any]]:
    """Drop the turn's own saved user row from the end of its history.

    A regenerated turn reuses the user message that is already stored, so the
    ancestor walk ends on that row. The answer loop appends the turn's user
    message itself; leaving the stored copy in the history sends the question
    to the model twice.
    """
    if (
        current_message_id is not None
        and messages
        and messages[-1].get("role") == "user"
        and str(messages[-1].get("id")) == str(current_message_id)
    ):
        return messages[:-1]
    return messages


def branch_summary(session: dict[str, Any], messages: list[dict[str, Any]]) -> tuple[str, int]:
    """Only trust a nonempty summary whose watermark is on this exact branch."""
    summary = str(session.get("compressed_summary") or "").strip()
    mark = session.get("summary_up_to_msg_id")
    if summary and mark:
        for index, row in enumerate(messages):
            if str(row.get("id")) == str(mark):
                return summary, index + 1
    # A sibling's cursor or a zero cursor from a legacy SQLite deletion.
    return "", 0


def _summary_slice(
    source: str,
    offset: int,
    previous: str,
    *,
    system: str,
    instruction: str,
    input_budget: int,
) -> tuple[str, int]:
    """Fit the entire text request, including any prior fold, without skipping text."""
    prefix = instruction
    if previous:
        prefix += f"Existing summary:\n{previous}\n\nOlder turns to fold in:\n"
    length = min(len(source) - offset, 4 * min(MAX_RAW_REBUILD_TOKENS, input_budget))
    while length > 0:
        prompt = prefix + source[offset : offset + length]
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        if _count_model_context_tokens(messages) <= input_budget:
            return prompt, offset + length
        length //= 2
    raise ValueError("No room for summary material in the selected context window")


class _SummaryChanged(Exception):
    """The stored summary moved while a new one was being written."""


class ContextBuilder:
    """Construct history against a bounded plan plus optional summary trace.

    Chat preserves the final whole exchange for the full request budget check.
    Strict callers enforce the history budget here. Both preserve stored rows.
    """

    def __init__(
        self,
        store: SessionStoreProtocol,
        history_budget_ratio: float = 0.35,
        summary_target_ratio: float = 0.40,
    ) -> None:
        self.store = store
        self.history_budget_ratio = history_budget_ratio
        self.summary_target_ratio = summary_target_ratio

    def _effective_context_window(self, llm_config: LLMConfig) -> int:
        return resolve_effective_context_window(
            context_window=getattr(llm_config, "context_window", None),
            model=str(getattr(llm_config, "model", "") or ""),
            max_tokens=getattr(llm_config, "max_tokens", None),
            binding=getattr(llm_config, "binding", None),
            base_url=str(
                getattr(llm_config, "base_url", "")
                or getattr(llm_config, "effective_url", "")
                or ""
            )
            or None,
        )

    def _history_budget(self, llm_config: LLMConfig) -> int:
        effective_context_window = self._effective_context_window(llm_config)
        ratio_budget = max(256, int(effective_context_window * self.history_budget_ratio))
        return min(ratio_budget, MAX_HISTORY_PLAN_TOKENS)

    def _summary_budget(self, budget: int, llm_config: LLMConfig | None = None) -> int:
        ratio_budget = max(96, int(budget * self.summary_target_ratio))
        output_cap = MAX_SUMMARY_OUTPUT_TOKENS
        if llm_config is not None:
            generation_limit = coerce_positive_int(getattr(llm_config, "max_tokens", None))
            if generation_limit is not None:
                output_cap = min(output_cap, generation_limit)
        return min(ratio_budget, output_cap)

    def _recent_budget(self, budget: int) -> int:
        # Keep the original ratio-based split independent of the summarizer's
        # output cap. Otherwise lowering that cap expands the verbatim tail and
        # leaves almost no headroom before the next compaction.
        return max(128, int(budget * (1 - self.summary_target_ratio)))

    def _rebuild_source_budget(self, llm_config: LLMConfig) -> int:
        # A raw prefix is eligible for drift-free rebuild up to this threshold;
        # beyond it we degrade to fold-in (existing summary + new turns).
        ratio_budget = max(1024, self._effective_context_window(llm_config) // 2)
        return min(ratio_budget, MAX_RAW_REBUILD_TOKENS)

    def _build_history(self, summary: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        history: list[dict[str, Any]] = []
        cleaned_summary = summary.strip()
        if cleaned_summary:
            history.append({"role": "system", "content": cleaned_summary})
        for item in messages:
            expanded_start = len(history)
            for expanded in expand_message_context(item):
                if expanded["role"] in {"user", "assistant"}:
                    history.append(expanded)
            if item.get("role") != "assistant":
                continue
            metadata = item.get("metadata")
            provider_state = normalize_provider_response_state(
                metadata.get("provider_response_state") if isinstance(metadata, dict) else None
            )
            if provider_state is None:
                continue
            for expanded in reversed(history[expanded_start:]):
                if expanded.get("role") == "assistant" and expanded.get("content"):
                    expanded["_provider_response_state"] = provider_state
                    break
        return history

    async def _append_event(
        self,
        events: list[StreamEvent],
        event: StreamEvent,
        on_event: Callable[[StreamEvent], Awaitable[None]] | None = None,
    ) -> None:
        events.append(event)
        if on_event is not None:
            await on_event(event)

    def _select_recent_messages(
        self,
        messages: list[dict[str, Any]],
        recent_budget: int,
        route: dict[str, str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        groups = history_groups(messages)
        if any(has_model_turn(row) for row in messages):
            # Rebuild each group once, then find the longest fitting suffix.
            # Images are shared across turns: adding per-group costs overcounts
            # repeats, while replaying every growing tail is quadratic work.
            replay_groups = [replay_history(group, route=route) for group in groups]
            start, end = 0, len(groups) - 1
            while start < end:
                middle = (start + end) // 2
                candidate = [message for group in replay_groups[middle:] for message in group]
                if self._recent_history_tokens(candidate) <= recent_budget:
                    end = middle
                else:
                    start = middle + 1
            # Always retain the newest whole turn, even if it alone overflows.
            cutoff = sum(len(group) for group in groups[:start])
            return messages[:cutoff], messages[cutoff:]

        selected: list[dict[str, Any]] = []
        total = 0
        for group in reversed(groups):
            tokens = 0
            for item in group:
                content = _history_content(item)
                clarification = extract_ask_user_clarifications(item)
                tokens += count_tokens(f"{content}\n{clarification}" if clarification else content)
                tokens += _provider_response_state_tokens(item)
            if selected and total + tokens > recent_budget:
                break
            selected[0:0] = group
            total += tokens
        cutoff = len(messages) - len(selected)
        return messages[:cutoff], selected

    def _recent_history_tokens(self, replayed: list[dict[str, Any]]) -> int:
        """Size a replayed tail when choosing how much history stays exact."""
        return _count_projected_model_tokens(replayed)

    def _model_tokens(
        self,
        messages: list[dict[str, Any]],
        summary: str = "",
        route: dict[str, str] | None = None,
    ) -> int:
        if any(has_model_turn(row) for row in messages):
            replayed = replay_history(messages, route=route)
            return _replay_tokens_with_summary(replayed, summary)
        return count_tokens(build_history_text(self._build_history(summary, messages))) + sum(
            _provider_response_state_tokens(row) for row in messages
        )

    def _first_fitting_suffix(
        self,
        groups: list[list[dict[str, Any]]],
        summary: str,
        route: dict[str, str] | None,
        budget: int,
    ) -> int:
        """Index of the longest suffix of ``groups[1:]`` that fits, else the newest.

        ``_model_tokens`` replays a suffix while it still holds a model turn and
        falls back to the legacy text estimate once it does not. The two modes
        disagree (replay drops completed thinking, for one), so suffix cost is
        monotone within a mode but can jump up across the switch. Search each
        mode separately, replay suffixes first because they are the longer ones.
        """
        last_modern = max(
            (
                index
                for index, group in enumerate(groups)
                if any(has_model_turn(row) for row in group)
            ),
            default=-1,
        )
        newest = len(groups) - 1
        for low, high in ((1, min(last_modern, newest)), (max(last_modern + 1, 1), newest)):
            end = high + 1
            while low < end:
                middle = (low + end) // 2
                candidate = [row for group in groups[middle:] for row in group]
                if self._model_tokens(candidate, summary, route) <= budget:
                    end = middle
                else:
                    low = middle + 1
            if low <= high:
                return low
        # Always retain the newest whole turn, even if it alone overflows.
        return newest

    def _check_history_budget(self, token_count: int, budget: int) -> None:
        """Validate the final plan; exact-recall builders can defer until projection."""
        if token_count > budget:
            raise HistoryBudgetExceeded(token_count, budget)

    async def _summarize(
        self,
        *,
        session_id: str,
        language: str,
        source_text: str,
        summary_budget: int,
        generation_budget: int | None = None,
        on_event: Callable[[StreamEvent], Awaitable[None]] | None = None,
        replay_request: dict[str, Any] | None = None,
        context_window: int | None = None,
        check_lease: Callable[[], Awaitable[None]] | None = None,
    ) -> tuple[str, list[StreamEvent]]:
        events: list[StreamEvent] = []
        if not source_text.strip():
            return "", events

        system_prompt = self._summary_instruction(language)
        agent = _ContextSummaryAgent(language=language)
        trace_meta = build_trace_metadata(
            call_id=new_call_id("context-summary"),
            phase="summarize_context",
            label="Summarize context",
            call_kind="llm_summarization",
            trace_id=session_id,
        )

        async def _trace_bridge(update: dict[str, Any]) -> None:
            if str(update.get("event", "")) != "llm_call":
                return
            state = str(update.get("state", "running"))
            metadata = {
                key: value
                for key, value in update.items()
                if key not in {"event", "state", "response", "chunk"}
            }
            if state == "running":
                await self._append_event(
                    events,
                    StreamEvent(
                        type=StreamEventType.PROGRESS,
                        source="context_builder",
                        stage="summarize_context",
                        content="Compressing conversation history...",
                        metadata=merge_trace_metadata(
                            metadata,
                            {"trace_kind": "call_status", "call_state": "running"},
                        ),
                    ),
                    on_event,
                )
            elif state == "complete":
                response = str(update.get("response", "") or "")
                if response:
                    await self._append_event(
                        events,
                        StreamEvent(
                            type=StreamEventType.CONTENT,
                            source="context_builder",
                            stage="summarize_context",
                            content=response,
                            metadata=merge_trace_metadata(
                                metadata,
                                {"trace_kind": "llm_output"},
                            ),
                        ),
                        on_event,
                    )
                await self._append_event(
                    events,
                    StreamEvent(
                        type=StreamEventType.PROGRESS,
                        source="context_builder",
                        stage="summarize_context",
                        content="",
                        metadata=merge_trace_metadata(
                            metadata,
                            {"trace_kind": "call_status", "call_state": "complete"},
                        ),
                    ),
                    on_event,
                )
            elif state == "error":
                await self._append_event(
                    events,
                    StreamEvent(
                        type=StreamEventType.ERROR,
                        source="context_builder",
                        stage="summarize_context",
                        content=str(update.get("response", "") or "Context summarization failed."),
                        metadata=merge_trace_metadata(metadata, {"call_state": "error"}),
                    ),
                    on_event,
                )

        agent.set_trace_callback(_trace_bridge)
        await self._append_event(
            events,
            StreamEvent(
                type=StreamEventType.STAGE_START,
                source="context_builder",
                stage="summarize_context",
                metadata=trace_meta,
            ),
            on_event,
        )
        # The instruction targets ~80% of the hard cap so the model's own
        # length control — not the max_tokens cut — is the binding limit.
        target_tokens = max(1, int(summary_budget * 0.8))
        # The summary is replayed as a system row on every later turn, so the
        # language it is written in keeps steering the answer long after the
        # turns it condensed have scrolled out. Unstated, a summary of a
        # foreign-language session comes back in the default language and the
        # reply follows it — #1511's drift "after a few rounds".
        prompt_prefix = (
            f"Update the summary using the material below. "
            f"Keep the total under {target_tokens} tokens.\n\n"
        )
        if language.startswith("zh"):
            prompt_prefix = f"请基于下面的材料更新摘要，总长度不超过 {target_tokens} tokens。\n\n"
        try:
            output_tokens = generation_budget or summary_budget
            input_budget = int(context_window * 0.90) - output_tokens if context_window else None
            replay_kwargs: dict[str, Any] = {}
            if replay_request is not None:
                # Reuse the conversation's warm prefix; only the instruction
                # is new. Tools are present for cache identity, never executed.
                instruction = (
                    f"{system_prompt}\n\nSummarize the conversation above in at most "
                    f"{target_tokens} tokens. Output only the summary; do not call tools."
                )
                replay_kwargs = {
                    "messages": deduplicate_user_images(
                        [
                            *replay_request["messages"],
                            {"role": "user", "content": instruction},
                        ]
                    ),
                    "tools": replay_request.get("tools"),
                }
                if (
                    input_budget is not None
                    and _count_model_context_tokens(replay_kwargs) > input_budget
                ):
                    # Never split a provider's tool exchange. Fall back to
                    # the display transcript when the warm prefix cannot fit.
                    replay_kwargs = {}
            offset = 0
            summary = ""
            while offset < len(source_text):
                if check_lease is not None:
                    await check_lease()
                if input_budget is not None and not replay_kwargs:
                    user_prompt, offset = _summary_slice(
                        source_text,
                        offset,
                        summary,
                        system=system_prompt,
                        instruction=prompt_prefix,
                        input_budget=input_budget,
                    )
                else:
                    user_prompt = prompt_prefix + source_text
                    offset = len(source_text)
                outcome = StreamOutcome()
                chunks = [
                    chunk
                    async for chunk in agent.stream_llm(
                        user_prompt=user_prompt,
                        system_prompt=system_prompt,
                        max_tokens=output_tokens,
                        stage="summarize_context",
                        trace_meta=trace_meta,
                        outcome=outcome,
                        **replay_kwargs,
                    )
                ]
                if outcome.finish_reason in {"error", CONTEXT_LENGTH_EXCEEDED_FINISH} or (
                    input_budget is not None and outcome.truncated
                ):
                    raise RuntimeError("Context summarization stream failed")
                summary = self._finalize_summary(
                    sanitize_summary("".join(chunks)), summary_budget, outcome
                )
                if not summary:
                    break
            return summary, events
        finally:
            await self._append_event(
                events,
                StreamEvent(
                    type=StreamEventType.STAGE_END,
                    source="context_builder",
                    stage="summarize_context",
                    metadata=trace_meta,
                ),
                on_event,
            )

    def _finalize_summary(self, summary: str, summary_budget: int, outcome: StreamOutcome) -> str:
        """Legacy prose summaries can trim a partial final sentence."""
        if count_tokens(summary) >= int(summary_budget * TRUNCATION_GUARD_RATIO):
            return trim_incomplete_tail(summary)
        return summary

    def _summary_instruction(self, language: str) -> str:
        """The summary task's policy, independently of a tutor's large prompt."""
        prompts = get_prompt_manager().load_prompts("chat", "context_summary_agent", language)
        system_prompt = prompts.get("system")
        if not isinstance(system_prompt, str) or not system_prompt.strip():
            raise ValueError("Context summary system prompt is not configured")
        return system_prompt.format(summary_language=language_label(language)).strip()

    def _condensation_failure_reason(self, exc: Exception) -> str:
        return type(exc).__name__

    async def build(
        self,
        *,
        session_id: str,
        llm_config: LLMConfig,
        language: str = "en",
        on_event: Callable[[StreamEvent], Awaitable[None]] | None = None,
        leaf_message_id: int | str | None = None,
        current_message_id: int | str | None = None,
        request_guard: bool = False,
        _skip_summary: bool = False,
    ) -> ContextBuildResult:
        session = await self.store.get_session(session_id)
        # When ``leaf_message_id`` is given (edit-branch turn), only the
        # ancestor path of that message is included in context — sibling
        # branches at any depth are excluded. ``current_message_id`` names a
        # stored user row that this turn is answering (regenerate), which the
        # answer loop sends as the new user message, not as history.
        ancestors = await self.store.get_messages_for_context(
            session_id, leaf_message_id=leaf_message_id
        )
        if session is None:
            return ContextBuildResult([], "", "", [], 0, self._history_budget(llm_config))
        if (
            request_guard
            and leaf_message_id is not None
            and (not ancestors or str(ancestors[-1].get("id")) != str(leaf_message_id))
        ):
            # An edit to a deleted or foreign parent must not silently create
            # an orphan or fall through to another branch.
            raise ValueError("The selected conversation branch is no longer available")
        messages = without_current_message(ancestors, current_message_id)

        budget = self._history_budget(llm_config)

        stored_summary, covered_rows = branch_summary(session, messages)
        messages = with_current_summary_only(messages, stored_summary)
        unsummarized = messages[covered_rows:]

        binding = getattr(llm_config, "binding", None)
        route = model_route(llm_config) if isinstance(binding, str) else None
        if os.getenv("DEEPTUTOR_CHAT_ENGINE") == "typescript-native":
            from deeptutor.runtime.ts_engine.config import compatibility_reason

            if not compatibility_reason(llm_config):
                from .native_history import build_native_history

                return await build_native_history(
                    self,
                    session_id=session_id,
                    llm_config=llm_config,
                    language=language,
                    messages=messages,
                    unsummarized=unsummarized,
                    summary=stored_summary,
                    route=route,
                    on_event=on_event,
                )
        current_history = self._build_history(stored_summary, unsummarized)
        current_tokens = self._model_tokens(unsummarized, stored_summary, route)
        previous_model_turn = next(
            (record for row in reversed(messages) if (record := model_turn(row)) is not None),
            None,
        )
        if current_tokens <= budget:
            return ContextBuildResult(
                conversation_history=current_history,
                conversation_summary=stored_summary,
                context_text=build_history_text(current_history),
                events=[],
                token_count=current_tokens,
                budget=budget,
                model_history=replay_history(unsummarized, stored_summary, route),
                previous_model_turn=previous_model_turn,
            )

        try:
            stored_summary, retained_rows, events = await self._condense(
                session_id=session_id,
                llm_config=llm_config,
                language=language,
                on_event=on_event,
                messages=messages,
                unsummarized=unsummarized,
                stored_summary=stored_summary,
                route=route,
                previous_model_turn=previous_model_turn,
                session=session,
                request_guard=request_guard,
                skip_summary=_skip_summary,
            )
        except _SummaryChanged:
            # An earlier exchange may have been deleted while the summary
            # model streamed. Read the current branch once, without a second
            # billable call or stale private state.
            return await self.build(
                session_id=session_id,
                llm_config=llm_config,
                language=language,
                on_event=on_event,
                leaf_message_id=leaf_message_id,
                current_message_id=current_message_id,
                request_guard=True,
                _skip_summary=True,
            )
        retained_groups = history_groups(retained_rows, pair_legacy=request_guard)
        if (
            len(retained_groups) > 1
            and self._model_tokens(retained_rows, stored_summary, route) > budget
        ):
            start = self._first_fitting_suffix(retained_groups, stored_summary, route, budget)
            retained_rows = [row for group in retained_groups[start:] for row in group]
        final_tokens = self._model_tokens(retained_rows, stored_summary, route)
        replay = replay_history(retained_rows, stored_summary, route)
        # Chat has a complete-request guard after prompts and schemas are known.
        # Its 35% target triggers compaction, not a hard failure on the newest
        # indivisible exchange. Strict consumers retain their old bound.
        fitted_tokens = None
        if request_guard:
            if final_tokens > self._effective_context_window(llm_config):
                fitted_tokens = _fit_tool_arguments(replay, stored_summary, budget)
        else:
            try:
                self._check_history_budget(final_tokens, budget)
            except HistoryBudgetExceeded:
                fitted_tokens = _fit_tool_arguments(replay, stored_summary, budget)
                if fitted_tokens is None:
                    raise
                self._check_history_budget(fitted_tokens, budget)
        if fitted_tokens is not None:
            final_tokens = fitted_tokens
            prompts = get_prompt_manager().load_prompts("chat", "context_summary_agent", language)
            await self._append_event(
                events,
                StreamEvent(
                    type=StreamEventType.PROGRESS,
                    source="history_replay",
                    stage="compact_history",
                    content=prompts["tool_arguments_omitted"],
                    metadata=build_trace_metadata(
                        call_id=new_call_id("history-replay"),
                        phase="compact_history",
                        label=prompts["history_replay_label"],
                        call_kind="history_replay",
                        call_state="complete",
                    ),
                ),
                on_event,
            )
        final_history = self._build_history(stored_summary, retained_rows)

        final_text = build_history_text(final_history)
        return ContextBuildResult(
            conversation_history=final_history,
            conversation_summary=stored_summary,
            context_text=final_text,
            events=events,
            token_count=final_tokens,
            budget=budget,
            model_history=replay,
            previous_model_turn=previous_model_turn,
        )

    async def _condense(
        self,
        *,
        session_id: str,
        llm_config: LLMConfig,
        language: str,
        on_event: Callable[[StreamEvent], Awaitable[None]] | None,
        messages: list[dict[str, Any]],
        unsummarized: list[dict[str, Any]],
        stored_summary: str,
        route: dict[str, str] | None,
        previous_model_turn: dict[str, Any] | None,
        session: dict[str, Any] | None = None,
        request_guard: bool = False,
        skip_summary: bool = False,
    ) -> tuple[str, list[dict[str, Any]], list[StreamEvent]]:
        """Persist one successful summary and return the still-unsummarized rows."""
        budget = self._history_budget(llm_config)
        summary_budget = self._summary_budget(budget, llm_config)
        recent_budget = self._recent_budget(budget)
        older_unsummarized, recent_messages = self._select_recent_messages(
            unsummarized, recent_budget, route=route
        )
        if (
            request_guard
            and older_unsummarized
            and recent_messages
            and older_unsummarized[-1].get("role") == "user"
            and recent_messages[0].get("role") == "assistant"
        ):
            # Old sessions can lack model_turn records. Do not fold the last
            # question into an archive while its answer stays in the live tail.
            recent_messages = older_unsummarized[-1:] + recent_messages
            older_unsummarized = older_unsummarized[:-1]
        # Everything not retained verbatim: previously summarized messages
        # plus the older unsummarized turns.
        prefix_messages = messages[: len(messages) - len(recent_messages)]
        prefix_transcript = format_messages_as_transcript(prefix_messages)

        # Anti-drift: while the raw prefix still fits the rebuild budget,
        # re-summarize from the original messages instead of folding the
        # previous summary into itself — summary-of-summary loses detail
        # monotonically. Only beyond that budget degrade to fold-in.
        rebuild_from_raw = bool(prefix_transcript) and count_tokens(
            prefix_transcript
        ) <= self._rebuild_source_budget(llm_config)
        merge_parts: list[str] = []
        if rebuild_from_raw:
            merge_parts.append(f"Conversation history to summarize:\n{prefix_transcript}")
        else:
            if stored_summary:
                merge_parts.append(f"Existing summary:\n{stored_summary}")
            older_transcript = format_messages_as_transcript(older_unsummarized)
            if older_transcript:
                merge_parts.append(f"Older turns to fold in:\n{older_transcript}")

        replay_request = None
        if (
            previous_model_turn
            and older_unsummarized
            and isinstance(previous_model_turn.get("system"), str)
            and (not route or matches_model_route(previous_model_turn.get("route"), route))
        ):
            # A different connection gets only the display transcript. The
            # previous system, provider replay fields and schemas stay private.
            # The current retained prefix is authoritative once model turns
            # exist; legacy sessions keep their raw-transcript rebuild path.
            replay_request = {
                "messages": [
                    {"role": "system", "content": previous_model_turn["system"]},
                    *[
                        {key: value for key, value in message.items() if key != "_context_snapshot"}
                        for message in replay_history(older_unsummarized, stored_summary, route)
                    ],
                ],
                "tools": previous_model_turn.get("tools"),
                "rows": older_unsummarized,
            }
            pending_summary = summary_snapshot(stored_summary)
            if pending_summary is not None and not any(
                message.get("content") == pending_summary["content"]
                for message in replay_request["messages"]
            ):
                replay_request["messages"].append(
                    {
                        key: value
                        for key, value in pending_summary.items()
                        if key != "_context_snapshot"
                    }
                )
        # The newest exchange can exceed the plan on its own. Never summarize
        # the retained tail: without a prefix ID the summary would be stored
        # with a zero watermark and replayed on sibling branches.
        up_to_msg_id = prefix_messages[-1].get("id") if prefix_messages else None
        new_summary = ""
        events: list[StreamEvent] = []
        try:
            self._summary_rows = older_unsummarized
            self._summary_prior = stored_summary
            summary_kwargs: dict[str, Any] = (
                {"replay_request": replay_request} if replay_request else {}
            )
            if request_guard:
                summary_kwargs["context_window"] = self._effective_context_window(llm_config)
            if not skip_summary and up_to_msg_id and (older_unsummarized or not request_guard):
                new_summary, events = await self._summarize(
                    session_id=session_id,
                    language=language,
                    source_text="\n\n".join(part for part in merge_parts if part.strip()),
                    summary_budget=summary_budget,
                    on_event=on_event,
                    **summary_kwargs,
                )
        except Exception as exc:
            # Keep private transcript/provider details out of diagnostics.
            logger.warning(
                "Context condensation failed (%s); bounding recent history without advancing its watermark",
                self._condensation_failure_reason(exc),
            )

        if up_to_msg_id and new_summary:
            # Advance the watermark only on a successful summarize — never
            # past turns that were not actually folded in.
            if request_guard:
                published = await self.store.update_summary(
                    session_id, new_summary, up_to_msg_id, expected=session
                )
                if not published:
                    raise _SummaryChanged
            else:
                await self.store.update_summary(session_id, new_summary, up_to_msg_id)
            stored_summary = new_summary
            retained_rows = with_current_summary_only(recent_messages, stored_summary)
        else:
            # Degrade for this turn only: keep the stale summary and as many
            # unsummarized turns as fit; nothing is marked as summarized, so
            # the next turn retries with the full material.
            retained_rows = unsummarized
        return stored_summary, retained_rows, events


__all__ = [
    "ContextBuildResult",
    "ContextBuilder",
    "HistoryBudgetExceeded",
    "TRUNCATION_GUARD_RATIO",
    "build_history_text",
    "count_tokens",
    "format_messages_as_transcript",
    "extract_ask_user_clarifications",
    "trim_incomplete_tail",
]
