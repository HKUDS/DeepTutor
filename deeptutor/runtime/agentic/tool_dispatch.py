"""Parallel tool-call dispatch with per-tool sub-traces.

Lifted from chat's pipeline. Capability-agnostic: the caller supplies:

* a ``KwargAugmenter`` — how to enrich the LLM-supplied tool args with
  server-side context (e.g. chat injects ``source_index`` for ``read_source``;
  solve will do the same for its own tools).
* a ``RetrieveMetaFactory`` — how to derive a "retrieve" trace variant for
  rag-flavored tools. This is a LABEL concern only: every tool call streams
  its running/terminal state and its intermediate progress into its own
  sub-trace regardless of flavor.
* labels for the trace UI rows (``tool_call``, ``retrieve``) plus the
  capability-specific copy for empty results / over-quota / tool failures.

The dispatcher executes all tool calls in parallel, emits one sub-trace per
tool call, and returns a :class:`DispatchOutcome` carrying the role=tool
messages, accumulated sources, and pause/terminate signals for the loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import json
import logging
from typing import Any, Literal

from deeptutor.core.context import UnifiedContext
from deeptutor.core.tool_protocol import (
    TOOL_EVENT_PROJECTION,
    ToolEventProjection,
    ToolLookup,
    provider_identity,
)
from deeptutor.core.trace import (
    build_trace_metadata,
    derive_trace_metadata,
    merge_trace_metadata,
    new_call_id,
)
from deeptutor.runtime.agentic.tool_arg_guard import (
    missing_args_message,
    unsatisfied_required_args,
)
from deeptutor.runtime.registry.tool_registry import get_tool_registry
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.utils.json_parser import parse_json_response

logger = logging.getLogger(__name__)

# Per assistant-message execution budget, not a whole-turn tool budget.
MAX_PARALLEL_TOOL_CALLS = 15

# Tools that pause the turn to show the user something. They run *after* the
# rest of their round and re-bind their arguments against whatever those calls
# committed: a model that poses a question and shows it in one round would
# otherwise have its card bound before the question existed, so the card could
# not carry the persisted version of it.
PAUSE_LAST_TOOLS = frozenset({"ask_user", "workspace_export"})


KwargAugmenter = Callable[[str, dict[str, Any], UnifiedContext], dict[str, Any]]
# Tool names whose whole job is to change what the *rest* of the round operates
# on (a mastery path, a workspace, …). Supplied per turn by the caller, since
# which tools rebind is a capability's knowledge, not the dispatcher's.
RebindingTools = frozenset[str]
RetrieveMetaFactory = Callable[[dict[str, Any], str, dict[str, Any]], dict[str, Any] | None]
# What a raising tool reports back to the model: the tool that failed *and*
# why. The cause is a parameter rather than something the caller may look up,
# because it is the half that kept going missing — the dispatcher holds the
# exception, every capability wrote its own message from the tool name alone,
# and three of the four called the result "unknown". A stopped Ollama says
# where it was listening and how to start it (#1356); the model was told "an
# unknown error occurred while executing rag" and went looking for one.
ToolErrorMessageFactory = Callable[[str, str], str]
#: Prompt-bundle key for that message. One key, one wording, five call sites.
TOOL_ERROR_NOTICE_KEY = "notices.tool_error"


def tool_error_message_factory(
    translate: Callable[..., str],
) -> ToolErrorMessageFactory:
    """A capability's localized failed-tool notice, from its own bundle.

    ``translate`` is the capability's ``_t``. The key and the English wording
    live here so the capabilities cannot drift apart again, and the fallback
    still names the cause — a bundle that predates this key degrades to
    English, never to silence about what went wrong.
    """

    def _message(tool_name: str, error: str) -> str:
        return translate(
            TOOL_ERROR_NOTICE_KEY,
            tool=tool_name,
            error=error,
            default=f"{tool_name} failed: {error}",
        )

    return _message


ToolCallStatus = Literal["ok", "error", "duplicate", "skipped", "empty_content", "ambiguous"]


@dataclass(frozen=True)
class DispatchOutcome:
    """Aggregated result of one iteration's tool dispatch.

    * ``terminate`` — a tool requested the loop end after this iteration; its
      content becomes the terminal assistant artefact. No built-in chat tool
      currently uses this; ``ask_user`` switched to ``pause`` instead.
    * ``pause`` (e.g. ``ask_user``) — the turn stays alive; the caller awaits
      a user reply, substitutes it into the matching ``role=tool`` message,
      and resumes iterating. The first tool to request pause wins; other
      parallel tools still execute and their results ride along.
    * ``tool_call_statuses`` — factual execution status per ``tool_call_id``
      populated by the dispatcher (``"ok"``, ``"error"``, ``"duplicate"``,
      ``"skipped"``, ``"empty_content"``, ``"ambiguous"``) so capability
      post-processors can distinguish real tool output from diagnostics,
      synthetic stubs, or colliding/blank call IDs.
    """

    sources: list[dict[str, Any]] = field(default_factory=list)
    tool_messages: list[dict[str, Any]] = field(default_factory=list)
    model_messages: list[dict[str, Any]] = field(default_factory=list, repr=False)
    tool_metadata_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    terminate: bool = False
    terminate_payload: dict[str, Any] | None = None
    pause: bool = False
    pause_payload: dict[str, Any] | None = None
    pause_tool_call_id: str | None = None
    tool_call_statuses: dict[str, ToolCallStatus] = field(default_factory=dict)


#: Notice text recorded for every call in a refused truncated batch. Matches
#: the chat loop's refusal wording so every flow reports the same sentence.
TRUNCATED_TOOL_CALL_NOTICE = (
    "Model output was truncated. No tools in this batch were executed; "
    "retry with complete arguments."
)


async def refuse_truncated_tool_calls(
    *,
    tool_calls: list[dict[str, Any]],
    stream: StreamBus,
    source: str,
    stage: str,
    notice: str = TRUNCATED_TOOL_CALL_NOTICE,
) -> list[dict[str, Any]]:
    """Record every call in a truncated batch as *not executed*.

    ``dispatch_tool_calls`` deliberately repairs malformed JSON before running
    a tool, which is the right default for a complete call that came back
    mangled and the worst possible default for a call the provider cut off mid
    arguments: repair would close the partial value and the tool would run on
    it. A round whose ``finish_reason`` says the output cap was hit therefore
    refuses the whole batch: each call gets one ``role: "tool"`` message with
    the notice, so the next round sees what was *not* executed and can retry
    with complete arguments.

    Display parsing uses the stdlib decoder only. A partial value is never
    repaired and never passed to a tool.
    """
    messages: list[dict[str, Any]] = []
    for call in tool_calls:
        name = str(call.get("name") or "")
        raw = call.get("arguments") or ""
        parsed: Any
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError:
            parsed = None
        display = parsed if isinstance(parsed, dict) else {"arguments": raw}
        await stream.tool_call(
            tool_name=name,
            args=display,
            source=source,
            stage=stage,
            metadata={"trace_kind": "tool_call", "truncated": True},
        )
        await stream.tool_result(
            tool_name=name,
            result=notice,
            source=source,
            stage=stage,
            metadata={"trace_kind": "tool_result", "truncated": True},
        )
        messages.append(
            {
                "role": "tool",
                "tool_call_id": call.get("id") or "",
                "name": name,
                "content": notice,
            }
        )
    return messages


async def dispatch_tool_calls(
    *,
    tool_calls: list[dict[str, Any]],
    context: UnifiedContext,
    stream: StreamBus,
    source: str,
    stage: str,
    iteration_index: int,
    registry: ToolLookup | None = None,
    kwarg_augmenter: KwargAugmenter | None = None,
    rebinding_tools: RebindingTools = frozenset(),
    retrieve_meta_factory: RetrieveMetaFactory | None = None,
    tool_call_label: str = "Tool call",
    retrieve_label: str = "Retrieve",
    empty_tool_result_message: str = "",
    start_retrieval_message: str = "Starting retrieval",
    too_many_tool_calls_message: str | None = None,
    tool_error_message_factory: ToolErrorMessageFactory | None = None,
    trace_id_prefix: str = "iter",
    tool_timeout: float | None = None,
    tool_max_retries: int = 0,
) -> DispatchOutcome:
    """Execute tool calls in parallel and assemble a :class:`DispatchOutcome`."""
    registry = registry or get_tool_registry()

    ambiguous_norm_ids = _find_ambiguous_tool_call_ids(tool_calls)

    skipped_calls = tool_calls[MAX_PARALLEL_TOOL_CALLS:]
    if len(tool_calls) > MAX_PARALLEL_TOOL_CALLS:
        if too_many_tool_calls_message:
            await stream.progress(
                too_many_tool_calls_message,
                source=source,
                stage=stage,
                metadata={"trace_kind": "warning"},
            )
        tool_calls = tool_calls[:MAX_PARALLEL_TOOL_CALLS]

    prepared, raw_args = _prepare_tool_args(
        tool_calls,
        context,
        kwarg_augmenter,
        registry=registry,
    )
    # Collapse duplicates within this parallel batch. Models occasionally
    # emit repeated tool_calls in one assistant message. For most tools,
    # "duplicate" means same tool + same JSON-normalised args. For
    # a pause tool, any second pause call in the same batch is a duplicate
    # even when its name or args differ: the runtime can await only one card.
    #
    # The first occurrence runs as normal; later duplicates short-circuit
    # to a stub role=tool result so OpenAI's tool-call/tool-message pairing
    # stays intact for the next API call. Duplicate ``ask_user`` calls are
    # also hidden from the user-facing trace stream to avoid duplicate Ask
    # Me rows/cards during the live turn.
    duplicate_of = _detect_duplicate_calls(prepared)
    suppress_ui_indices = {idx for idx in duplicate_of if prepared[idx][1] in PAUSE_LAST_TOOLS}
    per_tool_trace_meta = _build_per_tool_trace_meta(
        prepared,
        context=context,
        iteration_index=iteration_index,
        stage=stage,
        tool_call_label=tool_call_label,
        trace_id_prefix=trace_id_prefix,
        registry=registry,
    )

    for tool_index, (_tcid, tool_name, exec_args) in enumerate(prepared):
        if tool_index in suppress_ui_indices:
            continue
        # Strip server-injected private kwargs (``_sandbox_mounts`` & co.)
        # from the event payload: they are execution plumbing, not display
        # args, and may not be JSON-serializable (a Mount dataclass in the
        # event killed both the WS push and turn persistence). Parameters the
        # tool marked ``sensitive`` go too — the trace is shown to the person
        # the tool acts for, and a quiz's ``expected_answer`` reaching them
        # one disclosure triangle away defeats the question.
        withheld = _sensitive_arg_names(registry, tool_name)
        display_args = {
            k: v for k, v in exec_args.items() if not k.startswith("_") and k not in withheld
        }
        projection = exec_args.get(TOOL_EVENT_PROJECTION)
        if isinstance(projection, ToolEventProjection):
            display_args = {
                k: v
                for k, v in projection.arguments.items()
                if not k.startswith("_") and k not in withheld
            }
        await stream.tool_call(
            tool_name=tool_name,
            args=display_args,
            source=source,
            stage=stage,
            metadata=merge_trace_metadata(
                per_tool_trace_meta[tool_index],
                {"trace_kind": "tool_call"},
            ),
        )

    async def _run_one(tool_index: int) -> dict[str, Any]:
        primary_idx = duplicate_of.get(tool_index)
        if primary_idx is not None:
            primary_call_id = prepared[primary_idx][0]
            return _duplicate_stub_result(
                primary_call_id=primary_call_id,
                tool_name=prepared[tool_index][1],
            )
        _tcid, tool_name, exec_args = prepared[tool_index]
        rejection = await _reject_if_args_missing(
            registry=registry,
            tool_name=tool_name,
            exec_args=exec_args,
            stream=stream,
            source=source,
            stage=stage,
            trace_meta=per_tool_trace_meta[tool_index],
        )
        if rejection is not None:
            return rejection
        # Pause tools intentionally wait for user interaction. A wall-clock
        # tool timeout must not cancel that wait.
        policy_exempt = tool_name in PAUSE_LAST_TOOLS or (
            tool_name == "consult_subagent"
            and isinstance(exec_args.get("_subagent"), dict)
            and exec_args["_subagent"].get("kind") == "partner_group"
        )
        return await execute_tool_call(
            registry=registry,
            tool_name=tool_name,
            tool_args=exec_args,
            stream=stream,
            source=source,
            stage=stage,
            trace_meta=per_tool_trace_meta[tool_index],
            retrieve_meta=(
                retrieve_meta_factory(
                    per_tool_trace_meta[tool_index],
                    tool_name,
                    _public_invocation_args(exec_args),
                )
                if retrieve_meta_factory
                else None
            ),
            empty_tool_result_message=empty_tool_result_message,
            start_retrieval_message=start_retrieval_message,
            tool_error_message_factory=tool_error_message_factory,
            retrieve_label=retrieve_label,
            tool_timeout=None if policy_exempt else tool_timeout,
            tool_max_retries=0 if policy_exempt else tool_max_retries,
        )

    def _rebind(indices: list[int]) -> None:
        """Re-bind server-owned args from the model's originals.

        As idempotent as the first bind, so a call can be re-bound at any
        stage boundary; a duplicate short-circuits before it executes and has
        nothing to re-bind.
        """
        if kwarg_augmenter is None:
            return
        for index in indices:
            if duplicate_of.get(index) is not None:
                continue
            call_id, name, _stale = prepared[index]
            canonical_name, resolved_args = _resolve_tool_request(
                registry,
                name,
                raw_args[index],
            )
            prepared[index] = (
                call_id,
                name,
                kwarg_augmenter(canonical_name, resolved_args, context),
            )

    # Three ordered stages around one concurrent middle. Every call in a round
    # has its args bound before any of them runs, so a tool that *changes what
    # the round operates on* has to run before the calls it affects — and those
    # calls have to be re-bound afterwards, or they would still be pointed at
    # the state the round started with.
    #
    #   1. rebinding tools (serial: two of them in one round are a handoff,
    #      not a race), then everything else re-binds against the new target;
    #   2. everything else, concurrently;
    #   3. pausing tools, re-bound once more — their whole job is to show the
    #      user the state of the round, which does not exist until it has run.
    #      A pause costs no parallelism worth keeping: the turn is about to
    #      stop and wait anyway.
    rebinding = [index for index, (_, name, _) in enumerate(prepared) if name in rebinding_tools]
    pausing = [
        index
        for index, (_, name, _) in enumerate(prepared)
        if name in PAUSE_LAST_TOOLS and index not in set(rebinding)
    ]
    ordinary = [
        index
        for index in range(len(prepared))
        if index not in set(rebinding) and index not in set(pausing)
    ]
    by_index: dict[int, dict[str, Any]] = {}
    if rebinding:
        for index in rebinding:
            by_index[index] = await _run_one(index)
        _rebind(ordinary)
    if ordinary:
        by_index.update(
            zip(ordinary, await asyncio.gather(*[_run_one(i) for i in ordinary]), strict=True)
        )
    if pausing:
        _rebind(pausing)
        by_index.update(
            zip(pausing, await asyncio.gather(*[_run_one(i) for i in pausing]), strict=True)
        )
    results = [by_index[index] for index in range(len(prepared))]

    outcome = await _collect_outcome(
        prepared=prepared,
        results=results,
        per_tool_trace_meta=per_tool_trace_meta,
        duplicate_indices=set(duplicate_of),
        ambiguous_norm_ids=ambiguous_norm_ids,
        suppress_ui_indices=suppress_ui_indices,
        stream=stream,
        source=source,
        stage=stage,
    )
    # The assistant message still contains every requested call. Both Chat
    # Completions and Responses require an output for each id, even when the
    # execution limit skips it; otherwise the next round AND hard finish fail.
    # Keep these out of execution/argument binding and the executed-tool trace.
    for call in skipped_calls:
        skipped_id = str(call.get("id") or "")
        outcome.tool_messages.append(
            {
                "role": "tool",
                "tool_call_id": skipped_id,
                "name": call["name"],
                "content": (
                    f"Tool call not executed: this round is limited to {MAX_PARALLEL_TOOL_CALLS} "
                    "tool calls. Request this call again in a later round if still needed, "
                    f"with at most {MAX_PARALLEL_TOOL_CALLS} calls per round."
                ),
            }
        )
        norm_skipped = skipped_id.strip()
        if (
            not norm_skipped
            or norm_skipped in ambiguous_norm_ids
            or outcome.tool_call_statuses.get(skipped_id) == "ambiguous"
        ):
            outcome.tool_call_statuses[skipped_id] = "ambiguous"
        else:
            outcome.tool_call_statuses[skipped_id] = "skipped"
    return outcome


def _find_ambiguous_tool_call_ids(tool_calls: list[dict[str, Any]]) -> set[str]:
    """Return stripped ``tool_call_id`` values that are empty or collide within
    the batch (including skipped calls over ``MAX_PARALLEL_TOOL_CALLS``)."""
    counts: dict[str, int] = {}
    for tc in tool_calls:
        norm = str(tc.get("id") or "").strip()
        counts[norm] = counts.get(norm, 0) + 1
    return {norm for norm, count in counts.items() if not norm or count > 1}


def _detect_duplicate_calls(
    prepared: list[tuple[str, str, dict[str, Any]]],
) -> dict[int, int]:
    """Map duplicate-call indices to their primary occurrence.

    Two calls are duplicates when their (tool_name, JSON-normalised
    args) keys are identical. Pause tools are stricter: the first pause
    call is the primary and every later pause call in the same parallel
    batch maps to it, regardless of its name or args, because the UI and
    pause/resume runtime support one pending card per model tool batch.
    Non-serialisable args fall through to ``str()`` so unusual values still
    produce a deterministic key.
    """
    duplicate_of: dict[int, int] = {}
    seen: dict[tuple[str, str], int] = {}
    first_pause_idx: int | None = None
    for idx, (_tcid, tool_name, exec_args) in enumerate(prepared):
        if tool_name in PAUSE_LAST_TOOLS:
            if first_pause_idx is not None:
                duplicate_of[idx] = first_pause_idx
                continue
            first_pause_idx = idx
        try:
            args_key = json.dumps(exec_args, sort_keys=True, default=str)
        except (TypeError, ValueError):
            args_key = str(exec_args)
        key = (tool_name, args_key)
        primary = seen.get(key)
        if primary is None:
            seen[key] = idx
        else:
            duplicate_of[idx] = primary
    return duplicate_of


def _duplicate_stub_result(
    *,
    primary_call_id: str,
    tool_name: str,
) -> dict[str, Any]:
    """Synthetic result for a duplicate parallel tool_call.

    Carries no ``pause_for_user`` / ``terminate_turn`` / ``metadata`` so
    only the primary call drives pause/terminate decisions and the
    frontend renders a single card. The ``result_text`` is a directive
    aimed at the model: a one-line explanation it can read in the next
    iteration so it learns not to emit identical parallel tool_calls.
    """
    if tool_name in PAUSE_LAST_TOOLS:
        result_text = (
            f"(additional parallel {tool_name} tool_call — skipped. The earlier "
            f"pause call with id={primary_call_id!r} is the only one that will "
            "pause for the user's reply. Request one confirmation card at a time.)"
        )
    else:
        result_text = (
            "(duplicate parallel tool_call — skipped. The identical call "
            f"with id={primary_call_id!r} already ran in this batch; "
            "see its result. Do NOT emit two identical tool_calls in one "
            "assistant message — parallel calls must differ in arguments.)"
        )
    return {
        "result_text": result_text,
        "sources": [],
    }


async def _reject_if_args_missing(
    *,
    registry: ToolLookup,
    tool_name: str,
    exec_args: dict[str, Any],
    stream: StreamBus,
    source: str,
    stage: str,
    trace_meta: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Short-circuit a call whose required arguments never arrived.

    Returns ``None`` when the call is well-formed (dispatch proceeds), or a
    synthetic failed result whose text tells the model which arguments to
    fill in. See :mod:`deeptutor.runtime.agentic.tool_arg_guard` for why the
    tool itself is the wrong place to catch this.

    Unknown tool names and definitions that fail to build are passed
    through untouched: the registry owns those errors and reports them with
    the context this layer lacks.
    """
    try:
        tool = registry.get(tool_name)
        definition = tool.get_definition() if tool is not None else None
    except Exception:  # pragma: no cover - defensive: never block dispatch
        logger.debug("Arg guard skipped for %s (definition unavailable)", tool_name, exc_info=True)
        return None
    if definition is None:
        return None

    absent, blank = unsatisfied_required_args(definition, exec_args)
    if not absent and not blank:
        return None

    message = missing_args_message(tool_name, absent, empty=blank)
    if blank and not absent:
        logger.warning(
            "Rejected %s before dispatch: empty required args %s",
            tool_name,
            [arg.name for arg in blank],
        )
    elif blank:
        logger.warning(
            "Rejected %s before dispatch: missing required args %s; empty required args %s",
            tool_name,
            [arg.name for arg in absent],
            [arg.name for arg in blank],
        )
    else:
        logger.warning(
            "Rejected %s before dispatch: missing required args %s",
            tool_name,
            [arg.name for arg in absent],
        )
    if trace_meta is not None:
        # Close the sub-trace with a terminal state, as the raising path in
        # ``execute_tool_call`` does — a rejected call must not leave a row
        # that reads as still running. ``progress`` (not ``error``): this is
        # a recoverable per-call correction, and a stream ERROR makes a
        # partner turn re-run the whole turn on its backup model.
        unsatisfied = [*absent, *blank]
        reason = "empty" if blank and not absent else "missing"
        await stream.progress(
            f"{tool_name} not dispatched: {reason} {', '.join(arg.name for arg in unsatisfied)}",
            source=source,
            stage=stage,
            metadata=derive_trace_metadata(
                trace_meta,
                trace_kind="call_status",
                call_state="error",
                error=message,
            ),
        )
    return {
        "result_text": message,
        "success": False,
        "sources": [],
        "metadata": {"error": "missing_required_arguments"},
        "terminate_turn": False,
        "pause_for_user": None,
    }


RESERVED_ARGUMENT_NAMES = frozenset(
    {
        "_assessment_lock",
        "_assessment_outcome",
        "_assessment_refusal",
        "_assessment_turn_id",
        "_assessment_tutor_prompt",
        "_attached_kb_names",
        "_bind_active_mode",
        "_bind_active_path",
        "_bind_lesson_objective",
        "_claim_assessment_preparation",
        "_comment_on_grade_first",
        "_creation_context",
        "_cron_in_context",
        "_cron_owner",
        "_db_path",
        "_end_turn_on_card",
        "_grade_recorded",
        "_inspected_image_hashes",
        "_language",
        "_learner_message",
        "_mastery_path_id",
        "_mastery_session_mode",
        "_mastery_source_context",
        "_note_document_id",
        "_note_read_state",
        "_partner_authoring_context",
        "_partner_check",
        "_agreement_context",
        "_task_context",
        "_partner_group_context",
        "_present_mastery_sources",
        "_prerequisite_mode",
        "_profile_recorded",
        "_requested_visualizer",
        "_research_registry",
        "_revision_request_id",
        "_sandbox_code_workdir",
        "_sandbox_env",
        "_sandbox_internal_root",
        "_sandbox_mounts",
        "_sandbox_source_dir",
        "_sandbox_user_id",
        "_sandbox_workdir",
        "_session_id",
        "_solve_session_id",
        "_subagent",
        "_teaching_delivery",
        "_tool_loader",
        "_tutoring_path_id",
        "_turn_id",
        "_visualize_context",
        "_visualizer_registry",
        "_vision_supported",
        "_vault_path",
        "_working_brief",
        "_workspace_dir",
        "_workspace_id",
        "_workspace_root",
    }
)


def _drop_server_owned_args(tool_args: dict[str, Any]) -> dict[str, Any]:
    """Remove client-supplied arguments the runtime owns.

    `_`-prefixed names reach tools as provenance the runtime injected:
    `_learner_message` is the learner's own words, `_sandbox_mounts` is where
    the turn may write, `_turn_id` is which turn produced the call. Tools read
    them as fact.

    Nothing enforces that on the way in. A model emits arbitrary JSON, and the
    dispatch path never rejected a name it did not expect, so a model could
    write `_learner_message` itself and have a built-in tool believe it. That is
    how `mastery_grade` accepted a model-authored answer as grounds to
    overwrite a committed learner answer (#2595).

    Withholding the reserved names by name — rather than consulting each tool's
    schema — is deliberate. The set of names the runtime injects is fixed and
    small; which names an adapter's schema admits is not our question, and
    answering it correctly turned out to mean reimplementing JSON Schema
    (`properties`, `allOf`, `$ref`, `patternProperties`, `additionalProperties`
    defaults) for no security gain. Adapter arguments that happen not to be
    reserved are left alone, so an MCP server publishing `_id` keeps working.
    """

    if not any(str(key) in RESERVED_ARGUMENT_NAMES for key in tool_args):
        return tool_args
    return {k: v for k, v in tool_args.items() if str(k) not in RESERVED_ARGUMENT_NAMES}


def _prepare_tool_args(
    tool_calls: list[dict[str, Any]],
    context: UnifiedContext,
    kwarg_augmenter: KwargAugmenter | None,
    *,
    registry: ToolLookup | None = None,
) -> tuple[list[tuple[str, str, dict[str, Any]]], list[dict[str, Any]]]:
    """Bind each call's execution args, keeping the sanitised originals.

    The recorded originals are what a deferred re-bind starts from, so
    re-binding is exactly as idempotent as the first bind (see
    :data:`PAUSE_LAST_TOOLS`). They are recorded *after* the server-owned
    arguments are withheld: a re-bind replays them straight into the augmenter,
    so recording the raw JSON let any round containing a rebinding tool —
    ``ask_user`` and ``workspace_export`` always qualify — re-admit a forged
    ``_learner_message`` the first bind had already dropped.
    """
    prepared: list[tuple[str, str, dict[str, Any]]] = []
    raw_args: list[dict[str, Any]] = []
    for tc in tool_calls:
        tool_name = str(tc.get("name") or "").strip()
        tool_call_id = str(tc.get("id") or "").strip()
        tool_args = parse_json_response(
            tc.get("arguments") or "{}",
            logger_instance=logger,
            fallback={},
        )
        if not isinstance(tool_args, dict):
            tool_args = {}
        declared_args = _drop_server_owned_args(tool_args)
        canonical_name, resolved_args = _resolve_tool_request(registry, tool_name, declared_args)
        exec_args = (
            kwarg_augmenter(canonical_name, resolved_args, context)
            if kwarg_augmenter is not None
            else resolved_args
        )
        if canonical_name in {"brainstorm", "reason", "geogebra_analysis"}:
            # Shared by chat, research and direct dispatch. The language is
            # turn state, never a model-selected tool argument.
            exec_args = {**exec_args, "_language": context.language}
        prepared.append((tool_call_id, tool_name, exec_args))
        raw_args.append(dict(declared_args))
    return prepared, raw_args


def _resolve_tool_request(
    registry: ToolLookup | None,
    tool_name: str,
    tool_args: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Resolve aliases and their defaults before server-owned augmentation.

    Execution retains the model-provided name so trace rows remain faithful.
    Registries without alias support keep the original name and arguments.
    """
    if registry is None:
        return tool_name, dict(tool_args)
    resolver = getattr(registry, "resolve_request", None)
    if callable(resolver):
        try:
            resolved_name, resolved_args = resolver(tool_name, tool_args)
            return str(resolved_name or tool_name), dict(resolved_args)
        except Exception:
            return tool_name, dict(tool_args)
    try:
        tool = registry.get(tool_name)
    except Exception:
        return tool_name, dict(tool_args)
    return str(getattr(tool, "name", "") or tool_name), dict(tool_args)


def _build_per_tool_trace_meta(
    prepared: list[tuple[str, str, dict[str, Any]]],
    *,
    context: UnifiedContext,
    iteration_index: int,
    stage: str,
    tool_call_label: str,
    trace_id_prefix: str,
    registry: ToolLookup | None = None,
) -> list[dict[str, Any]]:
    """Allocate a fresh trace ``call_id`` for each tool so each appears as its
    own sub-trace row in the frontend's CallTracePanel."""
    metas: list[dict[str, Any]] = []
    for tool_index, (tool_call_id, tool_name, _exec_args) in enumerate(prepared):
        # Which external provider is about to run, if any. Resolved here, from
        # the tool object, because it is the only place that knows — the UI would
        # otherwise have to recover it by parsing ``mcp_<server>_<tool>``, which
        # is ambiguous as soon as a server's own name contains an underscore.
        source, provider = _provider_of(registry, tool_name)
        trace_call_id = new_call_id(f"{trace_id_prefix}-{iteration_index}-tool-{tool_index}")
        base_meta = build_trace_metadata(
            call_id=trace_call_id,
            phase=stage,
            label=tool_call_label,
            call_kind="tool_planning",
            trace_id=trace_call_id,
            trace_role="tool",
            trace_group="tool_call",
        )
        metas.append(
            merge_trace_metadata(
                base_meta,
                {
                    "tool_call_id": tool_call_id,
                    "tool_name": tool_name,
                    "tool_index": tool_index,
                    "iteration_index": iteration_index,
                    "session_id": context.session_id,
                    "turn_id": str(context.metadata.get("turn_id", "")),
                    # Omitted entirely for a built-in, so a row without them is
                    # unambiguously "not an external provider" rather than
                    # "an external provider we failed to identify".
                    **({"tool_source": source} if source else {}),
                    **({"tool_provider": provider} if provider else {}),
                },
            )
        )
    return metas


def _provider_of(registry: ToolLookup | None, tool_name: str) -> tuple[str, str]:
    """``(kind, provider_id)`` for *tool_name*, or two empty strings.

    Never raises: a name the registry cannot resolve is the normal case for a
    hallucinated tool call, and the trace row for it must still be built.
    """
    if registry is None:
        return "", ""
    try:
        tool = registry.get(tool_name)
    except Exception:
        return "", ""
    return provider_identity(tool) if tool is not None else ("", "")


def _public_invocation_args(arguments: dict[str, Any]) -> dict[str, Any]:
    projection = arguments.get(TOOL_EVENT_PROJECTION)
    if isinstance(projection, ToolEventProjection):
        return {**projection.arguments, "query": projection.retrieval_query}
    return arguments


def _sensitive_arg_names(registry: ToolLookup, tool_name: str) -> frozenset[str]:
    """Parameter names this tool keeps out of its trace event."""
    try:
        tool = registry.get(tool_name)
        definition = tool.get_definition() if tool is not None else None
    except Exception:
        return frozenset()
    if definition is None:
        return frozenset()
    return frozenset(
        param.name for param in definition.parameters if getattr(param, "sensitive", False)
    )


async def execute_tool_call(
    *,
    registry: ToolLookup,
    tool_name: str,
    tool_args: dict[str, Any],
    stream: StreamBus,
    source: str,
    stage: str,
    retrieve_meta: dict[str, Any] | None,
    trace_meta: dict[str, Any] | None = None,
    empty_tool_result_message: str = "",
    start_retrieval_message: str = "Starting retrieval",
    retrieve_label: str = "Retrieve",
    tool_error_message_factory: ToolErrorMessageFactory | None = None,
    tool_timeout: float | None = None,
    tool_max_retries: int = 0,
) -> dict[str, Any]:
    """Run one tool, streaming its state (and any intermediate progress) into
    the tool's own sub-trace.

    ``trace_meta`` is that sub-trace (the dispatcher's ``per_tool_trace_meta``
    row); ``retrieve_meta`` is the optional retrieve-flavored *variant* of it.
    Status rides the variant when there is one and the plain sub-trace
    otherwise — flavor picks the label, never whether the frontend gets a
    ``call_state`` to key its running/failed rendering on. With neither (a bare
    call from outside the dispatcher) there is no ``call_id`` for events to
    group under, so status stays silent.

    Returns a structured ``{result_text, success, sources, metadata,
    terminate_turn, pause_for_user}`` dict (same shape the dispatcher uses
    internally). Capabilities that want to invoke a single tool outside the
    parallel-dispatch path call this directly.
    """
    status_meta = retrieve_meta if retrieve_meta is not None else trace_meta

    async def _event_sink(
        event_type: str,
        message: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if status_meta is None or not message:
            return
        await stream.progress(
            message,
            source=source,
            stage=stage,
            metadata=derive_trace_metadata(
                status_meta,
                trace_kind=str(event_type or "tool_log"),
                **(metadata or {}),
            ),
        )

    # Retrieve keeps its narrated copy; a plain tool call opens and closes its
    # sub-trace with an empty message (as labeled_step does): the state lives in
    # the metadata, the web trace never renders call_status text, and the CLI
    # renderer — which does print non-empty status lines — already headers the
    # call from the ``tool_call`` event.
    if status_meta is not None:
        running_message = ""
        if retrieve_meta is not None:
            projection = tool_args.get(TOOL_EVENT_PROJECTION)
            query = (
                projection.retrieval_query
                if isinstance(projection, ToolEventProjection)
                else str(retrieve_meta.get("query") or tool_args.get("query") or "").strip()
            )
            running_message = f"Query: {query}" if query else start_retrieval_message
        await stream.progress(
            running_message,
            source=source,
            stage=stage,
            metadata=derive_trace_metadata(
                status_meta,
                trace_kind="call_status",
                call_state="running",
            ),
        )

    async def _execute_with_policy() -> Any:
        attempts = max(1, int(tool_max_retries) + 1)
        for attempt in range(1, attempts + 1):
            try:
                return await asyncio.wait_for(
                    registry.execute(
                        tool_name,
                        # Withheld when there is nowhere to publish (a bare call with
                        # neither meta): tools branch on the sink being present to decide
                        # whether to do the work at all — ``rag`` installs a log-capture
                        # handler for it — so handing over one that discards everything is
                        # strictly worse than handing over none.
                        event_sink=_event_sink if status_meta is not None else None,
                        **tool_args,
                    ),
                    timeout=tool_timeout,
                )
            except (asyncio.TimeoutError, ConnectionError) as exc:
                if attempt >= attempts:
                    if isinstance(exc, asyncio.TimeoutError) and tool_timeout is not None:
                        raise TimeoutError(
                            f"{tool_name} timed out after {tool_timeout:g} seconds"
                        ) from exc
                    raise
                retry_reason = "timed out" if isinstance(exc, asyncio.TimeoutError) else str(exc)
                await _event_sink(
                    "tool_log",
                    f"{tool_name} {retry_reason}; retrying attempt {attempt + 1}/{attempts}",
                    {"retry_attempt": attempt + 1, "max_attempts": attempts},
                )

    try:
        result = await _execute_with_policy()
        if status_meta is not None:
            await stream.progress(
                (
                    f"Retrieve complete ({len(result.content or '')} chars)"
                    if retrieve_meta is not None
                    else ""
                ),
                source=source,
                stage=stage,
                metadata=derive_trace_metadata(
                    status_meta,
                    trace_kind="call_status",
                    # A tool that reports failure in its result is the common
                    # failure idiom in this codebase (far more common than
                    # raising), so the terminal state has to read it. Claiming
                    # "complete" for a failed read_file would make the metadata
                    # confidently wrong exactly where it is now relied on.
                    call_state="complete" if result.success else "error",
                ),
            )
        raw_content = result.content or ""
        return {
            "result_text": raw_content or empty_tool_result_message,
            "success": result.success,
            "empty_content": bool(result.success) and not raw_content.strip(),
            "sources": result.sources,
            "metadata": result.metadata,
            "terminate_turn": getattr(result, "terminate_turn", False),
            "pause_for_user": getattr(result, "pause_for_user", None),
            "model_message": getattr(result, "model_message", None),
            "public_result": getattr(result, "public_result", None),
        }
    except Exception as exc:
        # Unknown tool names arrive here too (the registry raises KeyError), so
        # every failure mode — raise, missing tool — closes the sub-trace with a
        # terminal state instead of leaving a row that reads as completed.
        logger.error("Tool %s failed", tool_name, exc_info=True)
        if status_meta is not None:
            # A raising tool closes its sub-trace with a terminal *progress*
            # event, not a stream ERROR. The frontend keys terminality off
            # ``call_state`` alone, while an ERROR event means "the turn is in
            # trouble" to other consumers — a partner turn collects them and
            # re-runs the whole turn on its backup model, which would re-execute
            # side-effecting tools (exec, file and notebook writes) that one
            # failed call never used to trigger. Retrieval keeps its ERROR event:
            # that path predates this and has no side effects to repeat.
            emit = stream.error if retrieve_meta is not None else stream.progress
            await emit(
                (
                    f"Retrieve failed: {exc}"
                    if retrieve_meta is not None
                    else f"{tool_name} failed: {exc}"
                ),
                source=source,
                stage=stage,
                metadata=derive_trace_metadata(
                    status_meta,
                    trace_kind="call_status",
                    call_state="error",
                    error=str(exc),
                ),
            )
        cause = str(exc) or exc.__class__.__name__
        failure_msg = (
            tool_error_message_factory(tool_name, cause)
            if tool_error_message_factory is not None
            else f"Error executing {tool_name}: {cause}"
        )
        return {
            "result_text": failure_msg,
            "success": False,
            "sources": [],
            "metadata": {"error": str(exc)},
            "terminate_turn": False,
            "pause_for_user": None,
        }


async def _collect_outcome(
    *,
    prepared: list[tuple[str, str, dict[str, Any]]],
    results: list[dict[str, Any]],
    per_tool_trace_meta: list[dict[str, Any]],
    duplicate_indices: set[int] | None = None,
    ambiguous_norm_ids: set[str] | None = None,
    suppress_ui_indices: set[int] | None = None,
    stream: StreamBus,
    source: str,
    stage: str,
) -> DispatchOutcome:
    """Walk tool results: emit ``tool_result`` events and assemble the outcome.

    First terminating tool wins; first paused tool wins independently. Pause
    and terminate are mutually exclusive at the loop level — pause skips
    terminator emission because the loop will produce a real final answer
    after the user reply resumes.
    """
    aggregated_sources: list[dict[str, Any]] = []
    tool_messages: list[dict[str, Any]] = []
    model_messages: list[dict[str, Any]] = []
    model_image_count = 0
    tool_metadata_by_id: dict[str, dict[str, Any]] = {}
    tool_call_statuses: dict[str, ToolCallStatus] = {}
    terminate = False
    terminate_payload: dict[str, Any] | None = None
    pause = False
    pause_payload: dict[str, Any] | None = None
    pause_tool_call_id: str | None = None
    duplicate_indices = duplicate_indices or set()
    ambiguous_norm_ids = ambiguous_norm_ids or set()
    suppress_ui_indices = suppress_ui_indices or set()
    for tool_index, ((tool_call_id, tool_name, _exec_args), result) in enumerate(
        zip(prepared, results, strict=False)
    ):
        norm_id = tool_call_id.strip()
        is_ambiguous = not norm_id or norm_id in ambiguous_norm_ids
        if is_ambiguous or tool_call_statuses.get(tool_call_id) == "ambiguous":
            tool_call_statuses[tool_call_id] = "ambiguous"
        elif tool_index in duplicate_indices:
            tool_call_statuses[tool_call_id] = "duplicate"
        elif result.get("success") is False:
            tool_call_statuses[tool_call_id] = "error"
        elif result.get("empty_content"):
            tool_call_statuses[tool_call_id] = "empty_content"
        else:
            tool_call_statuses[tool_call_id] = "ok"
        result_text = str(result["result_text"])
        tool_meta = per_tool_trace_meta[tool_index]
        tool_extra_meta = result.get("metadata") if isinstance(result, dict) else None
        public_result = result.get("public_result")
        projected = isinstance(public_result, dict)
        public_text = str(public_result.get("content", "")) if projected else result_text
        public_meta = public_result.get("metadata") if projected else tool_extra_meta
        result_event_meta = merge_trace_metadata(tool_meta, {"trace_kind": "tool_result"})
        if isinstance(public_meta, dict) and public_meta:
            result_event_meta = merge_trace_metadata(
                result_event_meta,
                {"tool_metadata": dict(public_meta)},
            )
        if tool_index not in suppress_ui_indices:
            await stream.tool_result(
                tool_name=tool_name,
                result=public_text,
                source=source,
                stage=stage,
                metadata=result_event_meta,
            )
        aggregated_sources.extend((public_result if projected else result).get("sources") or [])
        tool_messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_call_id,
                "name": tool_name,
                "content": result_text,
            }
        )
        private_message = result.get("model_message")
        if isinstance(private_message, dict) and private_message.get("role") == "user":
            content = private_message.get("content")
            if isinstance(content, list):
                image_count = sum(
                    1
                    for part in content
                    if isinstance(part, dict) and part.get("type") == "image_url"
                )
                if image_count and model_image_count + image_count <= 2:
                    model_messages.append({**private_message, "_after_tool_call_id": tool_call_id})
                    model_image_count += image_count
                elif image_count:
                    tool_messages[-1]["content"] += (
                        "\n[Images from this tool call were omitted because the round's image "
                        "limit was reached. Request the relevant source separately to view them.]"
                    )
        if isinstance(tool_extra_meta, dict) and tool_extra_meta:
            tool_metadata_by_id[tool_call_id] = dict(tool_extra_meta)
        if result.get("terminate_turn") and not terminate:
            terminate = True
            terminate_payload = {
                "tool_name": tool_name,
                "content": result_text,
                "metadata": dict(tool_extra_meta) if isinstance(tool_extra_meta, dict) else {},
            }
        pause_request = result.get("pause_for_user")
        if pause_request and not pause:
            pause = True
            pause_payload = {
                "tool_name": tool_name,
                "ask_user": pause_request,
            }
            pause_tool_call_id = tool_call_id

    return DispatchOutcome(
        sources=aggregated_sources,
        tool_messages=tool_messages,
        model_messages=model_messages,
        tool_metadata_by_id=tool_metadata_by_id,
        terminate=terminate,
        terminate_payload=terminate_payload,
        pause=pause,
        pause_payload=pause_payload,
        pause_tool_call_id=pause_tool_call_id,
        tool_call_statuses=tool_call_statuses,
    )
