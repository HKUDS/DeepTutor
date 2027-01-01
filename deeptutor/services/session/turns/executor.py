"""Generated behavior slice of the unified turn runtime."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from contextvars import Token
import logging
from typing import TYPE_CHECKING, Any

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.session.artifact_attachments import (
    artifact_attachments,
    fill_preview_text,
)
from deeptutor.services.session.model_history import SOURCE_MESSAGE_METADATA_KEY
from deeptutor.services.session.provider_response_state import (
    normalize_provider_response_state,
)
from deeptutor.services.session.workspace_preferences import (
    WORKSPACE_MODE_MASTERY,
    WORKSPACE_MODE_READING,
)
from deeptutor.services.workspace.activity import workspace_writer

from .._turn_runtime_shared import (
    _assemble_persisted_answer,
    _build_question_bank_context,
    _clip_text,
    _extract_followup_question_context,
    _extract_memory_references,
    _extract_side_chat_context,
    _format_followup_question_context,
    _format_side_chat_context,
    _mastery_action_context,
    _mastery_path_id,
    _partner_group_references,
    _reading_action_context,
    _reading_material_id,
    _reading_material_revision,
    _reading_references,
    _reading_sections_context,
    _reading_viewport,
    _reading_viewport_image_attachments,
    _reading_workspace_id,
    _repair_chinese_emphasis_for_persistence,
    _request_snapshot_metadata,
    _resolve_side_chat_context,
    _resolve_turn_failure_metadata,
    _resolve_turn_outcome,
    _should_capture_assistant_content,
    _stamp_content_offset,
    _topic_material_manifest,
    _TurnExecution,
    _workspace_mode,
)
from ..answer_attachments import answer_block, is_answer, read_answers, with_answers
from ..quote_attachments import is_quote, quote_block, read_quotes, with_quotes
from ..source_inventory import records_parents
from .inbox import TurnInbox


def _capability_display_name(capability: str, language: str) -> str:
    from deeptutor.services.i18n import t

    key = f"capability.{capability}"
    return t(key, capability, language=language)


def _background_confirm_needed(payload: dict[str, Any]) -> str:
    from deeptutor.services.i18n import t

    return t(
        "background.confirm_needed",
        "Deep Research needs confirmation before it starts.",
        language=str(payload.get("language") or "en"),
    )


def _background_status_summary(capability: str, status: str, language: str) -> str:
    from deeptutor.services.i18n import t

    label = _capability_display_name(capability, language)
    key = f"background.status.{status}"
    return t(key, f"{label} {status}", language=language, name=label)


def _research_confirmation_choice(reply: dict[str, Any] | None) -> str | None:
    if not isinstance(reply, dict):
        return None
    hint = str(reply.get("execution_hint") or reply.get("text") or "").strip().lower()
    if hint in {"background", "foreground", "chat"}:
        return hint
    answers = reply.get("answers")
    if isinstance(answers, list):
        for item in answers:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip().lower()
            if text in {"background", "foreground", "chat"}:
                return text
    return None


if TYPE_CHECKING:
    from deeptutor.runtime.coordination import RuntimeCoordinator
    from deeptutor.services.llm.config import LLMConfig
    from deeptutor.services.session.protocol import SessionStoreProtocol

logger = logging.getLogger(__name__)


def normalize_branch_parent(value: Any) -> tuple[bool, int | str | None]:
    """Normalize a turn parent id without discarding PocketBase record ids.

    Returns ``(explicit, normalized)``. Canonical decimal rowids may travel as
    strings through JSON. Preserve other spellings, including leading zeros.
    Empty or invalid values clear the explicit flag so the store auto-appends.
    """
    if value is None:
        return True, None
    if isinstance(value, bool):
        return False, None
    if isinstance(value, int):
        return True, value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return False, None
        try:
            rowid = int(text)
        except ValueError:
            return True, text
        return True, rowid if str(rowid) == text else text
    return False, None


class TurnExecutor:
    if TYPE_CHECKING:
        store: SessionStoreProtocol
        coordinator: RuntimeCoordinator | None
        turn_engine: Any
        _lock: asyncio.Lock
        _executions: dict[str, _TurnExecution]
        _reply_queues: dict[str, asyncio.Queue[dict[str, Any] | None]]
        _inboxes: dict[str, TurnInbox]

        def _create_context_builder(self, *, tutoring: bool = False) -> Any: ...

        async def _publish_live_event(
            self,
            execution: _TurnExecution,
            event: StreamEvent,
        ) -> dict[str, Any]: ...

        async def _grade_submitted_card_answer(
            self,
            execution: _TurnExecution,
            *,
            path_id: str,
            answer: dict[str, Any],
        ) -> dict[str, Any] | None: ...

        async def _skip_card_question(
            self,
            execution: _TurnExecution,
            *,
            path_id: str,
            skip: dict[str, Any],
        ) -> dict[str, Any] | None: ...

        async def _publish_mastery_path_change(
            self,
            execution: _TurnExecution,
            *,
            capability_name: str,
            started_on: str,
            ended_on: str,
            mastery_mode: bool = False,
        ) -> None: ...

        async def _publish_mastery_mode_change(
            self,
            execution: _TurnExecution,
            *,
            started_in: str,
            ended_in: str,
        ) -> None: ...

        async def _flush_buffered_events(self, execution: _TurnExecution) -> None: ...

        async def _transition_execution(
            self,
            execution: _TurnExecution,
            status: str,
            error: str = "",
            *,
            failure_code: str = "",
            retryable: bool = False,
        ) -> bool: ...

        async def _maybe_generate_session_title(
            self,
            *,
            execution: _TurnExecution,
            session_id: str,
            ui_language: str,
        ) -> None: ...

    @workspace_writer
    async def _run_turn(self, execution: _TurnExecution) -> None:
        payload = execution.payload
        session_id = execution.session_id
        capability_name = execution.capability
        workspace_mode = _workspace_mode(payload.get("workspace_mode"), capability=capability_name)
        mastery_lease_managed = bool(payload.get("mastery_path_lease_managed"))
        turn_id = execution.turn_id
        attachments = []
        attachment_records = []
        assistant_events: list[dict[str, Any]] = []
        assistant_content = ""
        provider_response_state: dict[str, Any] | None = None
        context: UnifiedContext | None = None
        # Keep every published answer segment, including commentary before tools.
        content_segments: list[tuple[str | None, str]] = []

        def _persisted_answer() -> str:
            # clean_thinking_tags is a second line of defence: providers that
            # inline <think> in the content channel are split at streaming
            # time by the agent loop, but anything that slips through must
            # never be persisted as the user-facing answer.
            return _assemble_persisted_answer(content_segments)

        # Files the model generated this turn (exec artifacts),
        # persisted as assistant-message attachments so the UI shows openable
        # cards. Deduped by URL across the turn's SOURCES events.
        generated_attachments: list[dict[str, Any]] = []
        seen_artifact_urls: set[str] = set()
        stream_done_sent = False
        assistant_write: asyncio.Task[int | str] | None = None
        # Where the answer attaches, also when the turn is stopped halfway.
        parent: dict[str, Any] = {}
        llm_scope_token: Token[LLMConfig | None] | None = None
        reset_active_llm_selection: Callable[[Token[LLMConfig | None] | None], None] | None = None
        # One queue per turn for ``ask_user`` style pause-resume.
        # Created here (BEFORE the orchestrator runs) so the pipeline can
        # await on the awaitable we publish into ``context.metadata``.
        # Cleaned up unconditionally in the outer ``finally``.
        # One answer per pause. A second queued answer would be consumed by
        # the next ask_user question instead of the one it was written for.
        reply_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=1)
        self._reply_queues[turn_id] = reply_queue
        inbox = TurnInbox()
        self._inboxes[turn_id] = inbox

        # Stream delivery and the agent's waiter can race. Commit the pause
        # before exposing its event, and support callers without a pause event.
        pause_lock = asyncio.Lock()
        parked = False

        async def _park_for_reply() -> None:
            nonlocal parked
            async with pause_lock:
                if parked:
                    return
                entered_waiting = await self.store.transition_turn(
                    execution.turn_id,
                    "waiting_input",
                    expected_status="running",
                    fencing_token=(
                        execution.lease.fencing_token if execution.lease is not None else None
                    ),
                )
                if not entered_waiting:
                    execution.lease_lost = self.coordinator is not None
                    raise asyncio.CancelledError
                parked = True
                execution.awaiting_user_reply = True

        async def _wait_for_user_reply() -> dict[str, Any] | None:
            nonlocal parked
            await _park_for_reply()
            try:
                return await reply_queue.get()
            finally:
                execution.awaiting_user_reply = False
                parked = False
                # Restore the active execution state before the loop resumes or
                # the outer cancellation handler performs its terminal CAS.
                # A stale fencing token is rejected by the repository.
                with contextlib.suppress(Exception):
                    await asyncio.shield(
                        self.store.transition_turn(
                            execution.turn_id,
                            "running",
                            expected_status="waiting_input",
                            fencing_token=(
                                execution.lease.fencing_token
                                if execution.lease is not None
                                else None
                            ),
                        )
                    )

        # What this conversation narrowed its reach to. Entered before the turn
        # body so prompt building, the deferred tool view and ``read_skill``
        # all resolve against the same selection; ContextVars are task-local,
        # so a concurrent turn in another conversation is unaffected.
        # #1920/#1926: context condensation and pre-capability grading are
        # part of this turn too; the orchestrator inherits this collector.
        from deeptutor.services.llm.metrics import TurnUsage, current_usage
        from deeptutor.services.workspace.resources import turn_resource_selection

        usage_token = current_usage.set(
            TurnUsage(session_id=session_id, turn_id=turn_id, source=capability_name)
        )
        resource_scope = contextlib.ExitStack()
        resource_scope.enter_context(
            turn_resource_selection(
                skills=list(payload.get("skills") or []),
                mcp=list(payload.get("mcp") or []),
            )
        )
        try:
            # A queued turn may start after a learner's material grant changes.
            # Recheck before prompt construction and reading-tool execution.
            material_id = _reading_material_id(payload.get("reading_material_id"))
            if material_id:
                from deeptutor.multi_user.learning_access import assert_learning_material

                assert_learning_material(material_id)
            from deeptutor.agents.notebook import NotebookAnalysisAgent
            from deeptutor.core.context import Attachment, TurnRuntimeContext, UnifiedContext
            from deeptutor.core.source_context import SourceContext
            from deeptutor.modules.catalog import require_module
            from deeptutor.services.learning_journal import get_learning_journal_store
            from deeptutor.services.model_selection.runtime import (
                activate_llm_selection,
            )
            from deeptutor.services.model_selection.runtime import (
                reset_llm_selection as reset_active_llm_selection,
            )
            from deeptutor.services.workspace import get_content_workspace_service

            request_config = dict(payload.get("config", {}) or {})
            followup_question_context = _extract_followup_question_context(
                {"followup_question_context": payload.get("followup_question_context")}
            )
            side_chat_context = _extract_side_chat_context(
                {"selection_tutor_context": payload.get("selection_tutor_context")}
            )
            if side_chat_context:
                side_chat_context = await _resolve_side_chat_context(
                    self.store,
                    side_chat_context,
                )
            persist_user_message = bool(payload.get("persist_user_message", True))
            is_regenerate = bool(payload.get("regenerate", False))
            raw_user_content = str(payload.get("content", "") or "")
            # Edit-branching tip: when the FE includes ``parent_message_id``
            # (even as ``null``), the new user message attaches at that
            # exact parent — creating a sibling of any existing children
            # and forcing LLM context to come from that parent's ancestor
            # chain only. When the key is absent (legacy callers), the
            # store auto-appends to the latest message in the session.
            branch_parent_explicit = "parent_message_id" in payload
            branch_parent_raw = payload.get("parent_message_id")
            branch_parent_id: int | str | None
            if is_regenerate and payload.get("regenerated_from_message_id") is not None:
                # An interrupted submission may have a user row but no answer
                # to replace. Its tip still defines the only valid lineage.
                branch_parent_id = payload["regenerated_from_message_id"]
            elif branch_parent_explicit:
                branch_parent_explicit, branch_parent_id = normalize_branch_parent(
                    branch_parent_raw
                )
            else:
                branch_parent_id = None
            new_root = (
                branch_parent_explicit
                and branch_parent_id is None
                and await records_parents(self.store, session_id)
            )
            if not branch_parent_explicit and branch_parent_id is None:
                # Legacy clients append to the newest row. Resolve that tip once
                # for both history and sources instead of reading all siblings.
                latest = await self.store.get_last_message(session_id)
                if latest is not None:
                    branch_parent_id = latest["id"]
            notebook_references = payload.get("notebook_references", []) or []
            history_references = payload.get("history_references", []) or []
            partner_group_references = _partner_group_references(
                payload.get("partner_group_references")
            )
            question_notebook_references = payload.get("question_notebook_references", []) or []
            book_context_result = SourceContext()
            if payload.get("book_references"):
                require_module("books")
                from deeptutor.book.context import build_book_context

                book_context_result = build_book_context(payload["book_references"])
            if notebook_references:
                require_module("notebook")
                from deeptutor.services.notebook import get_notebook_manager

            book_references = book_context_result.references
            reading_references = _reading_references(payload.get("reading_references"))
            memory_references = _extract_memory_references(payload)
            notebook_context = ""
            history_context = ""
            question_bank_context = ""
            book_context = book_context_result.text

            import base64 as _b64
            import uuid as _uuid

            from deeptutor.services.storage import get_attachment_store

            replay_texts = payload.get("_replay_document_texts", {})
            for index, item in enumerate(payload.get("attachments", [])):
                record = {
                    "type": item.get("type", "file"),
                    "url": item.get("url", ""),
                    "base64": item.get("base64", ""),
                    "filename": item.get("filename", ""),
                    "mime_type": item.get("mime_type", ""),
                    "id": item.get("id", "") or _uuid.uuid4().hex[:12],
                }
                if index in replay_texts:
                    record["_replay_text"] = replay_texts[index]
                attachment_records.append(record)

            # Persist original bytes to the attachment store before extraction
            # so the frontend preview drawer can fetch the file later. The
            # extractor will clear base64 on documents to keep DB rows lean,
            # but the URL we record here outlives that pruning. Upload errors
            # are non-fatal — extraction still runs from the in-memory base64.
            attachment_store = get_attachment_store()
            materialize_session = getattr(attachment_store, "materialize_session", None)
            if callable(materialize_session):
                try:
                    await materialize_session(session_id)
                except OSError as exc:
                    logger.warning("could not move previous attachments into workspace: %s", exc)
            for record in attachment_records:
                if record.get("url"):
                    continue  # already hosted (e.g. legacy URL)
                b64 = record.get("base64") or ""
                if not b64:
                    continue
                try:
                    raw_bytes = _b64.b64decode(b64, validate=False)
                except Exception as exc:
                    logger.warning(
                        "skipping attachment upload for %r: invalid base64 (%s)",
                        record.get("filename"),
                        exc,
                    )
                    continue
                try:
                    record["url"] = await attachment_store.put(
                        session_id=session_id,
                        attachment_id=record["id"],
                        filename=record.get("filename", "") or "file",
                        data=raw_bytes,
                        mime_type=record.get("mime_type", "") or "",
                    )
                except Exception as exc:
                    logger.warning(
                        "attachment store rejected %r: %s",
                        record.get("filename"),
                        exc,
                    )

            from deeptutor.utils.document_extractor import extract_chat_documents

            # Keep the built-in extractor as a graceful fallback, then replace
            # each PDF's result with the configured parser output. OCR/layout
            # engines still see scanned pages and figures even with native text.
            # A quote is text the learner pointed at, not a document: read it
            # back as-is and keep it out of extraction.
            quotes = read_quotes(attachment_records)
            quote_records = [r for r in attachment_records if is_quote(r)]
            answers = read_answers(attachment_records)
            answer_records = [r for r in attachment_records if is_answer(r)]
            document_texts, attachment_records = await extract_chat_documents(
                [r for r in attachment_records if not is_quote(r) and not is_answer(r)]
            )
            attachment_records = quote_records + answer_records + attachment_records
            pdf_records = [
                record
                for record in attachment_records
                if str(record.get("filename") or "").lower().endswith(".pdf")
            ]
            pdf_names = {
                str(record.get("id") or ""): str(record.get("filename") or "PDF attachment")
                for record in pdf_records
            }
            from deeptutor.services.session.attachment_parsing import parse_chat_pdf_attachments

            loop = asyncio.get_running_loop()

            def _attachment_progress(attachment_id: str, phase: str, message: str) -> None:
                loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(
                        self._publish_live_event(
                            execution,
                            StreamEvent(
                                type=StreamEventType.PROGRESS,
                                source="attachment_parsing",
                                stage=phase,
                                content=message,
                                metadata={
                                    "attachment_id": attachment_id,
                                    "filename": pdf_names.get(attachment_id, "PDF attachment"),
                                    "phase": phase,
                                },
                            ),
                        )
                    )
                )

            for record in pdf_records:
                _attachment_progress(
                    str(record.get("id") or ""),
                    "received",
                    "PDF uploaded to DeepTutor",
                )

            attachment_records, document_texts = await parse_chat_pdf_attachments(
                attachment_records,
                attachment_store=attachment_store,
                session_id=session_id,
                document_texts=document_texts,
                on_progress=_attachment_progress,
            )

            # Immersive reading: the page the user is currently looking at
            # rides along as image attachments, so a vision model sees what
            # the question is about. A drawn page (vector diagram — common in
            # slide-exported PDFs) leads with a full-page render, since its
            # figures only exist as vectors and the embedded rasters alone
            # would be meaningless fragments; the page's embedded figures
            # follow. Total stays within READING_VIEWPORT_MAX_IMAGES (the
            # render takes one slot). Keyed on the resolved workspace mode —
            # the web composer sends capability "chat" with workspace_mode
            # "immersive_reading", and the mode resolver falls back to the
            # capability name for direct callers, so both shapes land here.
            if workspace_mode == "immersive_reading":
                attachment_records.extend(
                    _reading_viewport_image_attachments(
                        _reading_material_id(payload.get("reading_material_id")),
                        _reading_viewport(payload.get("reading_viewport")),
                    )
                )

            # Embedded images harvested out of office documents during
            # extraction arrive with base64 and no URL — host them too so
            # message previews survive the base64 pruning below and the
            # reader pane can display them.
            for record in attachment_records:
                if record.get("url") or not record.get("base64"):
                    continue
                try:
                    raw_bytes = _b64.b64decode(record["base64"], validate=False)
                except Exception as exc:
                    logger.warning(
                        "skipping embedded-image upload for %r: invalid base64 (%s)",
                        record.get("filename"),
                        exc,
                    )
                    continue
                try:
                    record["url"] = await attachment_store.put(
                        session_id=session_id,
                        attachment_id=record.get("id") or _uuid.uuid4().hex[:12],
                        filename=record.get("filename", "") or "image",
                        data=raw_bytes,
                        mime_type=record.get("mime_type", "") or "",
                    )
                except Exception as exc:
                    logger.warning(
                        "attachment store rejected embedded image %r: %s",
                        record.get("filename"),
                        exc,
                    )

            attachments = [
                Attachment(
                    type=r.get("type", "file"),
                    url=r.get("url", ""),
                    base64=r.get("base64", ""),
                    filename=r.get("filename", ""),
                    mime_type=r.get("mime_type", ""),
                    id=r.get("id", ""),
                    extracted_text=r.get("extracted_text", ""),
                )
                for r in attachment_records
            ]
            # DB persistence copy: drop base64 unconditionally now that the
            # original bytes live in the attachment store. Image attachments
            # used to keep base64 here (which bloated message rows); the URL
            # is now the stable source for previews.
            persisted_attachment_records = [
                {
                    **{k: v for k, v in r.items() if k != "base64"},
                    "base64": "",
                }
                for r in attachment_records
            ]

            new_user_message_id: int | str | None = None
            route = payload.get("capability_route")
            if isinstance(route, dict) and route.get("outcome") == "confirm":
                from deeptutor.services.session.background_tasks import (
                    BACKGROUND_CAPABILITIES,
                )

                if persist_user_message:
                    parent_kwargs: dict[str, Any] = (
                        {"parent_message_id": branch_parent_id}
                        if branch_parent_explicit or branch_parent_id is not None
                        else {}
                    )
                    new_user_message_id = await self.store.add_message(
                        session_id=session_id,
                        role="user",
                        content=raw_user_content,
                        capability=capability_name,
                        attachments=persisted_attachment_records,
                        metadata={
                            "turn_id": turn_id,
                            "capability_route": dict(route),
                        },
                        **parent_kwargs,
                    )
                    fallback_title = " ".join(raw_user_content.split())[:60]
                    if fallback_title:
                        session_row = await self.store.get_session(session_id)
                        existing_title = str((session_row or {}).get("title") or "").strip()
                        if existing_title.lower() in {
                            "",
                            "new chat",
                            "new conversation",
                            "untitled",
                            "untitled session",
                            "新对话",
                        }:
                            with contextlib.suppress(Exception):
                                if await self.store.update_session_title(
                                    session_id, fallback_title
                                ):
                                    await self._publish_live_event(
                                        execution,
                                        StreamEvent(
                                            type=StreamEventType.SESSION_META,
                                            source="capability_routing",
                                            metadata={"title": fallback_title},
                                        ),
                                    )

                confirm_target = str(route.get("suggested_capability") or "deep_research")
                confirm_choices = (
                    ["background", "foreground", "chat"]
                    if confirm_target in BACKGROUND_CAPABILITIES
                    else ["foreground", "chat"]
                )
                confirmation = dict(payload.get("research_confirmation") or {})
                confirmation.update(
                    {
                        "turn_id": turn_id,
                        "status": "waiting_input",
                        "choices": confirm_choices,
                        "capability": confirm_target,
                        "allow_noninteractive": bool(payload.get("allow_auto_route_confirm")),
                    }
                )
                payload["research_confirmation"] = confirmation
                wait_event = StreamEvent(
                    type=StreamEventType.WAIT_FOR_INPUT,
                    source="capability_routing",
                    content=_background_confirm_needed(payload),
                    metadata={
                        "research_confirmation": confirmation,
                        "capability_route": dict(route),
                    },
                )
                published = await self._publish_live_event(execution, wait_event)
                assistant_events.append(published)
                reply = await _wait_for_user_reply()
                hint = _research_confirmation_choice(reply)
                if hint == "foreground":
                    from deeptutor.runtime.registry.capability_registry import (
                        get_capability_registry,
                    )
                    from deeptutor.runtime.request_contracts import (
                        validate_capability_config,
                    )

                    target_capability = str(route.get("suggested_capability") or "deep_research")
                    capability_name = target_capability
                    payload["capability"] = target_capability
                    target_config: dict[str, Any] = {}
                    if target_capability == "deep_research":
                        target_config.setdefault("mode", "report")
                        target_config.setdefault("depth", "standard")
                    payload["config"] = validate_capability_config(target_capability, target_config)
                    routed_capability = get_capability_registry().get(target_capability)
                    if routed_capability is not None:
                        allowed_by_manifest = set(routed_capability.manifest.tools_used)
                        payload["tools"] = [
                            tool
                            for tool in (payload.get("tools") or [])
                            if tool in allowed_by_manifest
                        ]
                    payload["capability_route"] = {
                        **route,
                        "capability": target_capability,
                        "outcome": "route",
                        "execution_hint": "foreground",
                        "auto_routed": True,
                    }
                elif hint == "background":
                    from deeptutor.services.session.background_tasks import (
                        BackgroundTaskLimitError,
                        start_background_child_turn,
                    )

                    parent_session = await self.store.get_session(session_id)
                    if parent_session is None:
                        raise RuntimeError("Conversation not found in this workspace.")
                    snapshot = confirmation.get("chat_snapshot") or {}
                    target_capability = str(route.get("suggested_capability") or "deep_research")
                    try:
                        launch = await start_background_child_turn(
                            self,
                            parent=parent_session,
                            capability=target_capability,
                            payload=payload,
                        )
                    except BackgroundTaskLimitError:
                        if isinstance(snapshot, dict):
                            if isinstance(snapshot.get("tools"), list):
                                payload["tools"] = list(snapshot["tools"])
                            if isinstance(snapshot.get("config"), dict):
                                payload["config"] = dict(snapshot["config"])
                        capability_name = "chat"
                        payload["capability"] = "chat"
                        language = str(payload.get("language") or "en")
                        from deeptutor.services.i18n import t
                        from deeptutor.services.session.background_tasks import (
                            MAX_RUNNING_CHILDREN,
                        )

                        payload["background_limit_notice"] = t(
                            "background.limit_continue",
                            "This conversation already has {limit} background tasks running. Continuing in this conversation instead.",
                            language=language,
                            limit=MAX_RUNNING_CHILDREN,
                        )
                        payload["capability_route"] = {
                            **route,
                            "capability": "chat",
                            "execution_hint": "chat",
                            "auto_routed": False,
                            "reason": payload["background_limit_notice"],
                        }
                    else:
                        if isinstance(snapshot, dict):
                            if isinstance(snapshot.get("tools"), list):
                                payload["tools"] = list(snapshot["tools"])
                            if isinstance(snapshot.get("config"), dict):
                                payload["config"] = dict(snapshot["config"])
                        capability_name = "chat"
                        payload["capability"] = "chat"
                        payload["background_launch"] = launch
                        payload["capability_route"] = {
                            **route,
                            "capability": "chat",
                            "execution_hint": "background",
                            "auto_routed": False,
                        }
                else:
                    snapshot = confirmation.get("chat_snapshot") or {}
                    if isinstance(snapshot, dict):
                        if isinstance(snapshot.get("tools"), list):
                            payload["tools"] = list(snapshot["tools"])
                        if isinstance(snapshot.get("config"), dict):
                            payload["config"] = dict(snapshot["config"])
                    capability_name = "chat"
                    payload["capability"] = "chat"
                    payload["capability_route"] = {
                        **route,
                        "capability": "chat",
                        "execution_hint": hint or "chat",
                        "auto_routed": False,
                    }
                execution.capability = capability_name
                execution.payload = payload
                request_config = dict(payload.get("config", {}) or {})

            launch_fast = payload.get("background_launch")
            if isinstance(launch_fast, dict) and launch_fast.get("session_id"):
                if persist_user_message and new_user_message_id is None:
                    parent_kwargs: dict[str, Any] = (
                        {"parent_message_id": branch_parent_id}
                        if branch_parent_explicit or branch_parent_id is not None
                        else {}
                    )
                    new_user_message_id = await self.store.add_message(
                        session_id=session_id,
                        role="user",
                        content=raw_user_content,
                        capability=capability_name,
                        attachments=persisted_attachment_records,
                        metadata={
                            "turn_id": turn_id,
                            "background_task": dict(launch_fast),
                        },
                        **parent_kwargs,
                    )
                from deeptutor.services.i18n import t

                moved = t(
                    "background.moved",
                    "Moved to background. You can keep chatting while this task runs.",
                    language=str(payload.get("language") or "en"),
                )
                content_ev = StreamEvent(
                    type=StreamEventType.CONTENT,
                    source="background_task",
                    content=moved,
                    metadata={"background_task": dict(launch_fast)},
                )
                published_content = await self._publish_live_event(execution, content_ev)
                assistant_events.append(published_content)
                parent_link: dict[str, Any] = {}
                if new_user_message_id is not None:
                    parent_link["parent_message_id"] = new_user_message_id
                elif branch_parent_id is not None:
                    parent_link["parent_message_id"] = branch_parent_id
                assistant_message_id = await self.store.add_message(
                    session_id=session_id,
                    role="assistant",
                    content=moved,
                    capability=capability_name,
                    events=assistant_events,
                    metadata={"background_task": dict(launch_fast)},
                    **parent_link,
                )
                await self.store.link_turn_message(turn_id, assistant_message_id)
                done_meta: dict[str, Any] = {
                    "status": "completed",
                    "background_task": dict(launch_fast),
                }
                if new_user_message_id is not None:
                    done_meta["user_message_id"] = new_user_message_id
                if assistant_message_id is not None:
                    done_meta["assistant_message_id"] = assistant_message_id
                if isinstance(payload.get("capability_route"), dict):
                    done_meta["capability_route"] = dict(payload["capability_route"])
                await self._flush_buffered_events(execution)
                transitioned = await self._transition_execution(
                    execution,
                    "completed",
                    None,
                )
                if not transitioned:
                    execution.lease_lost = True
                    raise asyncio.CancelledError
                await self._publish_live_event(
                    execution,
                    StreamEvent(
                        type=StreamEventType.DONE,
                        source="background_task",
                        metadata=done_meta,
                    ),
                )
                stream_done_sent = True
                await self._flush_buffered_events(execution)
                return

            effective_route = payload.get("capability_route")
            if (
                isinstance(effective_route, dict)
                and effective_route.get("auto_routed")
                and effective_route.get("outcome") == "route"
            ):
                route_event = StreamEvent(
                    type=StreamEventType.PROGRESS,
                    source="capability_routing",
                    stage="routing",
                    content="",
                    metadata={"capability_route": dict(effective_route)},
                )
                published_route = await self._publish_live_event(execution, route_event)
                assistant_events.append(published_route)

            is_chat_capability = (capability_name or "") in {"", "chat"}
            prior_user_messages = [] if is_chat_capability and new_root else None
            if is_chat_capability and not new_root:
                from deeptutor.services.session.source_inventory import load_source_user_messages

                # Snapshot before persisting this turn's user row. The source
                # manifest, its turn ordinals and prior images share one branch.
                prior_user_messages = await load_source_user_messages(
                    self.store, session_id, branch_parent_id
                )
                if (
                    is_regenerate
                    and prior_user_messages
                    and str(prior_user_messages[-1].get("id"))
                    == str(payload.get("regenerated_from_message_id"))
                ):
                    prior_user_messages.pop()
                if new_user_message_id is not None and prior_user_messages:
                    prior_user_messages = [
                        item
                        for item in prior_user_messages
                        if str(item.get("id")) != str(new_user_message_id)
                    ]

            # Images attached in earlier turns of this conversation stay
            # readable (#1438): re-attach them (URL-only; the multimodal layer
            # resolves the bytes from the attachment store at request time) so
            # a vision model keeps seeing an image the learner attached before.
            # Text attachments are not repeated here — the source inventory's
            # historical walk already serves them. A side chat is deliberately
            # isolated from its own conversation's context.
            if not side_chat_context and not new_root:
                from deeptutor.services.session.source_inventory import (
                    collect_prior_image_attachments,
                )

                prior_images = await collect_prior_image_attachments(
                    self.store,
                    session_id=session_id,
                    leaf_message_id=branch_parent_id,
                    prior_user_messages=prior_user_messages,
                    exclude_urls={
                        str(r.get("url") or "") for r in attachment_records if r.get("url")
                    },
                )
                attachments.extend(
                    Attachment(
                        type="image",
                        url=rec["url"],
                        base64="",
                        filename=rec.get("filename", ""),
                        mime_type=rec.get("mime_type", ""),
                        id=rec.get("id", ""),
                        # Prior-turn images are labelled for the model (#2632):
                        # without the marker the multimodal layer presents them
                        # like current-turn uploads.
                        historical=bool(rec.get("historical", False)),
                        source_message_id=str(rec.get("source_message_id", "") or ""),
                    )
                    for rec in prior_images
                )

            sidebar_system_context = ""
            if side_chat_context:
                sidebar_system_context = _format_side_chat_context(
                    side_chat_context,
                    language=str(payload.get("language", "en") or "en"),
                )

            # Quiz follow-up context is part of the child session's durable
            # history and is inserted exactly once. Selection tutoring is
            # intentionally different: its source passage remains a per-turn
            # sidebar context and must not be copied into chat history.
            if followup_question_context:
                existing_messages = await self.store.get_messages_for_context(
                    session_id, leaf_message_id=branch_parent_id
                )
                if not existing_messages and branch_parent_id is None:
                    branch_parent_id = await self.store.add_message(
                        session_id=session_id,
                        role="system",
                        content=_format_followup_question_context(
                            followup_question_context,
                            language=str(payload.get("language", "en") or "en"),
                        ),
                        capability=capability_name or "chat",
                    )
                    new_root = False

            llm_config, llm_scope_token = activate_llm_selection(payload.get("llm_selection"))
            builder = (
                self._create_context_builder(tutoring=True)
                if workspace_mode == WORKSPACE_MODE_MASTERY
                else self._create_context_builder()
            )

            async def _emit_context_event(event: StreamEvent) -> None:
                if event.source in {"context", "context_builder"}:
                    return
                await self._publish_live_event(execution, event)

            if new_root:
                # None means "all rows" to a store. An explicit null in the
                # request means the opposite: the new question has no ancestors.
                from deeptutor.services.session.context_builder import ContextBuildResult

                history_result = ContextBuildResult([], "", "", [], 0, 0, model_history=[])
            else:
                history_result = await builder.build(
                    session_id=session_id,
                    llm_config=llm_config,
                    language=payload.get("language", "en"),
                    on_event=_emit_context_event,
                    leaf_message_id=branch_parent_id,
                    current_message_id=(
                        payload.get("regenerated_from_message_id")
                        if is_regenerate
                        else new_user_message_id
                    ),
                    **(
                        {"request_guard": True}
                        if is_chat_capability and workspace_mode != WORKSPACE_MODE_MASTERY
                        else {}
                    ),
                )
            memory_context = ""
            if memory_references:
                require_module("memory")
                from deeptutor.services.memory import get_memory_store

                memory_context = get_memory_store().read_l3_concat()

            # One snapshot per turn; selected-text tutoring stays independent
            # of an unrelated mission from earlier conversations (#1407).
            learning_journal_context = ""
            if not side_chat_context:
                try:
                    learning_journal_context = get_learning_journal_store().injection_markdown()
                except (OSError, ValueError):
                    logger.exception("Unable to read the learning journal; preserving its file")

            # Persona: at most one behaviour preset per turn, eagerly
            # injected (a persona must shape the voice from the first
            # token). Resolution: the user's own workspace first, then
            # admin-authored presets for every role (personas carry no
            # privileged workflow, so no grant gate applies).
            from deeptutor.multi_user.context import get_current_user
            from deeptutor.services.persona import (
                get_persona_service,
                load_visible_for_context,
            )

            current_user = get_current_user()
            learner_profile_prompt = ""
            if not current_user.is_admin:
                from deeptutor.multi_user.identity import get_user_by_id
                from deeptutor.multi_user.learner_profile import prompt_block

                account = get_user_by_id(current_user.id)
                if account and str(account[1].get("preset") or "standard") == "learner":
                    learner_profile_prompt = prompt_block(account[1].get("learner_profile"))
            from deeptutor.services.settings.user_profile import user_profile_prompt

            requested_persona = str(payload.get("persona") or "").strip()
            persona_context = (
                load_visible_for_context(
                    requested_persona,
                    workspace=get_persona_service(),
                )
                if requested_persona
                else ""
            )
            active_persona = requested_persona if persona_context else ""

            from deeptutor.services.skill.runtime import skill_context

            active_skills, skills_manifest = skill_context()

            # Chat capability uses the lightweight manifest + read_source
            # affordance (no upstream LLM call, no wholesale-dump into the
            # user message). All other capabilities keep the legacy concat
            # path because their internal pipelines consume the named blocks
            # (``[Notebook Context]`` etc.) directly.
            source_manifest_text = ""
            source_index: dict[str, str] = {}

            if prior_user_messages is not None:
                from deeptutor.services.session.source_inventory import (
                    build_inventory,
                    render_manifest,
                )

                resolved_notebook_records = (
                    get_notebook_manager().get_records_by_references(notebook_references)
                    if notebook_references
                    else []
                )
                inventory = await build_inventory(
                    self.store,
                    session_id=session_id,
                    leaf_message_id=branch_parent_id,
                    current_turn_ordinal=len(prior_user_messages) + 1,
                    prior_user_messages=prior_user_messages,
                    fresh_attachment_records=attachment_records,
                    fresh_notebook_records=resolved_notebook_records,
                    fresh_book_sections=book_context_result.sections,
                    fresh_history_session_ids=history_references,
                    fresh_question_entry_ids=question_notebook_references,
                    fresh_partner_group_references=partner_group_references,
                    fresh_reading_references=reading_references,
                    language=str(payload.get("language", "en") or "en"),
                )
                # The model may run for minutes. Release the source rows as soon
                # as their inputs have been materialized.
                del prior_user_messages
                source_manifest_text, source_index = render_manifest(inventory)
                effective_user_message = with_answers(
                    with_quotes(raw_user_content, quotes), answers
                )
            else:
                if notebook_references:
                    referenced_records = get_notebook_manager().get_records_by_references(
                        notebook_references
                    )
                    if referenced_records:
                        analysis_agent = NotebookAnalysisAgent(
                            language=str(payload.get("language", "en") or "en")
                        )
                        notebook_context = await analysis_agent.analyze(
                            user_question=raw_user_content,
                            records=referenced_records,
                            emit=_emit_context_event,
                        )

                if history_references:
                    from deeptutor.services.session.source_inventory import (
                        serialize_referenced_transcript,
                    )

                    history_records: list[dict[str, Any]] = []
                    for session_ref in history_references:
                        history_session_id = str(session_ref or "").strip()
                        if not history_session_id:
                            continue

                        history_session = await self.store.get_session(history_session_id)
                        if not history_session:
                            continue

                        history_messages = await self.store.get_messages_for_context(
                            history_session_id
                        )
                        transcript = serialize_referenced_transcript(
                            history_session,
                            history_messages,
                            language=str(payload.get("language", "en") or "en"),
                        )
                        if not transcript:
                            continue

                        history_summary = str(
                            history_session.get("compressed_summary", "") or ""
                        ).strip()
                        if not history_summary:
                            history_summary = _clip_text(
                                " ".join(
                                    str(message.get("content", "") or "").strip()
                                    for message in history_messages[-4:]
                                    if str(message.get("content", "") or "").strip()
                                ),
                                limit=400,
                            )
                        if not history_summary:
                            history_summary = f"{len(history_messages)} messages"

                        history_records.append(
                            {
                                "id": history_session_id,
                                "notebook_id": "__history__",
                                "notebook_name": "History",
                                "title": str(
                                    history_session.get("title", "") or "Untitled session"
                                ),
                                "summary": history_summary,
                                "output": transcript,
                                "metadata": {
                                    "session_id": history_session_id,
                                    "source": "history",
                                },
                            }
                        )

                    if history_records:
                        analysis_agent = NotebookAnalysisAgent(
                            language=str(payload.get("language", "en") or "en")
                        )
                        history_context = await analysis_agent.analyze(
                            user_question=raw_user_content,
                            records=history_records,
                            emit=_emit_context_event,
                        )
                        if not history_context.strip():
                            MAX_FALLBACK_CHARS = 8000
                            parts: list[str] = []
                            total = 0
                            for record in history_records:
                                output = record.get("output")
                                if not output:
                                    continue
                                part = f"## Session: {record.get('title', 'Untitled')}\n{output}"
                                if total + len(part) > MAX_FALLBACK_CHARS:
                                    remaining = MAX_FALLBACK_CHARS - total
                                    if remaining > 100:
                                        parts.append(part[:remaining] + "\n...(truncated)")
                                    break
                                parts.append(part)
                                total += len(part)
                            history_context = "\n\n".join(parts)

                if question_notebook_references:
                    question_bank_context = await _build_question_bank_context(
                        self.store, question_notebook_references
                    )

                effective_user_message = raw_user_content
                context_parts: list[str] = []
                if quotes:
                    context_parts.append(quote_block(quotes))
                if answers:
                    context_parts.append(answer_block(answers))
                if document_texts:
                    context_parts.append("[Attached Documents]\n" + "\n\n".join(document_texts))
                if book_context:
                    context_parts.append(f"[Book Context]\n{book_context}")
                if reading_references:
                    reading_context = await asyncio.to_thread(
                        _reading_sections_context, reading_references
                    )
                    if reading_context:
                        context_parts.append(f"[Reading Sections]\n{reading_context}")
                if notebook_context:
                    context_parts.append(f"[Notebook Context]\n{notebook_context}")
                if history_context:
                    context_parts.append(f"[History Context]\n{history_context}")
                if question_bank_context:
                    context_parts.append(f"[Question Bank Context]\n{question_bank_context}")
                if context_parts:
                    context_parts.append(f"[User Question]\n{raw_user_content}")
                    effective_user_message = "\n\n".join(context_parts)

            # A mastery topic carries materials the learner chose once, in the
            # create-topic wizard. They grounded the outline and were then never
            # seen again: the tutor taught the learner's own book from parametric
            # memory while its prompt claimed to teach *from* it.
            #
            # Deliberately NOT fed into ``source_index``: that key is what wakes
            # the explore_context pre-pass, which forces a bounded "read
            # everything relevant" investigation before the tutor's first LLM
            # call — the right posture for chat, wrong for tutoring, where the
            # model should decide for itself, turn by turn, whether a knowledge
            # point needs the source text at all. Mastery instead gets its own
            # index (``mastery_topic_source_index``) that only
            # ``MasteryLoopCapability`` wires to ``read_source``, so the manifest
            # (rendered into ``context.source_manifest`` below) is the only thing
            # every turn pays for; reading a material is the tutor's own call.
            #
            # Guarded on an empty chat-path index so materials the learner
            # attached to *this turn* (which took the chat path above) always win.
            mastery_topic_source_index: dict[str, str] = {}
            if workspace_mode == WORKSPACE_MODE_MASTERY and not source_index:
                topic_path_id = _mastery_path_id(payload.get("mastery_path_id"))
                if topic_path_id:
                    source_manifest_text, mastery_topic_source_index = await asyncio.to_thread(
                        _topic_material_manifest, topic_path_id
                    )

            # A card answer rides in on this turn's message, because posing a
            # question ends its turn. Rule on it before the tutor starts: the
            # card is on screen showing only what the learner picked, and the
            # verdict it is waiting for is already server-side.
            mastery_card_grade: dict[str, Any] | None = None
            mastery_card_rejection: dict[str, Any] | None = None
            mastery_card_skip: dict[str, Any] | None = None
            if workspace_mode == WORKSPACE_MODE_MASTERY:
                mastery_card_grade = await self._grade_submitted_card_answer(
                    execution,
                    path_id=_mastery_path_id(payload.get("mastery_path_id")),
                    answer=payload.get("mastery_answer") or {},
                )
                if mastery_card_grade and mastery_card_grade.get("reason") == "stale_card":
                    mastery_card_rejection = mastery_card_grade
                    mastery_card_grade = None
                # And its counterpart: a question the learner declined instead
                # of answering. Dropped here for the same reason a card answer
                # is graded here — the path must already be clear of it when
                # the tutor reads its first mastery_status.
                mastery_card_skip = await self._skip_card_question(
                    execution,
                    path_id=_mastery_path_id(payload.get("mastery_path_id")),
                    skip=payload.get("mastery_skip") or {},
                )

            # Agentic actions receive workspace behavior through loop
            # capabilities and tools. Standalone pipelines (Quiz, Research,
            # Visualize) cannot call those hooks, so give them a bounded,
            # explicit snapshot of the same workspace instead.
            if not is_chat_capability and capability_name not in {
                "ask_questions",
                "deep_solve",
                "immersive_reading",
                "mastery_path",
            }:
                workspace_context = ""
                if workspace_mode == WORKSPACE_MODE_READING:
                    workspace_context = await asyncio.to_thread(
                        _reading_action_context,
                        _reading_material_id(payload.get("reading_material_id")),
                        _reading_viewport(payload.get("reading_viewport")),
                        raw_user_content,
                    )
                elif workspace_mode == WORKSPACE_MODE_MASTERY:
                    workspace_context = await asyncio.to_thread(
                        _mastery_action_context,
                        _mastery_path_id(payload.get("mastery_path_id")),
                        source_manifest_text,
                        mastery_topic_source_index,
                    )
                # Audio overview reads the page itself and takes the message as
                # its topic, so the page must not be folded into the message.
                elif payload.get("note_document_id") and capability_name != "audio_overview":
                    from deeptutor.modules.catalog import require_module

                    require_module("co-writer")
                    from deeptutor.capabilities.notes.capability import note_action_context

                    workspace_context = await asyncio.to_thread(
                        note_action_context,
                        str(payload.get("note_document_id")),
                        payload.get("note_generation") or {},
                        session_id=session_id,
                        language=str(payload.get("language", "en") or "en"),
                    )
                if workspace_context:
                    effective_user_message = (
                        f"[Workspace Context]\n{workspace_context}\n\n"
                        f"[User Question]\n{effective_user_message}"
                    )

            conversation_history = list(history_result.conversation_history)
            conversation_context_text = history_result.context_text

            # SQLite returns integer rowids; PocketBase returns its string
            # record ids. Both are opaque to this layer — they only flow into
            # ``parent_message_id`` chaining and the DONE reconcile metadata.
            if persist_user_message and new_user_message_id is None:
                # Match the exact branch that supplied the history. This also
                # preserves the link on stores without SQLite's auto-append.
                parent_kwargs: dict[str, Any] = (
                    {"parent_message_id": branch_parent_id}
                    if branch_parent_explicit or branch_parent_id is not None
                    else {}
                )
                new_user_message_id = await self.store.add_message(
                    session_id=session_id,
                    role="user",
                    content=raw_user_content,
                    capability=capability_name,
                    attachments=persisted_attachment_records,
                    metadata={
                        **_request_snapshot_metadata(
                            payload=payload,
                            content=raw_user_content,
                            capability=capability_name,
                            config=request_config,
                            attachments=persisted_attachment_records,
                            notebook_references=notebook_references,
                            history_references=history_references,
                            partner_group_references=partner_group_references,
                            question_notebook_references=question_notebook_references,
                            book_references=book_references,
                            reading_references=reading_references,
                            persona=active_persona,
                            memory_references=memory_references,
                            llm_selection=payload.get("llm_selection"),
                        ),
                        # A recovered worker_lost turn may never have an
                        # assistant row. Keep its exact user-row association.
                        "turn_id": turn_id,
                    },
                    **parent_kwargs,
                )

            # Assistant continues the same branch as the user message it
            # answers. If we just persisted a new user row we chain off
            # that; if we did not (regenerate path) and the caller pinned a
            # parent, we use it; otherwise we let the store auto-append
            # (legacy behavior).
            if new_user_message_id is not None:
                parent["parent_message_id"] = new_user_message_id
            elif branch_parent_explicit:
                parent["parent_message_id"] = branch_parent_id
            elif is_regenerate and payload.get("regenerated_from_message_id") is not None:
                # Regenerate reuses the saved user row. PocketBase ids are
                # strings, so they cannot travel through the SQLite-only
                # parent_message_id request field, but the assistant still
                # needs an explicit link to hide an older failed attempt.
                parent["parent_message_id"] = payload["regenerated_from_message_id"]

            # The main chat surface is the learner's primary source of
            # questions. Record it as an L1 trace so the memory backlog and
            # ``recall.recent_queries`` see ordinary conversation, not only KB
            # searches. Side chats stay isolated from global memory, regenerate
            # turns do not persist a user row, and trace capture must never
            # break the turn.
            if new_user_message_id is not None and not side_chat_context:
                trace_text = raw_user_content.strip()
                if trace_text:
                    try:
                        from deeptutor.modules.catalog import module_enabled

                        if module_enabled("memory"):
                            from deeptutor.services.memory import get_memory_store
                            from deeptutor.services.memory.trace import TraceEvent

                            await get_memory_store().emit(
                                TraceEvent.new(
                                    "chat",
                                    "query",
                                    {
                                        "query": trace_text[:2000],
                                        "capability": capability_name,
                                    },
                                    session_id=session_id,
                                    turn_id=turn_id,
                                )
                            )
                    except Exception:
                        logger.warning("chat trace emit failed for turn %s", turn_id, exc_info=True)

            if not side_chat_context:
                from deeptutor.services.task_board import get_task_board_store
                from deeptutor.services.workspace.context import current_workspace_id

                task_context = await asyncio.to_thread(
                    get_task_board_store(migrate_legacy=False).context_text,
                    current_workspace_id(),
                    session_id,
                )
                source_manifest_text += task_context

            # A regenerated reply gets a new execution ID but answers an existing
            # learner submission. Trust only the original user row in this session.
            mastery_answer_turn_id = ""
            if (
                workspace_mode == WORKSPACE_MODE_MASTERY
                and is_regenerate
                and not persist_user_message
                and payload.get("regenerated_from_message_id") is not None
            ):
                original_id = str(payload["regenerated_from_message_id"])
                original = next(
                    (
                        row
                        for row in reversed(await self.store.get_messages(session_id))
                        if str(row["id"]) == original_id and row.get("role") == "user"
                    ),
                    None,
                )
                if original and original.get("content") == raw_user_content:
                    mastery_answer_turn_id = (original.get("metadata") or {}).get("turn_id") or ""

            context = UnifiedContext(
                session_id=session_id,
                user_message=effective_user_message,
                conversation_history=conversation_history,
                enabled_tools=payload.get("tools"),
                # A side chat stays isolated from global memory and every
                # other auto-mounted built-in.
                allowed_builtin_tools=[] if side_chat_context else None,
                active_capability=payload.get("capability"),
                knowledge_bases=payload.get("knowledge_bases", []),
                attachments=attachments,
                config_overrides=request_config,
                language=payload.get("language", "en"),
                memory_context=memory_context,
                ui_language=payload.get("_ui_language"),
                learning_journal_context=learning_journal_context,
                persona_context=persona_context,
                sidebar_context=sidebar_system_context,
                skills_manifest=skills_manifest,
                active_skills_context=active_skills,
                source_manifest=source_manifest_text,
                runtime=TurnRuntimeContext(
                    model_history=getattr(history_result, "model_history", None),
                    previous_model_turn=getattr(history_result, "previous_model_turn", None),
                    turn_id=turn_id,
                    wait_for_user_reply=_wait_for_user_reply,
                    drain_user_inputs=inbox.drain,
                    subagent_consult_budget=payload.get("subagent_consult_budget"),
                    consult_partner_id=payload.get("consult_partner_id"),
                    partner_discussion_group_id=payload.get("partner_discussion_group_id"),
                    answer_by=payload.get("answer_by"),
                    workspace=get_content_workspace_service().create_runtime_context(
                        capability=capability_name,
                        session_id=session_id,
                        turn_id=turn_id,
                        workspace_id=payload.get("_content_workspace_id"),
                        instructions=payload.get("_workspace_instructions"),
                    ),
                ),
                metadata={
                    "conversation_summary": history_result.conversation_summary,
                    "conversation_context_text": conversation_context_text,
                    "history_token_count": history_result.token_count,
                    "history_budget": history_result.budget,
                    "reply_language_fixed": bool(payload.get("_reply_language_fixed")),
                    "turn_id": turn_id,
                    "question_followup_context": followup_question_context or {},
                    "side_chat_context": side_chat_context or {},
                    "notebook_references": notebook_references,
                    "history_references": history_references,
                    "partner_group_references": partner_group_references,
                    "question_notebook_references": question_notebook_references,
                    "book_references": book_references,
                    "reading_references": reading_references,
                    "learner_profile_prompt": learner_profile_prompt,
                    "user_profile_prompt": user_profile_prompt(),
                    "mastery_path_id": _mastery_path_id(payload.get("mastery_path_id")),
                    "mastery_mode": workspace_mode == WORKSPACE_MODE_MASTERY,
                    "mastery_answer_turn_id": mastery_answer_turn_id,
                    # What this conversation is doing. It picks the tutor's
                    # prompt block and decides which tools will run, so it has
                    # to reach the turn context, not just the payload. Raw:
                    # "never recorded" is a distinct state from any mode.
                    "mastery_session_mode": payload.get("mastery_session_mode"),
                    # The ruling this turn opened with, when it opened with one.
                    # The tutor reads it as a seed rather than grading again.
                    "mastery_card_grade": mastery_card_grade or {},
                    "mastery_card_rejection": mastery_card_rejection or {},
                    # The question this turn opened by dropping, if it did.
                    "mastery_card_skip": mastery_card_skip or {},
                    # Whether the message is a pick on the open card at all,
                    # graded or not: "A" is an answer, not something to search.
                    "mastery_card_answered": workspace_mode == WORKSPACE_MODE_MASTERY
                    and bool(payload.get("mastery_answer")),
                    # The exact card this turn is answering, so mastery_assess
                    # resolves a choice label only against that interaction.
                    "mastery_card_answer_question_id": str(
                        (payload.get("mastery_answer") or {}).get("question_id") or ""
                    ).strip(),
                    "mastery_path_lease_managed": mastery_lease_managed,
                    # Immersive reading: the open material activates the reading
                    # capability and binds its tools; the viewport tells the
                    # model where the user is actually looking.
                    "note_document_id": payload.get("note_document_id"),
                    "note_generation": payload.get("note_generation") or {},
                    # What this conversation is authoring, for the creator
                    # loop extension (deeptutor.capabilities.creator). Empty
                    # string, like every other turn-kind flag here, means
                    # "not active" rather than absent.
                    "create_target": payload.get("create_target") or "",
                    "reading_material_id": _reading_material_id(payload.get("reading_material_id")),
                    "reading_material_revision": _reading_material_revision(
                        payload.get("reading_material_revision")
                    ),
                    "reading_workspace_id": _reading_workspace_id(
                        payload.get("reading_workspace_id")
                    ),
                    "immersive_reading_mode": workspace_mode == WORKSPACE_MODE_READING,
                    "reading_viewport": _reading_viewport(payload.get("reading_viewport")),
                    "book_context": book_context,
                    "book_context_warnings": book_context_result.warnings,
                    "memory_references": memory_references,
                    "question_bank_context": question_bank_context,
                    "memory_context": memory_context,
                    "active_persona": active_persona,
                    "llm_selection": payload.get("llm_selection") or {},
                    "llm_model": str(getattr(llm_config, "model", "") or ""),
                    "llm_provider": str(getattr(llm_config, "provider_name", "") or ""),
                    "llm_reasoning_effort": str(getattr(llm_config, "reasoning_effort", "") or ""),
                    "capability_route": payload.get("capability_route"),
                    # Per-turn full-text payload for read_source. Empty when
                    # the manifest is empty (non-chat capabilities, or chat
                    # turns with no attached sources). Consumed by the chat
                    # pipeline's tool kwargs injector, and — a non-empty value
                    # here specifically — by the explore_context pre-pass.
                    "source_index": source_index,
                    # A mastery topic's materials, read on demand by the
                    # tutor's own read_source calls (see
                    # ``MasteryLoopCapability.augment_kwargs``). Kept separate
                    # from ``source_index`` so topic materials never trigger
                    # explore_context's forced pre-pass.
                    "mastery_topic_source_index": {
                        **mastery_topic_source_index,
                        **getattr(history_result, "history_sources", {}),
                    },
                },
            )

            pending_done_event: StreamEvent | None = None
            launch = payload.get("background_launch")
            limit_notice = str(payload.get("background_limit_notice") or "").strip()
            if isinstance(launch, dict) and launch.get("session_id"):
                language = str(payload.get("language") or "en")
                from deeptutor.services.i18n import t

                moved = t(
                    "background.moved",
                    "Moved to background. You can keep chatting while this task runs.",
                    language=language,
                )

                async def _background_events():
                    yield StreamEvent(
                        type=StreamEventType.CONTENT,
                        source="background_task",
                        content=moved,
                        metadata={"background_task": dict(launch)},
                    )
                    yield StreamEvent(
                        type=StreamEventType.DONE,
                        source="background_task",
                        metadata={"background_task": dict(launch), "status": "completed"},
                    )

                event_iter = _background_events()
            else:
                event_iter = self.turn_engine.execute(context)
                if limit_notice:
                    chat_events = event_iter

                    async def _chat_with_limit_notice():
                        yield StreamEvent(
                            type=StreamEventType.CONTENT,
                            source="capability_routing",
                            content=f"{limit_notice}\n\n",
                        )
                        async for event in chat_events:
                            yield event

                    event_iter = _chat_with_limit_notice()
            async for event in event_iter:
                if event.type == StreamEventType.SESSION:
                    continue
                if event.type == StreamEventType.DONE:
                    pending_done_event = event
                    if event.metadata.get("usage_summary"):
                        assistant_events.append(event.to_dict())
                    capability_route = payload.get("capability_route")
                    if isinstance(capability_route, dict):
                        pending_done_event.metadata = {
                            **pending_done_event.metadata,
                            "capability_route": dict(capability_route),
                        }
                    continue
                if event.type == StreamEventType.WAIT_FOR_INPUT:
                    await _park_for_reply()
                session_row = await self.store.get_session(session_id)
                if (
                    session_row is not None
                    and str((session_row.get("preferences") or {}).get("session_kind") or "")
                    == "background_task"
                ):
                    from deeptutor.services.session.background_tasks import update_child_fields

                    stage = str(getattr(event, "stage", "") or event.metadata.get("stage") or "")
                    if stage:
                        await update_child_fields(self.store, session_id, stage=stage)
                payload_event = await self._publish_live_event(execution, event)
                if payload_event.get("type") not in {"done", "session"}:
                    # Cards and tool calls render between runs of answer
                    # text. Persist the exact boundary each one sat at so a
                    # reloaded turn lays the answer out the way it streamed,
                    # and so future context can replay assistant -> user ->
                    # assistant in order.
                    _stamp_content_offset(payload_event, _persisted_answer)
                    assistant_events.append(payload_event)
                if _should_capture_assistant_content(event):
                    call_id = (event.metadata or {}).get("call_id")
                    content_segments.append((str(call_id) if call_id else None, event.content))
                for attachment in artifact_attachments(event):
                    if attachment["url"] not in seen_artifact_urls:
                        seen_artifact_urls.add(attachment["url"])
                        generated_attachments.append(attachment)

            provider_response_state = normalize_provider_response_state(
                context.runtime.provider_response_state
            )
            assistant_provider_metadata = {
                **(
                    {"background_task": dict(payload["background_launch"])}
                    if isinstance(payload.get("background_launch"), dict)
                    else {}
                ),
                **(
                    {"provider_response_state": provider_response_state}
                    if provider_response_state
                    else {}
                ),
                **(
                    {"model_turn": context.runtime.model_turn} if context.runtime.model_turn else {}
                ),
            } or None
            if side_chat_context:
                # Persist the identity beside the prompt so a future backfill
                # does not have to parse localized instructions. The preference
                # on the thread remains the canonical anchor.
                source_message_id = side_chat_context.get("quoted_message_id")
                if source_message_id is None and side_chat_context.get("selected_text"):
                    source_message_id = side_chat_context.get("source_message_id")
                if source_message_id is not None:
                    assistant_provider_metadata = assistant_provider_metadata or {}
                    assistant_provider_metadata[SOURCE_MESSAGE_METADATA_KEY] = {
                        "message_id": source_message_id,
                        "role": str(side_chat_context.get("source_message_role") or ""),
                    }

            # A mastery turn may have changed which path it is on
            # (``mastery_switch`` / ``mastery_leave``). The conversation's
            # stored preference already followed it; tell the open client too,
            # so what it shows as "currently mastering" is not the path the
            # turn merely started on.
            await self._publish_mastery_path_change(
                execution,
                capability_name=capability_name,
                started_on=_mastery_path_id(payload.get("mastery_path_id")),
                ended_on=str(context.metadata.get("mastery_path_id") or ""),
                mastery_mode=mastery_lease_managed,
            )
            # …and it may have changed what the conversation is *doing*
            # (``mastery_mode``). Same reason as the path above: the stored
            # preference already followed it, the open client has not.
            await self._publish_mastery_mode_change(
                execution,
                started_in=str(payload.get("mastery_session_mode") or ""),
                ended_in=str(context.metadata.get("mastery_session_mode") or ""),
            )

            # Office binaries the browser cannot render need their text pulled
            # out now, while the files are still on disk, or their preview card
            # opens empty. Skipped on the cancelled path below: that one is
            # already unwinding and must not start new blocking work.
            await fill_preview_text(generated_attachments)

            # Persist every published content segment. Apply the CJK Markdown
            # repair only after every streamed segment has
            # arrived, so no incomplete response is ever rewritten.
            assistant_content = _repair_chinese_emphasis_for_persistence(
                _persisted_answer(),
                str(payload.get("language", "en") or "en"),
            )

            replacement = execution.replace_assistant_message_id
            turn_status, turn_error = _resolve_turn_outcome(assistant_events, pending_done_event)
            if replacement is not None:
                parent["replace_assistant_message_id"] = replacement

            async def _save_assistant_reply() -> int | str:
                message_id = await self.store.add_message(
                    session_id=session_id,
                    role="assistant",
                    content=assistant_content,
                    capability=capability_name,
                    events=[],
                    attachments=generated_attachments or None,
                    metadata=assistant_provider_metadata,
                    **parent,
                )
                if replacement is not None and not message_id:
                    raise RuntimeError("Unable to persist the replacement assistant message")
                await self.store.link_turn_message(turn_id, message_id)
                return message_id

            # The database can commit the insert before returning its id.
            # Let the same write finish linking the row if Stop arrives.
            assistant_message_id = None
            if replacement is None or turn_status == "completed":
                assistant_write = asyncio.create_task(_save_assistant_reply())
                assistant_message_id = await asyncio.shield(assistant_write)
            failure_code, retryable = _resolve_turn_failure_metadata(assistant_events)
            if pending_done_event is None:
                pending_done_event = StreamEvent(
                    type=StreamEventType.DONE,
                    source=capability_name,
                    metadata={"status": turn_status},
                )
            else:
                pending_done_event.metadata = {
                    **pending_done_event.metadata,
                    "status": turn_status,
                }
            if failure_code:
                pending_done_event.metadata["error_code"] = failure_code
            if retryable:
                pending_done_event.metadata["retryable"] = True
            # Attach the persisted row ids so the frontend can reconcile its
            # optimistic (negative) message ids with a targeted in-place swap
            # instead of refetching and re-rendering the whole session.
            accepted_user_message_id = new_user_message_id
            if accepted_user_message_id is None and is_regenerate:
                accepted_user_message_id = payload.get("regenerated_from_message_id")
            persisted_ids = {
                key: value
                for key, value in (
                    ("user_message_id", accepted_user_message_id),
                    ("assistant_message_id", assistant_message_id),
                )
                if value
            }
            if persisted_ids:
                pending_done_event.metadata = {**pending_done_event.metadata, **persisted_ids}
            if isinstance(payload.get("background_launch"), dict):
                pending_done_event.metadata = {
                    **pending_done_event.metadata,
                    "background_task": dict(payload["background_launch"]),
                }
            session_row = await self.store.get_session(session_id)
            if (
                session_row is not None
                and str((session_row.get("preferences") or {}).get("session_kind") or "")
                == "background_task"
            ):
                from deeptutor.services.session.background_tasks import (
                    update_child_fields,
                    write_result_card,
                )

                child_status = (
                    "completed"
                    if turn_status == "completed"
                    else "cancelled"
                    if turn_status == "cancelled"
                    else "failed"
                )
                error = None
                if child_status == "failed":
                    error = str(
                        (pending_done_event.metadata or {}).get("error")
                        or assistant_content
                        or "Background task failed"
                    )
                artifact_ref = {
                    "session_id": session_id,
                    "kind": "background_task",
                    "capability": capability_name,
                }
                await update_child_fields(
                    self.store,
                    session_id,
                    status=child_status,
                    stage=child_status,
                    error=error,
                    artifact_ref=artifact_ref,
                    summary=assistant_content
                    or _background_status_summary(
                        capability_name,
                        child_status,
                        str(payload.get("language") or "en"),
                    ),
                )
                parent_id = str(
                    (session_row.get("preferences") or {}).get("parent_session_id") or ""
                )
                if parent_id:
                    summary = assistant_content or _background_status_summary(
                        capability_name,
                        child_status,
                        str(payload.get("language") or "en"),
                    )
                    await write_result_card(
                        self.store,
                        parent_session_id=parent_id,
                        child_session_id=session_id,
                        capability=capability_name,
                        status=child_status,
                        summary=summary,
                        error=error,
                        artifact_ref=artifact_ref,
                    )
            # A learning block's "Generate" ran a pipeline that cannot propose
            # edits itself; file its result on that block before DONE, so the
            # page finds the review as soon as it hears the turn ended.
            note_generation = payload.get("note_generation") or {}
            if (
                turn_status == "completed"
                and capability_name != "chat"
                and note_generation.get("block_id")
                and payload.get("note_document_id")
            ):
                from deeptutor.modules.catalog import require_module

                require_module("co-writer")
                from deeptutor.capabilities.notes.generation import propose_generated_block

                zh = str(payload.get("language", "en") or "en").startswith("zh")
                try:
                    await asyncio.to_thread(
                        propose_generated_block,
                        note_document_id=str(payload.get("note_document_id")),
                        generation=note_generation,
                        events=assistant_events,
                        response=assistant_content,
                        turn_id=turn_id,
                        explanation=(
                            "为这个块生成的内容，替换前请先确认。"
                            if zh
                            else "Generated for this block. Review before replacing."
                        ),
                    )
                except Exception:
                    logger.warning(
                        "Filing the generated note block failed for turn %s", turn_id, exc_info=True
                    )
            # Commit all non-terminal events and the terminal row before DONE
            # becomes visible. The DONE envelope itself is then appended and
            # synchronously flushed, so a reconnect can never observe a
            # terminal row with a missing durable event prefix.
            await self._flush_buffered_events(execution)
            transitioned = await self._transition_execution(
                execution,
                turn_status,
                turn_error,
                failure_code=failure_code,
                retryable=retryable,
            )
            if not transitioned:
                execution.lease_lost = True
                raise asyncio.CancelledError
            await self._publish_live_event(execution, pending_done_event)
            stream_done_sent = True
            await self._flush_buffered_events(execution)
            if not is_regenerate and turn_status == "completed":
                # Title generation is post-turn metadata. Keep it after DONE
                # so the composer and duration clock stop as soon as the
                # assistant answer is saved; the frontend keeps this socket
                # open briefly so the later ``session_meta`` title update can
                # still arrive.
                try:
                    current_usage.reset(usage_token)
                    usage_token = None
                    await self._maybe_generate_session_title(
                        execution=execution,
                        session_id=session_id,
                        ui_language=str(payload.get("language", "en") or "en"),
                    )
                except Exception:
                    # Not debug: this step is the only thing that names a
                    # conversation, and it has no other error surface. Hiding
                    # its failures below the default log level is what let a
                    # broken title path go unnoticed.
                    logger.warning(
                        "Session title generation failed for turn %s", turn_id, exc_info=True
                    )
            # Flush once every terminal/post-turn event (DONE, and the title
            # ``session_meta`` above) has been published, not before: a
            # client that reconnects after this task's ``finally`` pops
            # ``execution`` from ``_executions`` falls back entirely to this
            # persisted backlog, and ``subscribe_turn`` synthesises an
            # id-less DONE when it finds none there -- permanently orphaning
            # the just-persisted assistant reply from that client's
            # reconcile path (it can still see the message after a full
            # session reload, since the row itself is fine; only the
            # targeted in-place swap is unreachable).
            await self._flush_buffered_events(execution)
        except asyncio.CancelledError:
            if execution.lease_lost:
                # The owner can no longer prove it holds the fencing token.
                # Do not publish or persist anything else; leader recovery
                # preserves the shared stream and writes worker_lost.
                if assistant_write is not None and not assistant_write.done():
                    assistant_write.cancel()
                    await asyncio.gather(assistant_write, return_exceptions=True)
                raise
            terminal_status = "failed" if execution.shutdown_requested else "cancelled"
            terminal_error = (
                "Server shutdown interrupted this turn"
                if execution.shutdown_requested
                else "Turn cancelled"
            )
            failure_code = "server_shutdown" if execution.shutdown_requested else ""
            retryable = execution.shutdown_requested
            if not stream_done_sent:
                await self._publish_live_event(
                    execution,
                    StreamEvent(
                        type=StreamEventType.ERROR,
                        source=capability_name,
                        content=terminal_error,
                        metadata={
                            "turn_terminal": True,
                            "status": terminal_status,
                            "error_code": failure_code,
                            "retryable": retryable,
                        },
                    ),
                )
            with contextlib.suppress(Exception):
                await self._flush_buffered_events(execution)
            # Best-effort: persist what the turn already produced (streamed
            # answer text, trace events, generated files) so cancelling a
            # turn does not erase visible work — files the model created are
            # on disk either way and must stay reachable. Shielded because
            # we are already unwinding a cancellation. Every step is
            # suppressed separately so the status update below always runs —
            # a turn left "running" gets mislabelled as a restart orphan.
            partial_content = _persisted_answer()
            if assistant_write is not None:
                with contextlib.suppress(Exception):
                    await asyncio.shield(assistant_write)
            elif execution.replace_assistant_message_id is None and (
                partial_content or generated_attachments or assistant_events
            ):
                with contextlib.suppress(Exception):
                    assistant_message_id = await asyncio.shield(
                        self.store.add_message(
                            session_id=session_id,
                            role="assistant",
                            **parent,
                            content=partial_content,
                            capability=capability_name,
                            events=[],
                            attachments=generated_attachments or None,
                            metadata=(
                                {
                                    **(
                                        {"provider_response_state": provider_response_state}
                                        if provider_response_state
                                        else {}
                                    ),
                                    **(
                                        {"model_turn": context.runtime.model_turn}
                                        if context and context.runtime.model_turn
                                        else {}
                                    ),
                                }
                                or None
                            ),
                        )
                    )
                    with contextlib.suppress(Exception):
                        await asyncio.shield(
                            self.store.link_turn_message(turn_id, assistant_message_id)
                        )
            transitioned = False
            with contextlib.suppress(Exception):
                transitioned = await self._transition_execution(
                    execution,
                    terminal_status,
                    terminal_error,
                    failure_code=failure_code,
                    retryable=retryable,
                )
            if not stream_done_sent and transitioned:
                await self._publish_live_event(
                    execution,
                    StreamEvent(
                        type=StreamEventType.DONE,
                        source=capability_name,
                        metadata={
                            "status": terminal_status,
                            "error_code": failure_code,
                            "retryable": retryable,
                        },
                    ),
                )
                stream_done_sent = True
                with contextlib.suppress(Exception):
                    await self._flush_buffered_events(execution)
            raise
        except Exception as exc:
            failure_code = str(getattr(exc, "error_code", "") or "")
            retryable_attr = getattr(exc, "retryable", None)
            retryable = retryable_attr if isinstance(retryable_attr, bool) else False
            resolved_failure_code = failure_code or "internal_error"
            resolved_retryable = retryable if failure_code else True
            if stream_done_sent:
                logger.error(
                    "Post-stream persistence for turn %s failed: %s",
                    turn_id,
                    exc,
                    exc_info=True,
                )
                # Suppress each step separately: a flush failure must not
                # also skip the status update, or the turn stays "running"
                # forever and gets mislabelled as a server-restart orphan.
                with contextlib.suppress(Exception):
                    await self._flush_buffered_events(execution)
                with contextlib.suppress(Exception):
                    await self._transition_execution(
                        execution,
                        "failed",
                        str(exc),
                        failure_code=resolved_failure_code,
                        retryable=resolved_retryable,
                    )
            else:
                logger.error("Turn %s failed: %s", turn_id, exc, exc_info=True)
                failure_metadata = {
                    "status": "failed",
                    "error_code": resolved_failure_code,
                    "retryable": resolved_retryable,
                }
                await self._publish_live_event(
                    execution,
                    StreamEvent(
                        type=StreamEventType.ERROR,
                        source=capability_name,
                        content=str(exc),
                        metadata={"turn_terminal": True, **failure_metadata},
                    ),
                )
                # A subscriber can query the same submission on another worker
                # as soon as it sees DONE. Commit the failure first.
                with contextlib.suppress(Exception):
                    await self._flush_buffered_events(execution)
                if await self._transition_execution(
                    execution,
                    "failed",
                    str(exc),
                    failure_code=resolved_failure_code,
                    retryable=resolved_retryable,
                ):
                    await self._publish_live_event(
                        execution,
                        StreamEvent(
                            type=StreamEventType.DONE,
                            source=capability_name,
                            metadata=failure_metadata,
                        ),
                    )
        finally:
            if usage_token is not None:
                current_usage.reset(usage_token)
            if execution.flush_task is not None:
                execution.flush_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await execution.flush_task
            resource_scope.close()
            if llm_scope_token is not None and reset_active_llm_selection is not None:
                reset_active_llm_selection(llm_scope_token)
            # Drop the reply queue first — any in-flight ``submit_user_reply``
            # that finds the queue gone will return ``False`` rather than
            # accumulating on a dead turn.
            self._reply_queues.pop(turn_id, None)
            self._inboxes.pop(turn_id, None)
            if bool(payload.get("mastery_path_lease_managed")):
                from deeptutor.learning.storage import LearningStore

                # By turn, not by the path the turn started on: mastery_switch
                # can move a turn onto a different path mid-flight, and freeing
                # the original id would release someone else's lease while
                # leaking the one this turn actually holds.
                with contextlib.suppress(Exception):
                    await asyncio.shield(
                        asyncio.to_thread(LearningStore().release_leases_for_turn, turn_id)
                    )
            async with self._lock:
                current = self._executions.get(turn_id)
                if current is not None:
                    for subscriber in current.subscribers:
                        with contextlib.suppress(asyncio.QueueFull):
                            subscriber.queue.put_nowait(None)
                    self._executions.pop(turn_id, None)
            coordination_task = execution.coordination_task
            if (
                coordination_task is not None
                and coordination_task is not asyncio.current_task()
                and not coordination_task.done()
            ):
                coordination_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await coordination_task
            if execution.lease is not None and self.coordinator is not None:
                with contextlib.suppress(Exception):
                    await self.coordinator.release_turn(execution.lease)
            with contextlib.suppress(Exception):
                session_row = await self.store.get_session(session_id)
                prefs = (session_row or {}).get("preferences") or {}
                if str(prefs.get("session_kind") or "") == "background_task" and str(
                    prefs.get("status") or ""
                ) in {"queued", "running", "waiting_input"}:
                    from deeptutor.services.session.background_tasks import (
                        update_child_fields,
                        write_result_card,
                    )

                    turn_row = await self.store.get_turn(turn_id)
                    turn_status = str((turn_row or {}).get("status") or "failed")
                    child_status = "cancelled" if turn_status == "cancelled" else "failed"
                    error = str((turn_row or {}).get("error") or "Background task failed")
                    artifact_ref = {
                        "session_id": session_id,
                        "kind": "background_task",
                        "capability": capability_name,
                    }
                    await update_child_fields(
                        self.store,
                        session_id,
                        status=child_status,
                        stage=child_status,
                        error=error if child_status == "failed" else None,
                        artifact_ref=artifact_ref,
                    )
                    parent_id = str(prefs.get("parent_session_id") or "")
                    if parent_id:
                        await write_result_card(
                            self.store,
                            parent_session_id=parent_id,
                            child_session_id=session_id,
                            capability=capability_name,
                            status=child_status,
                            summary=error
                            if child_status == "failed"
                            else _background_status_summary(
                                capability_name,
                                "cancelled",
                                str(payload.get("language") or "en"),
                            ),
                            error=error if child_status == "failed" else None,
                            artifact_ref=artifact_ref,
                        )
            # Release turn-owned references here and let Python's generational
            # GC manage ordinary chat allocations. A full gc.collect() in a
            # worker thread still holds the GIL and delays this turn's DONE
            # frame and unrelated streams. Allocation-heavy workers retain
            # their explicit memory-reclamation boundary.
