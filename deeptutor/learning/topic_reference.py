"""Read learner-confirmed, workspace-local history for outline planning."""

from __future__ import annotations

import re
import time
from typing import Literal

from pydantic import BaseModel

from deeptutor.learning import policy
from deeptutor.learning.evidence_projection import attempt_result, independent_question_attempts
from deeptutor.learning.models import (
    KnowledgePoint,
    LearningProgress,
    MasteryTopic,
    PriorLearningReference,
    TopicSourceKind,
)
from deeptutor.learning.storage import LearningStore
from deeptutor.services.workspace.knowledge import knowledge_base_ref_available


class PriorLearningCandidate(BaseModel):
    reference: PriorLearningReference
    path_name: str
    knowledge_point_name: str
    knowledge_type: str
    mastery_source: str
    evidence_kind: Literal["quantitative", "qualitative", "assisted", "self_report", "unknown"]
    independent_correct_count: int
    independent_failure_count: int
    latest_result: str = ""
    latest_at: float | None = None
    evidence_id: str = ""
    question_id: str = ""
    assessment_scope: str = ""
    review_due: bool = False
    source_status: Literal["current", "unknown", "unavailable"] = "unknown"
    goal_match: bool = False


def _objective_source_status(store, progress, topic, point, question_id: str) -> str:
    # Topic source references only provide liveness. Verify the historical
    # question's own pinned evidence when present; a current prepared packet
    # cannot establish which material supported a past assessment.
    from deeptutor.learning.lesson_evidence import (
        LessonUnavailable,
        selected_scope,
        validate_evidence,
    )

    sources = [
        source
        for source in topic.sources
        if not point.topic_source_ids or source.id in point.topic_source_ids
    ]
    if any(not source.available for source in sources):
        return "unavailable"
    if any(
        source.kind in {TopicSourceKind.KNOWLEDGE_BASE, TopicSourceKind.FILE} for source in sources
    ):
        text_scope = {}
        try:
            scope = selected_scope(
                topic, progress, point.id, text_scope=text_scope, keep_text_without_pdf=True
            )
        except LessonUnavailable:
            return "unavailable"
        if any(not knowledge_base_ref_available(ref) for ref in scope.keys() | text_scope.keys()):
            return "unavailable"
    if question_id:
        interaction = store.get_interaction(progress.book_id, question_id)
        packet = interaction.question.source_evidence if interaction else {}
        if packet.get("assessment_contract") and packet.get("sources"):
            try:
                validate_evidence(store, progress, point.id, packet, pinned_pages=True)
            except (LessonUnavailable, ValueError):
                return "unavailable"
            return "current"
    return "unknown"


def _goal_match(goal: str, point: KnowledgePoint, module_name: str) -> bool:
    # Explicitly describe this as a wording match, not semantic equivalence.
    terms = set(re.findall(r"[a-z0-9_+.-]{2,}|[\u3400-\u9fff]{2,}", goal.casefold()))
    name = f"{point.name} {module_name}".casefold()
    return any(term in name for term in terms) or (
        len(point.name.strip()) > 1 and point.name.casefold() in goal.casefold()
    )


def _candidate(store, progress, topic, point, module_name, goal) -> PriorLearningCandidate:
    attempts = [
        a for a in progress.quiz_attempts if a.knowledge_point_id == point.id and not a.voided
    ]
    # A question ID may be retried; only its most recent durable attempt is
    # used in this read-only evidence summary.
    unique = {}
    for attempt in sorted(attempts, key=lambda a: a.timestamp):
        if attempt.question_id:
            unique[attempt.question_id] = attempt
    independent = independent_question_attempts(progress, point.id)
    qualitative = [
        e
        for e in progress.learning_evidence
        if e.knowledge_point_id == point.id and e.assessment_type == "qualitative"
    ]
    mastery = policy.mastery_source(progress, point)
    latest = max(unique.values(), key=lambda a: a.timestamp, default=None)
    qualitative_latest = max(qualitative, key=lambda e: e.timestamp, default=None)
    evidence_id = ""
    question_id = ""
    assessment_scope = ""
    result = ""
    latest_at = None
    if qualitative_latest and (not latest or qualitative_latest.timestamp >= latest.timestamp):
        kind = "qualitative"
        evidence_id = qualitative_latest.evidence_id
        assessment_scope = qualitative_latest.assessment_scope
        result = qualitative_latest.result
        latest_at = qualitative_latest.timestamp
    elif latest:
        kind = "quantitative" if latest in independent else "assisted"
        question_id = latest.question_id
        result = attempt_result(latest)
        latest_at = latest.timestamp
    else:
        kind = "self_report" if mastery == "learner" else "unknown"
    state = progress.repetition_states.get(point.id)
    return PriorLearningCandidate(
        reference=PriorLearningReference(
            path_id=progress.book_id,
            knowledge_point_id=point.id,
            expected_revision=progress.version,
        ),
        path_name=policy.path_display_name(progress),
        knowledge_point_name=point.name,
        knowledge_type=point.type.value,
        mastery_source=mastery,
        evidence_kind=kind,
        independent_correct_count=sum(attempt_result(a) == "correct" for a in independent),
        independent_failure_count=sum(attempt_result(a) != "correct" for a in independent),
        latest_result=result,
        latest_at=latest_at,
        evidence_id=evidence_id,
        question_id=question_id,
        assessment_scope=assessment_scope,
        review_due=bool(state and state.next_review_at <= time.time()),
        source_status=_objective_source_status(store, progress, topic, point, question_id),
        goal_match=_goal_match(goal, point, module_name),
    )


def _read_topic(store: LearningStore, path_id: str) -> tuple[LearningProgress, MasteryTopic]:
    progress = store.load(path_id)
    if progress is None:
        raise ValueError("Referenced topic is unavailable in this workspace")
    topic = store.get_topic(path_id, progress=progress)
    if topic is None or topic.metadata.status != "active":
        raise ValueError("Referenced topic is unavailable in this workspace")
    return progress, topic


def preview_references(
    store: LearningStore, path_ids: list[str], goal: str
) -> list[PriorLearningCandidate]:
    candidates = []
    for path_id in dict.fromkeys(path_ids):
        progress, topic = _read_topic(store, path_id)
        points = [
            (point, module.name) for module in progress.modules for point in module.knowledge_points
        ]
        # A bounded preview: explicit topic selection avoids scanning unrelated
        # topics and wording matches come first within each chosen topic.
        points.sort(key=lambda item: not _goal_match(goal, item[0], item[1]))
        candidates.extend(
            _candidate(store, progress, topic, point, name, goal) for point, name in points[:8]
        )
    return candidates


def resolve_reference(store: LearningStore, reference: PriorLearningReference, goal: str):
    progress, topic = _read_topic(store, reference.path_id)
    if progress.version != reference.expected_revision:
        raise ValueError("Referenced topic changed; review its evidence again")
    point, _, module_name = policy.find_knowledge_point(progress, reference.knowledge_point_id)
    if point is None:
        raise ValueError("Referenced knowledge point is unavailable")
    candidate = _candidate(store, progress, topic, point, module_name, goal)
    if candidate.source_status == "unavailable":
        raise ValueError("Referenced evidence materials are unavailable")
    return candidate


def planning_references(store, references, goal: str) -> list[dict]:
    """Re-read confirmed references; never copy a past grade into this path."""
    result = []
    for reference in references[:8]:
        try:
            result.append(resolve_reference(store, reference, goal).model_dump(mode="json"))
        except ValueError:
            result.append(
                {"reference": reference.model_dump(mode="json"), "status": "unavailable_or_changed"}
            )
    return result
