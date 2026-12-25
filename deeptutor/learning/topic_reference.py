"""Read learner-confirmed, workspace-local history for outline planning."""

from __future__ import annotations

import re
import time
from typing import Literal

from pydantic import BaseModel

from deeptutor.core.errors import AccessError
from deeptutor.learning import policy
from deeptutor.learning.evidence_projection import (
    attempt_result,
    independent_question_attempts,
    latest_question_attempts_by_objective,
)
from deeptutor.learning.models import (
    KnowledgePoint,
    LearningProgress,
    MasteryTopic,
    PriorLearningReference,
    TopicSource,
    TopicSourceKind,
)
from deeptutor.learning.storage import LearningStore
from deeptutor.learning.topic_materials import build_topic_materials
from deeptutor.multi_user.knowledge_access import resolve_kb_document_path
from deeptutor.services.workspace.knowledge import (
    knowledge_base_ref_available,
    learning_source_access,
)

PREVIEW_PAGE_SIZE = 8

# Words that describe studying rather than a subject.
_GENERIC_TERMS = frozenset(
    "学习 掌握 理解 了解 熟悉 基础 入门 知识 学会 the and for with how to of in on an is my "
    "learn learning study understand understanding basics introduction use using".split()
)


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
    # Latest assessment and current selected materials; the historical counts
    # above summarize native outcomes without re-verifying all earlier sources.
    source_status: Literal["current", "unknown", "unavailable"] = "unknown"
    goal_match: bool = False


class PriorLearningPreview(BaseModel):
    candidates: list[PriorLearningCandidate]
    #: Points of the chosen topics that come after this page.
    remaining: int = 0


class PriorLearningSelectionError(ValueError):
    """The supplied selection is malformed."""


class PriorLearningReferenceError(ValueError):
    """The selected historical evidence can no longer be confirmed."""


def validate_reference_selection(references: list[PriorLearningReference]) -> None:
    if len(references) > 8:
        raise PriorLearningSelectionError("Select at most eight prior learning references")
    keys = {(reference.path_id, reference.knowledge_point_id) for reference in references}
    if len(keys) != len(references):
        raise PriorLearningSelectionError("Duplicate prior learning references")


def _source_available(source: TopicSource) -> bool:
    if not source.available:
        return False
    if source.kind == TopicSourceKind.KNOWLEDGE_BASE:
        return knowledge_base_ref_available(source.source_id)
    if source.kind == TopicSourceKind.FILE:
        kb = str(source.metadata.get("kb_name") or source.metadata.get("knowledge_base") or "")
        path = str(source.metadata.get("path") or source.source_id or "").replace("\\", "/")
        try:
            with learning_source_access([kb]):
                return resolve_kb_document_path(kb, path) is not None
        except (AccessError, FileNotFoundError, ValueError):
            return False
    if source.kind == TopicSourceKind.GOAL:
        return True
    # Resolve workspace/account ownership with the existing material loader. Its
    # readable rows are bounded; cache the availability once per preview.
    return any(row.available for row in build_topic_materials([source]).materials)


def _objective_source_status(
    store, progress, topic, point, question_id: str, availability: dict[str, bool]
) -> str:
    # Topic source references only provide liveness. Verify the historical
    # question's own pinned evidence when present; a current prepared packet
    # cannot establish which material supported a past assessment.
    from deeptutor.learning.lesson_evidence import LessonUnavailable
    from deeptutor.learning.semantic_assessment import validate_question

    sources = [
        source
        for source in topic.sources
        if not point.topic_source_ids or source.id in point.topic_source_ids
    ]
    if point.topic_source_ids and not set(point.topic_source_ids).issubset(
        {source.id for source in sources}
    ):
        return "unavailable"
    for source in sources:
        if source.id not in availability:
            availability[source.id] = _source_available(source)
        if not availability[source.id]:
            return "unavailable"
    if question_id:
        interaction = store.get_interaction(progress.book_id, question_id)
        packet = interaction.question.source_evidence if interaction else {}
        if interaction and packet.get("assessment_contract") and packet.get("sources"):
            if interaction.question.knowledge_point_id != point.id:
                return "unavailable"
            try:
                validate_question(store, progress, interaction.question)
            except (LessonUnavailable, ValueError):
                return "unavailable"
            return "current"
    return "unknown"


def _goal_score(goal: str, point: KnowledgePoint, module_name: str) -> float:
    """Rank a point by wording shared with the goal. This is not semantic equivalence."""
    goal_terms = _wording_terms(goal)

    def coverage(name: str) -> float:
        terms = _wording_terms(name)
        hits = sum(any(_same_word(term, other) for other in goal_terms) for term in terms)
        return hits / len(terms) if terms else 0.0

    name = point.name.strip().casefold()
    named = 1.0 if len(name) > 1 and name in goal.casefold() else 0.0
    return named + coverage(point.name) + coverage(module_name) / 4


def _wording_terms(text: str) -> set[str]:
    # Chinese and Japanese have no spaces: their runs are compared by pairs of
    # characters, so "梯度下降" in a goal still finds a point named "梯度下降法".
    from deeptutor.learning.text_evidence import _terms

    symbols = re.findall(r"[a-z0-9]+[+#]+", text.casefold())  # C++, C#
    return {term for term in (*_terms(text), *symbols) if len(term) > 1} - _GENERIC_TERMS


def _same_word(term: str, other: str) -> bool:
    if term == other:
        return True
    # Inflections and compounds: derivative/derivatives, async/asyncio.
    shorter, longer = sorted((term, other), key=len)
    return shorter.isascii() and len(shorter) >= 4 and longer.startswith(shorter)


def _candidate(
    store, progress, topic, point, module_name, goal, availability: dict[str, bool]
) -> PriorLearningCandidate:
    from deeptutor.learning.lesson_evidence import objective_fingerprint

    # A question ID may be retried; only its most recent durable attempt is
    # used in this read-only evidence summary.
    attempts = [
        attempt
        for attempt in latest_question_attempts_by_objective(progress).get(point.id, [])
        if not attempt.voided
    ]
    independent = independent_question_attempts(progress, point.id)
    qualitative = [
        e
        for e in progress.learning_evidence
        if e.knowledge_point_id == point.id and e.assessment_type == "qualitative"
    ]
    mastery = policy.mastery_source(progress, point)
    latest = attempts[-1] if attempts else None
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
            objective_fingerprint=objective_fingerprint(progress, point.id),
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
        source_status=_objective_source_status(
            store, progress, topic, point, question_id, availability
        ),
        goal_match=_goal_score(goal, point, module_name) > 0,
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
    store: LearningStore, path_ids: list[str], goal: str, *, offset: int = 0
) -> PriorLearningPreview:
    """One page of each chosen topic's points, closest wording first."""
    candidates: list[PriorLearningCandidate] = []
    remaining = 0
    for path_id in dict.fromkeys(path_ids):
        progress, topic = _read_topic(store, path_id)
        points = [
            (point, module.name) for module in progress.modules for point in module.knowledge_points
        ]
        # Checking a point's materials reads files, so each page is bounded. The
        # learner can load the rest: wording alone cannot rule a point out.
        points.sort(key=lambda item: -_goal_score(goal, item[0], item[1]))
        page = points[offset : offset + PREVIEW_PAGE_SIZE]
        remaining += max(0, len(points) - offset - PREVIEW_PAGE_SIZE)
        availability: dict[str, bool] = {}
        candidates.extend(
            _candidate(store, progress, topic, point, name, goal, availability)
            for point, name in page
        )
    return PriorLearningPreview(candidates=candidates, remaining=remaining)


def _usable_candidate(
    store: LearningStore,
    progress: LearningProgress,
    topic: MasteryTopic,
    reference: PriorLearningReference,
    goal: str,
    availability: dict[str, bool],
) -> PriorLearningCandidate:
    point, _, module_name = policy.find_knowledge_point(progress, reference.knowledge_point_id)
    if point is None:
        raise ValueError("Referenced knowledge point is unavailable")
    candidate = _candidate(store, progress, topic, point, module_name, goal, availability)
    confirmed = reference.objective_fingerprint
    if confirmed and candidate.reference.objective_fingerprint != confirmed:
        raise ValueError("Referenced knowledge point changed; review its evidence again")
    if candidate.source_status == "unavailable":
        raise ValueError("Referenced evidence materials are unavailable")
    return candidate


def resolve_reference(
    store: LearningStore,
    reference: PriorLearningReference,
    goal: str,
    availability: dict[str, bool] | None = None,
) -> PriorLearningCandidate:
    """Confirm a selection exactly as it was previewed, before it is saved."""
    progress, topic = _read_topic(store, reference.path_id)
    if progress.version != reference.expected_revision:
        raise ValueError("Referenced topic changed; review its evidence again")
    return _usable_candidate(
        store, progress, topic, reference, goal, availability if availability is not None else {}
    )


def planning_references(store, references, goal: str) -> list[dict]:
    """Re-read confirmed references; never copy a past grade into this path.

    The learner confirmed a knowledge point, not one revision of its topic.
    Every question posed there moves that revision, and a saved reference has
    no second confirmation step, so its summary follows the point's current
    record. It stops being usable when the point is removed or redefined, its
    topic is no longer active, or its materials are gone.
    """
    result = []
    topics: dict[str, tuple[LearningProgress, MasteryTopic]] = {}
    availability: dict[str, dict[str, bool]] = {}
    for reference in references[:8]:
        path_id = reference.path_id
        try:
            if path_id not in topics:
                topics[path_id] = _read_topic(store, path_id)
            candidate = _usable_candidate(
                store, *topics[path_id], reference, goal, availability.setdefault(path_id, {})
            )
            result.append(candidate.model_dump(mode="json"))
        except ValueError:
            result.append(
                {"reference": reference.model_dump(mode="json"), "status": "unavailable_or_changed"}
            )
    return result
