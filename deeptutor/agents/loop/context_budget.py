"""Per-turn accounting of what the chat loop put in the model's context window.

The composer surfaces "how full is the window, and what is filling it". Those
numbers only mean something if they describe the request the provider actually
received, so everything here measures *already-assembled* material — the
:class:`PromptBlock` list that produced the system prompt string, the tool
schemas that went into the call kwargs, and the final call's message list.
Re-deriving any of it would let the readout drift from what was sent.

The public entry point never raises: a context readout is an informational
extra and must never sink a turn.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
import json
import logging
from typing import Any

from deeptutor.capabilities.protocol import PromptBlock
from deeptutor.services.llm.context_window import (
    coerce_positive_int,
    known_context_window,
    resolve_effective_context_window,
)

from .request_plan import RequestPlan

logger = logging.getLogger(__name__)

TokenCounter = Callable[[str], int]

#: ``PromptBlock.name`` -> segment key. The general/runtime_policy/loop trio is
#: the loop's fixed preamble and reads as one line to a user; every other named
#: block earns its own. Names absent here are capability playbooks, which are
#: summed under ``capability``.
_BLOCK_SEGMENTS: dict[str, str] = {
    "general": "system_prompt",
    "runtime_policy": "system_prompt",
    "loop": "system_prompt",
    "runtime_snapshot_policy": "system_prompt",
    "persona_style": "persona_style",
    "partner_turn_policy": "partner_turn_policy",
    "memory": "memory",
    "learning_journal": "learning_journal",
    "tools": "tool_manifest",
    "knowledge_base_note": "knowledge_base_note",
    "skills": "skills",
    "sources": "sources",
    "extended_tools": "extended_tools",
    "notebooks": "notebooks",
    "workspace": "workspace",
    "workspace_instructions": "workspace_instructions",
}
_CAPABILITY_SEGMENT = "capability"


@dataclass(slots=True)
class LLMRequestSnapshot:
    """What one real provider call carried, captured at call time.

    ``messages`` must be a shallow copy: the loop appends to its own list every
    round, and the budget describes one request, not the list's end state.
    ``runtime_snapshots`` maps message index to the ``_context_snapshot`` name
    present before wire projection stripped internal markers, so snapshot
    messages are attributed directly to their segments without double counting.
    """

    messages: list[dict[str, Any]] = field(default_factory=list)
    tool_schemas: list[dict[str, Any]] = field(default_factory=list)
    runtime_snapshots: dict[int, str] = field(default_factory=dict)
    plan: RequestPlan | None = None
    reasoning_effort: str | None = None


def runtime_snapshot_positions(messages: Sequence[dict[str, Any]]) -> dict[int, str]:
    """Map message index -> ``_context_snapshot`` tag before wire projection strips them."""
    return {
        index: name
        for index, message in enumerate(messages)
        if isinstance(message, dict)
        and isinstance(name := message.get("_context_snapshot"), str)
        and name
    }


@dataclass(slots=True)
class ContextWindowInfo:
    """Effective window, plus whether it was guessed from the model name."""

    window: int
    estimated: bool


def resolve_window_info(
    *,
    context_window: Any = None,
    model: str = "",
    max_tokens: Any = None,
    binding: str | None = None,
    base_url: str | None = None,
) -> ContextWindowInfo:
    """Resolve the turn's window and report how it was obtained.

    A configured window is used verbatim, deliberately NOT routed through
    :func:`resolve_effective_context_window`: that helper clamps to
    ``MAX_EFFECTIVE_CONTEXT_WINDOW`` because it sizes the *history planning*
    budget, where an over-large window is a liability. The readout has the
    opposite duty — it must show the same number the operator sees on the
    model's settings page, or one window reads as two figures in two places.

    Only the fallback branch shares the planner's model-name heuristic, and an
    absent or unparseable value is exactly what selects it, so the same probe
    decides both the window and the ``estimated`` flag.
    """
    configured = coerce_positive_int(context_window)
    if configured is not None:
        return ContextWindowInfo(window=configured, estimated=False)
    known = known_context_window(model, binding=binding, base_url=base_url)
    if known is not None:
        return ContextWindowInfo(window=known, estimated=False)
    return ContextWindowInfo(
        window=resolve_effective_context_window(
            model=model, max_tokens=max_tokens, binding=binding, base_url=base_url
        ),
        estimated=True,
    )


def detect_counter_name() -> str:
    """Name of the tokenizer ``count_tokens`` will actually use in this process.

    Both share the offline-safe acquisition in
    :mod:`deeptutor.services.session.token_encoding`: the name is
    ``cl100k_base`` only once a verified local encoding has been acquired in
    the background, and ``heuristic`` whenever the chars/4 estimate is in
    play — missing tiktoken, cold cache, or acquisition still pending or
    failed. Probing that way can neither start the no-timeout CDN download
    nor block the loop (#2522).
    """
    # Imported lazily, like ``_default_counter`` below: the session package
    # pulls in the agent base classes, so a module-level import would close a
    # cycle.
    from deeptutor.services.session.token_encoding import ENCODING_NAME, get_local_encoding

    return ENCODING_NAME if get_local_encoding() is not None else "heuristic"


def count_conversation_tokens(
    messages: Sequence[dict[str, Any]],
    counter: TokenCounter,
) -> int:
    """Tokens of a request's messages, minus the leading system prompt.

    The system prompt is itemized block by block, so counting it here as well
    would put it in the total twice.
    """
    total = 0
    for index, message in enumerate(messages):
        if index == 0 and message.get("role") == "system":
            continue
        total += _message_tokens(message, counter)
    return total


def build_context_budget(
    *,
    blocks: Sequence[PromptBlock],
    request: LLMRequestSnapshot,
    model: str = "",
    context_window: Any = None,
    max_tokens: Any = None,
    loaded_deferred_names: Iterable[str] = (),
    deferred_tool_count: int = 0,
    counter: TokenCounter | None = None,
    binding: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any] | None:
    """Break the turn's last real request down into context-window segments.

    Returns ``None`` — never raises — when anything about the measurement goes
    wrong, so the caller simply omits the field.
    """
    try:
        return _build(
            blocks=blocks,
            request=request,
            model=model,
            context_window=context_window,
            max_tokens=max_tokens,
            loaded_deferred_names=loaded_deferred_names,
            deferred_tool_count=deferred_tool_count,
            counter=counter or _default_counter(),
            binding=binding,
            base_url=base_url,
        )
    except Exception:
        logger.warning("context budget measurement failed", exc_info=True)
        return None


def _build(
    *,
    blocks: Sequence[PromptBlock],
    request: LLMRequestSnapshot,
    model: str,
    context_window: Any,
    max_tokens: Any,
    loaded_deferred_names: Iterable[str],
    deferred_tool_count: int,
    counter: TokenCounter,
    binding: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    from deeptutor.services.session.model_history import SUMMARY_SNAPSHOT_NAME

    from .prompt_blocks import is_runtime_block

    snapshot_positions = {
        **runtime_snapshot_positions(request.messages),
        **request.runtime_snapshots,
    }
    snapshot_names = set(snapshot_positions.values())
    # Runtime blocks that shipped as tagged snapshot messages are measured
    # directly from those wire messages below (including updated/replayed and
    # retry-only snapshots), so exclude them from the leading system prompt.
    system_blocks = [
        block for block in blocks if not (is_runtime_block(block) and block.name in snapshot_names)
    ]
    system_block_totals = _prompt_block_tokens(system_blocks, counter)

    totals: dict[str, int] = {}
    _merge(totals, system_block_totals)
    _merge(
        totals,
        {"system_prompt": _render_overhead(request.messages, system_block_totals, counter)},
    )
    _merge(totals, _tool_schema_tokens(request.tool_schemas, set(loaded_deferred_names), counter))
    _merge(
        totals,
        _conversation_tokens(
            request.messages,
            snapshot_positions,
            counter,
            summary_snapshot_name=SUMMARY_SNAPSHOT_NAME,
        ),
    )

    # Rank once, then derive both the emitted segments and the total from it,
    # so ``used_tokens == sum(segments[].tokens)`` holds by construction rather
    # than by re-reading the dicts that were just built.
    ranked = [
        (key, tokens)
        for key, tokens in sorted(totals.items(), key=lambda item: (-item[1], item[0]))
        if tokens > 0
    ]
    segments: list[dict[str, Any]] = [{"key": key, "tokens": tokens} for key, tokens in ranked]
    used = sum(tokens for _, tokens in ranked)
    window = resolve_window_info(
        context_window=context_window,
        model=model,
        max_tokens=max_tokens,
        binding=binding,
        base_url=base_url,
    )
    return {
        "window": window.window,
        "window_estimated": window.estimated,
        "used_tokens": used,
        "free_tokens": max(0, window.window - used),
        "model": model,
        # Probed, not derived from ``counter``: the parameter exists so tests can
        # inject a deterministic stand-in, and production always takes the
        # default, so the probe and the counter in use are the same thing there.
        "counter": detect_counter_name(),
        "deferred_tool_count": max(0, int(deferred_tool_count)),
        "segments": segments,
    }


def _prompt_block_tokens(
    blocks: Sequence[PromptBlock],
    counter: TokenCounter,
) -> dict[str, int]:
    totals: dict[str, int] = {}
    for block in blocks:
        content = (block.content or "").strip()
        if not content:
            continue  # the assembler's join drops empty blocks too
        key = _BLOCK_SEGMENTS.get(block.name, _CAPABILITY_SEGMENT)
        # Measure the rendered form: the "## name" heading ships with the block.
        totals[key] = totals.get(key, 0) + counter(f"## {block.name}\n{content}")
    return totals


def _conversation_tokens(
    messages: Sequence[dict[str, Any]],
    snapshot_positions: dict[int, str],
    counter: TokenCounter,
    *,
    summary_snapshot_name: str,
) -> dict[str, int]:
    """Attribute non-system messages to their snapshot segment or ``messages``."""
    totals: dict[str, int] = {}
    for index, message in enumerate(messages):
        if index == 0 and message.get("role") == "system":
            continue
        snapshot_name = snapshot_positions.get(index)
        if not snapshot_name or snapshot_name == summary_snapshot_name:
            key = "messages"
        else:
            key = _BLOCK_SEGMENTS.get(snapshot_name, _CAPABILITY_SEGMENT)
        totals[key] = totals.get(key, 0) + _message_tokens(message, counter)
    return totals


def _render_overhead(
    messages: Sequence[dict[str, Any]],
    block_totals: dict[str, int],
    counter: TokenCounter,
) -> int:
    """Tokens the shipped system prompt carries beyond its blocks' own text.

    :meth:`ChatPromptAssembler.render` welds the blocks together with ``---``
    separators and appends the language directive, so the string that shipped
    is larger than the sum of its parts. Taking the difference against the
    message that actually went out keeps the readout tied to the request — a
    reimplementation of the joiner here would silently drift the next time its
    format changes.
    """
    if not messages:
        return 0
    head = messages[0]
    if head.get("role") != "system":
        return 0
    content = head.get("content")
    if not isinstance(content, str):
        return 0
    return max(0, counter(content) - sum(block_totals.values()))


def _tool_schema_tokens(
    schemas: Sequence[dict[str, Any]],
    loaded_deferred_names: set[str],
    counter: TokenCounter,
) -> dict[str, int]:
    """Split the sent schemas by origin: built-in registry vs deferred loader."""
    totals = {"system_tools": 0, "mcp_tools": 0}
    for schema in schemas:
        if not isinstance(schema, dict):
            continue
        key = "mcp_tools" if _schema_name(schema) in loaded_deferred_names else "system_tools"
        totals[key] += counter(_dumps(schema))
    return totals


def _message_tokens(message: dict[str, Any], counter: TokenCounter) -> int:
    total = 0
    content = message.get("content")
    if isinstance(content, str):
        total += counter(content)
    elif isinstance(content, list):
        from deeptutor.services.session.context_builder import IMAGE_CONTEXT_TOKEN_ESTIMATE

        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                total += counter(str(part.get("text") or ""))
            elif isinstance(part, dict) and part.get("type") in (
                "image_url",
                "input_image",
                "image",
            ):
                total += IMAGE_CONTEXT_TOKEN_ESTIMATE
    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list) and tool_calls:
        # Requested tool calls stay in-conversation for the rest of the turn,
        # so their arguments occupy the window just like message text.
        total += counter(_dumps(tool_calls))
    return total


def _schema_name(schema: dict[str, Any]) -> str:
    function = schema.get("function")
    if isinstance(function, dict):
        return str(function.get("name") or "")
    return str(schema.get("name") or "")


def _merge(totals: dict[str, int], more: dict[str, int]) -> None:
    for key, tokens in more.items():
        totals[key] = totals.get(key, 0) + tokens


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _default_counter() -> TokenCounter:
    # Imported lazily: ``context_builder`` pulls in the agent base classes, and
    # a module-level import from an agents module would close a cycle.
    from deeptutor.services.session.context_builder import count_tokens

    return count_tokens


__all__ = [
    "ContextWindowInfo",
    "LLMRequestSnapshot",
    "TokenCounter",
    "build_context_budget",
    "count_conversation_tokens",
    "detect_counter_name",
    "resolve_window_info",
    "runtime_snapshot_positions",
]
