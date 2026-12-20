"""Read-only prerequisite advice and a learner-selected temporary study focus."""

from __future__ import annotations

import time
from typing import Literal

from deeptutor.learning.lesson_evidence import objective_fingerprint
from deeptutor.learning.models import KnowledgePoint, LearningProgress, PrerequisiteCheck
from deeptutor.learning.policy import (
    QUALITATIVE_TYPES,
    find_knowledge_point,
    is_assessed_mastered,
    mastery_source,
    next_objective,
    visual_achievements,
)
from deeptutor.learning.storage import LearningStore


class PrerequisiteCheckConflict(ValueError):
    """The requested check no longer matches the path's current state."""


def _latest_result(progress: LearningProgress, point: KnowledgePoint, *, since: float = 0):
    """Find a current completed result without counting duplicate history surfaces."""
    if point.type in QUALITATIVE_TYPES:
        records = [
            row
            for row in progress.learning_evidence
            if row.knowledge_point_id == point.id
            and row.assessment_type == "qualitative"
            and row.timestamp >= since
        ]
        if not records:
            return None
        latest = records[-1]
        return {
            "result": latest.result,
            "evidence_id": latest.evidence_id,
            "timestamp": latest.timestamp,
            "assessment_scope": latest.assessment_scope,
            # Qualitative explanation can include clarification and tutoring.
            "independent": None,
        }
    attempts = [
        row
        for row in progress.quiz_attempts
        if row.knowledge_point_id == point.id
        and row.independent
        and not row.voided
        and row.timestamp >= since
    ]
    if not attempts:
        return None
    latest = attempts[-1]
    return {
        "result": latest.result,
        "question_id": latest.question_id,
        "timestamp": latest.timestamp,
        "independent": True,
    }


def prerequisite_candidates(
    progress: LearningProgress, origin_id: str, *, now: float | None = None
) -> list[dict]:
    """Suggest at most two actual direct prerequisites, with factual reasons."""
    origin, _, _ = find_knowledge_point(progress, origin_id)
    if origin is None:
        return []
    moment = time.time() if now is None else now
    candidates = []
    for point_id in origin.prerequisite_ids:
        point, _, _ = find_knowledge_point(progress, point_id)
        if point is None or point.id == origin_id:
            continue
        latest = _latest_result(progress, point)
        assessed = is_assessed_mastered(progress, point)
        repetition = progress.repetition_states.get(point.id)
        if latest and latest["result"] in {"incorrect", "partial"}:
            priority, reason = 0, "recent_failure"
        elif assessed and repetition and repetition.next_review_at <= moment:
            priority, reason = 1, "review_due"
        elif not set(point.required_visual_tasks).issubset(visual_achievements(progress, point.id)):
            priority, reason = 2, "visual_evidence_needed"
        elif mastery_source(progress, point) == "learner":
            priority, reason = 2, "learner_declared"
        elif latest is None:
            priority, reason = 2, "unassessed"
        elif assessed:
            priority, reason = 4, "previously_assessed"
        else:
            priority, reason = 3, "gate_not_met"
        candidates.append(
            (
                priority,
                {
                    "knowledge_point_id": point.id,
                    "name": point.name,
                    "reason": reason,
                    "latest_result": latest,
                    "assessed_mastered": assessed,
                },
            )
        )
    return [row for _, row in sorted(candidates, key=lambda item: item[0])[:2]]


def _valid_check(progress: LearningProgress, check: PrerequisiteCheck) -> bool:
    origin, _, _ = find_knowledge_point(progress, check.origin_id)
    point, _, _ = find_knowledge_point(progress, check.prerequisite_id)
    return bool(
        origin is not None
        and point is not None
        and point.id in origin.prerequisite_ids
        and objective_fingerprint(progress, origin.id) == check.origin_fingerprint
        and objective_fingerprint(progress, point.id) == check.prerequisite_fingerprint
    )


def prerequisite_check_view(progress: LearningProgress) -> dict | None:
    """Derive the current focus and review result from authoritative path state."""
    check = progress.prerequisite_check
    if check is None or check.status == "cancelled":
        return None
    origin, _, _ = find_knowledge_point(progress, check.origin_id)
    point, _, _ = find_knowledge_point(progress, check.prerequisite_id)
    payload = {
        "check_id": check.check_id,
        "status": check.status,
        "origin_id": check.origin_id,
        "origin_name": origin.name if origin else "",
        "prerequisite_id": check.prerequisite_id,
        "prerequisite_name": point.name if point else "",
        "origin_session_id": check.origin_session_id,
        "check_session_id": check.check_session_id,
        "origin_mode": check.origin_mode,
        "return_session_id": check.return_session_id,
    }
    if not _valid_check(progress, check):
        return {**payload, "status": "stale", "focus_id": ""}
    if check.status == "returning":
        since = check.returned_at or check.started_at
        explanation = progress.explained_objectives.get(origin.id, {})
        if check.return_session_id:
            assessed = any(
                row.knowledge_point_id == origin.id
                and row.session_id == check.return_session_id
                and row.timestamp >= since
                for row in progress.learning_evidence
            )
            explained = (
                explanation.get("session_id") == check.return_session_id
                and float(explanation.get("timestamp") or 0) >= since
            )
            if assessed or explained:
                return None
        return {**payload, "focus_id": origin.id}
    latest = _latest_result(progress, point, since=check.started_at)
    return {
        **payload,
        "focus_id": point.id,
        "latest_result": latest,
        "assessed_mastered": is_assessed_mastered(progress, point),
    }


def study_focus_id(progress: LearningProgress, session_id: str = "") -> str:
    check = prerequisite_check_view(progress)
    if not check or not check["focus_id"]:
        return ""
    owner = (
        check["return_session_id"] if check["status"] == "returning" else check["check_session_id"]
    )
    return check["focus_id"] if not session_id or not owner or owner == session_id else ""


def lesson_objective_id(progress: LearningProgress, mode: str, session_id: str = "") -> str:
    """The requested source packet must follow the accepted study focus."""
    if mode == "study" and progress.pending_question is None:
        focus = study_focus_id(progress, session_id)
        if focus:
            return focus
    return next_objective(progress).knowledge_point_id


def change_prerequisite_check(
    store: LearningStore,
    path_id: str,
    *,
    action: Literal["start", "resume", "return", "cancel"],
    request_id: str,
    expected_revision: int,
    check_id: str = "",
    origin_id: str = "",
    prerequisite_id: str = "",
    session_id: str = "",
) -> LearningProgress:
    """Persist an explicit learner decision without changing their assessment history."""

    def change(tx):
        progress = tx.progress
        previous = progress.prerequisite_check
        if previous is not None and previous.last_request_id == request_id:
            correct_retry = (
                (
                    action == "start"
                    and previous.check_id == request_id
                    and previous.origin_id == origin_id
                    and previous.prerequisite_id == prerequisite_id
                )
                or (
                    action == "return"
                    and previous.check_id == check_id
                    and previous.status == "returning"
                )
                or (
                    action == "cancel"
                    and previous.check_id == check_id
                    and previous.status == "cancelled"
                )
                or (
                    action == "resume"
                    and previous.check_id == check_id
                    and session_id
                    == (
                        previous.return_session_id
                        if previous.status == "returning"
                        else previous.check_session_id
                    )
                )
            )
            if correct_retry:
                return
            raise PrerequisiteCheckConflict("Request identity does not match the saved check.")
        if expected_revision != tx.base_revision:
            raise PrerequisiteCheckConflict("The learning path changed. Refresh and try again.")
        active = prerequisite_check_view(progress)
        interaction = tx.active_interaction()
        pending = progress.pending_question or (interaction.question if interaction else None)
        if pending is not None and not (
            action == "resume"
            and active
            and active["focus_id"]
            and all(
                point.knowledge_point_id == active["focus_id"]
                for point in pending.questions or [pending]
            )
        ):
            raise PrerequisiteCheckConflict("Finish or explicitly skip the pending question first.")
        if action == "start":
            if active and active["status"] != "stale":
                raise PrerequisiteCheckConflict(
                    "Return from or cancel the current prerequisite check first."
                )
            origin, _, _ = find_knowledge_point(progress, origin_id)
            point, _, _ = find_knowledge_point(progress, prerequisite_id)
            if origin is None or point is None or prerequisite_id not in origin.prerequisite_ids:
                raise PrerequisiteCheckConflict("Select a current prerequisite of this objective.")
            progress.prerequisite_check = PrerequisiteCheck(
                check_id=request_id,
                origin_id=origin_id,
                prerequisite_id=prerequisite_id,
                origin_fingerprint=objective_fingerprint(progress, origin_id),
                prerequisite_fingerprint=objective_fingerprint(progress, prerequisite_id),
                origin_session_id=session_id,
                check_session_id=session_id,
                started_at=time.time(),
                last_request_id=request_id,
            )
        else:
            if previous is None or previous.check_id != check_id or active is None:
                raise PrerequisiteCheckConflict("This prerequisite check is no longer active.")
            if action in {"return", "resume"}:
                if active["status"] == "stale":
                    raise PrerequisiteCheckConflict(
                        "The prerequisite relationship changed. Cancel this check."
                    )
            if action == "return":
                previous.status = "returning"
                if previous.return_session_id != session_id or previous.returned_at is None:
                    previous.returned_at = time.time()
                    previous.return_session_id = session_id
            elif action == "resume":
                if not session_id:
                    raise PrerequisiteCheckConflict(
                        "Open a study session before resuming this prerequisite check."
                    )
                if previous.status == "returning":
                    previous.return_session_id = session_id
                    previous.returned_at = time.time()
                else:
                    previous.check_session_id = session_id
            else:
                previous.status = "cancelled"
            previous.last_request_id = request_id
        tx.emit(
            f"prerequisite_check.{action}",
            {"check_id": progress.prerequisite_check.check_id},
            session_id=session_id,
        )

    progress, _ = store.mutate(path_id, change)
    return progress
