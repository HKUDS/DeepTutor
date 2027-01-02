"""QuestionPipeline — agentic-engine-based replacement for ``AgentCoordinator``.

Phase shape:

* **Phase 1 (Explore)** — one agentic loop over ``THINK`` / ``TOOL`` /
  ``FINISH``, using the same tool composition as chat. The ``FINISH``
  text streams live into the chat bubble as a brief, user-facing preface
  (e.g., "I researched X; now let me generate N questions"). Prior quiz
  history (if any) is fed in so the model articulates avoidance and
  weak-spot coverage.
* **Phase 2 (Plan)** — one ``PLAN`` labeled step emits a JSON plan with
  per-question templates ``[{question_id, topic, question_type,
  difficulty}, ...]``. No tools, no loop. Streams into the trace panel.
* **Phase 3 (Quiz)** — for each template, one agentic loop over the
  three ``THINK`` / ``TOOL`` / ``FINISH`` labels. ``FINISH`` is a strict
  JSON payload describing one question; the pipeline parses it (with
  one-shot repair on schema violation) and emits a structured
  ``quiz_question_emitted`` event so the frontend can render the
  question card the moment it's ready.

The orchestrator owns control flow (per-question iteration, repair pass,
incremental emission) and prompt assembly; everything else is delegated
to :mod:`deeptutor.runtime.agentic` and the shared tool-composition policy.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from enum import StrEnum
import inspect
import json
import logging
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

from deeptutor.agents._shared.capability_result import emit_capability_result
from deeptutor.agents._shared.tool_composition import (
    PARTNER_BUILTIN_TOOL_NAMES,
    PARTNER_SUPPRESSED_TOOLS,
    ToolMountFlags,
    compose_enabled_tools,
    current_owner_id,
    current_user_id,
    default_optional_tools,
    user_has_memory,
    user_has_notebooks,
    user_has_question_bank,
)
from deeptutor.agents._shared.tool_runtime import (
    bind_workspace_tool_runtime,
    drop_unconfigured_generation_tools,
    fallback_task_dir_from_metadata,
)
from deeptutor.core.context import Attachment, UnifiedContext
from deeptutor.core.tool_protocol import ToolLookup
from deeptutor.core.trace import (
    build_trace_metadata,
    derive_trace_metadata,
    merge_trace_metadata,
    new_call_id,
)
from deeptutor.runtime.agentic import (
    DispatchOutcome,
    LabeledStepResult,
    LabelProtocol,
    LLMClientConfig,
    UsageTracker,
    build_completion_kwargs,
    build_openai_client,
    can_use_native_tool_calling,
    dispatch_tool_calls,
    run_agentic_loop,
    run_labeled_step,
)
from deeptutor.runtime.agentic.labels import find_inline_labels
from deeptutor.runtime.agentic.messages import assistant_message
from deeptutor.runtime.agentic.tool_dispatch import (
    MAX_PARALLEL_TOOL_CALLS,
    tool_error_message_factory,
)
from deeptutor.runtime.agentic.usage import record_streamed_usage
from deeptutor.runtime.providers.scope import ToolScope
from deeptutor.runtime.providers.view import (
    ProviderToolView,
    build_tool_view,
    degraded_tool_view,
)
from deeptutor.runtime.registry.deferred_tools import (
    DeferredToolLoader,
    render_deferred_tools_manifest,
)
from deeptutor.runtime.registry.tool_registry import get_tool_registry
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.config import parse_language
from deeptutor.services.config.loader import get_capability_params
from deeptutor.services.llm import (
    LLMProviderTransportError,
    get_llm_config,
    prepare_multimodal_messages,
)
from deeptutor.services.llm.reasoning_params import RETRY_REASONING_EFFORT, retry_effort_for
from deeptutor.services.llm.request_compat import is_stream_options_unsupported
from deeptutor.services.llm.stream_timeout import get_stream_idle_timeout_seconds
from deeptutor.services.llm.usage_frame import token_counts
from deeptutor.services.prompt import get_prompt_manager
from deeptutor.services.prompt.language import append_language_directive
from deeptutor.services.sandbox import exec_capability_available
from deeptutor.utils.json_parser import parse_json_response

if TYPE_CHECKING:
    from deeptutor.services.rag.pipelines.pageindex.tools import PageIndexToolContext

logger = logging.getLogger(__name__)


SOURCE = "deep_question"
FEATURE = "deep_question"

STAGE_EXPLORING = "exploring"
STAGE_PLANNING = "planning"
STAGE_QUIZZING = "quizzing"
_KB_TOOLS = frozenset({"rag", "kb_files", "knowledge_frontier"})

LABEL_THINK = "THINK"
LABEL_TOOL = "TOOL"
LABEL_FINISH = "FINISH"
LABEL_PLAN = "PLAN"

# Sub-trace metadata that the frontend renders as a "Question" card.
# Pairs with TracePanels.tsx's getTraceHeader extension (call_kind/role).
CALL_KIND_QUIZ_QUESTION = "quiz_question_emitted"
TRACE_ROLE_QUIZ_QUESTION = "quiz_question"
TRACE_GROUP_QUIZ = "quiz"

_PROTOCOL_EXPLORE = LabelProtocol(
    allowed=(LABEL_THINK, LABEL_TOOL, LABEL_FINISH),
    terminal=frozenset({LABEL_FINISH}),
    intermediate=frozenset({LABEL_THINK}),
    final=frozenset({LABEL_FINISH}),
    tool_label=LABEL_TOOL,
)
_PROTOCOL_PLAN = LabelProtocol(
    allowed=(LABEL_PLAN,),
    terminal=frozenset({LABEL_PLAN}),
    intermediate=frozenset(),
    final=frozenset(),
    tool_label=None,
)
_PROTOCOL_QUIZ = LabelProtocol(
    allowed=(LABEL_THINK, LABEL_TOOL, LABEL_FINISH),
    terminal=frozenset({LABEL_FINISH}),
    intermediate=frozenset({LABEL_THINK}),
    final=frozenset({LABEL_FINISH}),
    tool_label=LABEL_TOOL,
)
_PROTOCOL_REPAIR = LabelProtocol(
    allowed=(LABEL_FINISH,),
    terminal=frozenset({LABEL_FINISH}),
    intermediate=frozenset(),
    final=frozenset({LABEL_FINISH}),
    tool_label=None,
)

DEFAULT_MAX_EXPLORE_ITERATIONS = 8
DEFAULT_MAX_QUIZ_ITERATIONS_PER_QUESTION = 5
# Token budgets live in agents.yaml, one entry per stage — see
# ``DEFAULT_QUESTION_PARAMS`` in services.config.loader. They used to be
# constants here, which meant no user could raise the plan step's ceiling
# (#1318) and that ``capabilities.question.max_tokens`` governed only the
# follow-up agent while these five calls ignored it. ``EXPLORE_FINISH`` went
# with them: it had been dead since it was written, referenced nowhere.
FINALIZATION_REPAIR_ATTEMPTS = 2
# Tool-result summarizer (Phase 1 reflection step). The summarizer runs
# after valid, non-empty tool results returned during Explore (skipping
# error, duplicate, skipped, empty_content, and ambiguous outcomes); its
# compressed output replaces the raw tool message in the loop's buffer so
# subsequent iterations — and the exploration_trace passed downstream —
# see the distilled version. Cost: one extra main-model LLM call per
# summarized tool result.
TOOL_SUMMARIZER_TEMPERATURE = 0.2
# Cost-control / prompt-size cap for raw tool outputs sent to the summarizer
# (aligned with ``NOTE_RAW_INPUT_TRUNCATE_CHARS = 8000`` in research/pipeline.py;
# a character heuristic rather than a tokenizer-exact context guarantee).
TOOL_SUMMARIZER_MAX_INPUT_CHARS = 8_000
_TOOL_SUMMARIZER_TRUNCATION_MARKER = "\n\n[... truncated ...]\n\n"
# Mirrors ``labeled_step._USAGE_TRAILER_GRACE_TIMEOUT_S`` and
# ``response_recovery.CLOSE_TIMEOUT_S`` without coupling to internal modules.
_USAGE_TRAILER_GRACE_TIMEOUT_S = 1.0
_STREAM_CLOSE_TIMEOUT_S = 2.0
_NON_SUMMARIZABLE_TOOL_STATUSES: frozenset[str] = frozenset(
    {"error", "duplicate", "skipped", "empty_content", "ambiguous"}
)


def _truncate_summarizer_input(text: str, max_chars: int) -> tuple[str, int, str]:
    """Bound raw tool output fed to the summarizer while keeping head and tail.

    Returns ``(bounded_text, omitted_chars, omitted_region)`` where
    ``len(bounded_text) <= max_chars`` whenever ``max_chars > 0`` and
    ``omitted_region`` is ``""``, ``"middle"``, or ``"trailing"``.
    """
    if max_chars <= 0 or len(text) <= max_chars:
        return text, 0, ""
    available = max_chars - len(_TOOL_SUMMARIZER_TRUNCATION_MARKER)
    if available <= 1:
        return text[:max_chars], len(text) - max_chars, "trailing"
    head_len = (available + 1) // 2
    tail_len = available - head_len
    bounded = f"{text[:head_len]}{_TOOL_SUMMARIZER_TRUNCATION_MARKER}{text[-tail_len:]}"
    return bounded, len(text) - head_len - tail_len, "middle"


async def _close_stream_handle(handle: Any) -> None:
    """Best-effort, cooperative close for SDK streams, wrappers, and async generators.

    Uses capability-based lookup (``close`` then ``aclose``) inside
    ``suppress(Exception)`` so proxy lookup failures cannot mask a primary
    exception. ``_STREAM_CLOSE_TIMEOUT_S`` is a cooperative per-handle bound:
    synchronous ``close()`` runs inline and uncooperative awaitables that
    ignore cancellation cannot be forcibly terminated without detached tasks.
    External ``CancelledError`` propagates.
    """
    if handle is None:
        return
    with suppress(Exception):
        close = getattr(handle, "close", None)
        if not callable(close):
            close = getattr(handle, "aclose", None)
        if not callable(close):
            return
        result = close()
        if inspect.isawaitable(result):
            async with asyncio.timeout(_STREAM_CLOSE_TIMEOUT_S):
                await result


class QuestionType(StrEnum):
    """Canonical question-type taxonomy. Source of truth for the planner,
    quiz-step prompt schema, and the normalizer / validator below."""

    CHOICE = "choice"
    MULTIPLE_SELECT = "multiple_select"
    CONCEPT = "concept"
    FILL_IN_BLANK = "fill_in_blank"
    SHORT_ANSWER = "short_answer"
    WRITTEN = "written"
    CODING = "coding"


_VALID_QUESTION_TYPES: frozenset[str] = frozenset(qt.value for qt in QuestionType)
_TYPES_WITH_OPTIONS: frozenset[str] = frozenset(
    {QuestionType.CHOICE.value, QuestionType.MULTIPLE_SELECT.value}
)
_VALID_DIFFICULTIES = ("easy", "medium", "hard")
_CHOICE_KEYS = ("A", "B", "C", "D")
# Labeled option entries: ``A: 14`` / ``A. 14`` / ``A - 14`` / ``A-14`` /
# ``A- Paris``. A bare hyphen with no following space only separates when
# the value does not start with a letter, so ``A-extra`` stays ambiguous
# (repair) instead of silently becoming option A with text ``extra``,
# while numeric ``A-14`` and spaced text ``A- Paris`` keep working.
_LABELED_CHOICE_OPTION_RE = re.compile(
    r"^\s*([A-Da-d])\s*(?:[:：.)]\s*|\s+-\s+|-\s+|-\s*(?=\d)|-(?=[^A-Za-z\s]))(.+?)\s*$"
)
# Set on a parsed quiz payload when the raw model reply contained an exact
# duplicate JSON key (which ``json.loads`` would otherwise resolve silently
# by keeping the last value). ``_collect_quiz_issues`` turns it into a
# repair-triggering issue; the field never reaches the learner.
_DUPLICATE_JSON_KEYS_FIELD = "__duplicate_json_keys__"


def _parse_option_keys(raw: object) -> list[str]:
    """Option keys from a list (``["A", "C"]``) or a string (``"A,C"`` /
    ``"A、C"`` / ``"AC"``), deduped in A-D order. Any token outside A-D
    invalidates the whole answer (returns ``[]``) so the validator
    rejects it instead of silently grading against a truncated key."""
    tokens: list[str] = []
    if isinstance(raw, (list, tuple)):
        tokens = [str(item or "").strip().upper() for item in raw]
    elif isinstance(raw, str):
        text = raw.strip().upper()
        tokens = [t for t in re.split(r"[,;，、；\s]+", text) if t]
        if len(tokens) == 1 and len(tokens[0]) > 1 and set(tokens[0]) <= set(_CHOICE_KEYS):
            tokens = list(tokens[0])
    if any(token not in _CHOICE_KEYS for token in tokens):
        return []
    return [key for key in _CHOICE_KEYS if key in tokens]


_FILL_IN_BLANK_TOKEN = "____"
_CONCEPT_ANSWERS: frozenset[str] = frozenset({"true", "false"})


# ---------------------------------------------------------------------------
# Question-type whitelist helpers (used by ``run`` / ``_explore`` / ``_plan``).
#
# The pipeline accepts an optional ``question_types`` allow-list and an
# optional ``per_type_counts`` distribution so callers can constrain the
# planner to a subset of the canonical taxonomy (or fix the per-type
# breakdown). Both inputs are tolerant: anything outside the canonical set
# is silently dropped; non-positive counts are removed.
# ---------------------------------------------------------------------------


def _normalize_type_list(types: list[str] | None) -> list[str]:
    """Filter / dedup a caller-supplied ``question_types`` list.

    Returns an ordered list of canonical type names. Unknown entries are
    dropped silently; ``None`` and ``[]`` both yield ``[]`` which downstream
    treats as "any canonical type is fair game".
    """
    if not types:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for raw in types:
        if not isinstance(raw, str):
            continue
        normalized = raw.strip().lower()
        if normalized in _VALID_QUESTION_TYPES and normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
    return out


def _normalize_per_type_counts(counts: dict[str, int] | None, allowed: list[str]) -> dict[str, int]:
    """Validate and clamp a per-type count map.

    Keys outside the canonical taxonomy — or outside ``allowed`` when
    non-empty — are dropped. Non-positive values are dropped. Returns an
    empty dict when there's nothing usable, in which case the planner is
    free to distribute the requested total however it sees fit.
    """
    if not counts:
        return {}
    allowed_set = frozenset(allowed) if allowed else _VALID_QUESTION_TYPES
    cleaned: dict[str, int] = {}
    for key, value in counts.items():
        if not isinstance(key, str):
            continue
        normalized = key.strip().lower()
        if normalized not in allowed_set:
            continue
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if count > 0:
            cleaned[normalized] = count
    return cleaned


def _format_allowed_types(types: list[str]) -> str:
    """Render ``allowed_types`` for prompt injection. ``[]`` collapses to
    ``"auto"`` so the model knows it can pick freely."""
    return ", ".join(types) if types else "auto"


def _format_per_type_counts(counts: dict[str, int]) -> str:
    """Render ``per_type_counts`` for prompt injection. ``{}`` collapses to
    ``"auto"`` so the model knows the breakdown is its call."""
    if not counts:
        return "auto"
    return ", ".join(f"{key}={value}" for key, value in counts.items())


def _normalize_type_list(raw: list[str] | None) -> list[str]:
    """Coerce a user-supplied type list into the canonical taxonomy.

    Unknown values are dropped; duplicates collapse; order preserved
    relative to first appearance. Empty list means "any type".
    """
    if not raw:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        value = str(item or "").strip().lower()
        if value in _VALID_QUESTION_TYPES and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _normalize_per_type_counts(
    raw: dict[str, int] | None,
    allowed_types: list[str],
) -> dict[str, int]:
    """Coerce per-type quantity targets into the canonical taxonomy.

    Drops counts for types not in ``allowed_types`` (when non-empty) or
    not in the canonical taxonomy (when allowed_types is empty). Negative
    or non-integer values become 0. Empty dict means "let the planner
    distribute".
    """
    if not raw:
        return {}
    accepted: frozenset[str] = frozenset(allowed_types) if allowed_types else _VALID_QUESTION_TYPES
    out: dict[str, int] = {}
    for key, value in raw.items():
        canonical = str(key or "").strip().lower()
        if canonical not in accepted:
            continue
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if count > 0:
            out[canonical] = count
    return out


def _format_allowed_types(allowed_types: list[str]) -> str:
    """Prompt-side rendering of the allowed-types directive."""
    if not allowed_types:
        return "any (planner picks per question)"
    return ", ".join(f"``{t}``" for t in allowed_types)


def _format_per_type_counts(per_type_counts: dict[str, int]) -> str:
    """Prompt-side rendering of the per-type quantity directive."""
    if not per_type_counts:
        return "no per-type targets (planner distributes freely)"
    return ", ".join(f"{t}={n}" for t, n in per_type_counts.items())


def _apply_per_type_counts(
    templates: list[QuizTemplate], per_type_counts: dict[str, int]
) -> list[QuizTemplate]:
    """Retype planned templates so the quiz matches the requested type mix.

    The planner prompt asks for the exact per-type counts, but a model can
    still return, say, five ``choice`` templates for ``choice=3,
    fill_in_blank=2``. Templates keep their type while that type has quota
    left; the rest are reassigned, in order, to the types still short.
    Topics, order and difficulty are unchanged.
    """
    remaining = dict(per_type_counts)
    surplus: list[int] = []
    for index, template in enumerate(templates):
        if remaining.get(template.question_type, 0) > 0:
            remaining[template.question_type] -= 1
        else:
            surplus.append(index)
    missing = [qtype for qtype, count in remaining.items() for _ in range(count)]
    adjusted = list(templates)
    for index, qtype in zip(surplus, missing):
        adjusted[index] = replace(adjusted[index], question_type=qtype)
    return adjusted


def _parse_labeled_choice_options(raw_options: list[Any]) -> dict[str, str]:
    """Read the canonical A–D object from a labeled option list.

    Some models answer the repair prompt with ``["A: 14", "B: 17", "C: 18",
    "D: 20"]`` instead of the schema's object. That list is unambiguous only
    when every entry is a string carrying a distinct A–D label and all four
    labels are present. Anything else returns an empty mapping so the strict
    schema check still rejects it. Applies to both ``choice`` and
    ``multiple_select`` (adapted from #3813).
    """
    clean: dict[str, str] = {}
    for item in raw_options:
        if not isinstance(item, str):
            return {}
        match = _LABELED_CHOICE_OPTION_RE.match(item)
        if match is None:
            return {}
        key = match.group(1).upper()
        value = match.group(2).strip()
        if key in clean or not value:
            return {}
        clean[key] = value
    return clean if set(clean) == set(_CHOICE_KEYS) else {}


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class QuizTemplate:
    question_id: str
    topic: str
    question_type: str
    difficulty: str
    # ``source`` distinguishes templates the planner invents from templates
    # lifted out of an exam paper. ``mimic`` templates carry the original
    # text so the quiz step can shadow / paraphrase rather than invent.
    source: str = "custom"
    reference_question: str | None = None
    reference_answer: str | None = None


@dataclass(frozen=True)
class QuizPlan:
    analysis: str
    templates: list[QuizTemplate] = field(default_factory=list)


@dataclass(frozen=True)
class QuizHistoryEntry:
    """One prior quiz item the learner attempted in this session."""

    question: str
    question_type: str
    correct_answer: str
    user_answer: str
    is_correct: bool | None
    turn_id: str = ""


@dataclass
class QuizPair:
    """Final shape one question takes when emitted to the frontend.

    Mirrors the legacy ``QAPair`` shape so ``QuizViewer`` keeps rendering.
    """

    question_id: str
    question: str
    question_type: str
    correct_answer: str
    explanation: str
    options: dict[str, str] | None = None
    topic: str = ""
    difficulty: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# QuestionPipeline
# ---------------------------------------------------------------------------


class QuestionPipeline:
    """One-shot orchestrator: instantiate per turn, call :meth:`run` once."""

    def __init__(
        self,
        *,
        language: str = "en",
        kb_name: str | None = None,
        enabled_tools: list[str] | None = None,
        max_explore_iterations: int = DEFAULT_MAX_EXPLORE_ITERATIONS,
        max_quiz_iterations_per_question: int = DEFAULT_MAX_QUIZ_ITERATIONS_PER_QUESTION,
        runtime_config: dict[str, Any] | None = None,
    ) -> None:
        self.language = parse_language(language)
        # The legacy coordinator can still supply a single fallback. A real
        # turn carries the complete, user-selected scope in UnifiedContext.
        self.kb_name = (kb_name or "").strip() or None
        self._rag_kbs = [self.kb_name] if self.kb_name else []
        self._pageindex_tool_context: dict[str, PageIndexToolContext] | None = None
        self.enabled_tools = list(enabled_tools or [])
        self.runtime_config: dict[str, Any] = dict(runtime_config or {})

        # Pull the exploring sub-config. Direct kwargs win for callers that
        # don't go through ``build_question_runtime_config``; runtime_config
        # is the path the capability wires up.
        exploring_cfg = (
            self.runtime_config.get("exploring")
            if isinstance(self.runtime_config.get("exploring"), dict)
            else {}
        )
        cfg_max_iter = exploring_cfg.get("max_iterations")
        if isinstance(cfg_max_iter, int) and cfg_max_iter > 0:
            self.max_explore_iterations = max(1, int(cfg_max_iter))
        else:
            self.max_explore_iterations = max(1, int(max_explore_iterations))

        summarizer_cfg = (
            exploring_cfg.get("tool_summarizer")
            if isinstance(exploring_cfg.get("tool_summarizer"), dict)
            else {}
        )
        self._budgets = get_capability_params("question")
        summarizer_tokens = summarizer_cfg.get("max_tokens")
        if isinstance(summarizer_tokens, int) and summarizer_tokens > 0:
            # main.yaml still wins where a user already set it, so nobody's
            # existing configuration changes underneath them. New installs
            # reach the same number through agents.yaml like every other
            # budget.
            self.tool_summarizer_max_tokens = int(summarizer_tokens)
        else:
            self.tool_summarizer_max_tokens = int(self._budgets["tool_summarizer"]["max_tokens"])
        self.tool_summarizer_enabled = bool(summarizer_cfg.get("enabled", True))

        self.max_quiz_iterations_per_question = max(1, int(max_quiz_iterations_per_question))

        self.llm_config = get_llm_config()
        self.binding = getattr(self.llm_config, "binding", None) or "openai"
        self.model = getattr(self.llm_config, "model", None)
        self.reasoning_effort = getattr(self.llm_config, "reasoning_effort", None)
        self.client_config = LLMClientConfig(
            binding=self.binding,
            model=self.model,
            api_key=getattr(self.llm_config, "api_key", None),
            base_url=getattr(self.llm_config, "base_url", None),
            api_version=getattr(self.llm_config, "api_version", None),
            extra_headers=getattr(self.llm_config, "extra_headers", None) or None,
            reasoning_effort=self.reasoning_effort,
            wire_api=getattr(self.llm_config, "wire_api", None) or "auto",
            api_format=getattr(self.llm_config, "api_format", None) or "auto",
        )

        self.registry = get_tool_registry()
        self._tool_view: ProviderToolView | None = None
        self._deferred_loader: DeferredToolLoader | None = None
        self._admitted_tool_order: list[str] = []
        self._last_live_schemas: list[dict[str, Any]] | None = None
        self.usage = UsageTracker(model=self.model)
        self._optional_tools = default_optional_tools()
        self._temperature = 0.4

        try:
            self._prompts: dict[str, Any] = (
                get_prompt_manager().load_prompts(
                    module_name="question",
                    agent_name="pipeline",
                    language=self.language,
                )
                or {}
            )
        except Exception as exc:
            logger.warning("Failed to load question pipeline prompts: %s", exc)
            self._prompts = {}

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    async def run(
        self,
        *,
        context: UnifiedContext,
        user_message: str,
        num_questions: int,
        difficulty: str = "",
        question_types: list[str] | None = None,
        per_type_counts: dict[str, int] | None = None,
        conversation_context: str = "",
        attachments: list[Attachment] | None = None,
        quiz_history: list[QuizHistoryEntry] | None = None,
        templates_override: list[QuizTemplate] | None = None,
        stream: StreamBus,
    ) -> dict[str, Any]:
        """Drive the pipeline. ``templates_override`` is the mimic-mode hook:
        when caller supplies pre-built templates (e.g., extracted from an
        uploaded exam paper), Phase 1 (Explore) and Phase 2 (Plan) are
        skipped — we jump straight to per-question quizzing with the
        provided templates.

        ``question_types`` is the allowed-types whitelist (empty = any
        type). ``per_type_counts`` optionally pins how many questions of
        each type to produce; when supplied, it must sum to
        ``num_questions`` (caller's responsibility).
        """
        if templates_override is not None and not templates_override:
            raise ValueError(
                self._t(
                    "notices.mimic_empty",
                    default="No usable questions were found in the selected exam paper.",
                )
            )

        attachments = list(attachments or [])
        image_attachments = [a for a in attachments if getattr(a, "type", "") == "image"]
        quiz_history = list(quiz_history or [])
        requested = max(1, int(num_questions or 1))

        allowed_types = _normalize_type_list(question_types)
        counts = _normalize_per_type_counts(per_type_counts, allowed_types)

        client = build_openai_client(self.client_config)

        try:
            await self._prepare_pageindex_tools(context.knowledge_bases)
            await self._prepare_deferred_tools(context)
            return await self._run_inner(
                context=context,
                user_message=user_message,
                num_questions=requested,
                difficulty=str(difficulty or "").strip().lower(),
                allowed_types=allowed_types,
                per_type_counts=counts,
                conversation_context=conversation_context.strip(),
                attachments=attachments,
                image_attachments=image_attachments,
                quiz_history=quiz_history,
                templates_override=templates_override,
                stream=stream,
                client=client,
            )
        except Exception as exc:
            logger.exception("QuestionPipeline.run failed: %s", exc)
            await self._emit_visible_failure(stream, exc)
            raise

    async def _run_inner(
        self,
        *,
        context: UnifiedContext,
        user_message: str,
        num_questions: int,
        difficulty: str,
        allowed_types: list[str],
        per_type_counts: dict[str, int],
        conversation_context: str,
        attachments: list[Attachment],
        image_attachments: list[Attachment],
        quiz_history: list[QuizHistoryEntry],
        templates_override: list[QuizTemplate] | None,
        stream: StreamBus,
        client: Any,
    ) -> dict[str, Any]:
        is_mimic = templates_override is not None
        logger.info(
            "QuestionPipeline.run: lang=%s kb=%s tools=%s requested=%d "
            "explore_iter=%d quiz_iter/q=%d history=%d mode=%s",
            self.language,
            context.knowledge_bases or self._rag_kbs,
            self.enabled_tools,
            num_questions,
            self.max_explore_iterations,
            self.max_quiz_iterations_per_question,
            len(quiz_history),
            "mimic" if is_mimic else "custom",
        )

        finish_text = ""
        if is_mimic:
            # Mimic mode: templates come from an exam paper. We skip explore
            # + plan and synthesize a minimal Plan envelope so downstream
            # rendering / result code paths stay identical. ``exploration_trace``
            # is the empty marker so quiz prompts render a coherent section.
            exploration_trace = self._t("empty.no_exploration_trace")
            plan = QuizPlan(analysis="", templates=list(templates_override or []))
        else:
            # ----- Phase 1: Explore -----
            async with stream.stage(STAGE_EXPLORING, source=SOURCE):
                finish_text, exploration_trace = await self._explore(
                    context=context,
                    user_message=user_message,
                    num_questions=num_questions,
                    difficulty=difficulty,
                    allowed_types=allowed_types,
                    per_type_counts=per_type_counts,
                    conversation_context=conversation_context,
                    attachments=attachments,
                    image_attachments=image_attachments,
                    quiz_history=quiz_history,
                    stream=stream,
                    client=client,
                )

            # ----- Phase 2: Plan -----
            async with stream.stage(STAGE_PLANNING, source=SOURCE):
                plan = await self._plan(
                    user_message=user_message,
                    exploration_trace=exploration_trace,
                    num_questions=num_questions,
                    difficulty=difficulty,
                    allowed_types=allowed_types,
                    per_type_counts=per_type_counts,
                    stream=stream,
                    client=client,
                )

        # ----- Phase 3: Quiz (per-question) -----
        qa_pairs: list[QuizPair] = []
        failed_count = 0
        async with stream.stage(STAGE_QUIZZING, source=SOURCE):
            for index, template in enumerate(plan.templates):
                qa_pair = await self._quiz_one(
                    template=template,
                    question_number=index + 1,
                    total_questions=len(plan.templates),
                    exploration_trace=exploration_trace,
                    plan=plan,
                    previous_pairs=qa_pairs,
                    image_attachments=image_attachments,
                    context=context,
                    stream=stream,
                    client=client,
                )
                if qa_pair.metadata.get("issues"):
                    # Still invalid after repair: count it, but never publish
                    # it — a streamed/final card would be gradable against an
                    # answer key validation already rejected (e.g. duplicate
                    # JSON option keys resolved by keeping the last value).
                    failed_count += 1
                    continue
                await self._emit_quiz_question(
                    stream=stream,
                    qa_pair=qa_pair,
                    index=index,
                    total=len(plan.templates),
                )
                qa_pairs.append(qa_pair)

        if not qa_pairs:
            # No usable question: stream the retry notice as a content
            # event, not only inside the result payload. Chat rebuilds the
            # visible reply from content events and session persistence
            # captures the same events, so a payload-only notice would
            # leave the bubble (and the reloaded reply) showing just the
            # introduction with no quiz card behind it.
            await self._emit_all_questions_failed(stream, finish_text=finish_text)

        # ----- Result envelope -----
        result_payload = self._build_result_payload(
            plan,
            qa_pairs,
            is_mimic=is_mimic,
            finish_text=finish_text,
            failed_count=failed_count,
        )
        await emit_capability_result(stream, result_payload, source=SOURCE, usage=self.usage)
        return result_payload

    # ------------------------------------------------------------------
    # Phase 1: Explore
    # ------------------------------------------------------------------
    async def _explore(
        self,
        *,
        context: UnifiedContext,
        user_message: str,
        num_questions: int,
        difficulty: str,
        allowed_types: list[str],
        per_type_counts: dict[str, int],
        conversation_context: str,
        attachments: list[Attachment],
        image_attachments: list[Attachment],
        quiz_history: list[QuizHistoryEntry],
        stream: StreamBus,
        client: Any,
    ) -> tuple[str, str]:
        """Drive Phase 1 and return a ``(finish_text, exploration_trace)`` pair.

        ``finish_text`` is the user-facing exploration preface (already
        streamed to ``stream.content`` during the loop via
        ``stream_body_live=True``). It is **not** consumed by downstream
        phases. ``exploration_trace`` is the full reasoning + tool-call
        history serialized for the plan / quiz prompts; tool results
        embedded in it have already been replaced by the Tool Summarizer
        step's compressed output.
        """
        system_prompt = self._t(
            "explore.system",
            kb_note=self._kb_system_note(),
            tool_list=self._tool_list_text(context),
            num_questions=num_questions,
        )
        deferred_manifest = self._deferred_tools_manifest(context)
        if deferred_manifest:
            system_prompt = f"{system_prompt}\n\n{deferred_manifest}"
        from deeptutor.agents._shared.workspace_prompt import (
            workspace_system_note,
            workspace_turn_note,
        )

        # Same split as the chat loop: the standing workspace rules stay in
        # the system prompt (byte-stable across turns), the per-turn output
        # folder travels at the end of the user message.
        workspace_note = workspace_system_note(
            context, language=self.language, state_turn_path=False
        )
        if workspace_note:
            system_prompt = f"{system_prompt}\n\n{workspace_note}"
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t(
            "explore.user_template",
            user_message=user_message,
            num_questions=num_questions,
            allowed_types=_format_allowed_types(allowed_types),
            per_type_counts=_format_per_type_counts(per_type_counts),
            difficulty=difficulty or "auto",
            attachments_summary=self._render_attachments_summary(attachments),
            conversation_context=conversation_context or self._t("empty.no_conversation"),
            quiz_history=self._render_quiz_history(quiz_history),
        )
        turn_note = workspace_turn_note(context, language=self.language)
        if turn_note:
            user_prompt = f"{user_prompt}\n\n{turn_note}"
        messages = self._build_system_user_messages(
            system_prompt, user_prompt, image_attachments=image_attachments
        )
        # Capture the initial-message count so the trace renderer can skip
        # them: only post-system+user iteration messages constitute the
        # exploration trace passed downstream.
        initial_message_count = len(messages)

        tool_schemas = (
            self._build_llm_tool_schemas(context) if self._use_native_tools(context) else None
        )

        host = _ExploreLoopHost(
            pipeline=self,
            stream=stream,
            context=context,
            client=client,
            tool_schemas=tool_schemas,
        )
        outcome = await run_agentic_loop(
            initial_messages=messages,
            protocol=_PROTOCOL_EXPLORE,
            client=client,
            model=self.model,
            completion_kwargs=self._completion_kwargs(self._budgets["answering"]["max_tokens"]),
            binding=self.binding,
            tool_schemas=tool_schemas,
            stream=stream,
            source=SOURCE,
            stage=STAGE_EXPLORING,
            max_iterations=self.max_explore_iterations,
            host=host,
            usage=self.usage,
            stream_body_live=True,
            eager_sub_trace=True,
        )
        finish_text = (outcome.final_text or "").strip()
        exploration_trace = self._render_exploration_trace(
            outcome.messages[initial_message_count:],
            finish_text=finish_text,
        )
        return finish_text, exploration_trace

    # ------------------------------------------------------------------
    # Phase 2: Plan
    # ------------------------------------------------------------------
    async def _plan(
        self,
        *,
        user_message: str,
        exploration_trace: str,
        num_questions: int,
        difficulty: str,
        allowed_types: list[str],
        per_type_counts: dict[str, int],
        stream: StreamBus,
        client: Any,
    ) -> QuizPlan:
        system_prompt = self._t("plan.system", num_questions=num_questions)
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t(
            "plan.user_template",
            user_message=user_message,
            exploration_trace=exploration_trace or self._t("empty.no_exploration_trace"),
            num_questions=num_questions,
            allowed_types=_format_allowed_types(allowed_types),
            per_type_counts=_format_per_type_counts(per_type_counts),
            difficulty=difficulty or "auto",
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root="quiz-plan",
            label=self._t("labels.plan", default="Plan"),
            stage=STAGE_PLANNING,
            call_kind="llm_planning",
            trace_role="plan",
            trace_group="plan",
        )
        step = await self._run_labeled_step(
            client=client,
            messages=messages,
            tool_schemas=None,
            protocol=_PROTOCOL_PLAN,
            stream=stream,
            stage=STAGE_PLANNING,
            iter_meta=iter_meta,
            max_tokens=self._budgets["planning"]["max_tokens"],
        )
        if step.reasoning_only:
            # The round was all thinking and no plan. Parsing it would hand
            # back an empty object indistinguishable from a model that had
            # nothing to say, and phase 3 iterates the templates — so a quiz
            # of zero questions would ship with no error anywhere (#1318).
            # Ask once more with thinking turned down, which is what frees
            # the budget for the answer.
            await stream.progress(
                self._t(
                    "notices.plan_reasoning_retry",
                    default=(
                        "The planner spent its whole budget reasoning; "
                        "asking again with less thinking."
                    ),
                ),
                source=SOURCE,
                stage=STAGE_PLANNING,
                metadata={"trace_kind": "warning"},
            )
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_PLAN,
                stream=stream,
                stage=STAGE_PLANNING,
                iter_meta=iter_meta,
                max_tokens=self._budgets["planning"]["max_tokens"],
                reasoning_effort=RETRY_REASONING_EFFORT,
            )
        plan = self._parse_plan(
            step.text,
            requested=num_questions,
            allowed_types=allowed_types,
            target_difficulty=difficulty,
            per_type_counts=per_type_counts,
        )
        if not plan.templates:
            # The retry above already gave a starved planner its second pass.
            # Still nothing means phase 3 would iterate an empty list and ship
            # a quiz of zero questions with no error anywhere — the shape
            # #1318 took. Fail where the cause is still legible.
            raise RuntimeError(self._t("notices.plan_unusable"))
        if len(plan.templates) < num_questions:
            # Fewer than asked is a smaller quiz, not a broken one: the
            # learner would rather answer three real questions than read a
            # failure. `_parse_plan` already caps the other direction.
            await stream.progress(
                self._t(
                    "notices.plan_count_mismatch",
                    got=len(plan.templates),
                    requested=num_questions,
                ),
                source=SOURCE,
                stage=STAGE_PLANNING,
                metadata={"trace_kind": "warning"},
            )
        return plan

    def _parse_plan(
        self,
        raw: str,
        *,
        requested: int,
        allowed_types: list[str],
        target_difficulty: str,
        per_type_counts: dict[str, int] | None = None,
    ) -> QuizPlan:
        data = parse_json_response(raw, logger_instance=logger, fallback={})
        if not isinstance(data, dict) or not data:
            return QuizPlan(analysis="", templates=[])
        analysis = str(data.get("analysis", "") or "")

        raw_items: list[Any]
        if isinstance(data.get("templates"), list):
            raw_items = list(data["templates"])
        elif isinstance(data.get("ideas"), list):
            raw_items = list(data["ideas"])
        else:
            raw_items = []

        # If the caller restricted types, the plan must only use that set.
        # Otherwise fall back to the full canonical taxonomy.
        allowed_set: frozenset[str] = (
            frozenset(allowed_types) if allowed_types else _VALID_QUESTION_TYPES
        )
        # The chosen fallback when the planner emits an out-of-set type:
        # prefer SHORT_ANSWER (concept-style Q&A) when allowed, else first
        # allowed type, else WRITTEN as a global default.
        if QuestionType.SHORT_ANSWER.value in allowed_set:
            fallback_type = QuestionType.SHORT_ANSWER.value
        elif allowed_set:
            fallback_type = next(iter(allowed_set))
        else:
            fallback_type = QuestionType.WRITTEN.value

        templates: list[QuizTemplate] = []
        seen_topics: set[str] = set()
        for idx, item in enumerate(raw_items, 1):
            if not isinstance(item, dict):
                continue
            topic = str(item.get("topic") or item.get("concentration") or "").strip()
            if not topic or topic.lower() in seen_topics:
                continue
            seen_topics.add(topic.lower())

            qtype_raw = str(item.get("question_type", "")).strip().lower()
            qtype = qtype_raw if qtype_raw in allowed_set else fallback_type

            diff_raw = str(item.get("difficulty", "")).strip().lower()
            diff = target_difficulty or diff_raw
            diff = diff if diff in _VALID_DIFFICULTIES else "medium"

            templates.append(
                QuizTemplate(
                    question_id=f"q_{len(templates) + 1}",
                    topic=topic,
                    question_type=qtype,
                    difficulty=diff,
                )
            )
            if len(templates) >= requested:
                break
        if per_type_counts:
            templates = _apply_per_type_counts(templates, per_type_counts)
        return QuizPlan(analysis=analysis, templates=templates)

    # ------------------------------------------------------------------
    # Phase 3: Quiz (one question)
    # ------------------------------------------------------------------
    async def _quiz_one(
        self,
        *,
        template: QuizTemplate,
        question_number: int,
        total_questions: int,
        exploration_trace: str,
        plan: QuizPlan,
        previous_pairs: list[QuizPair],
        image_attachments: list[Attachment],
        context: UnifiedContext,
        stream: StreamBus,
        client: Any,
    ) -> QuizPair:
        # The system prompt is identical for every question of a turn so the
        # questions share one cached prefix; everything that differs per
        # question (its number and template) lives in the user message, after
        # the shared exploration trace and plan.
        system_prompt = self._t(
            "quiz_step.system",
            kb_note=self._kb_system_note(),
            tool_list=self._tool_list_text(context),
        )
        deferred_manifest = self._deferred_tools_manifest(context)
        if deferred_manifest:
            system_prompt = f"{system_prompt}\n\n{deferred_manifest}"
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t(
            "quiz_step.user_template",
            question_number=question_number,
            total_questions=total_questions,
            question_id=template.question_id,
            topic=template.topic,
            question_type=template.question_type,
            difficulty=template.difficulty,
            exploration_trace=exploration_trace or self._t("empty.no_exploration_trace"),
            plan_summary=self._render_plan_summary(plan),
            previous_questions=self._render_previous_questions(previous_pairs),
            reference_block=self._render_reference_block(template),
        )
        messages = self._build_system_user_messages(
            system_prompt, user_prompt, image_attachments=image_attachments
        )

        tool_schemas = (
            self._build_llm_tool_schemas(context) if self._use_native_tools(context) else None
        )
        host = _QuizLoopHost(
            pipeline=self,
            template=template,
            stream=stream,
            context=context,
            client=client,
            tool_schemas=tool_schemas,
        )
        outcome = await run_agentic_loop(
            initial_messages=messages,
            protocol=_PROTOCOL_QUIZ,
            client=client,
            model=self.model,
            completion_kwargs=self._completion_kwargs(self._budgets["quiz_finish"]["max_tokens"]),
            binding=self.binding,
            tool_schemas=tool_schemas,
            stream=stream,
            source=SOURCE,
            stage=STAGE_QUIZZING,
            max_iterations=self.max_quiz_iterations_per_question,
            host=host,
            usage=self.usage,
            stream_body_live=False,
            eager_sub_trace=True,
        )
        payload = self._parse_quiz_payload(outcome.final_text)
        normalized = self._normalize_quiz_payload(template, payload)
        issues = await self._check_quiz(template, normalized, stream, client)
        if issues:
            await stream.progress(
                self._t("notices.repair_attempted"),
                source=SOURCE,
                stage=STAGE_QUIZZING,
                metadata={"trace_kind": "warning"},
            )
            repaired = await self._repair_quiz_payload(
                template=template,
                payload=normalized,
                issues=issues,
                stream=stream,
                client=client,
            )
            if repaired:
                normalized = self._normalize_quiz_payload(template, repaired)
                issues = await self._check_quiz(template, normalized, stream, client)
            if issues:
                await stream.progress(
                    self._t("notices.repair_failed"),
                    source=SOURCE,
                    stage=STAGE_QUIZZING,
                    metadata={"trace_kind": "warning"},
                )
        return self._payload_to_qa_pair(template, normalized, issues=issues)

    async def _check_quiz(
        self, template: QuizTemplate, payload: dict[str, Any], stream: StreamBus, client: Any
    ) -> list[str]:
        """Spend a separate solve only on well-formed, objectively gradable questions."""
        issues = self._collect_quiz_issues(template, payload)
        if issues or self.runtime_config.get("verify_answer_keys") is not True:
            return issues
        if template.question_type not in (
            *_TYPES_WITH_OPTIONS,
            QuestionType.FILL_IN_BLANK.value,
            QuestionType.CONCEPT.value,
        ):
            return []

        # No solution, explanation, generator history or reviewer tools.
        item = {k: payload[k] for k in ("question_type", "question", "options") if k in payload}
        messages = self._build_system_user_messages(
            self._t("verify.system"), json.dumps(item, ensure_ascii=False)
        )
        meta = self._build_simple_trace_meta(
            call_id_root=f"quiz-verify-{template.question_id}",
            label=self._t("labels.verify"),
            stage=STAGE_QUIZZING,
            call_kind="llm_reasoning",
            trace_role="thought",
            trace_group=TRACE_GROUP_QUIZ,
            question_id=template.question_id,
        )
        try:
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_REPAIR,
                stream=stream,
                stage=STAGE_QUIZZING,
                iter_meta=meta,
                max_tokens=self._budgets["repair"]["max_tokens"],
            )
        except Exception:
            logger.warning(
                "Independent quiz solve failed for %s", template.question_id, exc_info=True
            )
            return ["answer_key_unconfirmed"]
        reply = self._parse_quiz_payload(step.text)
        answer = reply.get("correct_answer")
        if (
            not isinstance(answer, str)
            or not answer.strip()
            or reply.get(_DUPLICATE_JSON_KEYS_FIELD)
        ):
            return ["answer_key_unconfirmed"]
        expected = payload["correct_answer"].strip()
        actual = answer.strip()
        if template.question_type == QuestionType.MULTIPLE_SELECT.value:
            actual = ",".join(_parse_option_keys(actual))
        if template.question_type != QuestionType.FILL_IN_BLANK.value:
            actual, expected = actual.upper(), expected.upper()
        return [] if actual == expected else ["answer_key_unconfirmed"]

    async def _repair_quiz_payload(
        self,
        *,
        template: QuizTemplate,
        payload: dict[str, Any],
        issues: list[str],
        stream: StreamBus,
        client: Any,
    ) -> dict[str, Any] | None:
        system_prompt = append_language_directive(
            self._t("repair.system"),
            self.language,
        )
        # Internal diagnostics (e.g. duplicate-key names) are not part of
        # the model payload: never show them to the repair model, or it may
        # echo the marker back and poison an otherwise clean repair.
        model_payload = {
            key: value for key, value in payload.items() if key != _DUPLICATE_JSON_KEYS_FIELD
        }
        user_prompt = self._t(
            "repair.user_template",
            question_id=template.question_id,
            topic=template.topic,
            question_type=template.question_type,
            difficulty=template.difficulty,
            invalid_payload=json.dumps(model_payload, ensure_ascii=False, indent=2),
            issues=json.dumps(issues, ensure_ascii=False),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root=f"quiz-repair-{template.question_id}",
            label=self._t("labels.repair", default="Repair question format"),
            stage=STAGE_QUIZZING,
            call_kind="llm_reasoning",
            trace_role="thought",
            trace_group=TRACE_GROUP_QUIZ,
            question_id=template.question_id,
        )
        # Repair uses a FINISH-only protocol so the host's existing parser
        # path can re-use ``_parse_quiz_payload`` on the buffered text.
        step = await self._run_labeled_step(
            client=client,
            messages=messages,
            tool_schemas=None,
            protocol=_PROTOCOL_REPAIR,
            stream=stream,
            stage=STAGE_QUIZZING,
            iter_meta=iter_meta,
            max_tokens=self._budgets["repair"]["max_tokens"],
        )
        if step.reasoning_only:
            # The round that exists to rescue a starved question is itself an
            # LLM round and starves the same way (#1508), and nothing after it
            # will ever ask again. Turn the thinking down, once.
            await stream.progress(
                self._t(
                    "notices.repair_reasoning_retry",
                    default=(
                        "The repair round spent its whole budget reasoning; "
                        "asking again with less thinking."
                    ),
                ),
                source=SOURCE,
                stage=STAGE_QUIZZING,
                metadata={"trace_kind": "warning"},
            )
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_REPAIR,
                stream=stream,
                stage=STAGE_QUIZZING,
                iter_meta=iter_meta,
                max_tokens=self._budgets["repair"]["max_tokens"],
                reasoning_effort=RETRY_REASONING_EFFORT,
            )
        return self._parse_quiz_payload(step.text)

    # ------------------------------------------------------------------
    # Tool Summarizer (Phase 1 reflection over a single tool_result)
    # ------------------------------------------------------------------
    async def _summarize_tool_result(
        self,
        *,
        tool_name: str,
        tool_result: str,
        iteration: int,
        stream: StreamBus,
        client: Any,
    ) -> str | None:
        """Run one main-model LLM call that compresses ``tool_result`` into a
        concise summary (bounding oversized inputs at
        ``TOOL_SUMMARIZER_MAX_INPUT_CHARS`` and appending a disclosure note
        when truncation occurs). The summary is streamed live to the trace
        panel under a "Reflecting..." sub-trace node and returned to the
        caller, which then substitutes it for the raw result in the loop's
        message buffer.

        Returns ``None`` on failure / empty input so the caller can keep the
        raw result instead.
        """
        text = (tool_result or "").strip()
        if not text:
            return None

        bounded_text, omitted_chars, omitted_region = _truncate_summarizer_input(
            text, TOOL_SUMMARIZER_MAX_INPUT_CHARS
        )

        system_prompt = self._t("tool_summarizer.system")
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t("tool_summarizer.user_template", tool_result=bounded_text)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        call_id = new_call_id(f"quiz-reflect-iter-{iteration}-{tool_name or 'tool'}")
        meta = build_trace_metadata(
            call_id=call_id,
            phase=STAGE_EXPLORING,
            label=self._t("labels.reflecting", default="DeepTutor Reflecting..."),
            call_kind="tool_result_reflection",
            trace_id=call_id,
            trace_role="reflection",
            trace_group="reflection",
            tool=tool_name,
            iteration=iteration,
        )
        # Open the sub-trace card before the LLM stream starts so the panel
        # registers the "Reflecting..." node immediately.
        await stream.progress(
            self._t("labels.reflecting", default="DeepTutor Reflecting..."),
            source=SOURCE,
            stage=STAGE_EXPLORING,
            metadata=merge_trace_metadata(
                meta, {"trace_kind": "call_status", "call_state": "running"}
            ),
        )

        chunks: list[str] = []
        # Keep the latest valid usage frame only — some providers emit usage on
        # multiple stream chunks; recording each one would N× inflate calls.
        usage_seen = None
        try:
            # ``build_completion_kwargs`` returns generation/provider kwargs;
            # ``model``/``messages``/``stream`` must be added explicitly
            # (mirrors how ``run_labeled_step`` composes its create call).
            # Keep construction inside the protected block so config failures
            # still close the opened "running" reflection card cleanly.
            kwargs: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "stream": True,
                **build_completion_kwargs(
                    temperature=TOOL_SUMMARIZER_TEMPERATURE,
                    model=self.model,
                    max_tokens=self.tool_summarizer_max_tokens,
                    binding=self.binding,
                    reasoning_effort=self.reasoning_effort,
                ),
            }
            kwargs["stream_options"] = {"include_usage": True}

            async def _create_response_stream() -> Any:
                try:
                    return await client.chat.completions.create(**kwargs)
                except Exception as create_exc:
                    if not is_stream_options_unsupported(create_exc):
                        raise
                    # Provider rejected ``stream_options``; retry once without it
                    # (same fallback as ``agent_loop`` / ``labeled_step``).
                    retry_kwargs = dict(kwargs)
                    retry_kwargs.pop("stream_options", None)
                    return await client.chat.completions.create(**retry_kwargs)

            idle_timeout_s = get_stream_idle_timeout_seconds()
            response_stream: Any = None
            stream_iter: Any = None
            finish_reason_seen: str | None = None
            terminal_usage_seen = False
            usage_trailer_deadline: float | None = None
            loop = asyncio.get_running_loop()
            try:
                try:
                    async with asyncio.timeout(idle_timeout_s):
                        response_stream = await _create_response_stream()
                except TimeoutError:
                    raise LLMProviderTransportError(
                        "The model provider connection timed out."
                    ) from None

                stream_iter = response_stream.__aiter__()
                while True:
                    timeout: float = idle_timeout_s
                    if finish_reason_seen is not None:
                        if self.usage is None or terminal_usage_seen:
                            break
                        if usage_trailer_deadline is None:
                            usage_trailer_deadline = loop.time() + _USAGE_TRAILER_GRACE_TIMEOUT_S
                        remaining = usage_trailer_deadline - loop.time()
                        if remaining <= 0:
                            break
                        timeout = remaining

                    try:
                        async with asyncio.timeout(timeout):
                            chunk = await stream_iter.__anext__()
                    except StopAsyncIteration:
                        break
                    except TimeoutError:
                        if finish_reason_seen is not None:
                            break
                        raise LLMProviderTransportError(
                            "The model provider stream timed out."
                        ) from None

                    already_terminal = finish_reason_seen is not None
                    choices = getattr(chunk, "choices", None) or []
                    choice = choices[0] if choices else None
                    normalized_reason = (
                        str(getattr(choice, "finish_reason", None) or "").strip().lower()
                        if choice is not None
                        else ""
                    )
                    if normalized_reason == "error":
                        raise LLMProviderTransportError("The model provider returned an error.")
                    if normalized_reason and not already_terminal:
                        finish_reason_seen = normalized_reason

                    usage_frame = getattr(chunk, "usage", None)
                    if usage_frame is not None and token_counts(usage_frame):
                        usage_seen = usage_frame
                        if finish_reason_seen is not None:
                            terminal_usage_seen = True

                    if already_terminal or choice is None:
                        continue
                    delta = getattr(choice, "delta", None)
                    if delta is None:
                        continue
                    text_chunk = getattr(delta, "content", None) or ""
                    if not text_chunk:
                        continue
                    chunks.append(text_chunk)
                    await stream.thinking(
                        text_chunk,
                        source=SOURCE,
                        stage=STAGE_EXPLORING,
                        metadata=merge_trace_metadata(meta, {"trace_kind": "llm_chunk"}),
                    )
            finally:
                try:
                    await _close_stream_handle(response_stream)
                finally:
                    if stream_iter is not None and stream_iter is not response_stream:
                        await _close_stream_handle(stream_iter)
        except Exception as exc:
            error_text = str(exc).strip() or type(exc).__name__
            logger.warning("Tool summarizer failed for %s: %s", tool_name, error_text)
            await stream.progress(
                self._t(
                    "notices.tool_summarizer_failed",
                    error=error_text,
                    default=(
                        f"Tool summarizer could not produce a summary ({error_text}); "
                        "passing raw tool result forward."
                    ),
                ),
                source=SOURCE,
                stage=STAGE_EXPLORING,
                metadata=merge_trace_metadata(
                    meta, {"trace_kind": "warning", "call_state": "error"}
                ),
            )
            return None

        # Zero-char defaults: the summarizer has no estimate fallback.
        record_streamed_usage(
            self.usage, usage_seen, agent_name="tool_summarizer", stage=f"tool:{tool_name}"
        )
        await stream.progress(
            "",
            source=SOURCE,
            stage=STAGE_EXPLORING,
            metadata=merge_trace_metadata(
                meta, {"trace_kind": "call_status", "call_state": "complete"}
            ),
        )

        summary = "".join(chunks).strip()
        if not summary:
            return None
        if omitted_chars > 0:
            retained_chars = len(text) - omitted_chars
            summary = (
                f"{summary}\n\n"
                f"[Note: raw tool output was truncated to {retained_chars} of "
                f"{len(text)} original characters before summarization; {omitted_chars} "
                f"{omitted_region} characters were omitted.]"
            )
        return summary

    # ------------------------------------------------------------------
    # Exploration trace serialization (Phase 1 → Phase 2/3 hand-off)
    # ------------------------------------------------------------------
    def _render_exploration_trace(
        self,
        loop_messages: list[dict[str, Any]],
        *,
        finish_text: str,
    ) -> str:
        """Serialize the explore loop's post-initial messages into a
        markdown blob consumed by the plan + quiz prompts.

        Tool results in ``loop_messages`` have already been replaced by the
        Tool Summarizer's output (the explore host substitutes them inside
        ``dispatch_tools``), so this renderer never has to compress anything
        — it just lays the buffer out in a readable form.

        The final FINISH assistant message is included as a labeled "final
        exploration preface" block so the planner can read the same closing
        synthesis the user saw, while still having every preceding tool
        result + thought to draw on.
        """
        if not loop_messages and not finish_text:
            return self._t("empty.no_exploration_trace")

        blocks: list[str] = []
        iteration = 0
        # Map tool_call_id → invoked function name so tool messages can
        # surface a human-readable label even though the role=tool message
        # itself only carries the id.
        tool_call_names: dict[str, str] = {}

        for message in loop_messages:
            role = message.get("role")
            content = (message.get("content") or "").strip()

            if role == "assistant":
                tool_calls = message.get("tool_calls") or []
                if tool_calls:
                    iteration += 1
                    for tc in tool_calls:
                        function = tc.get("function") or {}
                        name = function.get("name") or "tool"
                        tc_id = tc.get("id") or ""
                        if tc_id:
                            tool_call_names[tc_id] = name
                        raw_args = function.get("arguments") or "{}"
                        try:
                            parsed_args = json.loads(raw_args)
                            args_display = json.dumps(parsed_args, ensure_ascii=False, indent=2)
                        except Exception:
                            args_display = str(raw_args)
                        header = self._t(
                            "trace.iteration_tool_call",
                            n=iteration,
                            tool=name,
                            default=f"Iteration {iteration} — Tool call: {name}",
                        )
                        body_parts: list[str] = []
                        if content:
                            body_parts.append(content)
                        body_parts.append(f"Arguments:\n```json\n{args_display}\n```")
                        blocks.append(f"### {header}\n\n" + "\n\n".join(body_parts))
                    continue

                # Plain assistant content = a THINK iteration. Strip the
                # leading protocol label so downstream consumers don't have
                # to.
                if not content:
                    continue
                iteration += 1
                stripped = self._strip_protocol_label(content)
                header = self._t(
                    "trace.iteration_thought",
                    n=iteration,
                    default=f"Iteration {iteration} — Thought",
                )
                blocks.append(f"### {header}\n\n{stripped}")

            elif role == "tool":
                tc_id = message.get("tool_call_id") or ""
                name = tool_call_names.get(tc_id, "tool")
                header = self._t(
                    "trace.iteration_tool_result",
                    n=iteration,
                    tool=name,
                    default=f"Iteration {iteration} — Tool result (summarized): {name}",
                )
                blocks.append(f"### {header}\n\n{content or '(empty)'}")

            elif role == "user":
                # User-role messages inside the loop are protocol-repair
                # nudges or force-finish prompts injected by the host —
                # noise that downstream readers don't need.
                continue

        finish_label = self._t(
            "trace.finish_note", default="Final exploration preface (also shown to the user)"
        )
        if finish_text:
            blocks.append(f"### {finish_label}\n\n{finish_text.strip()}")

        return "\n\n".join(blocks) if blocks else self._t("empty.no_exploration_trace")

    @staticmethod
    def _strip_protocol_label(text: str) -> str:
        """Drop a leading ``THINK`` / ``TOOL`` / ``FINISH`` label so the trace
        rendering doesn't double up on protocol noise."""
        stripped = text.lstrip()
        for label in ("``THINK``", "``TOOL``", "``FINISH``"):
            if stripped.startswith(label):
                return stripped[len(label) :].lstrip("\n").lstrip()
        return text

    # ------------------------------------------------------------------
    # Incremental emission (per question)
    # ------------------------------------------------------------------
    async def _emit_quiz_question(
        self,
        *,
        stream: StreamBus,
        qa_pair: QuizPair,
        index: int,
        total: int,
    ) -> None:
        meta = build_trace_metadata(
            call_id=new_call_id(f"quiz-question-{index + 1}"),
            phase=STAGE_QUIZZING,
            label=f"{self._t('labels.quiz_step', default='Question')} {index + 1}",
            call_kind=CALL_KIND_QUIZ_QUESTION,
            trace_id=qa_pair.question_id,
            trace_role=TRACE_ROLE_QUIZ_QUESTION,
            trace_group=TRACE_GROUP_QUIZ,
            question_index=index,
            total_questions=total,
            qa_pair=self._qa_pair_to_dict(qa_pair),
        )
        await stream.content(
            self._render_question_markdown(qa_pair, index + 1),
            source=SOURCE,
            stage=STAGE_QUIZZING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    # ------------------------------------------------------------------
    # Final result envelope
    # ------------------------------------------------------------------
    def _all_questions_failed_notice(self) -> str:
        return self._t(
            "notices.all_questions_failed",
            default=(
                "I couldn't generate a usable question this time — "
                "the generated question failed validation and was "
                "skipped. Please try again, or narrow the topic."
            ),
        )

    async def _emit_all_questions_failed(self, stream: StreamBus, *, finish_text: str) -> None:
        call_id = new_call_id("quiz-all-failed")
        meta = build_trace_metadata(
            call_id=call_id,
            phase=STAGE_QUIZZING,
            label=self._t("labels.quiz_step", default="Question"),
            call_kind="llm_final_response",
            trace_id=call_id,
            trace_role="response",
            trace_group="stage",
        )
        notice = self._all_questions_failed_notice()
        # The introduction already streamed as content; append the notice
        # after a blank line so the visible/saved reply reads as one
        # message with each part exactly once.
        text = f"\n\n{notice}" if finish_text.strip() else notice
        await stream.content(
            text,
            source=SOURCE,
            stage=STAGE_QUIZZING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    def _build_result_payload(
        self,
        plan: QuizPlan,
        qa_pairs: list[QuizPair],
        *,
        is_mimic: bool = False,
        finish_text: str = "",
        failed_count: int | None = None,
    ) -> dict[str, Any]:
        """Compose the terminal envelope.

        On result-event arrival the frontend overwrites the chat bubble's
        body with ``response``. The QuizViewer renders the per-question
        cards from ``summary.results`` independently, **above** which it
        now stacks the response body — so we put ONLY the explore FINISH
        preface in ``response`` (no per-question markdown). Mimic mode
        has no Phase 1, so ``finish_text`` is empty and ``response``
        falls back to the rendered question summary so something still
        shows in the bubble even though the QuizViewer carries the same
        content.
        """
        # ``issues`` is what survives the repair attempt, so a non-empty list
        # means the question is still broken. Such items are counted as
        # failed but excluded from ``results``: publishing them would make
        # them gradable against a rejected answer key. ``error`` was read
        # here but is written nowhere, so an all-placeholder quiz reported
        # success=True / failed=0 and #1508 left no trace of having failed.
        valid_pairs = [qa for qa in qa_pairs if not qa.metadata.get("issues")]
        if failed_count is None:
            failed_count = len(qa_pairs) - len(valid_pairs)
        results = [
            {
                "qa_pair": self._qa_pair_to_dict(qa_pair),
                "metadata": dict(qa_pair.metadata),
            }
            for qa_pair in valid_pairs
        ]
        successful = len(valid_pairs)
        markdown = self._render_summary_markdown(valid_pairs)
        finish_block = finish_text.strip()
        if not valid_pairs:
            # Every question failed validation (and repair): there is no
            # quiz card to show, so the introduction must not stand alone
            # as the final reply. Say plainly that generation failed and
            # suggest retrying, keeping the streamed preface above it.
            notice = self._all_questions_failed_notice()
            response_body = f"{finish_block}\n\n{notice}" if finish_block else notice
        elif finish_block:
            # Custom mode: the user already watched FINISH stream into the
            # bubble. Keep that as the bubble's body so it doesn't disappear
            # when QuizViewer mounts. Question markdown lives in QuizViewer
            # — duplicating it here would render every question twice.
            response_body = finish_block
        else:
            # Mimic mode: no Phase 1 ran, so there's no streamed preface
            # to preserve. Fall back to the legacy summary markdown.
            response_body = markdown or "No questions generated."
        payload: dict[str, Any] = {
            "response": response_body,
            "summary": {
                "success": failed_count == 0 and bool(valid_pairs),
                "source": "exam" if is_mimic else "topic",
                "requested": len(plan.templates),
                "template_count": len(plan.templates),
                "completed": successful,
                "failed": failed_count,
                "templates": [self._template_to_dict(t) for t in plan.templates],
                "results": results,
                "analysis": plan.analysis,
            },
            "mode": "mimic" if is_mimic else "custom",
        }
        return payload

    # ------------------------------------------------------------------
    # Quiz payload parsing / validation / normalization
    # ------------------------------------------------------------------
    @staticmethod
    def _decode_json(text: str, *, raw: bool = False) -> Any:
        """Decode JSON, flagging exact duplicate keys instead of letting the
        decoder silently keep the last value.

        ``{"options": {"A": "original", ..., "A": "replacement"}}`` would
        otherwise overwrite option A before validation ever sees it. The
        payload content is preserved (so the repair prompt still shows the
        question) and the duplicate key names ride along under
        ``_DUPLICATE_JSON_KEYS_FIELD`` for ``_collect_quiz_issues``.
        """
        duplicates: list[str] = []

        def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            seen: set[str] = set()
            for key, _value in pairs:
                if key in seen and key not in duplicates:
                    duplicates.append(key)
                seen.add(key)
            return dict(pairs)

        if raw:
            parsed, _end = json.JSONDecoder(object_pairs_hook=_object).raw_decode(text)
        else:
            parsed = json.loads(text, object_pairs_hook=_object)
        if isinstance(parsed, dict):
            if duplicates:
                parsed[_DUPLICATE_JSON_KEYS_FIELD] = duplicates
            else:
                # A literal marker in the model reply is an echo of internal
                # diagnostics, not evidence of duplicate keys; drop it so a
                # clean repair cannot be invalidated by echoing it back.
                parsed.pop(_DUPLICATE_JSON_KEYS_FIELD, None)
        return parsed

    @classmethod
    def _parse_quiz_payload(cls, raw: str) -> dict[str, Any]:
        text = (raw or "").strip()
        if not text:
            return {}
        # ``question`` is Markdown and a coding answer is code, so a fence in the
        # reply can sit inside a field. A complete object is taken as it is
        # before any fence is read as a wrapper around the JSON.
        try:
            parsed = cls._decode_json(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
        # Strip a single fenced block if the model wrapped the JSON
        fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
        if fence:
            unwrapped = cls._first_json_object(fence.group(1).strip())
            if unwrapped:
                return unwrapped
        # No fence, or the wrapped object's own fences cut the match short.
        return cls._first_json_object(text)

    @classmethod
    def _first_json_object(cls, text: str) -> dict[str, Any]:
        try:
            parsed = cls._decode_json(text)
        except json.JSONDecodeError:
            # First JSON object only; trailing brace-prose must not extend the slice.
            start = text.find("{")
            if start == -1:
                return {}
            try:
                parsed = cls._decode_json(text[start:], raw=True)
            except json.JSONDecodeError:
                return {}
        return parsed if isinstance(parsed, dict) else {}

    @classmethod
    def _normalize_quiz_payload(
        cls, template: QuizTemplate, payload: dict[str, Any]
    ) -> dict[str, Any]:
        normalized = dict(payload or {})
        expected_type = template.question_type
        normalized["question_type"] = expected_type
        normalized["question"] = str(normalized.get("question", "") or "").strip()
        raw_answer = normalized.get("correct_answer", "")
        if expected_type == QuestionType.MULTIPLE_SELECT.value:
            # Accept a key list (["A", "C"]) or a string ("A,C" / "AC");
            # store the canonical sorted comma-joined form so every
            # downstream consumer keeps seeing a plain string.
            normalized["correct_answer"] = ",".join(_parse_option_keys(raw_answer))
        else:
            normalized["correct_answer"] = str(raw_answer or "").strip()
        normalized["explanation"] = str(normalized.get("explanation", "") or "").strip()

        raw_options = normalized.get("options")
        if expected_type in _TYPES_WITH_OPTIONS:
            clean: dict[str, str] = {}
            if isinstance(raw_options, dict):
                for key, value in raw_options.items():
                    # Reject unexpected/ambiguous keys (``E``, ``A-extra``,
                    # a second ``a``) instead of discarding or overwriting
                    # an option: an empty mapping fails validation and the
                    # payload goes to repair.
                    k = str(key or "").strip().upper()
                    v = str(value or "").strip()
                    if k not in _CHOICE_KEYS or k in clean or not v:
                        clean = {}
                        break
                    clean[k] = v
            elif isinstance(raw_options, (list, tuple)):
                clean = _parse_labeled_choice_options(list(raw_options))
            normalized["options"] = clean or None
            if expected_type == QuestionType.MULTIPLE_SELECT.value and clean:
                keys = [k for k in _parse_option_keys(normalized["correct_answer"]) if k in clean]
                normalized["correct_answer"] = ",".join(keys)
            elif clean and normalized["correct_answer"]:
                ans = normalized["correct_answer"].upper().strip()
                if ans in clean:
                    normalized["correct_answer"] = ans
                else:
                    answer = normalized["correct_answer"]
                    text_matches = [
                        key for key, value in clean.items() if answer.lower() == value.lower()
                    ]
                    match = re.fullmatch(
                        r"(?:\(([a-z])\)|([a-z])\s*[).:\-])(?:\s*(.*))?",
                        answer,
                        re.IGNORECASE,
                    )
                    if match:
                        key = (match.group(1) or match.group(2)).upper()
                        text = (match.group(3) or "").strip().lower()
                        if (
                            key in clean
                            and all(other == key for other in text_matches)
                            and (text_matches or not text or text == clean[key].strip().lower())
                        ):
                            normalized["correct_answer"] = key
                    elif len(text_matches) == 1:
                        normalized["correct_answer"] = text_matches[0]
        elif expected_type == QuestionType.CONCEPT.value:
            # Concept (T/F) answers ride through correct_answer as the lowercase
            # literal "true"/"false". Coerce any Chinese / casing variants the
            # model might emit before the rest of the pipeline sees them.
            normalized["options"] = None
            raw_ans = normalized["correct_answer"].lower()
            if raw_ans in {"true", "t", "对", "正确", "yes", "y", "1"}:
                normalized["correct_answer"] = "true"
            elif raw_ans in {"false", "f", "错", "错误", "no", "n", "0"}:
                normalized["correct_answer"] = "false"
        else:
            normalized["options"] = None
        return normalized

    @classmethod
    def _collect_quiz_issues(cls, template: QuizTemplate, payload: dict[str, Any]) -> list[str]:
        issues: list[str] = []
        question = str(payload.get("question") or "").strip()
        correct = str(payload.get("correct_answer") or "").strip()
        explanation = str(payload.get("explanation") or "").strip()
        options = payload.get("options")

        if not question:
            issues.append("missing_question")
        if not correct:
            issues.append("missing_correct_answer")
        if not explanation:
            issues.append("missing_explanation")
        if payload.get(_DUPLICATE_JSON_KEYS_FIELD):
            # The raw reply repeated a key (e.g. two ``"A"`` options); the
            # decoder kept the last value, so the item is ambiguous and must
            # go through repair instead of being accepted as-is.
            issues.append("duplicate_json_keys")

        qtype = template.question_type
        if qtype == QuestionType.CHOICE.value:
            if not isinstance(options, dict) or set(options.keys()) != set(_CHOICE_KEYS):
                issues.append("choice_options_must_be_a_to_d")
            if correct.upper() not in _CHOICE_KEYS:
                issues.append("choice_correct_answer_must_be_option_key")
        elif qtype == QuestionType.MULTIPLE_SELECT.value:
            if not isinstance(options, dict) or set(options.keys()) != set(_CHOICE_KEYS):
                issues.append("multiple_select_options_must_be_a_to_d")
            keys = _parse_option_keys(correct)
            if len(keys) < 2 or ",".join(keys) != correct.upper().replace(" ", ""):
                issues.append("multiple_select_correct_answer_must_be_option_keys")
        elif qtype == QuestionType.CONCEPT.value:
            if isinstance(options, dict) and options:
                issues.append("concept_must_not_have_options")
            if correct.lower() not in _CONCEPT_ANSWERS:
                issues.append("concept_correct_answer_must_be_true_or_false")
        elif qtype == QuestionType.FILL_IN_BLANK.value:
            if isinstance(options, dict) and options:
                issues.append("fill_in_blank_must_not_have_options")
            if question:
                blank_count = question.count(_FILL_IN_BLANK_TOKEN)
                if not blank_count:
                    issues.append("fill_in_blank_question_must_contain_blank_token")
                elif blank_count > 1:
                    # The generator prompt asks for exactly one blank and a
                    # single canonical answer, so a multi-blank question can
                    # never line up with the answer key.
                    issues.append("fill_in_blank_question_must_contain_single_blank")
        else:
            if isinstance(options, dict) and options:
                issues.append("non_choice_must_not_have_options")
            if correct.upper() in _CHOICE_KEYS and len(correct) == 1:
                issues.append("non_choice_correct_answer_looks_like_option_key")
        return issues

    def _payload_to_qa_pair(
        self,
        template: QuizTemplate,
        payload: dict[str, Any],
        *,
        issues: list[str],
    ) -> QuizPair:
        question = str(payload.get("question") or "").strip()
        if not question:
            question = f"[Generation failed] {template.topic}"
        if issues:
            # Unresolved validation failure: strip everything gradable so
            # the item cannot be answered against a rejected key even if
            # it reaches a renderer. Publication paths also drop it.
            return QuizPair(
                question_id=template.question_id,
                question=question,
                question_type=template.question_type,
                correct_answer="N/A",
                explanation="N/A",
                options=None,
                topic=template.topic,
                difficulty=template.difficulty,
                metadata={"issues": issues},
            )
        return QuizPair(
            question_id=template.question_id,
            question=question,
            question_type=template.question_type,
            correct_answer=str(payload.get("correct_answer") or "").strip() or "N/A",
            explanation=str(payload.get("explanation") or "").strip() or "N/A",
            options=payload.get("options") if isinstance(payload.get("options"), dict) else None,
            topic=template.topic,
            difficulty=template.difficulty,
            metadata={},
        )

    # ------------------------------------------------------------------
    # Forced-finish (max-iter recovery) — shared by explore + quiz
    # ------------------------------------------------------------------
    async def _force_finish(
        self,
        *,
        client: Any,
        messages: list[dict[str, Any]],
        stream: StreamBus,
        stage: str,
        trace_root: str,
        trace_extras: dict[str, Any],
        stream_body_live: bool,
        tool_schemas: list[dict[str, Any]] | None = None,
    ) -> tuple[str, bool, int]:
        # The loop's tools stay in the request so the forced round shares the
        # cached prefix of the rounds before it; the prompt tells the model to
        # stop calling tools. A tool call here is not dispatched: it fails the
        # attempt and gets the repair note.
        messages.append({"role": "user", "content": self._t("protocol.force_finish")})
        await stream.progress(
            self._t("notices.max_iterations_reached"),
            source=SOURCE,
            stage=stage,
            metadata={"trace_kind": "warning"},
        )
        calls = 0
        for attempt in range(FINALIZATION_REPAIR_ATTEMPTS):
            iter_meta = self._build_simple_trace_meta(
                call_id_root=f"{trace_root}-force-{attempt}",
                label=self._t("labels.reasoning", default="Reasoning"),
                stage=stage,
                **trace_extras,
            )
            final_meta = None
            if stream_body_live:
                final_call_id = new_call_id(f"{trace_root}-force-final-{attempt}")
                final_meta = build_trace_metadata(
                    call_id=final_call_id,
                    phase=stage,
                    label=self._t("labels.explore", default="Explore"),
                    call_kind="llm_final_response",
                    trace_id=final_call_id,
                    trace_role="response",
                    trace_group="stage",
                )
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=tool_schemas,
                protocol=_PROTOCOL_REPAIR,
                stream=stream,
                stage=stage,
                iter_meta=iter_meta,
                max_tokens=self._budgets["answering"]["max_tokens"],
                final_meta=final_meta,
            )
            calls += 1
            if step.label == LABEL_FINISH and not find_inline_labels(
                step.text, allowed_labels=_PROTOCOL_EXPLORE.allowed
            ):
                return step.text, True, calls
            content = step.text[:500]
            if step.tool_calls and not content.strip():
                # Anthropic rejects an empty text block next to the thinking
                # blocks, so the skipped call leaves a short note.
                content = self._t("protocol.force_finish_tool_call_skipped")
            messages.append(
                assistant_message(
                    content,
                    reasoning_content=step.reasoning_content,
                    thinking_blocks=list(step.thinking_blocks) or None,
                )
            )
            messages.append({"role": "user", "content": self._t("protocol.force_finish_repair")})
        return self._t("protocol.fallback_final"), False, calls

    # ------------------------------------------------------------------
    # Tool integration (mirrors chat's policy)
    # ------------------------------------------------------------------
    @property
    def tool_lookup(self) -> ToolLookup:
        """Registry this turn resolves and dispatches tools through.

        Returns the per-turn scoped view once :meth:`_prepare_deferred_tools`
        has resolved it, falling back to the PageIndex overlay or the base
        process registry when a caller or test skips preparation.
        """
        view = getattr(self, "_tool_view", None)
        if view is not None:
            return view.registry
        tool_context = getattr(self, "_pageindex_tool_context", None)
        if isinstance(tool_context, dict):
            if tool_context:
                return next(reversed(tool_context.values())).registry
            return self.registry
        if tool_context is not None:
            return tool_context.registry
        return self.registry

    def _attached_rag_kbs(self) -> list[str]:
        rag_kbs = getattr(self, "_rag_kbs", None)
        if rag_kbs is not None:
            return list(rag_kbs)
        kb_name = getattr(self, "kb_name", None)
        if kb_name and not getattr(self, "_pageindex_tool_context", None):
            return [kb_name]
        return []

    def _pageindex_tools(self) -> tuple[Any, ...]:
        """All PageIndex SDK tools prepared across attached PageIndex KBs."""
        tool_context = getattr(self, "_pageindex_tool_context", None)
        if not tool_context:
            return ()
        bundles = tool_context.values() if isinstance(tool_context, dict) else (tool_context,)
        tools: list[Any] = []
        for bundle in bundles:
            try:
                tools.extend(bundle.tools)
            except Exception:
                logger.warning(
                    "pageindex tool context unavailable; continuing without", exc_info=True
                )
        return tuple(tools)

    @staticmethod
    def _is_partner_turn(context: UnifiedContext) -> bool:
        return str((context.metadata or {}).get("source") or "") == "partner"

    @staticmethod
    def _current_user_id() -> str:
        return current_user_id()

    @staticmethod
    def _current_owner_id() -> str:
        return current_owner_id()

    def _tool_scope(self, context: UnifiedContext) -> ToolScope:
        """Per-turn policy inputs for the external-provider layer."""
        from deeptutor.services.workspace.resources import current_resources

        selected_mcp = current_resources().mcp
        raw_filter = (context.metadata or {}).get("mcp_tools_filter")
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

    @staticmethod
    def _exclusive_capability_active(context: UnifiedContext) -> bool:
        """True when a knowledge capability owns the turn (replaces the surface).

        Delegates to ``AgenticLoopPipeline._exclusive_capability_active`` so
        quiz and chat share the exact same exclusive-capability policy.
        """
        from deeptutor.agents.loop.pipeline import AgenticLoopPipeline

        return AgenticLoopPipeline._exclusive_capability_active(context)

    async def _prepare_deferred_tools(self, context: UnifiedContext) -> None:
        """Resolve this turn's external-provider (MCP / CLI) tool surface.

        Mirrors ``AgenticLoopPipeline._prepare_deferred_tools`` so the quiz
        pipeline shares the exact same authorization, workspace MCP selection,
        scoped registry enforcement, and ``load_tools`` progressive-disclosure
        loader.
        """
        pageindex_tools = self._pageindex_tools()
        refusal_message = self._t(
            "notices.tool_not_available",
            default=(
                "This tool is not available in this conversation. Only "
                "the tools listed in the prompt can be called."
            ),
        )
        if not can_use_native_tool_calling(
            binding=getattr(self, "binding", "") or "",
            model=getattr(self, "model", None),
        ):
            # A non-native model cannot call provider tools at all, so skip
            # connecting MCP servers / owner scopes purely to discard them.
            view = self._fallback_tool_view(pageindex_tools, refusal_message)
        else:
            try:
                view = await build_tool_view(
                    base_registry=self.registry,
                    scope=self._tool_scope(context),
                    language=self.language,
                    refusal_message=refusal_message,
                    overlay_tools=pageindex_tools,
                    preloaded_names=[tool.name for tool in pageindex_tools],
                )
            except Exception:
                logger.warning("deferred-tool preparation failed", exc_info=True)
                view = self._fallback_tool_view(pageindex_tools, refusal_message)
        self._tool_view = view
        self._deferred_loader = view.loader
        self._admitted_tool_order = []
        self._last_live_schemas = None

    def _fallback_tool_view(
        self,
        overlay_tools: tuple[Any, ...],
        refusal_message: str,
    ) -> ProviderToolView:
        """Fail-closed view that still keeps resource-bound overlay tools."""
        return degraded_tool_view(
            base_registry=self.registry,
            overlay_tools=overlay_tools,
            refusal_message=refusal_message,
        )

    def _deferred_provider_pool(self) -> list[Any]:
        view = getattr(self, "_tool_view", None)
        if view is None:
            return []
        return [tool for tool in view.pool if getattr(tool, "provider_kind", "") != "pageindex"]

    def _has_deferred_tools(self, context: UnifiedContext | None = None) -> bool:
        if getattr(self, "_deferred_loader", None) is None:
            return False
        if context is not None and self._exclusive_capability_active(context):
            return False  # The capability owns the surface; no catalog is shown.
        if not can_use_native_tool_calling(
            binding=getattr(self, "binding", "") or "",
            model=getattr(self, "model", None),
        ):
            return False
        lookup_get = getattr(self.tool_lookup, "get", None)
        if not callable(lookup_get) or lookup_get("load_tools") is None:
            return False
        return bool(self._deferred_provider_pool())

    def _deferred_tools_manifest(self, context: UnifiedContext) -> str:
        if not self._has_deferred_tools(context):
            return ""
        allowed_builtins = context.allowed_builtin_tools
        if allowed_builtins is not None and "load_tools" not in allowed_builtins:
            return ""
        view = getattr(self, "_tool_view", None)
        if view is None:
            return ""
        provider_pool = self._deferred_provider_pool()
        if len(provider_pool) == len(view.pool):
            return view.manifest
        return render_deferred_tools_manifest(provider_pool, language=self.language)

    async def _prepare_pageindex_tools(self, knowledge_bases: list[str] | None = None) -> None:
        """Partition each attached reference once, keeping workspace-qualified IDs intact."""
        from deeptutor.modules.catalog import require_module

        selected = dict.fromkeys(
            name.strip() for name in (knowledge_bases or [self.kb_name]) if name and name.strip()
        )
        self._rag_kbs = []
        self._pageindex_tool_context = None
        if not selected:
            return
        require_module("knowledge")
        from deeptutor.services.rag.pipelines.pageindex.tools import (
            build_pageindex_tool_context,
        )

        contexts: dict[str, PageIndexToolContext] = {}
        chained_registry: ToolLookup = self.registry
        for name in selected:
            tool_context = await build_pageindex_tool_context(
                name,
                base_registry=chained_registry,
                # Two Cloud KBs expose the same SDK method names. Give each
                # its own binding so source metadata stays with its library.
                namespace=f"kb{len(contexts) + 1}_" if contexts else "",
            )
            if tool_context is None:
                self._rag_kbs.append(name)
            else:
                contexts[name] = tool_context
                chained_registry = tool_context.registry
        self._pageindex_tool_context = contexts or None

    def _pageindex_tool_names(self) -> list[str]:
        return [tool.name for tool in self._pageindex_tools()]

    def _mount_flags(self, context: UnifiedContext) -> ToolMountFlags:
        return ToolMountFlags(
            has_kb=bool(self._attached_rag_kbs()),
            has_sources=bool(self._source_index(context)),
            has_memory=user_has_memory(),
            has_notebooks=user_has_notebooks(),
            has_question_bank=user_has_question_bank(),
            has_deferred_tools=self._has_deferred_tools(context),
            has_exec=exec_capability_available(),
        )

    def _resolved_tools(self, context: UnifiedContext) -> list[str]:
        is_partner = self._is_partner_turn(context)
        names = compose_enabled_tools(
            registry=self.tool_lookup,
            requested_tools=self.enabled_tools,
            optional_whitelist=self._optional_tools,
            mount_flags=self._mount_flags(context),
            builtin_whitelist=(
                set(context.allowed_builtin_tools)
                if context.allowed_builtin_tools is not None
                else None
            ),
            # Partners get the partner_* memory/history tools force-mounted and
            # chat's read_memory/write_memory suppressed, exactly as in chat.
            forced=PARTNER_BUILTIN_TOOL_NAMES if is_partner else (),
            suppressed=PARTNER_SUPPRESSED_TOOLS if is_partner else (),
        )
        resolved = list(dict.fromkeys([*names, *self._pageindex_tool_names()]))
        return drop_unconfigured_generation_tools(resolved)

    def _use_native_tools(self, context: UnifiedContext) -> bool:
        """Native tool calling is only worth enabling when (a) the binding /
        model actually supports it and (b) we have at least one tool to
        mount. Returning True with no tools would make the model improvise
        text-based "tool calls" since the prompt still mentions tools."""
        loader = getattr(self, "_deferred_loader", None)
        has_tools = bool(self._resolved_tools(context)) or bool(
            loader is not None and loader.loaded_names
        )
        return has_tools and can_use_native_tool_calling(binding=self.binding, model=self.model)

    @staticmethod
    def _schema_tool_name(schema: Any) -> str:
        if not isinstance(schema, dict):
            return ""
        function = schema.get("function")
        if not isinstance(function, dict):
            return ""
        return str(function.get("name") or "")

    def _attach_deferred_schemas(self, tool_schemas: list[dict[str, Any]]) -> None:
        """Append already-loaded deferred schemas, keep prior order, and bind live list."""
        view = getattr(self, "_tool_view", None)
        if view is None or view.loader is None:
            return
        admitted: list[str] = list(getattr(self, "_admitted_tool_order", None) or ())
        admitted_set = set(admitted)
        for schema in getattr(self, "_last_live_schemas", None) or ():
            name = self._schema_tool_name(schema)
            if name and name not in admitted_set:
                admitted.append(name)
                admitted_set.add(name)
        existing = {name for schema in tool_schemas if (name := self._schema_tool_name(schema))}
        for schema in view.loader.initial_schemas():
            name = self._schema_tool_name(schema)
            if name and name not in existing:
                tool_schemas.append(schema)
                existing.add(name)
        if admitted:
            order = {name: idx for idx, name in enumerate(admitted)}
            tool_schemas.sort(key=lambda item: order.get(self._schema_tool_name(item), len(order)))
        for schema in tool_schemas:
            name = self._schema_tool_name(schema)
            if name and name not in admitted_set:
                admitted.append(name)
                admitted_set.add(name)
        self._admitted_tool_order = admitted
        self._last_live_schemas = tool_schemas
        view.loader.bind_live_schemas(tool_schemas)

    def _build_llm_tool_schemas(self, context: UnifiedContext) -> list[dict[str, Any]]:
        schemas = self.tool_lookup.build_openai_schemas(self._resolved_tools(context))
        rag_kbs = self._attached_rag_kbs()
        source_ids = sorted((self._source_index(context) or {}).keys())
        for schema in schemas:
            function = schema.get("function") if isinstance(schema, dict) else None
            if not isinstance(function, dict):
                continue
            parameters = function.get("parameters") or {}
            if not isinstance(parameters, dict):
                continue
            properties = parameters.get("properties") or {}
            name = function.get("name")
            if name in _KB_TOOLS and isinstance(properties, dict):
                if name == "rag" and isinstance(properties.get("query"), dict):
                    properties["query"].setdefault("minLength", 1)
                kb_schema = properties.get("kb_name")
                if isinstance(kb_schema, dict) and rag_kbs:
                    kb_schema["enum"] = rag_kbs
            if name == "read_source" and isinstance(properties, dict):
                sid_schema = properties.get("source_id")
                if isinstance(sid_schema, dict) and source_ids:
                    sid_schema["enum"] = source_ids
            parameters["additionalProperties"] = False
        self._attach_deferred_schemas(schemas)
        return schemas

    def _augment_tool_kwargs(
        self,
        tool_name: str,
        args: dict[str, Any],
        context: UnifiedContext,
    ) -> dict[str, Any]:
        workspace = context.runtime.workspace
        task_dir = (
            Path(workspace.output_dir)
            if workspace is not None
            else fallback_task_dir_from_metadata(context, feature=FEATURE)
        )
        kwargs = bind_workspace_tool_runtime(
            tool_name,
            args,
            context,
            fallback_task_dir=task_dir,
            sandbox_user_id=self._current_user_id(),
        )
        if tool_name in _KB_TOOLS:
            # The schema guides a model, but only the runtime can enforce the
            # turn's scope. An ambiguous call must not silently read KB #1.
            rag_kbs = self._attached_rag_kbs()
            kwargs["_attached_kb_names"] = rag_kbs
            if len(rag_kbs) == 1:
                kwargs.setdefault("kb_name", rag_kbs[0])
            if tool_name == "rag":
                # Only the server may resolve the chosen reference to an
                # on-disk root and a bound retrieval provider.
                kwargs.pop("kb_base_dir", None)
                kwargs.pop("provider", None)
                kwargs.setdefault("mode", "hybrid")
        elif tool_name == "load_tools":
            kwargs["_tool_loader"] = getattr(self, "_deferred_loader", None)
        elif tool_name in {"reason", "brainstorm"}:
            kwargs.setdefault("context", context.user_message)
        elif tool_name == "web_search":
            kwargs.setdefault("query", context.user_message)
            if task_dir is not None:
                kwargs.setdefault("output_dir", str(task_dir / "web_search"))
        elif tool_name == "paper_search":
            kwargs.setdefault("max_results", 3)
            kwargs.setdefault("years_limit", 3)
            kwargs.setdefault("sort_by", "relevance")
        elif tool_name == "read_source":
            kwargs["source_index"] = self._source_index(context)
        elif tool_name == "save_favorite":
            kwargs["conversation_history"] = list(context.conversation_history or [])
            kwargs["current_user_message"] = context.user_message or ""
        return kwargs

    def _retrieve_trace_metadata(
        self,
        tool_meta: dict[str, Any],
        *,
        tool_name: str,
        tool_args: dict[str, Any],
    ) -> dict[str, Any] | None:
        if tool_name != "rag":
            return None
        return derive_trace_metadata(
            tool_meta,
            label=self._t("labels.retrieve", default="Retrieve"),
            call_kind="rag_retrieval",
            trace_role="retrieve",
            trace_group="retrieve",
            query=str(tool_args.get("query", "") or ""),
        )

    @staticmethod
    def _source_index(context: UnifiedContext) -> dict[str, str]:
        idx = context.metadata.get("source_index")
        return idx if isinstance(idx, dict) and idx else {}

    def _tool_list_text(self, context: UnifiedContext) -> str:
        text = self.tool_lookup.build_prompt_text(
            self._resolved_tools(context),
            format="list_with_usage",
            language=self.language,
        )
        return text or self._fallback_empty_tool_list()

    def _fallback_empty_tool_list(self) -> str:
        return "- 无" if self.language == "zh" else "- none"

    def _kb_system_note(self) -> str:
        notes = []
        rag_kbs = self._attached_rag_kbs()
        if rag_kbs:
            names = ", ".join(repr(name) for name in rag_kbs)
            notes.append(
                f"已挂载知识库：{names}。调用 rag 时，每次从中选一个名称填入 kb_name。"
                if self.language == "zh"
                else f"Attached knowledge bases: {names}. Use one of these names as kb_name per rag call."
            )
        pageindex_contexts = getattr(self, "_pageindex_tool_context", None)
        pageindex_items = (
            list(pageindex_contexts.items())
            if isinstance(pageindex_contexts, dict)
            else [(self.kb_name or "pageindex", pageindex_contexts)]
            if pageindex_contexts is not None
            else []
        )
        for name, tool_context in pageindex_items:
            docs = (
                "; ".join(
                    f"{document} (doc_id: {doc_id})"
                    for document, doc_id in sorted(tool_context.documents.items())
                )
                or "(no indexed documents)"
            )
            tools = ", ".join(tool.name for tool in tool_context.tools)
            instructions = tool_context.instructions.strip()
            if self.language == "zh":
                notes.append(
                    f"已挂载 PageIndex 知识库 {name!r}。请用这些工具读取此库：{tools}。"
                    f"文档：{docs}。不要用 rag 检索此库。"
                    + (f"\nPageIndex SDK 阅读说明：\n{instructions}" if instructions else "")
                )
            else:
                notes.append(
                    f"Attached PageIndex knowledge base: {name!r}. Read this library with "
                    f"{tools}. Documents: {docs}. Do not use rag for this library."
                    + (
                        f"\nPageIndex SDK reading instructions:\n{instructions}"
                        if instructions
                        else ""
                    )
                )
        if len(rag_kbs) + len(pageindex_items) > 1:
            notes.append(
                "按用户指定的范围取材，默认并行检索每个相关知识库，综合各库的有效证据出题。"
                if self.language == "zh"
                else "Unless the user narrows the scope, search each relevant library in "
                "parallel and draw on the evidence from all of them across the quiz."
            )
        return "\n".join(notes)

    # ------------------------------------------------------------------
    # LLM call helpers
    # ------------------------------------------------------------------
    def _completion_kwargs(
        self, max_tokens: int, reasoning_effort: str | None = None
    ) -> dict[str, Any]:
        # A structured retry may lower thinking, but must not turn it back on.
        if reasoning_effort == RETRY_REASONING_EFFORT:
            reasoning_effort = retry_effort_for(self.reasoning_effort)
        return build_completion_kwargs(
            temperature=self._temperature,
            model=self.model,
            max_tokens=max_tokens,
            binding=self.binding,
            # A step may turn thinking down for one call (a retry after the
            # model spent the whole budget on it); otherwise the configured
            # level stands.
            reasoning_effort=reasoning_effort or self.reasoning_effort,
        )

    async def _run_labeled_step(
        self,
        *,
        client: Any,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]] | None,
        protocol: LabelProtocol,
        stream: StreamBus,
        stage: str,
        iter_meta: dict[str, Any],
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        final_meta: dict[str, Any] | None = None,
        eager_sub_trace: bool = True,
    ) -> LabeledStepResult:
        if max_tokens is None:
            max_tokens = int(self._budgets["answering"]["max_tokens"])
        return await run_labeled_step(
            client=client,
            model=self.model,
            messages=messages,
            completion_kwargs=self._completion_kwargs(max_tokens, reasoning_effort),
            tool_schemas=tool_schemas,
            allowed_labels=protocol.allowed,
            final_labels=protocol.final,
            tool_label=protocol.tool_label,
            stream=stream,
            source=SOURCE,
            stage=stage,
            iter_meta=iter_meta,
            binding=self.binding,
            usage=self.usage,
            final_meta=final_meta,
            eager_sub_trace=eager_sub_trace,
        )

    # ------------------------------------------------------------------
    # Message + trace assembly
    # ------------------------------------------------------------------
    def _build_system_user_messages(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        image_attachments: list[Attachment] | None = None,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        if image_attachments:
            mm_result = prepare_multimodal_messages(
                messages, image_attachments, binding=self.binding, model=self.model
            )
            return mm_result.messages
        return messages

    def _build_simple_trace_meta(
        self,
        *,
        call_id_root: str,
        label: str,
        stage: str,
        call_kind: str = "llm_reasoning",
        trace_role: str = "thought",
        trace_group: str = "stage",
        **extra: Any,
    ) -> dict[str, Any]:
        call_id = new_call_id(call_id_root)
        return build_trace_metadata(
            call_id=call_id,
            phase=stage,
            label=label,
            call_kind=call_kind,
            trace_id=call_id,
            trace_role=trace_role,
            trace_group=trace_group,
            **extra,
        )

    # ------------------------------------------------------------------
    # Rendering helpers
    # ------------------------------------------------------------------
    def _render_attachments_summary(self, attachments: list[Attachment]) -> str:
        if not attachments:
            return self._t("empty.no_attachments")
        lines = []
        for att in attachments:
            name = getattr(att, "filename", "") or getattr(att, "type", "attachment")
            kind = getattr(att, "type", "")
            lines.append(f"- {name} ({kind})")
        return "\n".join(lines)

    def _render_quiz_history(self, history: list[QuizHistoryEntry]) -> str:
        if not history:
            return self._t("empty.no_quiz_history")
        lines = [
            (
                f"- ({entry.turn_id or '?'}) [{self._correctness_label(entry.is_correct)}] "
                f"{entry.question[:160]}"
                + (
                    f" — learner answer: {entry.user_answer[:80]}; "
                    f"reference: {entry.correct_answer[:80]}"
                    if entry.user_answer or entry.correct_answer
                    else ""
                )
            )
            for entry in history
        ]
        return "\n".join(lines)

    def _correctness_label(self, is_correct: bool | None) -> str:
        if is_correct is True:
            return "correct" if self.language != "zh" else "做对"
        if is_correct is False:
            return "incorrect" if self.language != "zh" else "做错"
        return "unknown" if self.language != "zh" else "未知"

    def _render_plan_summary(self, plan: QuizPlan) -> str:
        if not plan.templates:
            return "(empty plan)"
        lines = []
        if plan.analysis:
            lines.append(f"Analysis: {plan.analysis}")
        for template in plan.templates:
            lines.append(
                f"  - [{template.question_id}] ({template.question_type}/"
                f"{template.difficulty}) {template.topic}"
            )
        return "\n".join(lines)

    def _render_previous_questions(self, qa_pairs: list[QuizPair]) -> str:
        if not qa_pairs:
            return self._t("empty.no_previous_questions")
        return "\n".join(f"{i}. {qa.question}" for i, qa in enumerate(qa_pairs, 1))

    def _render_reference_block(self, template: QuizTemplate) -> str:
        """Mimic-mode reference block injected into ``quiz_step.user_template``.

        For ``custom`` templates this is the YAML-supplied empty marker so
        the LLM treats this as a generative task; for ``mimic`` templates
        we surface the original exam-paper question (and reference answer
        when present) so the LLM shadows the source's style and difficulty
        rather than inventing a fresh stem.
        """
        if template.source != "mimic":
            return self._t("empty.no_reference")
        reference_q = (template.reference_question or "").strip()
        reference_a = (template.reference_answer or "").strip()
        if not reference_q and not reference_a:
            return self._t("empty.no_reference")
        lines: list[str] = []
        if reference_q:
            lines.append(f"Reference question:\n{reference_q}")
        if reference_a:
            lines.append(f"Reference answer:\n{reference_a}")
        return "\n\n".join(lines)

    def _render_question_markdown(self, qa: QuizPair, ordinal: int) -> str:
        header = "题目" if self.language == "zh" else "Question"
        lines = [f"### {header} {ordinal}\n", qa.question]
        if isinstance(qa.options, dict) and qa.options:
            for key in _CHOICE_KEYS:
                if key in qa.options:
                    lines.append(f"- {key}. {qa.options[key]}")
        if qa.correct_answer:
            answer_label = "答案" if self.language == "zh" else "Answer"
            lines.append(f"\n**{answer_label}:** {qa.correct_answer}")
        if qa.explanation:
            expl_label = "解析" if self.language == "zh" else "Explanation"
            lines.append(f"\n**{expl_label}:** {qa.explanation}")
        return "\n".join(lines).strip()

    def _render_summary_markdown(self, qa_pairs: list[QuizPair]) -> str:
        return "\n\n".join(
            self._render_question_markdown(qa, i + 1) for i, qa in enumerate(qa_pairs)
        )

    @staticmethod
    def _qa_pair_to_dict(qa: QuizPair) -> dict[str, Any]:
        return {
            "question_id": qa.question_id,
            "question": qa.question,
            "question_type": qa.question_type,
            "options": qa.options,
            "correct_answer": qa.correct_answer,
            "explanation": qa.explanation,
            "difficulty": qa.difficulty,
            "concentration": qa.topic,
        }

    @staticmethod
    def _template_to_dict(template: QuizTemplate) -> dict[str, Any]:
        return {
            "question_id": template.question_id,
            "topic": template.topic,
            "question_type": template.question_type,
            "difficulty": template.difficulty,
            "source": template.source,
            "reference_question": template.reference_question,
            "reference_answer": template.reference_answer,
        }

    # ------------------------------------------------------------------
    # Visible failure
    # ------------------------------------------------------------------
    async def _emit_visible_failure(self, stream: StreamBus, exc: BaseException) -> None:
        call_id = new_call_id("quiz-failure")
        meta = build_trace_metadata(
            call_id=call_id,
            phase=STAGE_QUIZZING,
            label=self._t("labels.quiz_step", default="Question"),
            call_kind="llm_final_response",
            trace_id=call_id,
            trace_role="response",
            trace_group="stage",
        )
        message = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        await stream.error(
            message,
            source=SOURCE,
            stage=STAGE_QUIZZING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "error"}),
        )
        prefix = "⚠️ " if self.language == "zh" else "⚠ "
        await stream.content(
            f"{prefix}{message}",
            source=SOURCE,
            stage=STAGE_QUIZZING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    # ------------------------------------------------------------------
    # YAML lookup
    # ------------------------------------------------------------------
    def _t(self, key: str, default: str = "", **kwargs: Any) -> str:
        value: Any = self._prompts
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        if not isinstance(value, str):
            return default
        if kwargs:
            try:
                return value.format(**kwargs)
            except (KeyError, IndexError, ValueError):
                return value
        return value


# ---------------------------------------------------------------------------
# LoopHosts
# ---------------------------------------------------------------------------


class _BaseLoopHost:
    """Common LoopHost wiring shared by explore + quiz hosts.

    Subclasses customize the iteration trace metadata, the final-emission
    behavior, and the force-finalize copy.
    """

    def __init__(
        self,
        *,
        pipeline: QuestionPipeline,
        stream: StreamBus,
        context: UnifiedContext,
        client: Any,
        tool_schemas: list[dict[str, Any]] | None = None,
    ) -> None:
        self._pipeline = pipeline
        self._stream = stream
        self._context = context
        self._client = client
        self._tool_schemas = tool_schemas

    async def guard_context_window(self, messages: list[dict[str, Any]]) -> None:
        # v1 doesn't run an in-loop trimmer for the quiz pipeline. Per-phase
        # message buffers are bounded by max_iterations × per-call size.
        return

    async def dispatch_tools(
        self,
        *,
        iteration: int,
        tool_calls: list[dict[str, Any]],
    ) -> DispatchOutcome:
        too_many = None
        if len(tool_calls) > MAX_PARALLEL_TOOL_CALLS:
            too_many = self._pipeline._t(
                "notices.too_many_tool_calls",
                requested=len(tool_calls),
                limit=MAX_PARALLEL_TOOL_CALLS,
            )
        outcome = await dispatch_tool_calls(
            tool_calls=tool_calls,
            context=self._context,
            stream=self._stream,
            source=SOURCE,
            stage=self._stage,
            iteration_index=iteration,
            registry=self._pipeline.tool_lookup,
            kwarg_augmenter=self._pipeline._augment_tool_kwargs,
            retrieve_meta_factory=lambda meta, tn, ta: self._pipeline._retrieve_trace_metadata(
                meta, tool_name=tn, tool_args=ta
            ),
            tool_call_label=self._pipeline._t("labels.tool_call", default="Tool call"),
            retrieve_label=self._pipeline._t("labels.retrieve", default="Retrieve"),
            empty_tool_result_message=self._pipeline._t("notices.empty_tool_result"),
            start_retrieval_message=self._pipeline._t(
                "notices.start_retrieval", default="Starting retrieval"
            ),
            too_many_tool_calls_message=too_many,
            tool_error_message_factory=tool_error_message_factory(self._pipeline._t),
            trace_id_prefix=self._trace_id_prefix,
        )
        pageindex_sources = [
            source for source in outcome.sources if source.get("type") == "pageindex"
        ]
        if pageindex_sources:
            await self._stream.sources(pageindex_sources, source=SOURCE, stage=self._stage)
        return outcome

    async def resolve_pause(self, dispatch: DispatchOutcome) -> bool:
        # ``ask_user`` would pause the turn — quiz pipeline v1 doesn't wire up
        # the wait/resume path. Terminate the loop so the turn closes cleanly.
        return False

    async def emit_terminator(self, payload: dict[str, Any] | None) -> None:
        # No quiz tool is wired to terminate the loop with content.
        return

    def protocol_retry_notice(self) -> str:
        return self._pipeline._t(
            "notices.protocol_retry",
            default="The model violated the action-label protocol; retrying.",
        )

    def protocol_repair_message(self, violation: str) -> str:
        return self._pipeline._t(
            f"protocol.{violation}",
            default=f"Protocol violation: {violation}.",
        )

    # The two attributes below are set by each subclass.
    _stage: str = ""
    _trace_id_prefix: str = "iter"


class _ExploreLoopHost(_BaseLoopHost):
    """Drives the Explore phase. FINISH streams live to the chat bubble.

    Layers a Tool Summarizer over the base ``dispatch_tools``: after the
    parent dispatch returns, this host fires one main-model LLM call per
    valid ``role=tool`` message (skipping non-summarizable statuses such as
    ``error``, ``duplicate``, ``skipped``, ``empty_content``, and
    ``ambiguous``) to compress the raw result into a concise summary,
    streams that summary to a "Reflecting..." trace node, and substitutes it
    back into the loop's message buffer. Downstream phases see the
    summarized version via the exploration_trace.
    """

    _stage = STAGE_EXPLORING
    _trace_id_prefix = "quiz-explore-iter"

    async def dispatch_tools(
        self,
        *,
        iteration: int,
        tool_calls: list[dict[str, Any]],
    ) -> DispatchOutcome:
        outcome = await super().dispatch_tools(iteration=iteration, tool_calls=tool_calls)
        if not self._pipeline.tool_summarizer_enabled or not outcome.tool_messages:
            return outcome

        # Build a tool_call_id → name map as a fallback when a tool message
        # omits its ``name`` field so the reflection node carries a
        # human-readable tool label.
        name_by_id: dict[str, str] = {}
        for tc in tool_calls:
            tc_id = str(tc.get("id") or "").strip()
            if tc_id:
                name_by_id[tc_id] = str(tc.get("name") or "tool")

        summarized: list[dict[str, Any]] = []
        for message in outcome.tool_messages:
            new_message = dict(message)
            tc_id = str(message.get("tool_call_id") or "")
            tc_id_stripped = tc_id.strip()
            status = outcome.tool_call_statuses.get(tc_id)
            if status is None:
                status = outcome.tool_call_statuses.get(tc_id_stripped)
            if status in _NON_SUMMARIZABLE_TOOL_STATUSES:
                summarized.append(new_message)
                continue
            tool_name = str(message.get("name") or name_by_id.get(tc_id_stripped) or "tool")
            # ``load_tools`` returns a short control confirmation with exact
            # loaded tool names; summarizing it adds an extra LLM round and
            # risks paraphrasing those names.
            if tool_name == "load_tools":
                summarized.append(new_message)
                continue
            content = str(message.get("content") or "")
            summary = await self._pipeline._summarize_tool_result(
                tool_name=tool_name,
                tool_result=content,
                iteration=iteration,
                stream=self._stream,
                client=self._client,
            )
            if summary:
                new_message["content"] = summary
            summarized.append(new_message)

        return replace(outcome, tool_messages=summarized)

    def build_iteration_trace_meta(self, iteration: int) -> tuple[dict[str, Any], dict[str, Any]]:
        iter_call_id = new_call_id(f"quiz-explore-iter-{iteration}")
        iter_meta = build_trace_metadata(
            call_id=iter_call_id,
            phase=STAGE_EXPLORING,
            label=self._pipeline._t("labels.reasoning", default="Reasoning"),
            call_kind="llm_reasoning",
            trace_id=iter_call_id,
            trace_role="thought",
            trace_group="stage",
        )
        final_call_id = new_call_id("quiz-explore-final")
        final_meta = build_trace_metadata(
            call_id=final_call_id,
            phase=STAGE_EXPLORING,
            label=self._pipeline._t("labels.explore", default="Explore"),
            call_kind="llm_final_response",
            trace_id=final_call_id,
            trace_role="response",
            trace_group="stage",
        )
        return iter_meta, final_meta

    async def emit_final(self, text: str, final_meta: dict[str, Any]) -> None:
        # Reached when ``stream_body_live=False`` would have been set; the
        # explore loop runs with ``stream_body_live=True`` so the
        # ``run_agentic_loop`` skips this. Kept for protocol compliance.
        if not text:
            return
        await self._stream.content(
            text,
            source=SOURCE,
            stage=STAGE_EXPLORING,
            metadata=merge_trace_metadata(final_meta, {"trace_kind": "llm_output"}),
        )

    async def force_finalize(
        self,
        *,
        messages: list[dict[str, Any]],
        start_iteration: int,
    ) -> tuple[str, bool, int]:
        return await self._pipeline._force_finish(
            client=self._client,
            messages=messages,
            stream=self._stream,
            stage=STAGE_EXPLORING,
            trace_root="quiz-explore",
            trace_extras={
                "call_kind": "llm_reasoning",
                "trace_role": "thought",
                "trace_group": "stage",
            },
            stream_body_live=True,
            tool_schemas=self._tool_schemas,
        )


class _QuizLoopHost(_BaseLoopHost):
    """Drives one quiz question's loop.

    FINISH text is buffered (``stream_body_live=False``); the pipeline
    parses + repairs + emits a structured ``quiz_question_emitted`` event
    after the loop returns. This host's ``emit_final`` is a deliberate
    no-op so the loop doesn't drop the raw JSON into the chat bubble.
    """

    _stage = STAGE_QUIZZING

    def __init__(
        self,
        *,
        pipeline: QuestionPipeline,
        template: QuizTemplate,
        stream: StreamBus,
        context: UnifiedContext,
        client: Any,
        tool_schemas: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(
            pipeline=pipeline,
            stream=stream,
            context=context,
            client=client,
            tool_schemas=tool_schemas,
        )
        self._template = template
        self._trace_id_prefix = f"quiz-{template.question_id}-iter"

    def build_iteration_trace_meta(self, iteration: int) -> tuple[dict[str, Any], dict[str, Any]]:
        iter_call_id = new_call_id(f"quiz-{self._template.question_id}-iter-{iteration}")
        iter_meta = build_trace_metadata(
            call_id=iter_call_id,
            phase=STAGE_QUIZZING,
            label=self._pipeline._t("labels.reasoning", default="Reasoning"),
            call_kind="llm_reasoning",
            trace_id=iter_call_id,
            trace_role="thought",
            trace_group=TRACE_GROUP_QUIZ,
            question_id=self._template.question_id,
        )
        # The visible "Question" card is emitted by the pipeline after the
        # loop returns (with the structured qa_pair). ``final_meta`` is
        # never consumed because ``stream_body_live=False`` AND
        # ``emit_final`` is a no-op for this host.
        return iter_meta, iter_meta

    async def emit_final(self, text: str, final_meta: dict[str, Any]) -> None:
        # Intentional no-op. See class docstring.
        return

    async def force_finalize(
        self,
        *,
        messages: list[dict[str, Any]],
        start_iteration: int,
    ) -> tuple[str, bool, int]:
        return await self._pipeline._force_finish(
            client=self._client,
            messages=messages,
            stream=self._stream,
            stage=STAGE_QUIZZING,
            trace_root=f"quiz-{self._template.question_id}",
            trace_extras={
                "call_kind": "llm_reasoning",
                "trace_role": "thought",
                "trace_group": TRACE_GROUP_QUIZ,
                "question_id": self._template.question_id,
            },
            stream_body_live=False,
            tool_schemas=self._tool_schemas,
        )


# Awaitable re-export so host return types resolve cleanly when callers
# type-check this module in isolation (mirrors solve/pipeline.py).
_ = Awaitable  # type: ignore[assignment]
