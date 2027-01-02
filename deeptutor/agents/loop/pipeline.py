"""Turn assembly for the exploring-loop agent.

This is the loop's *host*: it owns everything :class:`~deeptutor.agents.loop.agent_loop.AgentLoop`
needs to run a turn — the LLM client, the round and token budgets, the tool
surface, the message list, tool dispatch and kwargs injection, the capability
hooks — and none of what makes a turn a *chat* turn.

What a specific loop owns is stated as three class attributes
(:attr:`~AgenticLoopPipeline.prompt_module`, :attr:`~AgenticLoopPipeline.prompt_agent`,
:attr:`~AgenticLoopPipeline.prompt_assembler_class`): which prompt pack to load
and how to assemble it into a system prompt. Chat is the default profile
because chat is what the base blocks describe; a loop with its own protocol —
mastery tutoring — subclasses and swaps the profile instead of adding a
correction block on top of chat's.

Tool composition is deliberately *not* one of those seams. A specialised loop
gets the same surface a chat turn would (the user's composer toggles, the same
auto-mount rules) plus its capability's own tools, so switching modes never
silently takes a tool away. A loop that wants a narrower surface overrides
:meth:`~AgenticLoopPipeline._compose_enabled_tools`.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from deeptutor.agents._shared.tool_composition import (
    ToolMountFlags,
    claude_mem_enabled,
    compose_enabled_tools,
    default_optional_tools,
    partner_can_record_questions,
    tools_gated_by,
    user_has_mastery_topics,
    user_has_notebooks,
    user_has_question_bank,
)
from deeptutor.agents._shared.tool_runtime import (
    bind_workspace_tool_runtime,
    drop_unconfigured_generation_tools,
)
from deeptutor.agents.loop.context_budget import LLMRequestSnapshot, build_context_budget
from deeptutor.agents.loop.prompt_blocks import (
    TOOL_MANIFEST_SNAPSHOT,
    LoopPromptAssembler,
    retracted_snapshot,
)
from deeptutor.agents.loop.request_plan import (
    CONTEXT_WINDOW_GUARD_RATIO as CONTEXT_WINDOW_GUARD_RATIO,
)
from deeptutor.agents.loop.request_plan import RequestPlan, plan_request
from deeptutor.capabilities import (
    LoopExtension,
    PromptBlock,
    active_loop_capabilities,
    any_exclusive_capability_active,
)
from deeptutor.capabilities.protocol import END_LOOP
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.core.tool_protocol import ToolLookup
from deeptutor.core.trace import (
    build_trace_metadata,
    derive_trace_metadata,
    merge_trace_metadata,
    new_call_id,
)
from deeptutor.knowledge.manifest import KbManifest, render_manifest_note
from deeptutor.runtime.agentic import (
    DispatchOutcome,
    LLMClientConfig,
    UsageTracker,
    build_completion_kwargs,
    can_use_native_tool_calling,
    dispatch_tool_calls,
)
from deeptutor.runtime.agentic.tool_dispatch import (
    MAX_PARALLEL_TOOL_CALLS,
    tool_error_message_factory,
)
from deeptutor.runtime.providers import ToolScope
from deeptutor.runtime.providers.view import ProviderToolView, build_tool_view
from deeptutor.runtime.registry.deferred_tools import DeferredToolLoader, proxy_call_refusal
from deeptutor.runtime.registry.tool_registry import get_tool_registry
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.config import get_chat_params
from deeptutor.services.config.loader import (
    MIN_CHAT_RESPONSE_TOKENS,
    resolve_chat_response_max_tokens,
)
from deeptutor.services.llm import (
    get_llm_config,
    get_token_limit_kwargs,  # noqa: F401  (re-exported for tests)
    prepare_multimodal_messages,
    supports_tools,  # noqa: F401  (re-exported for tests)
)
from deeptutor.services.llm.capabilities import catalog_capability_override
from deeptutor.services.prompt import get_prompt_manager, normalize_language
from deeptutor.services.prompt.lookup import prompt_text as _prompt_text
from deeptutor.tools.builtin import PARTNER_BUILTIN_TOOL_NAMES

if TYPE_CHECKING:
    from deeptutor.services.llm.failover import Candidate

logger = logging.getLogger(__name__)

# Chat memory tools a partner turn replaces with the partner_* variants.
_PARTNER_SUPPRESSED_TOOLS: tuple[str, ...] = ("read_memory", "write_memory")


class LocalDeferredTools(NamedTuple):
    """Built-in/capability tools a turn offers through ``load_tools``."""

    names: tuple[str, ...]
    #: Names of a mode the user opened; recorded as loaded for the session.
    eager: set[str]
    #: Usage rules returned by ``load_tools`` alongside a tool's schema.
    guides: dict[str, str]


LOOP_EXCLUDED_TOOLS: set[str] = set()
LOOP_OPTIONAL_TOOLS = default_optional_tools(excluded=LOOP_EXCLUDED_TOOLS)

KB_SEED_MAX_KBS = 3
KB_SEED_CHARS_PER_KB = 4000
# Exploring-loop budget: max LLM rounds in one turn's loop. A round without
# tool calls ends the loop early — that is the normal exit.
DEFAULT_MAX_ROUNDS = 8
# Provider image token accounting varies by model and resolution. Reserve a
# conservative amount for each image instead of treating source pixels as free.
IMAGE_TOKEN_GUARD_RESERVE = 4096
_DispatchOutcome = DispatchOutcome


def _accepts_keyword(func: Any, name: str) -> bool:
    """Whether ``func`` takes ``name`` as a keyword (directly or via ``**kwargs``).

    Lets the pipeline hand a capability hook an argument added later without
    breaking third-party hooks written against the older signature.
    """
    try:
        params = inspect.signature(func).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        param.name == name or param.kind is inspect.Parameter.VAR_KEYWORD for param in params
    )


def _read_int(cfg: Any, *, key: str, default: int) -> int:
    if isinstance(cfg, dict):
        value = cfg.get(key, default)
    else:
        value = default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalise_user_reply(raw: Any) -> tuple[str, list[dict[str, str]] | None]:
    if isinstance(raw, str):
        return raw, None
    if isinstance(raw, dict):
        text = str(raw.get("text") or "")
        answers_raw = raw.get("answers")
        if isinstance(answers_raw, list) and answers_raw:
            answers: list[dict[str, str]] = []
            for entry in answers_raw:
                if not isinstance(entry, dict):
                    continue
                qid = str(entry.get("questionId") or entry.get("id") or "").strip()
                if qid:
                    answers.append({"questionId": qid, "text": str(entry.get("text") or "")})
            return text, answers or None
        return text, None
    return str(raw or ""), None


def _format_user_reply_body(
    text: str,
    answers: list[dict[str, str]] | None,
    ask_user_payload: dict[str, Any],
    *,
    prompts: dict[str, Any] | None = None,
) -> str:
    prompt_map = prompts or {}
    empty = _prompt_text(prompt_map, ("empty", "empty_reply"), "(empty reply)")
    skipped = _prompt_text(prompt_map, ("empty", "skipped_reply"), "(skipped)")
    question_fallback = _prompt_text(prompt_map, ("empty", "question_fallback"), "(question)")
    user_answered = _prompt_text(prompt_map, ("empty", "user_answered"), "User answered:")
    if answers:
        prompts_by_id: dict[str, str] = {}
        for q in ask_user_payload.get("questions") or []:
            if isinstance(q, dict):
                qid = str(q.get("id") or "")
                prompts_by_id[qid] = str(q.get("prompt") or qid)
        lines = [user_answered]
        for entry in answers:
            qid = entry.get("questionId", "")
            prompt = prompts_by_id.get(qid) or qid or question_fallback
            value = (entry.get("text") or "").strip() or skipped
            lines.append(f"- {prompt}\n  -> {value}")
        return "\n".join(lines)
    flat = (text or "").strip() or empty
    return f"{user_answered} {flat}"


def _merge_prompt_packs(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Overlay *override* onto *base*, one nesting level at a time.

    Recursive because a pack's sections are dicts (``loop``, ``notices``): a
    loop that restates ``loop.system`` must not thereby drop ``loop.user`` and
    every notice its engine still emits.
    """
    merged = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _merge_prompt_packs(current, value)
        else:
            merged[key] = value
    return merged


def _format_ask_user_prompt(ask_user_payload: dict[str, Any]) -> str:
    """Render the ask_user payload as a prompt event-stream clients can show."""
    intro = str(ask_user_payload.get("intro") or "").strip()
    lines: list[str] = []
    for index, question in enumerate(ask_user_payload.get("questions") or [], 1):
        if not isinstance(question, dict):
            continue
        header = str(question.get("header") or "").strip()
        prompt = str(question.get("prompt") or "").strip()
        lines.append(f"{index}. {header + ': ' if header else ''}{prompt}")
    body = "\n".join(lines)
    if intro and body:
        return f"{intro}\n\n{body}"
    return body or intro or _flatten_ask_user_summary(ask_user_payload)


def _flatten_ask_user_summary(ask_user_payload: dict[str, Any]) -> str:
    questions = ask_user_payload.get("questions") or []
    if isinstance(questions, list) and questions:
        prompts = [str(q.get("prompt") or "") for q in questions if isinstance(q, dict)]
        prompts = [p for p in prompts if p]
        if prompts:
            return " | ".join(prompts)
    return str(ask_user_payload.get("question") or "")


class AgenticLoopPipeline:
    """Run one turn as a single exploring agent loop.

    Subclass to build a loop that is not chat: point the three profile
    attributes below at your own prompt pack and assembler. Everything else —
    the tool surface, dispatch, budgets, capability hooks — is inherited as-is.
    """

    #: Prompt pack this loop reads its copy from, resolved by the prompt
    #: manager as ``<module>/<agent>`` per language.
    prompt_module: str = "chat"
    prompt_agent: str = "agentic_chat"
    #: Optional pack loaded *underneath* the one above, key by key. Most of a
    #: pack is engine copy — tool-call labels, retry notices, the snip marker —
    #: which belongs to the loop machinery rather than to any one loop. A
    #: specialised pack states only what makes it that loop and inherits the
    #: rest from here, so a new notice added to the engine reaches every loop
    #: instead of silently falling back to an English default in all but one.
    prompt_base_module: str | None = None
    prompt_base_agent: str | None = None
    #: Assembler that turns the turn's fragments into the system prompt. The
    #: base one describes chat; a loop with its own protocol supplies its own
    #: (see :meth:`LoopPromptAssembler.foundation_blocks`).
    prompt_assembler_class: type[LoopPromptAssembler] = LoopPromptAssembler
    #: Namespace for the turn's on-disk scratch directory. Deliberately shared
    #: with chat across every loop: ``PathService.is_public_output_path`` keys
    #: the ``/files/outputs`` download route off it, so a per-loop namespace
    #: would make generated files unreachable rather than merely tidier.
    workspace_namespace: str = "chat"

    def __init__(
        self,
        language: str = "en",
        *,
        max_rounds: int | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        initial_tool_choice: str | None = None,
        event_source: str = "chat",
        event_stage: str = "responding",
        emit_result: bool = True,
    ) -> None:
        # Prompt resources fall back to English; the requested output language
        # must still reach the assembler's final language directive.
        self.language = normalize_language(language)
        self.llm_config = get_llm_config()
        self.binding = getattr(self.llm_config, "binding", None) or "openai"
        self.model = getattr(self.llm_config, "model", None)
        self.api_key = getattr(self.llm_config, "api_key", None)
        self.base_url = getattr(self.llm_config, "base_url", None)
        self.api_version = getattr(self.llm_config, "api_version", None)
        self.extra_headers = getattr(self.llm_config, "extra_headers", None) or {}
        self.reasoning_effort = getattr(self.llm_config, "reasoning_effort", None)
        # Process-wide registry. Stays the base for the whole turn; the
        # per-turn scoped view lives on ``_tool_view`` (see ``tool_lookup``).
        self.registry: ToolLookup = get_tool_registry()
        self._usage = UsageTracker(model=self.model)
        self._tool_view: ProviderToolView | None = None
        self._deferred_loader: DeferredToolLoader | None = None
        self._deferred_pool: list[Any] = []
        self._exec_enabled = False
        self._rag_kb_snapshot: tuple[list[str], list[str]] | None = None
        self._client_candidates: list[Candidate] | None = None
        self._kb_manifests: list[KbManifest] = []
        # A selected capability may require one specific tool on the first
        # internal loop round. Later rounds return to model-directed selection.
        self.initial_tool_choice = (initial_tool_choice or "").strip() or None
        # The blocks the turn's system prompt was rendered from, kept for the
        # context-budget breakdown (see ``measure_context_budget``).
        self._last_prompt_blocks: list[PromptBlock] = []
        # The loop engine is capability-neutral. Chat keeps these defaults;
        # capabilities such as visualize can reuse the exact loop while owning
        # their stream namespace and final result envelope.
        self.event_source = str(event_source or "chat")
        self.event_stage = str(event_stage or "responding")
        self.emit_result = bool(emit_result)
        self.last_result: dict[str, Any] | None = None

        try:
            chat_cfg = get_chat_params()
        except Exception as exc:
            logger.warning("Failed to load chat params, using defaults: %s", exc)
            chat_cfg = {}
        try:
            self._chat_temperature = float(chat_cfg.get("temperature", 0.2))
        except (TypeError, ValueError):
            self._chat_temperature = 0.2
        self._max_rounds = _read_int(chat_cfg, key="max_rounds", default=DEFAULT_MAX_ROUNDS)
        self._exploring_max_tokens = _read_int(
            chat_cfg.get("exploring"), key="max_tokens", default=1600
        )
        self._respond_max_tokens = resolve_chat_response_max_tokens(chat_cfg.get("responding"))
        # Per-capability overrides (e.g. deep solve forwards its own round
        # budget / temperature / answer-token cap, read from the solve
        # settings). Chat itself passes none and keeps the chat_cfg values.
        if max_rounds is not None:
            self._max_rounds = max(1, int(max_rounds))
        if temperature is not None:
            self._chat_temperature = float(temperature)
        if max_tokens is not None:
            self._respond_max_tokens = max(MIN_CHAT_RESPONSE_TOKENS, int(max_tokens))

        from .reasoning_recovery import ReasoningBudgetRecovery

        self.reasoning_budget_recovery = ReasoningBudgetRecovery.from_config(
            chat_cfg.get("reasoning_budget_recovery"), base_max_tokens=self.loop_max_tokens
        )

        self._prompts: dict[str, Any] = self._load_prompt_pack()
        self._prompt_assembler = self.prompt_assembler_class(
            prompts=self._prompts,
            language=self.language,
        )
        self._client_config = LLMClientConfig(
            binding=self.binding,
            model=self.model,
            api_key=self.api_key,
            base_url=self.base_url,
            api_version=self.api_version,
            extra_headers=self.extra_headers or None,
            reasoning_effort=self.reasoning_effort,
            wire_api=getattr(self.llm_config, "wire_api", None) or "auto",
            api_format=getattr(self.llm_config, "api_format", None) or "auto",
        )

    def _load_prompt_pack(self, *, language: str | None = None) -> dict[str, Any]:
        """This loop's copy, with :attr:`prompt_base_module` merged underneath."""
        pack = self._read_prompt_pack(self.prompt_module, self.prompt_agent, language=language)
        if not self.prompt_base_module or not self.prompt_base_agent:
            return pack
        base = self._read_prompt_pack(
            self.prompt_base_module, self.prompt_base_agent, language=language
        )
        return _merge_prompt_packs(base, pack)

    def _read_prompt_pack(
        self, module_name: str, agent_name: str, *, language: str | None = None
    ) -> dict[str, Any]:
        try:
            return (
                get_prompt_manager().load_prompts(
                    module_name=module_name,
                    agent_name=agent_name,
                    language=language or self.language,
                )
                or {}
            )
        except Exception as exc:
            logger.warning("Failed to load %s/%s prompts: %s", module_name, agent_name, exc)
            return {}

    @property
    def usage(self) -> UsageTracker:
        return self._usage

    @property
    def tool_lookup(self) -> ToolLookup:
        """Registry to use for this turn.

        The scoped view once ``_prepare_deferred_tools`` has resolved it —
        which is what refuses provider tools the caller is not authorised for
        at dispatch time — and the process registry before that.

        ``getattr`` because tests construct partially-initialised pipelines
        via ``__new__`` (the same reason the mount flags read that way).
        """
        view = getattr(self, "_tool_view", None)
        return view.registry if view is not None else self.registry

    @property
    def max_rounds(self) -> int:
        return max(1, self._max_rounds)

    def effective_max_rounds(self, context: UnifiedContext) -> int:
        """Round budget for this turn, lifted to satisfy any capability minimum.

        A capability that needs guaranteed loop headroom — the subagent
        capability, which must allow its full consult budget plus a finishing
        round — sets ``context.runtime.min_loop_rounds``; the loop honours
        the larger of that and the configured budget. A generic seam (like
        solve's ``solve_max_replans``) so the loop stays capability-agnostic.
        """
        try:
            floor = int(context.runtime.min_loop_rounds or 0)
        except (TypeError, ValueError):
            floor = 0
        return max(self.max_rounds, floor)

    @property
    def exploring_max_tokens(self) -> int:
        return max(128, self._exploring_max_tokens)

    @property
    def respond_max_tokens(self) -> int:
        return self._respond_max_tokens

    @property
    def loop_max_tokens(self) -> int:
        """Single per-round token budget for the merged loop.

        The loop has no separate exploring/respond split, so every round —
        including the round that writes the final answer — uses one budget.
        It must be large enough for a full answer; the responding budget is
        that ceiling (tool-only rounds rarely approach it).
        """
        return self.respond_max_tokens

    async def run(self, context: UnifiedContext, stream: StreamBus) -> dict[str, Any]:
        self._ui_prompts = self._load_prompt_pack(language=context.status_language)
        if context.runtime.workspace is None:
            from deeptutor.services.workspace import get_content_workspace_service

            context.runtime.workspace = get_content_workspace_service().create_runtime_context(
                capability=context.active_capability or self.workspace_namespace,
                session_id=context.session_id or "direct",
                turn_id=context.runtime.turn_id or self._workspace_key(context),
            )
        selected_kbs = self._selected_kbs(context)
        # Resolve membership once before composing tools, seeding, or building
        # the prompt. Resolving a mounted KB can wait on the model catalog lock.
        rag_kbs = (
            await asyncio.to_thread(self._classify_rag_kbs, selected_kbs) if selected_kbs else []
        )
        self._rag_kb_snapshot = (selected_kbs, rag_kbs)
        await self._prepare_deferred_tools(context)
        await self._prepare_kb_manifests(context)
        self._exec_enabled = await self._exec_allowed(context)
        enabled_tools = self._compose_enabled_tools(context)
        use_native_tools = self._use_native_tools(context, enabled_tools)
        tool_schemas = self._turn_tool_schemas(enabled_tools, context) if use_native_tools else None

        if (
            os.getenv("DEEPTUTOR_CHAT_ENGINE") == "typescript-native"
            and not self._native_compatibility_reason()
        ):
            from deeptutor.agents.loop.native_adapter import run_native_turn

            self.last_result = await run_native_turn(
                self, context, stream, enabled_tools if use_native_tools else [], tool_schemas or []
            )
            return self.last_result

        from deeptutor.agents.loop.agent_loop import AgentLoop
        from deeptutor.runtime.agentic.chain_client import resolve_chain_candidates

        # Catalog reads may wait for a settings writer. Client construction
        # itself stays on this loop so it can reuse the loop-local pool.
        self._client_candidates = await asyncio.to_thread(
            resolve_chain_candidates, self._client_config, self._current_user_id()
        )
        try:
            client = self._build_openai_client()
        finally:
            self._client_candidates = None
        loop = AgentLoop(
            pipeline=self,
            context=context,
            stream=stream,
            client=client,
            enabled_tools=enabled_tools if use_native_tools else [],
            tool_schemas=tool_schemas,
        )
        self.last_result = await loop.run()
        return self.last_result

    def _turn_tool_schemas(
        self, enabled_tools: list[str], context: UnifiedContext
    ) -> list[dict[str, Any]]:
        """This turn's ``tools[]``: composed schemas, then the session's loaded ones.

        The list is the first thing in the provider's cache key, so it is laid
        out in the previous turn's order: with unchanged toggles it is the same
        bytes, and anything new (a tool loaded last turn, a first favorite)
        lands at the end.
        """
        tool_schemas = self._build_llm_tool_schemas(enabled_tools, context)
        if self._tool_view is not None:
            if self._tool_view.loader is not None:
                # With ``call_tool`` mounted, loading a tool leaves ``tools[]``
                # as it is; see ``DeferredToolLoader.proxy``.
                self._tool_view.loader.proxy = "call_tool" in enabled_tools
            self._tool_view.attach(tool_schemas)
        if tool_schemas:
            # Reuse the last admitted order, including deferred tools loaded
            # during that turn. Removed/unauthorized tools stay removed.
            prior = (context.runtime.previous_model_turn or {}).get("tools") or []
            order = {item["function"]["name"]: i for i, item in enumerate(prior)}
            tool_schemas.sort(key=lambda item: order.get(item["function"]["name"], len(order)))
        return tool_schemas

    def _native_compatibility_reason(self) -> str:
        """Admit explicit recovery policies to the shared effects host."""
        if self.reasoning_budget_recovery.strategy != "prompt":
            return "configured reasoning-budget recovery policy"
        from deeptutor.runtime.ts_engine.config import compatibility_reason

        return compatibility_reason(self.llm_config)

    # ---- prompt assembly -------------------------------------------------

    def _build_system_prompt(
        self,
        enabled_tools: list[str],
        context: UnifiedContext,
        *,
        include_tool_manifest: bool = True,
    ) -> str:
        # Assemble once, then render: the context-budget breakdown is measured
        # from these very blocks, so a second ``blocks()`` call could drift from
        # the prompt actually sent.
        # Native schemas already describe every mounted tool; a text manifest
        # on top would only repeat them (and re-append on each tool change).
        native = include_tool_manifest and self._use_native_tools(context, enabled_tools)
        self._prompt_assembler.native_tool_schemas = native
        runtime_blocks = self._capability_runtime_blocks(context)
        if native and self._tool_schemas_rejected_last_turn(context):
            # The provider refused the schemas last turn and the loop fell back
            # to DSML with the text manifest. Keep that snapshot current instead
            # of retracting it now and appending it again on the next fallback.
            manifest_block = self._tool_manifest_block(enabled_tools)
            if manifest_block is not None:
                runtime_blocks.append(manifest_block)
        self._last_prompt_blocks = self._prompt_assembler.blocks(
            context=context,
            tool_manifest="" if native else self._tool_manifest(enabled_tools),
            kb_note=self._kb_system_note(context),
            deferred_tools_manifest=(
                self._deferred_tools_manifest() if include_tool_manifest else ""
            ),
            notebook_manifest=self._build_notebook_manifest(),
            workspace_note=self._workspace_system_note(context),
            capability_blocks=self._capability_system_blocks(context, enabled_tools),
            include_tool_manifest=include_tool_manifest,
            runtime_blocks=runtime_blocks,
        )
        stable_blocks, self._runtime_snapshots = self._prompt_assembler.split_for_replay(
            self._last_prompt_blocks
        )
        return self._prompt_assembler.render(
            stable_blocks,
            allow_user_override=not bool(context.metadata.get("reply_language_fixed")),
        )

    def _build_loop_messages(
        self,
        *,
        context: UnifiedContext,
        enabled_tools: list[str],
        kb_seed: str = "",
        include_tool_manifest: bool = True,
    ) -> list[dict[str, Any]]:
        """Build the turn's ONE conversation.

        The loop appends each round (assistant + ``role=tool`` results) to
        this list, so the system prompt stays byte-stable for the whole turn
        and the KB cache prefix is preserved. The KB seed rides inside the
        trailing user message, not the system prompt.
        """
        system_prompt = self._build_system_prompt(
            enabled_tools,
            context,
            include_tool_manifest=include_tool_manifest,
        )
        user_content = self._prompt_assembler.user_message(
            context=context,
            kb_seed=kb_seed,
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        history = context.runtime.model_history
        if history is not None:
            from copy import deepcopy

            messages.extend(deepcopy(history))
        for item in context.conversation_history if history is None else []:
            role = item.get("role")
            content = item.get("content")
            if role in {"user", "assistant"} and isinstance(content, (str, list)):
                message: dict[str, Any] = {"role": role, "content": content}
                if role == "assistant" and isinstance(item.get("_provider_response_state"), dict):
                    message["_provider_response_state"] = item["_provider_response_state"]
                messages.append(message)
            elif role == "system" and isinstance(content, str) and content.strip():
                # ContextBuilder emits the compressed-history summary as a
                # leading system message; deliver it right after the system
                # prompt so compacted turns stay visible to the model.
                header = _prompt_text(
                    self._prompts,
                    ("notices", "conversation_summary_header"),
                    "[Conversation summary]",
                )
                messages.append({"role": "system", "content": f"{header}\n{content}"})
        previous_snapshots = {
            item["_context_snapshot"]: item.get("content")
            for item in messages
            if isinstance(item.get("_context_snapshot"), str)
        }
        snapshots = dict(self._runtime_snapshots)
        # The rolling summary is a runtime fact like any other: it is rewritten
        # when compaction runs, so it must reach the model as a *trailing*
        # snapshot rather than a leading system message. Appended last, a
        # rewrite (and the compaction that causes it) only ever adds bytes after
        # everything the previous request already sent, keeping that request a
        # prompt-cache hit; the snapshot tag makes the unchanged case a no-op on
        # later turns instead of re-appending a fresh copy every turn.
        from deeptutor.services.session.model_history import (
            SUMMARY_SNAPSHOT_NAME,
            summary_snapshot,
        )

        metadata = context.metadata if isinstance(context.metadata, dict) else {}
        summary_row = summary_snapshot(str(metadata.get("conversation_summary") or ""))
        if summary_row is not None:
            snapshots[SUMMARY_SNAPSHOT_NAME] = summary_row["content"]
        for name in sorted(previous_snapshots.keys() - snapshots.keys()):
            snapshots[name] = retracted_snapshot(name)
        # Already-sent snapshots belong to the cache prefix; append their updates.
        self._model_turn_start = len(messages)
        for name, snapshot in snapshots.items():
            if previous_snapshots.get(name) != snapshot:
                messages.append({"role": "user", "content": snapshot, "_context_snapshot": name})
        messages.append({"role": "user", "content": user_content})
        return self._prepare_messages_with_attachments(messages, context)

    def _finish_exhausted_instruction(self) -> str:
        return self._prompt_assembler.finish_exhausted_instruction()

    def _settle_exhausted_instruction(self) -> str:
        return self._prompt_assembler.settle_exhausted_instruction()

    def _tool_manifest_block(self, enabled_tools: list[str]) -> PromptBlock | None:
        """The text tool list as the ``tools`` runtime block, for DSML fallback.

        Native requests leave it out (the schemas describe every tool). When a
        provider rejects the schemas, the retry has nothing else to show the
        model, so the agent loop puts this block back as a snapshot.
        """
        manifest = self._tool_manifest(enabled_tools).strip()
        return PromptBlock(TOOL_MANIFEST_SNAPSHOT, manifest) if manifest else None

    def _tool_manifest_snapshot(self, enabled_tools: list[str]) -> str:
        block = self._tool_manifest_block(enabled_tools)
        return self._prompt_assembler.snapshot(block) if block is not None else ""

    def _tool_schemas_rejected_last_turn(self, context: UnifiedContext) -> bool:
        """Whether the previous turn on this route fell back to text tool calls."""
        previous = context.runtime.previous_model_turn or {}
        from deeptutor.services.session.model_history import matches_model_route, model_route

        return bool(previous.get("tool_schemas_rejected")) and matches_model_route(
            previous.get("route"),
            model_route(self.llm_config, provider=self.binding, model=self.model),
        )

    def _tool_manifest(self, enabled_tools: list[str]) -> str:
        names = list(enabled_tools)
        loader = self._deferred_loader
        if loader is not None:
            # Tools reached through ``call_tool`` are not in ``tools[]``: listing
            # them here would invite a direct call, and loading one would grow
            # this manifest and append another copy of it to the history.
            proxied = loader.proxied_names if loader.proxy else set()
            for name in sorted(loader.loaded_names - proxied):
                if name not in names:
                    names.append(name)
        try:
            return self.tool_lookup.build_prompt_text(
                names,
                format="list_with_usage",
                language=self.language,
            )
        except TypeError:
            return self.tool_lookup.build_prompt_text(names)
        except Exception:
            logger.warning("failed to build tool prompt text", exc_info=True)
            return ""

    def _tool_result_snip_marker(self) -> str:
        return self._t(
            "notices.tool_result_snipped",
            default=(
                "[earlier tool result snipped to stay within context window; "
                "call the same tool again if the content is still needed]"
            ),
        )

    def _prepare_messages_with_attachments(
        self,
        messages: list[dict[str, Any]],
        context: UnifiedContext,
    ) -> list[dict[str, Any]]:
        return prepare_multimodal_messages(
            messages,
            context.attachments,
            binding=self.binding,
            model=self.model,
        ).messages

    # ---- deferred tools / tool composition ------------------------------

    @staticmethod
    def _is_partner_turn(context: UnifiedContext) -> bool:
        """Whether this turn runs under a partner's synthetic scope.

        A partner turn executes as a synthetic non-admin user but acts as the
        admin owner's extension. Authorization for these turns travels through
        context metadata (the owner-scoped ``mcp_tools_filter`` / exec gate),
        not the synthetic user's grant file — so callers must bypass real-user
        grant resolution and defer to that metadata whitelist instead.
        """
        return str((context.metadata or {}).get("source") or "") == "partner"

    async def _prepare_deferred_tools(self, context: UnifiedContext) -> None:
        """Resolve this turn's external-provider (MCP / CLI) tool surface.

        The policy — grant intersection, resource-derived grants, filtering,
        the progressive-disclosure loader, the manifest — lives in
        ``runtime.providers``. All the pipeline owns is translating the turn's
        context into a :class:`ToolScope`.
        """
        self._pageindex_providers: set[str] = set()
        self._pageindex_cloud_instructions = ""
        self._pageindex_oss_instructions = ""
        pageindex_tools: list[Any] = []
        try:
            for kb, bundle in await self._pageindex_sdk_tool_bundles(context):
                self._pageindex_providers.add(bundle.provider)
                if bundle.provider == "pageindex-oss":
                    self._pageindex_oss_instructions = bundle.instructions
                else:
                    self._pageindex_cloud_instructions = bundle.instructions
                pageindex_tools.extend(bundle.tools)
        except Exception:
            logger.warning("PageIndex SDK tool preparation failed", exc_info=True)
        try:
            view = await build_tool_view(
                base_registry=self.registry,
                scope=self._tool_scope(context),
                language=self.language,
                refusal_message=self._t(
                    "notices.tool_not_available",
                    default=(
                        "This tool is not available in this conversation. Only "
                        "the tools listed in the prompt can be called."
                    ),
                ),
                overlay_tools=pageindex_tools,
                preloaded_names=[tool.name for tool in pageindex_tools],
            )
        except Exception:
            # ``build_tool_view`` is contractually non-raising; this is defence
            # in depth because it is the turn's first await — a failure here
            # would kill the turn before a single stream event is emitted.
            logger.warning("deferred-tool preparation failed", exc_info=True)
            view = ProviderToolView.empty(self.registry)
        self._tool_view = view
        self._deferred_loader = view.loader
        # Kept as a plain list: the context-budget chip counts the provider
        # tools whose schemas never entered the window.
        self._deferred_pool = list(view.pool)
        self._mount_local_deferred_tools(context)

    # ---- locally deferred tools ------------------------------------------
    #
    # Built-in and capability tools that used to be mounted by a per-message
    # heuristic (research tools when a message says "论文", setup tools when it
    # says "switch the model", or on an unconfigured install's first message).
    # Mounting them per message made ``tools[]`` — the very start of the cached
    # prompt — differ between two turns of one conversation. They are listed in
    # the Extended Tools catalog instead and reach ``tools[]`` only through the
    # session's loaded set, which only grows.

    def _deferral_allowed(self, context: UnifiedContext) -> bool:
        """Whether optional tools can be offered through ``load_tools`` this turn."""
        if self._exclusive_capability_active(context):
            return False  # The capability owns the surface; no catalog is shown.
        allowed = context.allowed_builtin_tools
        if allowed is not None and "load_tools" not in allowed:
            return False  # A restricted caller keeps eager access instead.
        lookup_get = getattr(self.tool_lookup, "get", None)
        return callable(lookup_get) and lookup_get("load_tools") is not None

    def _local_deferred_tools(self, context: UnifiedContext) -> LocalDeferredTools:
        """Which built-in/capability tools this turn offers through ``load_tools``.

        ``eager`` names belong to a capability that is active this turn (an
        explicitly opened setup mode): they are recorded as loaded for the
        session rather than mounted, so they arrive in the same place and stay
        after the mode is left.
        """
        names: list[str] = []
        eager: set[str] = set()
        guides: dict[str, str] = {}
        builtin_whitelist = context.allowed_builtin_tools
        from deeptutor.modules.catalog import module_enabled

        if module_enabled("research"):
            from deeptutor.tools.research_tools import SCIENTIFIC_TOOL_NAMES, scientific_context

            # The message is deliberately not consulted: a regex hit only earns
            # a hint in the user message (``_turn_disclosure_notes``). Deep
            # research and the ``paper_search`` toggle are the user's own mode
            # switches, so there the tools are mounted outright — and leave
            # with the toggle — exactly like any other toggled tool.
            if not scientific_context("", context.active_capability, context.enabled_tools or []):
                names.extend(
                    name
                    for name in SCIENTIFIC_TOOL_NAMES
                    if builtin_whitelist is None or name in builtin_whitelist
                )
        from deeptutor.capabilities import all_loop_capabilities

        for cap in all_loop_capabilities(context):
            cap_names = [str(name) for name in getattr(cap, "deferred_tools", ()) or ()]
            if not cap_names:
                continue
            offers = getattr(cap, "defers_tools", None)
            if callable(offers) and not offers(context):
                continue  # e.g. setup on a partner turn, where every write is refused
            names.extend(cap_names)
            if cap.is_active(context):
                eager.update(cap_names)
            guide_hook = getattr(cap, "deferred_tool_guide", None)
            if callable(guide_hook):
                try:
                    guide = guide_hook(language=self.language, prompts=self._prompts)
                except Exception:
                    logger.warning("deferred tool guide failed for %s", cap.name, exc_info=True)
                    guide = ""
                if guide:
                    for name in cap_names:
                        guides[name] = guide
        return LocalDeferredTools(names=tuple(dict.fromkeys(names)), eager=eager, guides=guides)

    def _mount_local_deferred_tools(self, context: UnifiedContext) -> None:
        """Add this turn's locally deferred tools to the provider tool view."""
        from deeptutor.capabilities.disclosure import set_deferral_available

        self._local_deferred_names: set[str] = set()
        self._eager_guides: list[str] = []
        available = self._deferral_allowed(context)
        # ``is_active`` has already been asked by now — ``_tool_scope`` and
        # ``_deferral_allowed`` both check for an exclusive capability — so an
        # unset flag briefly reads as "no deferral" there. That is harmless: a
        # capability that reads this flag is additive, never exclusive, and
        # the flag is recorded before anything that shapes the turn asks again
        # (``_local_deferred_tools`` below, the composed tool list, the system
        # prompt, the turn notes). It cannot be set earlier because deciding it
        # needs the exclusive check.
        set_deferral_available(context, available)
        if not available:
            return
        local = self._local_deferred_tools(context)
        view = self._tool_view
        tools = [view.registry.get(name) for name in local.names]
        tools = [tool for tool in tools if tool is not None]
        if not tools:
            return
        from deeptutor.runtime.registry.deferred_tools import (
            DeferredToolLoader,
            render_deferred_tools_manifest,
        )
        from deeptutor.services.mcp import (
            load_loaded_tools,
            load_proxied_tools,
            record_loaded_tools,
        )

        local_names = {tool.name for tool in tools}
        self._local_deferred_names = local_names
        pool = (*view.pool, *tools)
        persisted = load_loaded_tools(context.session_id)
        loaded = persisted | (view.loader.loaded_names if view.loader else set())
        eager = local.eager & local_names
        recorded_proxied = load_proxied_tools(context.session_id)
        # An opened mode's tools are native: they join ``tools[]`` and are
        # called directly, even if an earlier ``load_tools`` had made them
        # reachable only through ``call_tool``. Otherwise the mode's turns
        # would have them neither in ``tools[]`` nor in a note saying how to
        # reach them.
        promoted = eager & recorded_proxied
        proxied = recorded_proxied - eager
        # Rules for tools that reach ``tools[]`` without a ``load_tools`` call
        # (an opened mode): delivered in this turn's user message.
        self._eager_guides = list(
            dict.fromkeys(
                local.guides[name]
                for name in sorted((eager - loaded) | promoted)
                if name in local.guides
            )
        )
        if not eager <= loaded or promoted:
            loaded |= eager
            # Persist now: an eagerly-opened mode's tools stay in this
            # conversation's ``tools[]`` after the mode is left.
            record_loaded_tools(context.session_id, persisted | eager, proxied=proxied)
        loader = DeferredToolLoader(
            registry=view.registry,
            session_id=context.session_id,
            loaded=loaded,
            allowed={tool.name for tool in pool},
            capability_names=local_names,
            guides={name: text for name, text in local.guides.items() if name in local_names},
            proxied=proxied,
        )
        self._tool_view = ProviderToolView(
            registry=view.registry,
            loader=loader,
            pool=pool,
            # One catalog for provider and local tools alike: rendering the
            # whole pool keeps the snapshot a function of the pool, not of how
            # it was assembled.
            manifest=render_deferred_tools_manifest(list(pool), language=self.language),
        )
        self._deferred_loader = loader
        self._deferred_pool = list(pool)

    def _tool_scope(self, context: UnifiedContext) -> ToolScope:
        """Per-turn policy inputs for the provider layer."""
        from deeptutor.services.workspace.resources import current_resources

        selected_mcp = current_resources().mcp
        raw_filter = context.metadata.get("mcp_tools_filter")
        return ToolScope(
            owner_id=self._current_owner_id(),
            workspace_mcp=frozenset(selected_mcp) if selected_mcp is not None else None,
            is_partner=self._is_partner_turn(context),
            session_id=context.session_id,
            caller_whitelist=(
                frozenset(str(name) for name in raw_filter)
                if isinstance(raw_filter, list)
                else None
            ),
            exclusive_capability=self._exclusive_capability_active(context),
        )

    async def _pageindex_sdk_tool_bundles(self, context: UnifiedContext):
        if not self._selected_kbs(context):
            return []
        from deeptutor.multi_user.knowledge_access import resolve_kb
        from deeptutor.services.rag.factory import PAGEINDEX_OSS_PROVIDER, PAGEINDEX_PROVIDER
        from deeptutor.services.rag.pipelines.pageindex.tools import build_sdk_tool_bundle
        from deeptutor.services.rag.provider_binding import resolve_bound_provider

        def resolve_provider(kb: str) -> tuple[str, str, str]:
            resource = resolve_kb(kb, require_write=False)
            base_dir = str(resource.base_dir)
            return resource.name, base_dir, resolve_bound_provider(base_dir, resource.name)

        bundles = []
        seen_providers: set[str] = set()
        for kb in self._selected_kbs(context):
            name, base_dir, provider = await asyncio.to_thread(resolve_provider, kb)
            if provider not in {PAGEINDEX_PROVIDER, PAGEINDEX_OSS_PROVIDER}:
                continue
            # Cloud tools are account-wide and OSS selection already permits at
            # most one local library, so one SDK bundle per provider is enough.
            if provider in seen_providers:
                continue
            bundles.append(
                (
                    kb,
                    await build_sdk_tool_bundle(
                        name,
                        base_dir,
                        provider=provider,
                    ),
                )
            )
            seen_providers.add(provider)
        return bundles

    def _deferred_tools_manifest(self) -> str:
        view = getattr(self, "_tool_view", None)
        return view.manifest if view is not None else ""

    async def _exec_allowed(self, context: UnifiedContext) -> bool:
        try:
            from deeptutor.services.sandbox import IsolationLevel, get_sandbox_service

            # A partner turn runs as a synthetic non-admin user but IS the admin
            # owner's extension (partners are anchored to the admin workspace), so
            # exec follows the owner's authority — not the partner's "user" role.
            # The owner still gates exec per-partner via the builtin-tool whitelist.
            is_partner = self._is_partner_turn(context)

            level = await get_sandbox_service().isolation_level()
            if level is IsolationLevel.SYSTEM:
                # Admin can switch exec off per user (grant v2). ``None``
                # follows the policy: SYSTEM isolation serves everyone.
                from deeptutor.multi_user.tool_access import exec_override

                return exec_override() is not False
            if level is IsolationLevel.APPLICATION:
                if is_partner:
                    return True
                try:
                    from deeptutor.multi_user.context import get_current_user

                    return bool(get_current_user().is_admin)
                except Exception:
                    # Single-user local runtime: APPLICATION isolation is the
                    # same explicit opt-in posture TutorBot uses for local dev.
                    return True
            return False
        except Exception:
            logger.warning("exec policy gate failed; disabling exec", exc_info=True)
            return False

    def _compose_enabled_tools(self, context: UnifiedContext) -> list[str]:
        is_partner = self._is_partner_turn(context)
        from deeptutor.modules.catalog import module_enabled

        local_deferred = getattr(self, "_local_deferred_names", set())
        # Tools gated on the user's *data* (a first favorite, a first saved
        # question, a first mastery topic) stay mounted for the rest of the
        # conversation once they appeared: the data showing up mid-session must
        # not rewrite the cached tool list, and it never disappears again in a
        # way the model must be shielded from. The same holds for gates read
        # off a single turn (the message text, the attached KBs, the referenced
        # book page): ``tools[]`` heads the provider's cache key, so a tool
        # dropped because one message lacked the signal re-bills the whole
        # history on that turn and on the one that brings it back.
        sticky = self._previously_mounted_tools(context)
        scientific = False
        if module_enabled("research"):
            from deeptutor.tools.research_tools import SCIENTIFIC_TOOL_NAMES, scientific_context

            # Deferred research tools reach ``tools[]`` through the session's
            # loaded set only; the message regex no longer mounts them. Where
            # nothing can be deferred (a whitelist without ``load_tools``), the
            # regex still opens the gate, and it stays open for the session.
            scientific = not set(SCIENTIFIC_TOOL_NAMES) <= local_deferred and (
                bool(sticky & tools_gated_by("has_scientific_research"))
                or scientific_context(
                    context.user_message, context.active_capability, context.enabled_tools or []
                )
            )
        # A KB detached mid-conversation keeps rag & co. mounted; dispatch then
        # refuses any knowledge base the turn no longer carries (see
        # ``_augment_tool_kwargs``), so this is never a way back into it. An
        # exclusive capability replaces the surface anyway and keeps its own
        # KB rule (#650).
        rag_kbs = self._coexisting_rag_kbs(context)
        self._kb_tools_sticky_only = (
            not rag_kbs
            and bool(sticky & tools_gated_by("has_kb"))
            and not self._exclusive_capability_active(context)
        )

        from deeptutor.multi_user.learning_access import current_learning_policy
        from deeptutor.services.skill.attachment import may_hold_skill

        def has_book_authoring():
            from deeptutor.modules.catalog import module_enabled

            if not module_enabled("books"):
                return False
            # The tool refuses by itself when no single page is attached
            # (``ProposeBookEditTool.execute``), so it may outlive the turn
            # that referenced the page.
            if "propose_book_edit" in sticky:
                return True
            if not context.metadata.get("book_references"):
                return False
            from deeptutor.book.authoring_tool import authoring_scope

            return bool(authoring_scope(context))

        composed = compose_enabled_tools(
            registry=self.tool_lookup,
            requested_tools=context.enabled_tools,
            optional_whitelist=LOOP_OPTIONAL_TOOLS,
            mount_flags=ToolMountFlags(
                has_scientific_research=scientific,
                # PageIndex KBs are read via the preloaded MCP tools, not rag —
                # a conversation with only PageIndex KBs doesn't mount rag at all.
                # Excludes KBs owned by an exclusive capability (an Obsidian vault
                # is read via its own tools, never rag) so a pure-vault turn still
                # doesn't mount rag, while co-selected LlamaIndex KBs do (#650).
                has_kb=bool(rag_kbs) or self._kb_tools_sticky_only,
                # read_source is owned by the explore_context pre-pass (it runs
                # the investigation over attached sources), not the answer loop.
                # Keep it off the answer surface even when sources are present.
                has_sources=False,
                has_book_authoring=has_book_authoring(),
                has_calendar_plan=bool(context.session_id)
                and callable(context.runtime.wait_for_user_reply)
                and module_enabled("calendar"),
                # A partner keeps its own skills, chosen in its settings, and a
                # learning account cannot manage skills at all.
                has_skill_attachment=not is_partner
                and (
                    "propose_skill_install" in sticky
                    or any(may_hold_skill(item.filename) for item in context.attachments)
                )
                and current_learning_policy() is None,
                # ``read_memory`` (80 tokens) is mounted whenever memory is
                # on, even before there is anything to read: an empty read is a
                # valid answer, and gating it on content meant the first
                # ``write_memory`` of a conversation changed ``tools[]``.
                has_memory=module_enabled("memory"),
                has_claude_mem=module_enabled("memory") and claude_mem_enabled(),
                has_notebooks="list_favorites" in sticky or user_has_notebooks(),
                # A partner turn mounts the bank even when it is still empty:
                # the tool's record action must be available to file the FIRST
                # wrong question the learner owns up to (#1244). Product chat
                # keeps the entries-exist gate.
                has_question_bank="question_bank" in sticky
                or user_has_question_bank()
                or partner_can_record_questions(),
                has_skills="read_skill" in sticky
                or bool(context.skills_manifest or context.active_skills_context),
                has_deferred_tools=getattr(self, "_deferred_loader", None) is not None,
                # Only built-in/capability tools are proxied; a loader serving
                # provider tools alone has nothing for ``call_tool`` to reach.
                has_proxyable_tools=bool(
                    getattr(getattr(self, "_deferred_loader", None), "proxyable", False)
                ),
                has_exec=getattr(self, "_exec_enabled", False),
                # Reaching a mastery topic is a chat-wide affordance, not part
                # of any capability: the learner names what they are studying
                # and gets a card that opens the real study screen. Only the
                # atlas listing is withheld from a mastery turn, which reads
                # its own through ``mastery_paths``.
                # A mastery turn mounts navigation from the start: its first
                # turn usually creates the topic, and mounting it only then
                # grew tools[] on the second turn (one full cache miss).
                has_mastery_nav="mastery_sessions" in sticky
                or bool(context.metadata.get("mastery_mode"))
                or self._mastery_nav_available(context),
                has_mastery_topics=(
                    ("mastery_topics" in sticky or self._mastery_nav_available(context))
                    and not context.metadata.get("mastery_mode")
                ),
            ),
            capability_owned=self._capability_owned_tools(context),
            exclusive=self._exclusive_capability_active(context),
            coexisting=self._capability_coexisting_tools(context),
            builtin_whitelist=(
                set(context.allowed_builtin_tools)
                if context.allowed_builtin_tools is not None
                else None
            ),
            # Partners get the partner_* memory/history tools force-mounted and
            # chat's read_memory/write_memory suppressed — the split-memory model
            # (own workspace writable, owner's memory read-only) lives in those
            # tools, not in chat's.
            forced=PARTNER_BUILTIN_TOOL_NAMES if is_partner else (),
            suppressed=_PARTNER_SUPPRESSED_TOOLS if is_partner else (),
        )
        composed = drop_unconfigured_generation_tools(composed)
        if self._typescript_engine_requested():
            # The TypeScript engine dispatches calls itself and does not
            # forward ``call_tool``; it keeps loading schemas into ``tools[]``.
            composed = [name for name in composed if name != "call_tool"]
        lookup_get = getattr(self.tool_lookup, "get", None)
        if callable(lookup_get) and lookup_get("workspace_export") is not None:
            composed.append("workspace_export")
        # Locally deferred tools arrive through the loader (``attach``), never
        # through the composed list — even when this turn would have mounted
        # them — so their position and bytes never depend on the message.
        return [name for name in dict.fromkeys(composed) if name not in local_deferred]

    @staticmethod
    def _typescript_engine_requested() -> bool:
        return os.getenv("DEEPTUTOR_CHAT_ENGINE") == "typescript-native"

    def _resolve_proxied_tool_calls(
        self, tool_calls: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], set[str]]:
        """Point each forwardable ``call_tool`` call at the tool it names.

        Returns the calls to dispatch and the ids of the rewritten ones. The
        assistant message keeps the model's own ``call_tool`` call — only
        dispatch sees the real name, so the tool runs with its own argument
        checks, injected kwargs, policies and trace. A call that cannot be
        forwarded is left alone and reaches ``CallToolTool``, which reports
        the reason :func:`proxy_call_refusal` gives here.
        """
        loader = getattr(self, "_deferred_loader", None)
        if loader is None or not any(call.get("name") == "call_tool" for call in tool_calls):
            return tool_calls, set()
        resolved: list[dict[str, Any]] = []
        renamed: set[str] = set()
        for call in tool_calls:
            if call.get("name") != "call_tool":
                resolved.append(call)
                continue
            raw = call.get("arguments") or "{}"
            try:
                outer = json.loads(raw) if isinstance(raw, str) else raw
            except (TypeError, ValueError):
                outer = None
            outer = outer if isinstance(outer, dict) else {}
            refusal, inner = proxy_call_refusal(loader, outer.get("name"), outer.get("arguments"))
            if refusal is not None or inner is None:
                resolved.append(call)
                continue
            target = str(outer.get("name") or "").strip()
            resolved.append(
                {**call, "name": target, "arguments": json.dumps(inner, ensure_ascii=False)}
            )
            call_id = str(call.get("id") or "")
            if call_id:
                # An id-less result cannot be matched back to the call; an
                # empty id here would rename every id-less tool message.
                renamed.add(call_id)
        return resolved, renamed

    @staticmethod
    def _previously_mounted_tools(context: UnifiedContext) -> set[str]:
        """Tool names the previous model turn of this conversation was offered."""
        prior = (context.runtime.previous_model_turn or {}).get("tools") or []
        names: set[str] = set()
        for item in prior:
            function = item.get("function") if isinstance(item, dict) else None
            if isinstance(function, dict) and function.get("name"):
                names.add(str(function["name"]))
        return names

    def _mastery_nav_available(self, context: UnifiedContext) -> bool:
        """Whether this turn should be able to point at a mastery topic.

        Resolved once per turn and cached on the context: the gate opens a
        SQLite connection, and the two flags derived from it are read
        independently.
        """
        cached = context.metadata.get("_mastery_nav_available")
        if isinstance(cached, bool):
            return cached
        available = user_has_mastery_topics()
        context.metadata["_mastery_nav_available"] = available
        return available

    def _active_loop_capabilities(self, context: UnifiedContext) -> tuple[LoopExtension, ...]:
        return active_loop_capabilities(context)

    @staticmethod
    def _exclusive_capability_active(context: UnifiedContext) -> bool:
        """True when a knowledge capability owns the turn (replaces the surface).

        The capability's own tools replace chat's built-ins. rag scaffolding
        (mount / KB seed / kb note) is still provided for any co-selected KBs the
        capability does NOT own — see ``_coexisting_rag_kbs`` (issue #650).
        """
        return any_exclusive_capability_active(context)

    def _capability_owned_tools(self, context: UnifiedContext) -> tuple[str, ...]:
        """The active capabilities' own tools — added on top of chat's full surface."""
        names: list[str] = []
        for cap in self._active_loop_capabilities(context):
            names.extend(cap.owned_tools)
        return tuple(names)

    def _capability_coexisting_tools(self, context: UnifiedContext) -> tuple[str, ...]:
        """Built-ins the active exclusive capability declares as coexisting.

        Honoured only in the exclusive branch of
        :func:`~deeptutor.agents._shared.tool_composition.compose_enabled_tools`
        (issue #2612): each name still passes its usual gate there, so a
        declaration never forces anything on.
        """
        names: list[str] = []
        for cap in self._active_loop_capabilities(context):
            names.extend(getattr(cap, "coexisting_tools", ()) or ())
        return tuple(names)

    def _capability_rebinding_tools(self, context: UnifiedContext) -> frozenset[str]:
        """Tools that repoint the rest of the round at a different target.

        Optional, like ``pre_loop``: a capability declares the tools whose
        effect the round's other calls must see (``mastery_switch`` moves the
        turn onto another path), and the dispatcher runs them first and
        re-binds the rest against the result.
        """
        names: list[str] = []
        for cap in self._active_loop_capabilities(context):
            names.extend(getattr(cap, "rebinding_tools", ()) or ())
        return frozenset(names)

    def _capability_system_blocks(
        self,
        context: UnifiedContext,
        enabled_tools: list[str] | None = None,
    ):
        blocks = []
        for cap in self._active_loop_capabilities(context):
            block = cap.system_block(
                context,
                language=self.language,
                prompts=self._prompts,
            )
            if block is not None:
                blocks.append(block)
            # An exclusive capability that keeps coexisting built-ins mounted
            # (e.g. the web pair, #2612) must also say so in its own prompt —
            # otherwise the model reads the exclusive playbook as "no web this
            # turn" and disclaims tools that are actually mounted. The mention
            # is filtered through the composed list, so a tool whose gate
            # closed (web_search toggled off) is never advertised.
            coexisting_block = getattr(cap, "coexisting_tools_block", None)
            if not callable(coexisting_block):
                continue
            extra_block = coexisting_block(
                context,
                language=self.language,
                mounted_tools=enabled_tools or [],
            )
            if extra_block is not None:
                blocks.append(extra_block)
        return blocks

    def _capability_runtime_blocks(self, context: UnifiedContext) -> list[PromptBlock]:
        """Per-capability facts that change within a session.

        Collected from the optional ``runtime_snapshot`` hook and marked
        ``runtime`` so :meth:`LoopPromptAssembler.split_for_replay` replays
        them as append-only snapshots instead of rewriting the system prompt.
        """
        from dataclasses import replace

        blocks: list[PromptBlock] = []
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "runtime_snapshot", None)
            if not callable(hook):
                continue
            block = hook(context, language=self.language, prompts=self._prompts)
            if block is not None and block.content.strip():
                blocks.append(replace(block, runtime=True))
        return blocks

    def _capability_pre_loop_seed(self, context: UnifiedContext) -> str:
        seeds = [
            seed.strip()
            for cap in self._active_loop_capabilities(context)
            if (seed := cap.pre_loop_seed(context))
        ]
        seeds.extend(self._turn_disclosure_notes(context))
        return "\n\n".join(seed for seed in seeds if seed)

    def _turn_disclosure_notes(self, context: UnifiedContext) -> list[str]:
        """Per-message pointers at deferred tools, for the end of the user message.

        This is where a message heuristic ends up: it costs a sentence in the
        newest message instead of rewriting ``tools[]`` and the system prompt.
        """
        local_deferred = getattr(self, "_local_deferred_names", set())
        if not local_deferred:
            return []
        loader = self._deferred_loader
        loaded = loader.loaded_names if loader is not None else set()
        notes: list[str] = list(getattr(self, "_eager_guides", []))
        from deeptutor.modules.catalog import module_enabled

        # The research module may not be installed (a minimal install ships
        # without ``deeptutor.tools.research_tools``); then there is nothing to
        # point at, and the setup tools alone must not pull it in.
        if module_enabled("research"):
            from deeptutor.tools.research_tools import SCIENTIFIC_TOOL_NAMES, scientific_context

            research = [n for n in SCIENTIFIC_TOOL_NAMES if n in local_deferred and n not in loaded]
            if research and scientific_context(context.user_message):
                notes.append(
                    self._t("notices.research_tools_hint").format(
                        tools=", ".join(f"`{name}`" for name in research)
                    )
                )
        from deeptutor.capabilities import all_loop_capabilities

        guides = loader.guides if loader is not None else {}
        for cap in all_loop_capabilities(context):
            hook = getattr(cap, "turn_note", None)
            if not callable(hook):
                continue
            kwargs: dict[str, Any] = {"language": self.language, "prompts": self._prompts}
            if _accepts_keyword(hook, "loaded_tools"):
                kwargs["loaded_tools"] = frozenset(loaded)
            try:
                note = hook(context, **kwargs)
            except Exception:
                logger.warning("turn note failed for capability %s", cap.name, exc_info=True)
                continue
            if not note:
                continue
            # A capability that speaks up on this turn and whose tools are
            # already loaded gets its rules repeated next to its note: the
            # ``load_tools`` result (or opening turn) that delivered them may
            # have been trimmed from the history while the tools stayed in
            # ``tools[]``.
            cap_loaded = [
                name
                for name in getattr(cap, "deferred_tools", ()) or ()
                if name in loaded and name in local_deferred and name in guides
            ]
            for guide in dict.fromkeys(guides[name] for name in cap_loaded):
                if guide not in notes:
                    notes.append(guide)
            # Repeated rules are no use if the tools cannot be reached: proxied
            # ones are not in ``tools[]``, and the ``load_tools`` result with
            # their definitions may be gone too.
            proxied = sorted(
                name
                for name in getattr(cap, "deferred_tools", ()) or ()
                if loader is not None and loader.proxy and name in loader.proxied_names
            )
            if proxied:
                hint = self._t("notices.proxied_tools_hint").format(
                    tools=", ".join(f"`{name}`" for name in proxied)
                )
                if hint and hint not in notes:
                    notes.append(hint)
            notes.append(note.strip())
        return [note for note in notes if note]

    def _capability_skips_kb_seed(self, context: UnifiedContext) -> bool:
        """Let an active capability say this turn's message is not a query.

        The KB seed searches the raw user message. That is right for a
        question, and wrong for a quiz pick like "A": the search has no
        context and short-query backends reject it (#1624). The KBs stay
        mounted, so the model can still retrieve with a real query.
        """
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "skip_kb_seed", None)
            if not callable(hook):
                continue
            try:
                if hook(context):
                    return True
            except Exception:
                logger.warning(
                    "kb seed hook failed for capability %s",
                    getattr(cap, "name", "?"),
                    exc_info=True,
                )
        return False

    def _capability_settlement_recovery(
        self,
        context: UnifiedContext,
    ) -> tuple[str, tuple[str, ...]] | None:
        """Ask for a receipt-backed, restricted final tool action after settlement."""
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "settlement_recovery", None)
            if not callable(hook):
                continue
            try:
                recovery = hook(context)
            except Exception:
                logger.warning("Settlement recovery failed for %s", cap.name, exc_info=True)
                continue
            if recovery is not None:
                return recovery
        return None

    def _capability_finish_instruction(self, context: UnifiedContext, final_text: str) -> str:
        """Let an active capability reject a narrow tool-less finish once.

        This is a protocol guard, not a content generator: capabilities return
        a short instruction only when their own state proves that required tool
        work remains. A guard failure must not sink the learner's answer.
        """
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "finish_instruction", None)
            if not callable(hook):
                continue
            try:
                instruction = hook(context, final_text)
            except Exception:
                logger.warning(
                    "finish guard failed for capability %s",
                    getattr(cap, "name", "?"),
                    exc_info=True,
                )
                continue
            content = str(instruction or "").strip()
            if content:
                return content
        return ""

    def _capability_tool_round_output_policy(
        self,
        context: UnifiedContext,
        final_text: str,
        tool_names: tuple[str, ...],
    ) -> str:
        """Let a finish-guard capability classify a tool round's prose."""
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "tool_round_output_policy", None)
            if not callable(hook):
                continue
            try:
                policy = str(hook(context, final_text, tool_names) or "").strip()
            except Exception:
                logger.warning(
                    "tool-round policy failed for capability %s",
                    getattr(cap, "name", "?"),
                    exc_info=True,
                )
                continue
            if policy in {"publish", "discard"}:
                return policy
        return ""

    def _capability_final_text_override(
        self,
        context: UnifiedContext,
        final_text: str,
    ) -> str | None:
        """Return a capability-owned canonical answer after private protocol work."""
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "final_text_override", None)
            if not callable(hook):
                continue
            try:
                override = hook(context, final_text)
            except Exception:
                logger.warning(
                    "final-text override failed for capability %s",
                    getattr(cap, "name", "?"),
                    exc_info=True,
                )
                continue
            if override is not None:
                return str(override).strip()
        return None

    def _has_capability_finish_guard(self, context: UnifiedContext) -> bool:
        """Whether a capability may need to inspect a tool-less finish first."""
        return any(
            callable(getattr(cap, "finish_instruction", None))
            for cap in self._active_loop_capabilities(context)
        )

    def _capability_buffers_visible_output(self, context: UnifiedContext) -> bool:
        """Whether an active capability must see a round before the user does.

        Buffering a round costs the turn its streaming: nothing reaches the
        reader until the round is complete and its protocol has ruled. That is
        the right trade only for a capability whose rounds are *protocol
        artefacts* — a visualization payload, a private invoke/no-invoke
        decision — where the prose either never belongs to the reader or is
        republished verbatim by ``final_text_override`` and would otherwise
        appear twice.

        Ordinary tutoring and authoring prose streams immediately. Finish
        checks may request more tool work, but cannot withdraw public text.

        Declared explicitly rather than inferred, because the two groups are
        indistinguishable from their hooks: both define ``finish_instruction``.
        """
        return any(
            bool(getattr(cap, "buffers_visible_output", False))
            for cap in self._active_loop_capabilities(context)
        )

    async def _capability_pre_loop_briefings(
        self,
        context: UnifiedContext,
        stream: StreamBus,
    ) -> str:
        """Run each active capability's optional async ``pre_loop`` hook and
        join their returned blocks into one seed fragment.

        The hook is optional (read via ``getattr`` so plain capabilities are
        unaffected) and runs once before the answer loop's first LLM call —
        see the ``pre_loop`` note on :class:`LoopExtension`. Failures are
        swallowed: a pre-pass is best-effort grounding and must never sink the
        turn.
        """
        blocks: list[str] = []
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "pre_loop", None)
            if not callable(hook):
                continue
            try:
                block = await hook(context, stream, usage=self._usage)
            except Exception:
                logger.warning(
                    "pre_loop hook failed for capability %s",
                    getattr(cap, "name", "?"),
                    exc_info=True,
                )
                continue
            content = (getattr(block, "content", "") or "").strip()
            if content:
                blocks.append(content)
        return "\n\n".join(blocks)

    def _build_llm_tool_schemas(
        self,
        enabled_tools: list[str],
        context: UnifiedContext,
    ) -> list[dict[str, Any]]:
        schemas = self.tool_lookup.build_openai_schemas(enabled_tools)
        for schema in schemas:
            function = schema.get("function") if isinstance(schema, dict) else None
            if not isinstance(function, dict):
                continue
            parameters = function.get("parameters")
            if not isinstance(parameters, dict):
                continue
            properties = parameters.get("properties") or {}
            if function.get("name") == "rag" and isinstance(properties, dict):
                if isinstance(properties.get("query"), dict):
                    properties["query"].setdefault("minLength", 1)
            if function.get("name") == "geogebra_analysis" and isinstance(properties, dict):
                properties.pop("image_base64", None)
                required = parameters.get("required")
                if isinstance(required, list):
                    parameters["required"] = [n for n in required if n != "image_base64"]
            parameters["additionalProperties"] = False
        return schemas

    # ---- notebook / context helpers -------------------------------------

    def _build_notebook_manifest(self) -> str:
        choices = self._notebook_choices_full()
        if not choices:
            return ""
        capped = choices[:30]
        lines = [
            "[用户的收藏夹列表]" if self.language == "zh" else "[User's favorites collections]"
        ]
        for entry in capped:
            nid = entry.get("id", "")
            name = entry.get("name", nid)
            count = entry.get("record_count", 0)
            lines.append(f"- `{nid}` - {name} ({count} records)")
        if len(choices) > len(capped):
            lines.append(
                f"... (+{len(choices) - len(capped)} more; call `list_favorites` to see the rest)"
            )
        return "\n".join(lines)

    @staticmethod
    def _notebook_choices_full() -> list[dict[str, Any]]:
        try:
            from deeptutor.services.notebook import get_notebook_manager

            notebooks = get_notebook_manager().list_notebooks() or []
        except Exception:
            return []
        rows: list[dict[str, Any]] = []
        for nb in notebooks:
            nid = str(nb.get("id") or "").strip()
            if not nid:
                continue
            name = str(nb.get("name") or nb.get("title") or nid).strip() or nid
            try:
                count = int(nb.get("record_count") or 0)
            except (TypeError, ValueError):
                count = 0
            rows.append({"id": nid, "name": name, "record_count": count})
        return rows

    @staticmethod
    def _notebook_choices() -> list[dict[str, str]]:
        return [
            {"id": str(row["id"]), "name": str(row["name"])}
            for row in AgenticLoopPipeline._notebook_choices_full()
        ]

    # ---- tool execution --------------------------------------------------

    async def _execute_tool_call(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        *,
        stream: StreamBus | None = None,
        retrieve_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from deeptutor.runtime.agentic import execute_tool_call

        stream = stream or StreamBus()
        return await execute_tool_call(
            registry=self.tool_lookup,
            tool_name=tool_name,
            tool_args=tool_args,
            stream=stream,
            source=self.event_source,
            stage=self.event_stage,
            retrieve_meta=retrieve_meta,
            empty_tool_result_message=self._t("notices.empty_tool_result"),
            start_retrieval_message=self._t(
                "notices.start_retrieval", default="Starting retrieval"
            ),
            retrieve_label=self._t("labels.retrieve", default="Retrieve"),
            tool_error_message_factory=tool_error_message_factory(self._t),
        )

    async def _dispatch_tool_calls(
        self,
        *,
        tool_calls: list[dict[str, Any]],
        context: UnifiedContext,
        stream: StreamBus,
        iteration_index: int,
        stage: str = "exploring",
    ) -> DispatchOutcome:
        # Capabilities may bind records to text the turn has actually published.
        # Model messages also contain discarded/private prose and are not proof
        # of delivery. The callback reads the existing bus; it adds no ledger.
        context.extension("published_assistant_content")["snapshot"] = lambda: (
            stream.public_content_snapshot(source=self.event_source, stage=stage)
        )
        too_many = None
        if len(tool_calls) > MAX_PARALLEL_TOOL_CALLS:
            too_many = self._t(
                "notices.too_many_tool_calls",
                requested=len(tool_calls),
                limit=MAX_PARALLEL_TOOL_CALLS,
            )
        return await dispatch_tool_calls(
            tool_calls=tool_calls,
            context=context,
            stream=stream,
            source=self.event_source,
            stage=stage,
            iteration_index=iteration_index,
            registry=self.tool_lookup,
            kwarg_augmenter=self._augment_tool_kwargs,
            rebinding_tools=self._capability_rebinding_tools(context),
            retrieve_meta_factory=lambda meta, tn, ta: self._retrieve_trace_metadata(
                meta, context=context, tool_name=tn, tool_args=ta
            ),
            tool_call_label=self._t("labels.tool_call", default="Tool call"),
            retrieve_label=self._t("labels.retrieve", default="Retrieve"),
            empty_tool_result_message=self._t("notices.empty_tool_result"),
            start_retrieval_message=self._t(
                "notices.start_retrieval", default="Starting retrieval"
            ),
            too_many_tool_calls_message=too_many,
            tool_error_message_factory=tool_error_message_factory(self._t),
            trace_id_prefix=f"{self.event_source}-loop",
        )

    async def _notify_pause_hooks(
        self,
        context: UnifiedContext,
        hook_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        """Tell the active loop capabilities about an ``ask_user`` boundary.

        These hooks record side state (a mastery path commits the question's
        awaiting/answered transitions here) — they do not produce the reply.
        So one failing is a bookkeeping problem, not a reason to throw away a
        turn the learner is in the middle of: log it and keep the conversation
        alive, rather than surfacing a traceback where a question should be.
        """
        for capability in self._active_loop_capabilities(context):
            hook = getattr(capability, hook_name, None)
            if not callable(hook):
                continue
            try:
                await hook(*args, **kwargs)
            except Exception:
                logger.warning(
                    "Loop capability %s failed in %s",
                    getattr(capability, "name", type(capability).__name__),
                    hook_name,
                    exc_info=True,
                )

    async def _await_user_reply_and_resolve(
        self,
        *,
        context: UnifiedContext,
        stream: StreamBus,
        dispatch: DispatchOutcome,
    ) -> bool:
        ask_user = (dispatch.pause_payload or {}).get("ask_user") or {}
        await self._notify_pause_hooks(context, "on_user_pause", context, ask_user)
        waiter = context.runtime.wait_for_user_reply
        if not callable(waiter):
            await self._emit_terminator_final_response(
                stream,
                {
                    "tool_name": (dispatch.pause_payload or {}).get("tool_name", "ask_user"),
                    "content": _flatten_ask_user_summary(ask_user),
                    "metadata": {"ask_user": ask_user},
                },
            )
            return False

        # The turn is about to park in ``waiting_input`` until the reply queue
        # yields. Executor-side state is not visible to clients that only read
        # the event stream, so announce the pause here: without it such clients
        # see no events at all and cannot tell a pending question from a hang.
        await stream.emit(
            StreamEvent(
                type=StreamEventType.WAIT_FOR_INPUT,
                source=self.event_source,
                stage=self.event_stage,
                content=_format_ask_user_prompt(ask_user),
                metadata={
                    "ask_user": ask_user,
                    "tool_call_id": dispatch.pause_tool_call_id,
                },
            )
        )
        raw_reply = await waiter()
        if raw_reply is None:
            return False
        reply_text, answers = _normalise_user_reply(raw_reply)
        await self._notify_pause_hooks(
            context,
            "on_user_resume",
            context,
            ask_user,
            reply_text=reply_text,
            answers=answers,
        )
        # The reply happened, so it belongs in the transcript whether or not the
        # loop goes on — emit the trace before deciding to stop.
        meta: dict[str, Any] = {
            "trace_kind": "user_reply",
            "ask_user_resolved": True,
            "ask_user_tool_call_id": dispatch.pause_tool_call_id,
            "reply_preview": (reply_text or "")[:200],
        }
        if answers:
            meta["answers"] = list(answers)
        await stream.progress(
            "",
            source=self.event_source,
            stage=self.event_stage,
            metadata=meta,
        )

        # Neutral stop signal for loop plugins (e.g. a crisis redirect): the
        # outer capability owns the final message, so skip further LLM rounds.
        # Everything below only exists to feed the answer back to the model.
        if context.interaction.end_loop or context.metadata.get(END_LOOP):
            return False

        if (dispatch.pause_payload or {}).get("tool_name") == "propose_calendar_plan":
            from deeptutor.tools.calendar_plan import plan_scope, resolve_calendar_plan

            resolution = await asyncio.to_thread(
                resolve_calendar_plan,
                plan_scope(context),
                dispatch.tool_metadata_by_id.get(dispatch.pause_tool_call_id or "", {}),
                reply_text,
                answers,
            )
        else:
            resolution = await self._resolve_workspace_export(
                context=context, dispatch=dispatch, reply_text=reply_text, answers=answers
            )

        body_text = _format_user_reply_body(
            reply_text,
            answers,
            ask_user,
            prompts=self._prompts,
        )
        continue_directive = self._t(
            "notices.ask_user_resolved_directive",
            default=(
                "[ask_user resolved. Continue the user's original request using these answers. "
                "Do not stop with an acknowledgement.]"
            ),
        )
        directive = f"{body_text}\n\n{continue_directive}"
        if resolution:
            directive = f"{resolution}\n\n{directive}"
        for tm in dispatch.tool_messages:
            if tm.get("tool_call_id") == dispatch.pause_tool_call_id:
                tm["content"] = directive
                break
        return True

    @staticmethod
    async def _resolve_workspace_export(
        *,
        context: UnifiedContext,
        dispatch: DispatchOutcome,
        reply_text: str,
        answers: list[dict[str, str]] | None,
    ) -> str:
        """Execute an approved export exactly once at the pause boundary."""
        if (dispatch.pause_payload or {}).get("tool_name") != "workspace_export":
            return ""
        call_id = dispatch.pause_tool_call_id or ""
        metadata = dispatch.tool_metadata_by_id.get(call_id) or {}
        request = metadata.get("workspace_export")
        if not isinstance(request, dict):
            return "[workspace export failed: authorization metadata was unavailable]"
        question_id = str(request.get("question_id") or "")
        allow_label = str(request.get("allow_label") or "")
        response_values = [reply_text]
        response_values.extend(
            str(answer.get("text") or "")
            for answer in answers or []
            if not question_id or answer.get("questionId") == question_id
        )
        approved = any(
            value.strip().casefold() == allow_label.casefold()
            for value in response_values
            if value.strip()
        )
        if not approved:
            return "[workspace export denied; no file was written]"
        workspace = context.runtime.workspace
        if workspace is None or str(request.get("workspace_id") or "") != workspace.workspace_id:
            return "[workspace export failed: the workspace binding changed]"
        try:
            from deeptutor.services.workspace import get_content_workspace_service

            service = get_content_workspace_service()
            binding = service.binding_by_id(workspace.workspace_id)
            completed = await asyncio.to_thread(
                service.export_once,
                binding,
                source_path=str(request.get("source_path") or ""),
                destination_path=str(request.get("destination_path") or ""),
                overwrite=bool(request.get("overwrite", False)),
                expected_sha256=str(request.get("sha256") or ""),
            )
        except (OSError, ValueError) as exc:
            return f"[workspace export failed: {exc}]"
        return (
            "[workspace export authorized once and completed: "
            f"{completed['source_path']} -> {completed['destination_path']}]"
        )

    def _augment_tool_kwargs(
        self,
        tool_name: str,
        args: dict[str, Any],
        context: UnifiedContext,
    ) -> dict[str, Any]:
        if tool_name == "propose_calendar_plan":
            from deeptutor.tools.calendar_plan import plan_scope

            return {
                **args,
                "_plan_scope": plan_scope(context),
                "_language": context.language or "en",
            }
        if tool_name == "propose_book_edit":
            from deeptutor.book.authoring_tool import authoring_scope

            return {
                **args,
                "_book_scope": authoring_scope(context),
                "_source_session_id": context.session_id,
                "_source_turn_id": str(context.metadata.get("turn_id", "")),
            }
        if tool_name == "propose_skill_install":
            return {**args, "_session_id": context.session_id}
        runtime_workspace = context.runtime.workspace
        if runtime_workspace is not None:
            task_dir = None
        else:
            # Compatibility for tests and third-party direct callers that
            # invoke the kwargs seam without first calling run(). Real turns
            # are initialized at run() and never enter this branch.
            from deeptutor.services.path_service import get_path_service

            workspace_key = self._workspace_key(context)
            task_dir = (
                get_path_service().get_task_workspace(self.workspace_namespace, workspace_key)
                if workspace_key
                else None
            )
        kwargs = bind_workspace_tool_runtime(
            tool_name,
            args,
            context,
            fallback_task_dir=task_dir,
            sandbox_user_id=self._current_user_id(),
        )
        task_dir = Path(runtime_workspace.output_dir) if runtime_workspace is not None else task_dir
        if getattr(self, "_kb_tools_sticky_only", False) and tool_name in tools_gated_by("has_kb"):
            # Mounted only to keep ``tools[]`` stable after the user detached
            # every knowledge base: the tools refuse a KB outside this list.
            kwargs["_attached_kb_names"] = []
        if tool_name in {"rag", "preprint"} or tool_name.startswith(
            ("pageindex_cloud_", "pageindex_oss_")
        ):
            if tool_name == "rag":
                kwargs.setdefault("mode", "hybrid")
            elif tool_name == "preprint":
                kwargs["_research_registry"] = self.tool_lookup
            from deeptutor.services.llm.capabilities import supports_vision

            kwargs["_vision_supported"] = supports_vision(
                getattr(self, "binding", ""), getattr(self, "model", None)
            )
        elif tool_name == "kb_files":
            # The report is read by the user as much as by the model, so it is
            # written in the turn's language. Injected server-side; the tool
            # exposes no ``language`` parameter for the model to get wrong.
            kwargs["language"] = context.language or "en"
        elif tool_name in {"load_tools", "call_tool"}:
            # ``call_tool`` only runs when a call was not forwarded; it asks
            # the loader why, the same way the forwarding step did.
            kwargs["_tool_loader"] = self._deferred_loader
        elif tool_name == "cron":
            # Owner routing is supplied server-side — the model never picks
            # where a scheduled task's output lands.
            meta = context.metadata or {}
            cron_job_id = str(meta.get("cron_job_id") or meta.get("_cron_job_id") or "")
            kwargs["_cron_in_context"] = bool(
                cron_job_id or str(meta.get("source") or "") == "cron"
            )
            if self._is_partner_turn(context):
                channel_meta = meta.get("channel_metadata")
                kwargs["_cron_owner"] = {
                    "kind": "partner",
                    "partner_id": str(meta.get("partner_id") or ""),
                    "channel": str(meta.get("channel") or ""),
                    "chat_id": str(meta.get("chat_id") or ""),
                    "session_key": str(meta.get("session_key") or ""),
                    "channel_meta": dict(channel_meta) if isinstance(channel_meta, dict) else {},
                    "language": context.language or "en",
                }
            else:
                from deeptutor.multi_user.context import get_current_user
                from deeptutor.services.workspace.context import current_workspace_id

                user = get_current_user()
                kwargs["_cron_owner"] = {
                    "kind": "chat",
                    "user_id": user.id,
                    "is_admin": user.is_admin,
                    "session_id": context.session_id,
                    "workspace_id": current_workspace_id(),
                    "language": context.language or "en",
                }
        elif tool_name in {"reason", "brainstorm"}:
            kwargs.setdefault("context", context.user_message)
        elif tool_name == "paper_search":
            kwargs.setdefault("max_results", 3)
            kwargs.setdefault("years_limit", 3)
            kwargs.setdefault("sort_by", "relevance")
        elif tool_name == "web_search":
            kwargs.setdefault("query", context.user_message)
            if task_dir is not None:
                kwargs.setdefault("output_dir", str(task_dir / "web_search"))
        elif tool_name == "save_favorite":
            kwargs["conversation_history"] = list(context.conversation_history or [])
            kwargs["current_user_message"] = context.user_message or ""
        elif tool_name == "geogebra_analysis":
            first_image = next(
                (
                    att
                    for att in (context.attachments or [])
                    if getattr(att, "type", "") == "image" and getattr(att, "base64", "")
                ),
                None,
            )
            if first_image is not None:
                raw_b64 = first_image.base64
                if raw_b64.startswith("data:"):
                    kwargs["image_base64"] = raw_b64
                else:
                    mime = getattr(first_image, "mime_type", "") or "image/png"
                    kwargs["image_base64"] = f"data:{mime};base64,{raw_b64}"
            kwargs["language"] = context.language or "zh"
        for cap in self._active_loop_capabilities(context):
            kwargs = cap.augment_kwargs(tool_name, kwargs, context)
        return kwargs

    def _retrieve_trace_metadata(
        self,
        tool_meta: dict[str, Any],
        *,
        context: UnifiedContext,
        tool_name: str,
        tool_args: dict[str, Any],
    ) -> dict[str, Any] | None:
        _ = context
        if tool_name == "rag":
            return derive_trace_metadata(
                tool_meta,
                label=self._t("labels.retrieve", default="Retrieve"),
                call_kind="rag_retrieval",
                trace_role="retrieve",
                trace_group="retrieve",
                query=str(tool_args.get("query", "") or ""),
            )
        # The remaining entries are pure label/call_kind customisation: every
        # tool now gets an event_sink and a call_state unconditionally
        # (``execute_tool_call``), so a long-running tool no longer has to pose
        # as a retrieval to stream its progress. What it still needs from here
        # is the call_kind the frontend renders it by.
        if tool_name in ("imagegen", "videogen"):
            return derive_trace_metadata(
                tool_meta,
                label=self._t("labels.tool_call", default="Tool call"),
                call_kind="media_generation",
                query=str(tool_args.get("prompt", "") or ""),
            )
        # consult_subagent drives a live local agent; the frontend keys its
        # in-place transcript row off this call_kind.
        if tool_name == "consult_subagent":
            return derive_trace_metadata(
                tool_meta,
                label=self._t("labels.consult_subagent", default="Consult agent"),
                call_kind="subagent_consult",
                query=str(tool_args.get("question", "") or ""),
            )
        return None

    # ---- KB seed ---------------------------------------------------------

    async def _retrieve_kb_seed_block(
        self,
        context: UnifiedContext,
        stream: StreamBus,
    ) -> str:
        # Only traditional RAG KBs are pre-seeded. PageIndex and capability-owned
        # KBs are read with their tools inside the reasoning loop.
        # A partner inherits every KB visible to its workspace rather than a
        # per-turn selection, so the first three alphabetical KBs are not the
        # sender's choice. Leave rag mounted and let the model retrieve only
        # the subject it needs with a focused query.
        if self._is_partner_turn(context):
            return ""
        kbs = self._coexisting_rag_kbs(context)
        query = (context.user_message or "").strip()
        if not kbs or not query:
            return ""
        if self._capability_skips_kb_seed(context):
            return ""
        if len(kbs) > KB_SEED_MAX_KBS:
            kbs = kbs[:KB_SEED_MAX_KBS]
        results = await asyncio.gather(*(self._seed_search_one_kb(kb, query, stream) for kb in kbs))
        sections: list[str] = []
        sources: list[dict[str, Any]] = []
        for kb, result in zip(kbs, results, strict=False):
            if result is None:
                continue
            text, kb_sources = result
            sections.append(f"## {kb}\n{text}")
            sources.extend(kb_sources)
        if not sections:
            return ""
        if sources:
            await stream.sources(
                sources,
                source=self.event_source,
                stage=self.event_stage,
                metadata={"trace_kind": "sources"},
            )
        header = self._t(
            "knowledge_base_seed.header",
            default=(
                "[Knowledge Base Context]\n"
                "Passages retrieved from attached knowledge bases for the current question."
            ),
        )
        return header + "\n\n" + "\n\n".join(sections)

    async def _seed_search_one_kb(
        self,
        kb_name: str,
        query: str,
        stream: StreamBus,
    ) -> tuple[str, list[dict[str, Any]]] | None:
        call_id = new_call_id(f"{self.event_source}-kb-seed")
        retrieve_meta = build_trace_metadata(
            call_id=call_id,
            phase=self.event_stage,
            label=self._t("labels.retrieve", default="Retrieve"),
            call_kind="rag_retrieval",
            trace_id=call_id,
            trace_role="retrieve",
            trace_group="retrieve",
            query=query,
        )
        result = await self._execute_tool_call(
            "rag",
            {"query": query, "kb_name": kb_name, "mode": "hybrid"},
            stream=stream,
            retrieve_meta=retrieve_meta,
        )
        metadata = result.get("metadata") or {}
        if not result.get("success") or metadata.get("error_type") or metadata.get("needs_reindex"):
            # Keep retrieval failures visible in both the replayable trace and
            # the model context. Never let an error become a citable passage.
            error_type = str(
                metadata.get("error_type")
                or ("needs_reindex" if metadata.get("needs_reindex") else "retrieval_failed")
            )
            note = f"Knowledge base {kb_name}: retrieval unavailable ({error_type}). No source content was obtained; do not claim this library was consulted successfully."
            if error_type == "content_access_denied":
                note += " IMA restricts subscribed-library files to its own client."
            await stream.observation(
                note,
                source=self.event_source,
                stage=self.event_stage,
                metadata={
                    **retrieve_meta,
                    "call_state": "error",
                    "trace_layer": "summary",
                    "error_type": error_type,
                },
            )
            return note, []
        text = str(metadata.get("content") or metadata.get("answer") or "").strip()
        if not text:
            return None
        if len(text) > KB_SEED_CHARS_PER_KB:
            text = text[:KB_SEED_CHARS_PER_KB].rstrip() + "\n...[truncated]"
        return text, list(result.get("sources") or [])

    # ---- emissions / context guard --------------------------------------

    async def _emit_final_text(
        self,
        stream: StreamBus,
        text: str,
        final_meta: dict[str, Any],
    ) -> None:
        if not text:
            return
        await stream.content(
            text,
            source=self.event_source,
            stage=self.event_stage,
            metadata=merge_trace_metadata(final_meta, {"trace_kind": "llm_output"}),
        )

    async def _emit_protocol_fallback_final_response(
        self,
        stream: StreamBus,
        content: str,
    ) -> None:
        final_meta = build_trace_metadata(
            call_id=new_call_id(f"{self.event_source}-final-response"),
            phase=self.event_stage,
            label=self._t("labels.final_response", default="Final response"),
            call_kind="llm_final_response",
            trace_id=f"{self.event_source}-final-response",
            trace_role="response",
            trace_group="stage",
            fallback=True,
        )
        await self._emit_final_text(stream, content, final_meta)

    async def _emit_terminator_final_response(
        self,
        stream: StreamBus,
        payload: dict[str, Any] | None,
    ) -> None:
        if not payload:
            return
        content = str(payload.get("content") or "").strip()
        if not content:
            return
        final_meta = build_trace_metadata(
            call_id=new_call_id(f"{self.event_source}-final-response"),
            phase=self.event_stage,
            label=self._t("labels.final_response", default="Final response"),
            call_kind="llm_final_response",
            trace_id=f"{self.event_source}-final-response",
            trace_role="response",
            trace_group="stage",
            terminator_tool=str(payload.get("tool_name") or ""),
        )
        merged: dict[str, Any] = {"trace_kind": "llm_output"}
        tool_metadata = payload.get("metadata") or {}
        if isinstance(tool_metadata, dict) and tool_metadata:
            merged["tool_metadata"] = dict(tool_metadata)
        await stream.content(
            content,
            source=self.event_source,
            stage=self.event_stage,
            metadata=merge_trace_metadata(final_meta, merged),
        )

    async def _guard_context_window(
        self,
        messages: list[dict[str, Any]],
        stream: StreamBus,
        tool_schemas: list[dict[str, Any]] | None = None,
        *,
        output_target: int | None = None,
        snapshots: dict[int, str] | None = None,
        source_messages: list[dict[str, Any]] | None = None,
        goal: str = "",
        config: Any = None,
        calibration: Any = None,
        window_limit: int | None = None,
    ) -> RequestPlan:
        plan = plan_request(
            messages,
            tool_schemas,
            config=config or self.llm_config,
            model=(getattr(config, "model", None) or self.model or ""),
            output_target=output_target or self.loop_max_tokens,
            history_end=getattr(self, "_model_turn_start", 0),
            source_messages=source_messages,
            goal=goal,
            snapshots=snapshots or {},
            calibration=calibration,
            window_limit=window_limit,
            overflow_message=self._t(
                "notices.context_input_too_large",
                default="This request exceeds the model context window. Shorten the input or select a larger window.",
            ),
        )
        if plan.compacted:
            await stream.progress(
                self._t("notices.context_window_guard"),
                source=self.event_source,
                stage=self.event_stage,
                metadata={
                    "trace_kind": "warning",
                    "compaction": plan.readout()["compaction"],
                },
            )
        return plan

    def measure_context_budget(self, request: LLMRequestSnapshot) -> dict[str, Any] | None:
        """Break the turn's last real request down for the composer's chip.

        Measured after the fact from what was actually sent — never a dry run.
        Returns ``None`` when the measurement fails, so the turn is unaffected.
        """
        loaded = self._deferred_loader.loaded_names if self._deferred_loader is not None else set()
        budget = build_context_budget(
            blocks=self._last_prompt_blocks,
            request=request,
            model=request.plan.model if request.plan else str(self.model or ""),
            context_window=request.plan.window
            if request.plan
            else getattr(self.llm_config, "context_window", None),
            max_tokens=getattr(self.llm_config, "max_tokens", None),
            loaded_deferred_names=loaded,
            deferred_tool_count=self._unloaded_deferred_tool_count(loaded),
            binding=getattr(self.llm_config, "binding", None),
            base_url=str(
                getattr(self.llm_config, "base_url", "")
                or getattr(self.llm_config, "effective_url", "")
                or ""
            )
            or None,
        )
        if budget is not None and request.plan is not None:
            budget.update(request.plan.readout())
            budget["window_estimated"] = request.plan.window_source == "default"
            if request.plan.compacted:
                budget["task_state"] = self._t(
                    "notices.context_compaction_stats",
                    batches=request.plan.folded,
                    results=request.plan.shortened,
                    rows=request.plan.removed,
                )
        # The composer's runtime readout shows the model; the effective
        # reasoning effort rides along when one was resolved for the turn
        # (#641) — a provider default (``None`` here) stays implicit.
        if budget is not None and self.reasoning_effort:
            budget["reasoning_effort"] = str(self.reasoning_effort)
        return budget

    def _unloaded_deferred_tool_count(self, loaded: set[str]) -> int:
        """Extended tools whose full schemas never entered the window.

        They cost only their manifest line (the ``extended_tools`` block), so
        they are reported as a scalar rather than as a segment.
        """
        try:
            pool = getattr(self, "_deferred_pool", None) or []
            return sum(1 for tool in pool if tool.get_definition().name not in loaded)
        except Exception:
            logger.debug("deferred-tool count probe failed", exc_info=True)
            return 0

    @staticmethod
    def _request_message_tokens(message: dict[str, Any]) -> int:
        """Tokens one message costs in the request, counted as history planning counts it."""
        from deeptutor.services.session.context_builder import _count_model_context_tokens

        # ``_call_llm`` strips this bookkeeping key before the provider sees the message.
        sent = {key: value for key, value in message.items() if key != "_context_snapshot"}
        return _count_model_context_tokens(sent)

    @staticmethod
    def _tool_schema_tokens(tool_schemas: list[dict[str, Any]] | None) -> int:
        """Tokens the ``tools`` payload costs when the request carries it."""
        if not tool_schemas:
            return 0
        from deeptutor.services.session.context_builder import _count_model_context_tokens

        return _count_model_context_tokens(tool_schemas)

    @staticmethod
    def _estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
        return sum(AgenticLoopPipeline._request_message_tokens(msg) for msg in messages)

    # ---- LLM client ------------------------------------------------------

    def _build_openai_client(self):
        # One client per healthy candidate when the catalog declares fallbacks;
        # the loop advances on a pre-output failure (issue #2693 P1).
        from deeptutor.runtime.agentic.chain_client import build_chain_client

        return build_chain_client(
            self._client_config,
            owner_id=self._current_user_id(),
            candidates=self._client_candidates,
            temperature=getattr(self, "_chat_temperature", None),
        )

    def _completion_kwargs(self, max_tokens: int) -> dict[str, Any]:
        return build_completion_kwargs(
            temperature=self._chat_temperature,
            model=self.model,
            max_tokens=max_tokens,
            binding=self.binding,
            reasoning_effort=self.reasoning_effort,
            context_window=getattr(self.llm_config, "context_window", None),
        )

    def _can_use_native_tool_calling(self) -> bool:
        return can_use_native_tool_calling(binding=self.binding, model=self.model)

    def _use_native_tools(self, context: UnifiedContext, enabled_tools: list[str]) -> bool:
        """Whether this turn sends native ``tools[]`` schemas.

        Local OpenAI-compatible servers (vLLM, Ollama, …) are opted out of
        native tool calling because support depends on the loaded model, so
        an ordinary chat turn falls back to prose there. An *exclusive*
        capability turn is different: its owned tools are the whole surface
        (e.g. ``consult_subagent`` for a selected subagent KB), so opting out
        silently makes the capability uncallable — the model can only emit
        the call as text and the turn ends (issue #3888). Attempt native
        schemas for those turns instead; a server that really cannot take
        them rejects the request and the loop's existing schema-rejection
        fallback retries with the text manifest / DSML parsing. A user who
        explicitly declared ``supports_tools=False`` for the model still
        wins outright.
        """
        if not enabled_tools:
            return False
        if self._can_use_native_tool_calling():
            return True
        if not self._exclusive_capability_active(context):
            return False
        declared = catalog_capability_override(self.binding, self.model, "supports_tools")
        return declared is not False

    # ---- small helpers ---------------------------------------------------

    @staticmethod
    def _current_user_id() -> str:
        try:
            from deeptutor.multi_user.context import get_current_user

            return str(get_current_user().id or "anonymous")
        except Exception:
            return "anonymous"

    @staticmethod
    def _current_owner_id() -> str:
        """Id of the owning account — NOT the same as ``_current_user_id``.

        A partner resolves to the person who owns it and an administrator to the
        deployment id, which is how owner-keyed state (a caller's own MCP
        servers and their credentials) is addressed everywhere else. Using the
        raw current-user id here would have an admin's self-configured servers
        written under one name and read under another.
        """
        try:
            from deeptutor.multi_user.paths import current_owner_id

            return current_owner_id()
        except Exception:
            logger.debug("owner id resolution failed", exc_info=True)
            return ""

    @staticmethod
    def _selected_kbs(context: UnifiedContext) -> list[str]:
        return [str(kb).strip() for kb in context.knowledge_bases if str(kb).strip()]

    def _rag_kbs(self, context: UnifiedContext) -> list[str]:
        """Attached KBs served by rag; PageIndex KBs use their SDK tools."""
        selected_kbs = self._selected_kbs(context)
        snapshot = getattr(self, "_rag_kb_snapshot", None)
        if snapshot is not None and snapshot[0] == selected_kbs:
            return snapshot[1]
        return self._classify_rag_kbs(selected_kbs)

    @staticmethod
    def _classify_rag_kbs(selected_kbs: list[str]) -> list[str]:
        if not selected_kbs:
            return []
        from deeptutor.services.rag.pipelines.pageindex import is_pageindex_kb

        return [kb for kb in selected_kbs if not is_pageindex_kb(kb)]

    def _capability_owned_kbs(self, context: UnifiedContext) -> set[str]:
        """Selected KBs consumed by an active capability's own tools (not rag).

        An exclusive knowledge capability (Obsidian) reads its vault through its
        own tools; those KB refs must be excluded from the rag surface. Read via
        ``getattr`` so plain capabilities without the seam are unaffected.
        """
        owned: set[str] = set()
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "owned_kbs", None)
            if callable(hook):
                owned |= set(hook(context))
        return owned

    def _coexisting_rag_kbs(self, context: UnifiedContext) -> list[str]:
        """rag-served KBs that coexist with an exclusive knowledge capability.

        When an Obsidian vault owns the turn, co-selected LlamaIndex KBs would
        otherwise be silently dropped (issue #650). These stay reachable via
        rag; vault KBs (which have no rag index) are excluded. Equals
        ``_rag_kbs`` for a plain chat turn (no capability owns any KB).
        """
        owned = self._capability_owned_kbs(context)
        return [kb for kb in self._rag_kbs(context) if kb not in owned]

    @staticmethod
    def _workspace_key(context: UnifiedContext) -> str:
        raw = str(
            context.metadata.get("turn_id")
            or context.session_id
            or context.metadata.get("message_id")
            or "direct"
        )
        cleaned = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in raw)
        return cleaned.strip("_") or "direct"

    def _kb_system_note(self, context: UnifiedContext) -> str:
        if not self._selected_kbs(context):
            return ""
        rag_note = ""
        # Coexisting rag KBs only: when an Obsidian vault owns the turn, its own
        # system block covers the vault, and this note tells the model the
        # co-selected LlamaIndex KBs are reachable via rag (issue #650). A
        # pure-vault turn yields no coexisting KBs, so the note stays empty.
        rag_kbs = self._coexisting_rag_kbs(context)
        if rag_kbs:
            joined = ", ".join(rag_kbs)
            rag_note = (
                f"用户已挂载知识库：{joined}。调用 rag 时，kb_name 必须从其中选一个。"
                if self.language == "zh"
                else (
                    f"Attached knowledge bases: {joined}. When calling rag, kb_name "
                    "must be one of these names."
                )
            )
        if rag_note and self._is_partner_turn(context):
            guidance = str(self._prompts.get("partner_rag_guidance") or "").strip()
            if guidance:
                rag_note += " " + guidance
        return rag_note + self._kb_manifest_system_note() + self._pageindex_system_note()

    async def _prepare_kb_manifests(self, context: UnifiedContext) -> None:
        """Read the attached KBs' document inventories once per turn.

        Retrieval cannot answer "how many files are in here" — the passages it
        returns say nothing about the size of the collection they came from. The
        inventory is read here instead (off the event loop: a directory walk per
        local KB, and a cached browse call for a connected library that exposes
        one) and rendered into a runtime snapshot, which is appended again only
        when its contents change and makes counts answerable without a tool
        round-trip.

        PageIndex KBs are excluded: ``_pageindex_system_note`` already lists
        their documents for the SDK tools. Fails soft — a KB
        whose files cannot be read costs the manifest, not the turn.
        """
        self._kb_manifests = []
        kbs = self._rag_kbs(context)
        if not kbs:
            return
        try:
            self._kb_manifests = await asyncio.to_thread(self._collect_kb_manifests, kbs)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Failed to build knowledge base manifests: %s", exc)

    @staticmethod
    def _collect_kb_manifests(kbs: list[str]) -> list[KbManifest]:
        from deeptutor.multi_user.knowledge_access import resolve_kb_manifest

        manifests: list[KbManifest] = []
        for kb in kbs:
            try:
                manifest = resolve_kb_manifest(kb)
            except Exception as exc:
                logger.warning("Failed to read documents of knowledge base '%s': %s", kb, exc)
                continue
            if manifest is not None:
                manifests.append(manifest)
        return manifests

    def _kb_manifest_system_note(self) -> str:
        """What the attached KBs contain, from :meth:`_prepare_kb_manifests`."""
        if not self._kb_manifests:
            return ""
        note = render_manifest_note(self._kb_manifests, language=self.language)
        return f"\n{note}" if note else ""

    def _pageindex_system_note(self) -> str:
        """Retrieval instructions for attached PageIndex KBs.

        Populated by ``_prepare_deferred_tools`` once per turn and included in
        the independently updated tool-context snapshot.
        """
        providers = getattr(self, "_pageindex_providers", None) or set()
        if not providers:
            return ""

        blocks: list[str] = []
        if "pageindex" in providers:
            instructions = str(getattr(self, "_pageindex_cloud_instructions", "") or "").strip()
            if self.language == "zh":
                blocks.append(
                    "\n以下知识库使用 PageIndex Cloud。使用已加载的 pageindex_cloud_* "
                    "SDK 工具先查看文档结构、再读取相关页面；不要使用 rag 读取这些 "
                    "PageIndex 知识库。\n\nPageIndex SDK 阅读说明：\n"
                    f"{instructions}"
                )
            else:
                blocks.append(
                    "\nThe following knowledge bases use PageIndex Cloud. Read them with "
                    "the preloaded pageindex_cloud_* SDK tools; inspect structure, then "
                    "read relevant pages. Do not use rag to read these PageIndex knowledge "
                    "bases.\n\nPageIndex SDK reading instructions:\n"
                    f"{instructions}"
                )
        if "pageindex-oss" in providers:
            instructions = str(getattr(self, "_pageindex_oss_instructions", "") or "").strip()
            if self.language == "zh":
                blocks.append(
                    "\n以下知识库使用 PageIndex OSS。使用已加载的 pageindex_oss_* 工具，"
                    "在当前推理循环中先查看文档结构、再读取相关页面；不要使用 rag 读取这些 "
                    "PageIndex 知识库。\n\nPageIndex SDK 阅读说明：\n"
                    f"{instructions}"
                )
            else:
                blocks.append(
                    "\nThe following knowledge bases use PageIndex OSS. Use the preloaded "
                    "pageindex_oss_* tools inside this reasoning loop; inspect structure, "
                    "then read relevant pages. Do not use rag to read these PageIndex knowledge "
                    "bases.\n\nPageIndex SDK reading instructions:\n"
                    f"{instructions}"
                )
        return "".join(blocks)

    def _workspace_system_note(self, context: UnifiedContext) -> str:
        runtime = getattr(context, "runtime", None)
        workspace = getattr(runtime, "workspace", None)
        if workspace is None:
            # Prompt-only/direct callers have no turn workspace to describe.
            # Never invent a physical fallback path or teach a second shell-
            # based execution protocol; the exec schema is the sole contract.
            return ""
        from deeptutor.agents._shared.workspace_prompt import workspace_system_note

        # The note is replayed as the "workspace" runtime snapshot inside the
        # cached prompt prefix, so it must stay byte-identical for the whole
        # session (issue #2621). The per-turn output folder therefore rides in
        # the trailing user message instead — see LoopPromptAssembler
        # .user_message — where fresh bytes cannot invalidate the prefix.
        return workspace_system_note(
            context,
            language=self.language,
            allow_export=True,
            state_turn_path=False,
        )

    def _t(self, key: str, default: str = "", **kwargs: Any) -> str:
        value: Any = self._prompts
        if key.startswith(("labels.", "notices.")):
            value = getattr(self, "_ui_prompts", self._prompts)
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                value = default
                break
            value = value[part]
        if not isinstance(value, str):
            value = default
        if kwargs:
            try:
                return value.format(**kwargs)
            except (KeyError, IndexError, ValueError):
                return value
        return value


__all__ = [
    "AgenticLoopPipeline",
    "LOOP_OPTIONAL_TOOLS",
    "KB_SEED_CHARS_PER_KB",
    "KB_SEED_MAX_KBS",
    "_DispatchOutcome",
    "_read_int",
]
