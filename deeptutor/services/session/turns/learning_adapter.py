"""Generated behavior slice of the unified turn runtime."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.core.trace import build_trace_metadata

if TYPE_CHECKING:
    from deeptutor.learning.storage import MasteryPathLease
    from deeptutor.services.session.protocol import SessionStoreProtocol

    from .._turn_runtime_shared import _TurnExecution


logger = logging.getLogger(__name__)


class LearningTurnAdapter:
    if TYPE_CHECKING:
        store: SessionStoreProtocol
        _lock: asyncio.Lock
        _executions: dict[str, _TurnExecution]

        async def _publish_live_event(
            self,
            execution: _TurnExecution,
            event: StreamEvent,
        ) -> dict[str, Any]: ...

        async def cancel_turn(self, turn_id: str) -> bool: ...

    async def _is_awaiting_user_reply(self, turn_id: str) -> bool:
        async with self._lock:
            execution = self._executions.get(turn_id)
            return execution is not None and execution.awaiting_user_reply

    async def _release_superseded_lease(self, path_id: str, lease: MasteryPathLease) -> None:
        """Free ``lease`` when its turn can no longer be working on the path.

        Two cases release it. A turn that is no longer ``running`` (finished,
        or orphaned by a restart) is simply gone. A turn parked inside
        ``ask_user`` is alive but idle — it holds the lease for as long as the
        learner takes to answer, which may be forever. Since the posed question
        is persisted on the path itself, the arriving turn resumes exactly
        where the parked one stopped, so handing the path over loses nothing;
        the parked turn is cancelled rather than left to mutate a path it no
        longer owns. Only a turn that is actively generating keeps the lease.
        """
        from deeptutor.learning.storage import LearningStore

        # Liveness is coordinator-owned. A request handled by another worker
        # must never infer that a persisted running turn is orphaned merely
        # because no Python task exists in this process.
        leased_turn = await self.store.get_turn(lease.turn_id)
        alive = leased_turn is not None and str(leased_turn.get("status") or "") == "running"
        if alive:
            if not await self._is_awaiting_user_reply(lease.turn_id):
                # Genuinely busy — leave the lease, and let the store report
                # the conflict to the caller.
                return
            await self.cancel_turn(lease.turn_id)
        # Scoped to the superseded turn id, so a lease already re-taken by
        # someone else survives.
        await asyncio.to_thread(
            LearningStore().release_path_lease,
            path_id,
            turn_id=lease.turn_id,
        )

    async def _commit_mastery_card_answer(
        self,
        *,
        path_id: str,
        session_id: str,
        turn_id: str,
        question_id: str,
        answer: str,
        answers: dict[str, str] | None = None,
    ) -> None:
        """Record an answer submitted from a card that outlived its turn.

        Posing a question ends the turn, so the answer comes back as the next
        turn's message rather than through a parked turn's reply queue.
        Committing it here — before the tutor's first token — is what lets
        ``mastery_status`` report the interaction as ``answered`` carrying the
        learner's own words, so the model grades what they actually picked
        instead of having to pair a bare "C" with a question from scrollback.

        Best-effort by design: the answer is also in the message the learner
        sent and the tutor can still grade it from there, so a stale card or a
        storage hiccup must not sink the turn.
        """
        from deeptutor.learning.service import LearningService

        def _commit() -> None:
            LearningService().record_question_answer(
                path_id,
                answer,
                interaction_id=question_id,
                session_id=session_id,
                turn_id=turn_id,
                answers=answers,
                supplements_previous_answer=None,
            )

        try:
            await asyncio.to_thread(_commit)
        except Exception:
            logger.warning(
                "Failed to commit mastery card answer for path %s question %s",
                path_id,
                question_id,
                exc_info=True,
            )

    async def _is_mismatched_card_replay(
        self,
        *,
        path_id: str,
        submission: dict[str, Any],
        receipt: dict[str, Any],
    ) -> bool:
        """Identify a single-card replay that does not assess this submission.

        Compare the actual final receipt, not only a pre-grading snapshot, so
        another conversation completing the question cannot bypass the check.
        Use the stored question's choice mapping for equivalent answer forms;
        preserve ordinary retry and grouped-answer semantics. Never mutate the
        committed interaction or grade a different pending question.
        """
        result = receipt.get("result") or {}
        if (
            not receipt.get("replayed")
            or result.get("results") is not None
            or result.get("final") is False
        ):
            return False
        answers = submission.get("answers")
        current = str(
            answers.get(submission["question_id"], submission.get("text") or "")
            if isinstance(answers, dict)
            else submission.get("text") or ""
        ).strip()
        previous = str(result.get("learner_answer") or "").strip()
        if current == previous:
            return False

        from deeptutor.learning.pending import is_readable_choice_answer, resolve_choice_submission
        from deeptutor.learning.storage import LearningStore

        interaction = await asyncio.to_thread(
            LearningStore().get_interaction, path_id, submission["question_id"]
        )
        if interaction is not None and interaction.question.question_type == "choice":
            options = interaction.question.choice_map
            if is_readable_choice_answer(current, options):
                resolved = resolve_choice_submission(current, options)
                return not resolved or resolved != resolve_choice_submission(previous, options)
        return True

    async def _grade_submitted_card_answer(
        self,
        execution: _TurnExecution,
        *,
        path_id: str,
        answer: dict[str, Any],
        answer_attachments: list[dict[str, Any]] | None = None,
        answer_config: Any = None,
    ) -> dict[str, Any] | None:
        """Rule on a card answer now, before the tutor writes a word.

        Everything the card needs to show a verdict is already server-side:
        the expected label and the explanation were registered when the
        question was posed. Waiting for the tutor to call ``mastery_grade``
        left the learner looking at their own pick for as long as a full LLM
        round took — half a minute, for a ruling that takes milliseconds and
        was never the model's to make.

        The verdict is published as the ``mastery_grade`` tool result the card
        already reads, so it renders with no client change and persists with
        the turn (a reload still shows it). The tutor's own grade call later in
        the turn replays the same committed attempt rather than scoring twice.

        Best-effort: an answer that cannot be graded — a stale card, an
        unreadable pick — leaves the interaction as it was for the tutor to
        sort out, and never sinks the turn.
        """
        question_id = str((answer or {}).get("question_id") or "").strip()
        text = str((answer or {}).get("text") or "")
        answers = (answer or {}).get("answers")
        if not path_id or not question_id or (not text and answers is None):
            return None
        # Grading is one deterministic engine operation and this tool is its
        # only entry point; calling it here keeps that logic in one place
        # rather than growing a second copy on the runtime side.
        from deeptutor.capabilities.mastery.tools import MasteryGradeTool
        from deeptutor.learning.pending import supersedes_ungraded_reply
        from deeptutor.learning.storage import LearningStore

        image_answer = bool(answer.get("image_answers"))
        if image_answer:
            from deeptutor.learning.card_image_answer import (
                ImageAnswerUnavailable,
                transcribe_card_answer,
            )

            try:
                answer = await transcribe_card_answer(
                    path_id, answer, answer_attachments or [], answer_config
                )
                text, answers = answer["text"], answer.get("answers")
            except ImageAnswerUnavailable:
                await self._publish_mastery_group_rejection(
                    execution, question_id, reason="image_answer"
                )
                return {"question_id": question_id, "reason": "image_answer"}

        try:
            interaction = await asyncio.to_thread(
                LearningStore().get_interaction, path_id, question_id
            )
            if interaction is not None and supersedes_ungraded_reply(interaction, text) is not None:
                # The tutor will grade this message with the conversation that prompted it.
                return None
            result = await MasteryGradeTool().execute(
                _mastery_path_id=path_id,
                _session_id=execution.session_id,
                _turn_id=execution.turn_id,
                question_id=question_id,
                **(
                    {"_learner_message": text, "_card_image_transcription": True}
                    if image_answer and answers is None
                    else {}
                ),
                **({"answers": answers} if answers is not None else {"answer": text}),
            )
        except Exception:
            logger.warning(
                "Failed to grade mastery card answer for path %s question %s",
                path_id,
                question_id,
                exc_info=True,
            )
            reason = "image_answer" if image_answer else ""
            await self._publish_mastery_group_rejection(execution, question_id, reason=reason)
            return {"question_id": question_id, "reason": reason} if reason else None
        payload = (result.metadata or {}).get("mastery_grade")
        if not result.success or not isinstance(payload, dict):
            reason = "image_answer" if image_answer else ""
            await self._publish_mastery_group_rejection(execution, question_id, reason=reason)
            return {"question_id": question_id, "reason": reason} if reason else None
        try:
            mismatched = await self._is_mismatched_card_replay(
                path_id=path_id, submission=answer, receipt=payload
            )
        except Exception:
            # A replay we cannot verify must not become a new answer's verdict.
            logger.warning("Could not verify mastery card replay", exc_info=True)
            mismatched = True
        if mismatched:
            await self._publish_mastery_group_rejection(execution, question_id, reason="stale_card")
            return {"question_id": question_id, "reason": "stale_card"}
        # One complete trace group, the same shape the dispatcher emits for a
        # tool the model called: a lone result with no terminal status renders
        # as a row that never stops running.
        call_id = f"mastery-grade-{execution.turn_id}-{question_id}"
        trace_meta = build_trace_metadata(
            call_id=call_id,
            phase="grading",
            label="Mastery Grade",
            call_kind="tool_call",
            trace_id=call_id,
            tool="mastery_grade",
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.TOOL_RESULT,
                source="mastery",
                stage="grading",
                content=result.content,
                metadata={
                    **trace_meta,
                    "trace_kind": "tool_result",
                    "tool_metadata": {"mastery_grade": payload},
                },
            ),
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.PROGRESS,
                source="mastery",
                stage="grading",
                content="",
                metadata={
                    **trace_meta,
                    "trace_kind": "call_status",
                    "call_state": "complete",
                },
            ),
        )
        return payload

    async def _publish_mastery_group_rejection(
        self, execution: _TurnExecution, question_id: str, *, reason: str = ""
    ) -> None:
        """Reopen an optimistically submitted card without fabricating a verdict."""
        call_id = f"mastery-grade-{execution.turn_id}-{question_id}"
        trace = build_trace_metadata(
            call_id=call_id,
            phase="grading",
            label="Mastery Grade",
            call_kind="tool_call",
            trace_id=call_id,
            tool="mastery_grade",
        )
        message = (
            "This question was already completed. This reply was not graded; request a new practice question."
            if reason == "stale_card"
            else "The image answer could not be graded. Retry with a clear photo or enter your answer as text."
            if reason == "image_answer"
            else "These answers could not be submitted. Please review or retry."
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.TOOL_RESULT,
                source="mastery",
                stage="grading",
                content=message,
                metadata={
                    **trace,
                    "trace_kind": "tool_result",
                    "tool_metadata": {
                        "mastery_answer_rejected": {
                            "question_id": question_id,
                            "message": message,
                            **({"reason": reason} if reason else {}),
                        }
                    },
                },
            ),
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.PROGRESS,
                source="mastery",
                stage="grading",
                content="",
                metadata={**trace, "trace_kind": "call_status", "call_state": "error"},
            ),
        )

    async def _skip_card_question(
        self,
        execution: _TurnExecution,
        *,
        path_id: str,
        skip: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Drop the question the learner declined, before the tutor starts.

        A posed question ends its turn and stays open on the path, so a learner
        who does not want to answer it had no way past it: the engine holds one
        open question, and the tutor's next ``mastery_quiz`` simply re-presents
        the same card. Abandoning it here — the same place a card answer is
        graded — means the tutor's first ``mastery_status`` already sees a path
        with nothing pending, and can move on without being told to.

        Scoped to the question the card named: by the time this runs, an open
        question that is *not* the one on the learner's card is one they never
        declined.

        Best-effort, like grading: a stale card must not sink the turn.
        """
        question_id = str((skip or {}).get("question_id") or "").strip()
        if not path_id or not question_id:
            return None
        from deeptutor.capabilities.mastery.tools import MasterySkipQuestionTool
        from deeptutor.learning.service import LearningService

        try:
            service = await asyncio.to_thread(LearningService)
            active = await asyncio.to_thread(service.store.get_active_interaction, path_id)
            if active is None or active.interaction_id != question_id:
                # Already answered, already skipped, or superseded. Nothing to
                # drop, and nothing the card can be told that it does not
                # already show.
                return None
            result = await MasterySkipQuestionTool().execute(
                _mastery_path_id=path_id,
                _session_id=execution.session_id,
                _turn_id=execution.turn_id,
            )
        except Exception:
            logger.warning(
                "Failed to skip mastery card question for path %s question %s",
                path_id,
                question_id,
                exc_info=True,
            )
            return None
        payload = (result.metadata or {}).get("mastery_skip_question")
        if not result.success or not isinstance(payload, dict):
            return None
        # The tool reports the interaction it dropped; the card matches on the
        # id it was posed with, which is the same value. Stated explicitly so
        # the card can find its own verdict without trusting that.
        payload = {**payload, "question_id": question_id}
        call_id = f"mastery-skip-{execution.turn_id}-{question_id}"
        trace_meta = build_trace_metadata(
            call_id=call_id,
            phase="grading",
            label="Mastery Skip",
            call_kind="tool_call",
            trace_id=call_id,
            tool="mastery_skip_question",
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.TOOL_RESULT,
                source="mastery",
                stage="grading",
                content=result.content,
                metadata={
                    **trace_meta,
                    "trace_kind": "tool_result",
                    "tool_metadata": {"mastery_skip_question": payload},
                },
            ),
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.PROGRESS,
                source="mastery",
                stage="grading",
                content="",
                metadata={
                    **trace_meta,
                    "trace_kind": "call_status",
                    "call_state": "complete",
                },
            ),
        )
        return payload

    async def _acquire_mastery_path_lease(
        self,
        *,
        path_id: str,
        session_id: str,
        turn_id: str,
        owns_path: bool,
    ) -> None:
        """Bind a session to its path and take over from any superseded turn."""
        from deeptutor.learning.storage import LearningStore, PathLeaseConflictError

        learning_store = LearningStore()
        await asyncio.to_thread(
            learning_store.bind_session,
            path_id,
            session_id,
            owns_path=owns_path,
        )
        lease = await asyncio.to_thread(learning_store.get_path_lease, path_id)
        if lease is not None and lease.turn_id != turn_id and lease.session_id != "__path_api__":
            await self._release_superseded_lease(path_id, lease)
        try:
            await asyncio.to_thread(
                learning_store.acquire_path_lease,
                path_id,
                session_id,
                turn_id,
            )
        except PathLeaseConflictError as exc:
            raise RuntimeError(
                "mastery_path_busy: "
                f"path {path_id!r} is already active in session {exc.lease.session_id!r}"
            ) from exc

    @staticmethod
    async def _validate_mastery_session_topic(
        *,
        session_id: str,
        requested_path_id: str,
        remembered_path_id: str,
    ) -> None:
        """Reject a topic URL paired with a conversation held on another path.

        A conversation is on exactly one path, so this is a comparison against
        one value: the membership the store holds, or — for a conversation
        that predates memberships — the path remembered on the session. A
        conversation with neither is new and may start anywhere.

        An in-chat ``mastery_switch`` moves the membership itself, so a
        legitimate move is never seen here as a mismatch.
        """

        from deeptutor.learning.storage import LearningStore

        learning_store = LearningStore()
        current = await asyncio.to_thread(
            learning_store.path_id_for_session,
            session_id,
        )
        expected = current or str(remembered_path_id or "").strip()
        if expected and requested_path_id != expected:
            raise RuntimeError(
                "mastery_session_topic_mismatch: "
                f"session {session_id!r} is on path {expected!r}, not {requested_path_id!r}"
            )
