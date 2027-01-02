"""Guided Learning API Router."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, nullcontext, suppress
import html
import json
import re
import time
from typing import Literal
import uuid

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, StrictBool, StrictInt, model_validator
from pydantic import ValidationError as PydanticValidationError

from deeptutor.learning import policy as learning_policy
from deeptutor.learning import prompts as learning_prompts
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
    MasteryInteraction,
    MasteryTopic,
    ReadingLearningRecords,
    ReviewStrategyTemplate,
    TopicFolder,
    TopicMetadata,
    TopicSource,
    TopicSourceKind,
)
from deeptutor.learning.objective_relations import (
    ObjectiveRelationError,
    RelationRefs,
    normalize_refs,
)
from deeptutor.learning.prerequisite_check import (
    PrerequisiteCheckConflict,
    change_prerequisite_check,
    prerequisite_candidates,
    prerequisite_check_view,
    select_study_point,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import (
    MAX_TOPIC_FOLDER_NAME_LEN,
    LearningConflictError,
    LearningStore,
    TopicFolderNameConflictError,
    TopicFolderNotFoundError,
)
from deeptutor.learning.topic_generation import MAX_MODULE_LIMIT
from deeptutor.services.settings.interface_settings import get_response_language
from deeptutor.services.workspace.knowledge import knowledge_base_ref_available
from deeptutor.utils.json_parser import parse_json_response

router = APIRouter()
ws_router = APIRouter()

#: Signals that change what a topic screen shows without advancing the path's
#: revision, so they are forwarded even when the durable event tail is empty.
#: A conversation joining or leaving the topic changes its session list; a
#: deleted topic changes everything.
_SCREEN_ONLY_SIGNALS = frozenset({"session.bound", "session.released", "topic.deleted"})


def get_learning_service() -> LearningService:
    # Create a fresh store + service per request to avoid object-level race conditions.
    store = LearningStore()
    return LearningService(store)


def _turn_application_service():
    from deeptutor.app.container import get_application_container

    return get_application_container().turns


def _validate_book_id(book_id: str) -> None:
    """Reject empty or path-traversal-bearing book ids (shared by all endpoints)."""
    if not book_id or ".." in book_id or "/" in book_id or "\\" in book_id or ":" in book_id:
        raise HTTPException(status_code=400, detail="Invalid book_id")


def _parse_modules(body_modules: list[dict]) -> list[LearningModule]:
    """Parse raw module dicts into LearningModule objects (shared by init/replace)."""
    modules: list[LearningModule] = []
    for i, m in enumerate(body_modules):
        kps_data = m.get("knowledge_points", [])
        try:
            kps = [KnowledgePoint(**kp) for kp in kps_data]
        except PydanticValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid knowledge_point data in modules[{i}]: {exc.errors()}",
            ) from exc
        # Remove knowledge_points from m to avoid duplicate argument to LearningModule.
        m_clean = {k: v for k, v in m.items() if k != "knowledge_points"}
        try:
            modules.append(LearningModule(knowledge_points=kps, **m_clean))
        except PydanticValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid module data in modules[{i}]: {exc.errors()}",
            ) from exc
    return modules


def _validate_runnable_modules(modules: list[LearningModule], *, status_code: int = 400) -> None:
    if not modules:
        raise HTTPException(
            status_code=status_code, detail="At least one learning module is required"
        )
    for mod in modules:
        if not mod.knowledge_points:
            raise HTTPException(
                status_code=status_code,
                detail=f"Module {mod.id!r} must contain at least one knowledge point",
            )


async def _cancel_active_learning_turn(book_id: str) -> None:
    learning_store = LearningStore()
    turns = _turn_application_service()
    lease = await asyncio.to_thread(learning_store.get_path_lease, book_id)
    if lease is not None:
        if lease.session_id == "__path_api__":
            # Another administrative mutation owns the path. The caller's
            # acquisition attempt will return a deterministic HTTP 409.
            return
        if await turns.cancel_turn_and_wait(lease.turn_id):
            # ``cancel_turn`` can finalize a restart orphan without an
            # in-memory task, so its normal runtime ``finally`` cannot release
            # the mastery path lease.
            await asyncio.to_thread(
                learning_store.release_path_lease,
                book_id,
                turn_id=lease.turn_id,
            )
        else:
            raise HTTPException(
                status_code=409,
                detail="Active learning turn could not be stopped before changing this path",
            )
        return

    # Compatibility for turns started before explicit path leases existed.
    session_ids = await asyncio.to_thread(learning_store.list_session_ids, book_id)
    if book_id not in session_ids:
        session_ids.append(book_id)
    from deeptutor.services.session import get_session_store

    session_store = get_session_store()
    for session_id in session_ids:
        for turn in await session_store.list_active_turns(session_id):
            if str(turn.get("capability") or "") == "mastery_path":
                if not await turns.cancel_turn_and_wait(turn["id"]):
                    raise HTTPException(
                        status_code=409,
                        detail="Active learning turn could not be stopped before changing this path",
                    )


@asynccontextmanager
async def _exclusive_path_mutation(
    book_id: str, *, create_unbound_path: bool = True, cancel_turn: bool = True
):
    """Cancel the tutor, then exclude a newly racing tutor/API write."""
    from deeptutor.learning.storage import PathLeaseConflictError

    if cancel_turn:
        await _cancel_active_learning_turn(book_id)
    store = LearningStore()
    operation_id = f"api-{uuid.uuid4().hex}"
    try:
        await asyncio.to_thread(
            store.acquire_path_lease,
            book_id,
            "__path_api__",
            operation_id,
            bind_session=False,
            create_unbound_path=create_unbound_path,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
    except PathLeaseConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "Mastery path changed activity while the operation was starting; "
                f"active session: {exc.lease.session_id}"
            ),
        ) from exc
    try:
        yield operation_id
    finally:
        await asyncio.to_thread(
            store.release_path_lease,
            book_id,
            turn_id=operation_id,
        )


# ── Request models ───────────────────────────────────────────────────────────


class KnowledgePointInput(BaseModel):
    id: str | None = None
    client_ref: str = ""
    name: str = Field(..., min_length=1, max_length=200)
    type: KnowledgeType = KnowledgeType.CONCEPT
    module_id: str = ""
    prerequisite_ids: list[str] = Field(default_factory=list)
    prerequisite_refs: list[str] = Field(default_factory=list)
    topic_source_ids: list[str] = Field(default_factory=list)
    topic_source_refs: list[str] = Field(default_factory=list)


class ModuleInput(BaseModel):
    id: str | None = None
    name: str = Field(..., min_length=1, max_length=200)
    order: int | None = None
    objective: str = Field(default="", max_length=300)
    pass_threshold: float = 0.7
    knowledge_points: list[KnowledgePointInput] = Field(default_factory=list)


class InitModulesRequest(BaseModel):
    modules: list[ModuleInput]


class RenamePathRequest(BaseModel):
    """An empty name is a valid request: it restores the derived display name."""

    name: str = ""


class TopicArchiveRequest(BaseModel):
    archived: StrictBool


class ReviewSettingsRequest(BaseModel):
    """Update either setting independently without rescheduling on pause or resume."""

    desired_retention: float | None = Field(default=None, ge=0.7, le=0.99, allow_inf_nan=False)
    paused: StrictBool | None = None

    @model_validator(mode="after")
    def require_setting(self):
        if self.desired_retention is None and self.paused is None:
            raise ValueError("Provide desired_retention or paused")
        return self


class ReviewStrategyRequest(BaseModel):
    """Create/edit a custom review strategy: per-round intervals per type."""

    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    #: Optional recall target applied when the strategy is bound to a path.
    desired_retention: float | None = Field(default=None, ge=0.7, le=0.99, allow_inf_nan=False)
    intervals: dict[KnowledgeType, list[StrictInt]]


class DuplicateReviewStrategyRequest(BaseModel):
    name: str = Field(default="", max_length=120)


class PathReviewStrategyRequest(BaseModel):
    """Bind a path to a strategy; an empty template_id restores the default."""

    template_id: str = ""


class TopicFolderRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=MAX_TOPIC_FOLDER_NAME_LEN)


class PinTopicRequest(BaseModel):
    pinned: bool = Field(strict=True)


class MoveTopicFolderRequest(BaseModel):
    """Replace memberships. Legacy clients can still send a single folder_id."""

    folder_id: str = Field(default="", max_length=64)
    folder_ids: list[str] | None = None


class ChapterImport(BaseModel):
    title: str
    knowledge_points: list[str] = []


class ImportFromBookRequest(BaseModel):
    chapters: list[ChapterImport]


class TopicSourceRequest(BaseModel):
    id: str = ""
    client_ref: str = ""
    kind: TopicSourceKind
    source_id: str = ""
    label: str = Field(..., min_length=1, max_length=200)
    excerpt: str = Field(default="", max_length=8_000)
    available: bool = True
    metadata: dict = Field(default_factory=dict)


class GenerateTopicDraftRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    goal: str = Field(..., min_length=1, max_length=2_000)
    sources: list[TopicSourceRequest] = Field(default_factory=list, max_length=16)
    #: Documents a previous draft left out. Sent when the learner asks for
    #: them to be covered, so the regeneration is told what was missed rather
    #: than being asked the same question and expected to answer differently.
    must_cover: list[str] = Field(default_factory=list, max_length=40)


class ConfirmTopicRequest(GenerateTopicDraftRequest):
    # The learner states a goal and picks materials; naming is not one more
    # box to fill before they can start. An empty name is derived from the
    # goal below, and stays renameable afterwards.
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=500)
    emoji: str = Field(default="🧭", max_length=16)
    #: Multi-select folders. An empty selection means Uncategorized.
    folder_id: str = Field(default="", max_length=64)
    folder_ids: list[str] | None = None
    # Optional: a mastery goal is created *before* it has an outline, and the
    # outline is then designed with the tutor in the goal's first session.
    # The region ceiling is the generator's, not a second opinion: a route
    # over a fourteen-document library legitimately has more than eight, and
    # this used to reject the very draft the server had just produced.
    modules: list[ModuleInput] = Field(default_factory=list, max_length=MAX_MODULE_LIMIT)


class EditTopicMapRequest(BaseModel):
    expected_revision: int | None = Field(default=None, ge=0)
    modules: list[ModuleInput] = Field(..., min_length=1, max_length=MAX_MODULE_LIMIT)


class EditTopicSourcesRequest(BaseModel):
    expected_revision: int | None = Field(default=None, ge=0)
    #: The non-goal materials the learner wants this goal to teach from. The
    #: goal row is owned by the topic metadata and is never replaced here.
    sources: list[TopicSourceRequest] = Field(default_factory=list, max_length=16)


class LearnerOverrideRequest(BaseModel):
    mastered: bool
    note: str = Field(default="", max_length=500)


class DeferObjectiveRequest(BaseModel):
    note: str = Field(default="", max_length=500)


class ResumeObjectiveRequest(BaseModel):
    """``deferred_at`` from the objective report names the deferral to clear."""

    deferred_at: float = Field(..., allow_inf_nan=False)


class StudyPointRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=256)
    knowledge_point_id: str = Field(min_length=1, max_length=256)
    expected_revision: StrictInt = Field(ge=0)


class PrerequisiteCheckRequest(BaseModel):
    action: Literal["start", "resume", "return", "cancel"]
    request_id: str = Field(min_length=1, max_length=96)
    expected_revision: int = Field(ge=0)
    check_id: str = Field(default="", max_length=96)
    origin_id: str = Field(default="", max_length=256)
    prerequisite_id: str = Field(default="", max_length=256)
    session_id: str = Field(min_length=1, max_length=256)


def _topic_sources(items: list[TopicSourceRequest]) -> list[TopicSource]:
    return [
        TopicSource(
            id=item.id.strip() or f"source_{uuid.uuid4().hex}",
            kind=item.kind,
            source_id=item.source_id.strip()[:300],
            label=item.label.strip(),
            excerpt=item.excerpt.strip(),
            position=index,
            available=item.available,
            metadata=dict(item.metadata),
        )
        for index, item in enumerate(items)
    ]


def _topic_source_aliases(
    items: list[TopicSourceRequest], sources: list[TopicSource]
) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for item, source in zip(items, sources, strict=True):
        alias = item.client_ref.strip()
        if alias:
            if alias in aliases and aliases[alias] != source.id:
                raise ObjectiveRelationError(f"Source reference {alias!r} is ambiguous")
            aliases[alias] = source.id
    return aliases


def _module_payloads(modules: list[ModuleInput]) -> list[dict]:
    return [module.model_dump(mode="json") for module in modules]


def _relation_refs(
    inputs: list[ModuleInput], modules: list[LearningModule]
) -> dict[str, RelationRefs]:
    refs: dict[str, RelationRefs] = {}
    for input_module, module in zip(inputs, modules, strict=True):
        for input_point, point in zip(
            input_module.knowledge_points, module.knowledge_points, strict=True
        ):
            refs[point.id] = RelationRefs(
                client_ref=input_point.client_ref.strip(),
                prerequisite_refs=normalize_refs(
                    [*input_point.prerequisite_refs, *input_point.prerequisite_ids],
                    label="prerequisite",
                ),
                topic_source_refs=normalize_refs(
                    [*input_point.topic_source_refs, *input_point.topic_source_ids],
                    label="topic source",
                ),
            )
    return refs


def _review_queue(progress, *, now: float | None = None) -> list[dict]:
    from deeptutor.learning.review_advice import (
        recommended_due_review_ranks,
        repeated_failure_candidates,
    )
    from deeptutor.learning.review_strategy import scheduler_for_progress
    from deeptutor.learning.scheduler import review_sort_key

    moment = time.time() if now is None else now
    scheduler = scheduler_for_progress(progress)
    names = {kp.id: kp.name for module in progress.modules for kp in module.knowledge_points}
    tasks = learning_policy.reviewable_tasks(progress)
    failures = repeated_failure_candidates(progress)
    ranks = recommended_due_review_ranks(
        [task for task in tasks if task.knowledge_point_id not in progress.deferred_objectives],
        failures,
        now=moment,
    )
    return [
        {
            "id": task.id,
            "knowledge_point_id": task.knowledge_point_id,
            "knowledge_point_name": names.get(task.knowledge_point_id, ""),
            "knowledge_type": task.knowledge_type.value,
            "due_at": task.due_at,
            "priority": task.priority,
            "due": task.due_at <= moment,
            "forgetting_risk": round(task.forgetting_risk, 3),
            "reason": task.reason,
            "evidence_source": task.evidence_source,
            "evidence_id": task.evidence_id,
            "stability": round(task.state.stability, 3),
            "retrievability": round(scheduler.retrievability(task.state, now=moment), 3),
            "desired_retention": task.state.desired_retention,
            "lapse_count": task.state.lapse_count,
            "recent_failure": bool(
                task.state.consecutive_wrong
                or any(
                    error.knowledge_point_id == task.knowledge_point_id
                    and error.status in ("active", "retrying")
                    for error in progress.error_records
                )
            ),
            "repeated_independent_failures": failures.get(task.knowledge_point_id, {}).get(
                "count", 0
            ),
            "recommended_rank": ranks.get(task.id),
        }
        for task in sorted(
            tasks,
            key=lambda item: review_sort_key(item, now=moment),
        )
    ]


def _read_projection(progress, *, now: float | None = None):
    """Build a fresh queue for reads without persisting hydration or time drift."""
    from deeptutor.learning.review_strategy import scheduler_for_progress

    projected = progress.model_copy(deep=True)
    moment = time.time() if now is None else now
    projected.review_queue = scheduler_for_progress(projected).build_review_queue(
        projected, now=moment
    )
    return projected


def _next_step_payload(store: LearningStore, path_id: str, progress) -> dict:
    interaction = (
        store.get_active_interaction(path_id) if progress.pending_question is not None else None
    )
    return _next_step_from_interaction(progress, interaction)


def _next_step_from_interaction(
    progress: LearningProgress,
    interaction: MasteryInteraction | None,
) -> dict:
    pending = progress.pending_question
    if interaction is not None and (
        pending is None or interaction.interaction_id != pending.question_id
    ):
        # A different session can replace the active question between the two reads.
        interaction = None
    return learning_policy.next_objective(
        progress,
        interaction=interaction,
        pending_session_id=interaction.session_id if interaction is not None else "",
    ).to_dict()


def _review_settings_payload(progress: LearningProgress) -> dict:
    binding = progress.review_strategy
    strategy = None
    if binding is not None:
        strategy = {
            "template_id": binding.template_id,
            "name": binding.name,
            "builtin": binding.builtin,
            "desired_retention": binding.desired_retention,
            "intervals": {
                knowledge_type.value: list(rounds)
                for knowledge_type, rounds in binding.intervals.items()
            },
        }
    return {
        "desired_retention": progress.desired_retention,
        "scope": "path",
        "paused": progress.reviews_suspended,
        "strategy": strategy,
    }


def _topic_payload_from_snapshot(
    progress: LearningProgress,
    topic: MasteryTopic,
    session_count: int,
    active_interaction: MasteryInteraction | None,
) -> dict:
    from deeptutor.learning.module_checks import latest_checks

    path_id = progress.book_id
    moment = time.time()
    projected = _read_projection(progress, now=moment)
    # A stored source says what the learner chose, not that its knowledge base
    # still exists. Override the flag for this response only; the snapshot is
    # never rewritten.
    sources = []
    for source in topic.sources:
        payload = source.model_dump(mode="json")
        if source.kind is TopicSourceKind.KNOWLEDGE_BASE:
            payload["available"] = knowledge_base_ref_available(source.source_id)
        elif source.kind is TopicSourceKind.FILE and source.metadata.get("kb_name"):
            payload["available"] = knowledge_base_ref_available(str(source.metadata["kb_name"]))
        sources.append(payload)
    return {
        "path_id": path_id,
        "name": learning_policy.path_display_name(progress),
        "metadata": topic.metadata.model_dump(mode="json"),
        "folders": [{"folder_id": f.folder_id, "name": f.name} for f in topic.folders],
        "folder_name": topic.folders[0].name if topic.folders else "",
        "sources": sources,
        "path_revision": progress.version,
        "prerequisite_check": prerequisite_check_view(progress),
        "study_selections": progress.study_selections,
        "next": learning_policy.next_objective(
            projected,
            now=moment,
            interaction=active_interaction,
            pending_session_id=active_interaction.session_id if active_interaction else "",
        ).to_dict(),
        "map": learning_policy.map_summary(projected, now=moment),
        "reviews": _review_queue(projected, now=moment),
        "review_settings": _review_settings_payload(progress),
        "module_checks": latest_checks(progress),
        # Who this goal is for. Null until intake has happened, which is also
        # what the dashboard renders as "not asked yet".
        "learner_profile": (
            progress.learner_profile.model_dump(mode="json")
            if progress.learner_profile is not None and not progress.learner_profile.is_empty()
            else None
        ),
        "session_count": session_count,
        "updated_at": progress.updated_at,
    }


def _topic_payload(store: LearningStore, path_id: str) -> dict:
    progress = store.load(path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    topic = store.get_topic(path_id, progress=progress)
    if topic is None:  # pragma: no cover - a loaded path always synthesizes metadata
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    active_interaction = (
        store.get_active_interaction(path_id) if progress.pending_question is not None else None
    )
    return _topic_payload_from_snapshot(
        progress,
        topic,
        len(store.list_session_ids(path_id)),
        active_interaction,
    )


# ── Endpoints ────────────────────────────────────────────────────────────────


@router.get("/topics")
async def list_topics(include_archived: bool = False):
    store = LearningStore()

    def project() -> list[dict]:
        return [
            _topic_payload_from_snapshot(*snapshot)
            for snapshot in store.list_topic_snapshots(
                status=None if include_archived else "active"
            )
        ]

    topics = await asyncio.to_thread(project)
    return {"topics": topics}


@router.get("/topics/index")
async def list_topic_index():
    """Just enough to *name* a topic: id, title, emoji.

    The sidebar groups study conversations under their topic, and it refreshes
    on every stream end. ``/topics`` answers with each path's whole knowledge
    map, review queue and source excerpts — kilobytes per topic, none of which
    a group header renders. This is the same walk with the payload cut to what
    a label needs.

    Declared above ``/topics/{path_id}``: that route matches any single
    segment, so a literal path below it would never be reached.
    """
    store = LearningStore()
    return {
        "topics": await asyncio.to_thread(
            lambda: [
                {
                    "path_id": progress.book_id,
                    "name": learning_policy.path_display_name(progress),
                    "emoji": topic.metadata.emoji,
                }
                for progress, topic, _session_count, _interaction in store.list_topic_snapshots(
                    status="active"
                )
            ]
        )
    }


@router.get("/reading/records", response_model=ReadingLearningRecords)
async def list_reading_learning_records() -> ReadingLearningRecords:
    """Reading progress and extension activity for the current account."""

    store = LearningStore()
    return await asyncio.to_thread(store.list_reading_records)


@router.post("/topics/draft")
async def generate_topic_route(body: GenerateTopicDraftRequest):
    from deeptutor.learning.topic_generation import TopicGenerationError, generate_topic_draft

    try:
        return await generate_topic_draft(
            name=body.name,
            goal=body.goal,
            sources=_topic_sources(body.sources),
            language=get_response_language(),
            must_cover=body.must_cover,
        )
    except TopicGenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


#: Longest provisional name derived from a goal. A goal is a paragraph; a name
#: has to fit on a card.
_PROVISIONAL_NAME_CHARS = 32


def _provisional_name(goal: str) -> str:
    """A card-sized name for a goal the learner did not name themselves.

    The goal's own opening clause, because that is the sentence they wrote and
    the one they will recognise in a list. Anything is better than the storage
    id, which is what an unnamed path displayed before goals could be created
    without an outline to borrow a module name from.
    """
    head = re.split(r"[\n。.!?！？;；]", str(goal or "").strip(), maxsplit=1)[0].strip()
    if not head:
        return ""
    if len(head) <= _PROVISIONAL_NAME_CHARS:
        return head
    return head[:_PROVISIONAL_NAME_CHARS].rstrip() + "…"


@router.post("/topics")
async def create_topic(body: ConfirmTopicRequest):
    from deeptutor.learning.topic_generation import (
        TopicGenerationError,
        materialize_modules,
    )

    path_id = f"topic_{uuid.uuid4().hex}"
    modules = []
    if body.modules:
        try:
            modules = materialize_modules(
                path_id,
                _module_payloads(body.modules),
                strict=True,
                module_limit=MAX_MODULE_LIMIT,
                # A confirm payload is caller-authored: the model's draft
                # happened at the draft step, so the generation-time waypoint
                # cap must not reject externally-authored curricula (#2636).
                objective_cap=None,
            )
        except TopicGenerationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    sources = _topic_sources(body.sources)
    source_aliases = _topic_source_aliases(body.sources, sources)
    store = LearningStore()
    folder_ids = _folder_selection(body)
    metadata = TopicMetadata(
        path_id=path_id,
        goal=body.goal.strip(),
        description=body.description.strip(),
        emoji=body.emoji.strip() or "🧭",
        map_seed=store._default_map_seed(path_id),
    )
    # A name is a different object from a goal: the goal is the sentence they
    # wrote, the name is the label they will recognise in a list months later.
    # The task model writes it; the truncated goal stands in when it cannot.
    resolved_name = body.name.strip()
    if not resolved_name:
        from deeptutor.learning.topic_naming import suggest_topic_name

        resolved_name = await suggest_topic_name(
            body.goal,
            source_labels=[source.label for source in sources],
        ) or _provisional_name(body.goal)
    service = LearningService(store)
    try:
        progress = await asyncio.to_thread(
            service.create_topic,
            path_id,
            name=resolved_name,
            modules=modules,
            metadata=metadata,
            sources=sources,
            folder_ids=folder_ids,
            relation_refs=_relation_refs(body.modules, modules),
            source_aliases=source_aliases,
        )
    except TopicFolderNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Folder not found") from exc
    except ObjectiveRelationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    payload = await asyncio.to_thread(_topic_payload, store, path_id)
    payload["path_revision"] = progress.version
    return payload


@router.get("/topics/{path_id}")
async def get_topic(path_id: str):
    _validate_book_id(path_id)
    return await asyncio.to_thread(_topic_payload, LearningStore(), path_id)


@router.get("/topics/{path_id}/prerequisite-candidates")
async def get_prerequisite_candidates(path_id: str, origin_id: str):
    """Read factual advice for the learner's actual study objective."""
    _validate_book_id(path_id)
    progress = await asyncio.to_thread(LearningStore().load, path_id)
    if progress is None or learning_policy.find_knowledge_point(progress, origin_id)[0] is None:
        raise HTTPException(status_code=404, detail="Objective not found")
    return {
        "origin_id": origin_id,
        "path_revision": progress.version,
        "candidates": prerequisite_candidates(progress, origin_id),
    }


async def _require_study_session(
    store: LearningStore, path_id: str, session_id: str, *, allow_other_modes: bool = False
) -> None:
    from deeptutor.capabilities.mastery.mode import normalize_mode
    from deeptutor.services.session import get_session_store

    bound_path = await asyncio.to_thread(store.path_id_for_session, session_id)
    if bound_path != path_id:
        raise HTTPException(status_code=404, detail="Session not found on this path")
    session = await get_session_store().get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found on this path")
    preferences = session.get("preferences") or {}
    if not allow_other_modes and normalize_mode(preferences.get("mastery_session_mode")) != "study":
        raise HTTPException(status_code=409, detail="Open a study session first.")


@router.put("/topics/{path_id}/study-point")
async def update_study_point(path_id: str, body: StudyPointRequest):
    """Select a study waypoint in this session without changing the learner's grades."""
    _validate_book_id(path_id)
    store = LearningStore()
    async with _exclusive_path_mutation(path_id, create_unbound_path=False, cancel_turn=False):
        await _require_study_session(store, path_id, body.session_id)
        try:
            await asyncio.to_thread(select_study_point, store, path_id, **body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return await asyncio.to_thread(_topic_payload, store, path_id)


@router.post("/topics/{path_id}/prerequisite-check")
async def update_prerequisite_check(path_id: str, body: PrerequisiteCheckRequest):
    """Apply an explicit learner decision while preserving the pending question."""
    _validate_book_id(path_id)
    store = LearningStore()
    async with _exclusive_path_mutation(path_id, create_unbound_path=False, cancel_turn=False):
        await _require_study_session(
            store, path_id, body.session_id, allow_other_modes=body.action == "cancel"
        )
        try:
            await asyncio.to_thread(change_prerequisite_check, store, path_id, **body.model_dump())
        except PrerequisiteCheckConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return await asyncio.to_thread(_topic_payload, store, path_id)


@router.put("/topics/{path_id}/sources")
async def edit_topic_sources(path_id: str, body: EditTopicSourcesRequest):
    """Replace the materials an existing goal teaches from.

    Sources were write-once at creation: a goal pointed at a conversation or a
    knowledge base forever, even after the material was deleted or the learner
    realised only part of a library was still relevant. The goal row itself is
    preserved from the topic metadata; everything else is replaced in one
    transaction, so the outline and the mastery evidence are untouched.
    """
    _validate_book_id(path_id)
    store = LearningStore()
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    conflict = "Topic materials have changed. Reopen the editor and try again."
    if body.expected_revision is not None and body.expected_revision != progress.version:
        raise HTTPException(status_code=409, detail=conflict)
    async with _exclusive_path_mutation(path_id, create_unbound_path=False):
        topic = await asyncio.to_thread(store.get_topic, path_id, progress=progress)
        if topic is None:  # pragma: no cover - a loaded path always synthesizes metadata
            raise HTTPException(status_code=404, detail="Mastery topic not found")
        goal_sources = [source for source in topic.sources if source.kind is TopicSourceKind.GOAL]
        incoming = [
            source
            for source in _topic_sources(body.sources)
            if source.kind is not TopicSourceKind.GOAL
        ]
        sources = [*goal_sources, *incoming]
        for position, source in enumerate(sources):
            source.position = position

        def update(tx):
            if tx.progress.version != progress.version:
                raise HTTPException(status_code=409, detail=conflict)
            tx.put_topic(topic.metadata, sources)

        try:
            await asyncio.to_thread(store.mutate, path_id, update)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
    return await asyncio.to_thread(_topic_payload, LearningStore(), path_id)


@router.put("/topics/{path_id}/archive")
async def archive_topic(path_id: str, body: TopicArchiveRequest):
    _validate_book_id(path_id)
    store = LearningStore()
    try:
        await asyncio.to_thread(
            store.mutate, path_id, lambda tx: tx.set_topic_archived(body.archived)
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
    return await asyncio.to_thread(_topic_payload, store, path_id)


@router.get("/topics/{path_id}/review-settings")
async def get_review_settings(path_id: str):
    _validate_book_id(path_id)
    progress = await asyncio.to_thread(LearningStore().load, path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    return _review_settings_payload(progress)


@router.put("/topics/{path_id}/review-settings")
async def update_review_settings(path_id: str, body: ReviewSettingsRequest):
    _validate_book_id(path_id)
    if not await asyncio.to_thread(LearningStore().exists, path_id):
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    # Pausing only gates reminders. A retention change reschedules the path
    # and still needs exclusive access, but a pause must not cancel a lesson.
    async with (
        _exclusive_path_mutation(path_id, create_unbound_path=False)
        if body.desired_retention is not None
        else nullcontext()
    ):
        store = LearningStore()

        def update(tx):
            from deeptutor.learning.review_strategy import scheduler_for_progress

            changes = {}
            target = body.desired_retention
            if target is not None and (
                tx.progress.desired_retention != target
                or any(
                    state.desired_retention != target
                    for state in tx.progress.repetition_states.values()
                )
            ):
                scheduler_for_progress(tx.progress).set_desired_retention(tx.progress, target)
                changes["desired_retention"] = target
            if body.paused is not None and tx.progress.reviews_paused != body.paused:
                tx.progress.reviews_paused = body.paused
                changes["paused"] = body.paused
            if changes:
                tx.touch()
                tx.emit("review.settings_changed", changes)

        try:
            await asyncio.to_thread(store.mutate, path_id, update)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
    return await asyncio.to_thread(_topic_payload, LearningStore(), path_id)


# ── Review strategy templates (#1908) ─────────────────────────────────────────


def _strategy_payload(template: ReviewStrategyTemplate) -> dict:
    return template.model_dump(mode="json")


def _resolve_review_strategy(
    store: LearningStore, template_id: str
) -> ReviewStrategyTemplate | None:
    """Find a strategy by id: preset templates in code, custom ones in the store."""
    from deeptutor.learning.review_strategy import builtin_templates

    builtin = builtin_templates().get(template_id)
    if builtin is not None:
        return builtin
    try:
        return store.get_review_strategy(template_id)
    except ValueError:
        # Ids that cannot be a stored template are simply unknown ones.
        return None


def _build_custom_template(
    body: ReviewStrategyRequest, *, template_id: str
) -> ReviewStrategyTemplate:
    try:
        return ReviewStrategyTemplate(
            template_id=template_id,
            name=body.name,
            description=body.description,
            desired_retention=body.desired_retention,
            intervals=body.intervals,
        )
    except PydanticValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc.errors())) from exc


@router.get("/review-strategies")
async def list_review_strategies():
    """Every strategy the learner can bind: presets first, then their own."""
    from deeptutor.learning.review_strategy import BUILTIN_TEMPLATE_IDS, builtin_templates

    store = LearningStore()
    presets = builtin_templates()
    customs = await asyncio.to_thread(store.list_review_strategies)
    strategies = [presets[template_id] for template_id in BUILTIN_TEMPLATE_IDS]
    strategies.extend(customs)
    return {"strategies": [_strategy_payload(template) for template in strategies]}


@router.post("/review-strategies", status_code=201)
async def create_review_strategy(body: ReviewStrategyRequest):
    store = LearningStore()
    template = _build_custom_template(body, template_id=f"custom-{uuid.uuid4().hex[:12]}")
    try:
        saved = await asyncio.to_thread(store.save_review_strategy, template)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _strategy_payload(saved)


@router.get("/review-strategies/{template_id}")
async def get_review_strategy(template_id: str):
    template = await asyncio.to_thread(_resolve_review_strategy, LearningStore(), template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Review strategy not found")
    return _strategy_payload(template)


@router.put("/review-strategies/{template_id}")
async def update_review_strategy(template_id: str, body: ReviewStrategyRequest):
    from deeptutor.learning.review_strategy import BUILTIN_TEMPLATE_IDS

    if template_id in BUILTIN_TEMPLATE_IDS:
        raise HTTPException(status_code=403, detail="Built-in preset strategies cannot be edited")
    store = LearningStore()

    def _load_existing() -> ReviewStrategyTemplate | None:
        try:
            return store.get_review_strategy(template_id)
        except ValueError:
            return None

    existing = await asyncio.to_thread(_load_existing)
    if existing is None:
        raise HTTPException(status_code=404, detail="Review strategy not found")
    replacement = _build_custom_template(body, template_id=template_id)
    replacement.created_at = existing.created_at
    try:
        saved = await asyncio.to_thread(store.save_review_strategy, replacement)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _strategy_payload(saved)


@router.post("/review-strategies/{template_id}/duplicate", status_code=201)
async def duplicate_review_strategy(template_id: str, body: DuplicateReviewStrategyRequest):
    source = await asyncio.to_thread(_resolve_review_strategy, LearningStore(), template_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Review strategy not found")
    copy = ReviewStrategyTemplate(
        template_id=f"custom-{uuid.uuid4().hex[:12]}",
        name=body.name.strip() or f"{source.name} (copy)",
        description=source.description,
        desired_retention=source.desired_retention,
        intervals=source.intervals,
    )
    saved = await asyncio.to_thread(LearningStore().save_review_strategy, copy)
    return _strategy_payload(saved)


@router.delete("/review-strategies/{template_id}")
async def delete_review_strategy(template_id: str):
    from deeptutor.learning.review_strategy import BUILTIN_TEMPLATE_IDS

    if template_id in BUILTIN_TEMPLATE_IDS:
        raise HTTPException(status_code=403, detail="Built-in preset strategies cannot be deleted")

    def _delete() -> bool:
        try:
            return LearningStore().delete_review_strategy(template_id)
        except ValueError:
            return False

    if not await asyncio.to_thread(_delete):
        raise HTTPException(status_code=404, detail="Review strategy not found")
    return {"deleted": True}


# ── Folders ──────────────────────────────────────────────────────────────────
#
# Folders only decide where a path is listed. Filing a path never takes the
# path lease or advances its revision, so it cannot interrupt a tutor turn.


def _folder_selection(body: ConfirmTopicRequest | MoveTopicFolderRequest) -> list[str]:
    if body.folder_ids is None:
        _validate_folder_id(body.folder_id)
        return [body.folder_id] if body.folder_id else []
    if body.folder_id:
        raise HTTPException(status_code=422, detail="Send folder_ids or folder_id, not both")
    for folder_id in body.folder_ids:
        if not folder_id or len(folder_id) > 64:
            raise HTTPException(status_code=422, detail="Invalid folder_id")
        _validate_folder_id(folder_id)
    return body.folder_ids


def _validate_folder_id(folder_id: str) -> None:
    if ".." in folder_id or "/" in folder_id or "\\" in folder_id or ":" in folder_id:
        raise HTTPException(status_code=400, detail="Invalid folder_id")


def _folder_payload(folder: TopicFolder, path_count: int = 0) -> dict:
    return {**folder.model_dump(mode="json"), "path_count": path_count}


@router.get("/folders")
async def list_topic_folders():
    """Every folder by name, with how many active paths each one holds."""
    folders = await asyncio.to_thread(LearningStore().list_topic_folders)
    return {"folders": [_folder_payload(folder, count) for folder, count in folders]}


@router.post("/folders", status_code=201)
async def create_topic_folder(body: TopicFolderRequest):
    try:
        folder = await asyncio.to_thread(LearningStore().create_topic_folder, body.name)
    except TopicFolderNameConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _folder_payload(folder)


@router.patch("/folders/{folder_id}")
async def rename_topic_folder(folder_id: str, body: TopicFolderRequest):
    _validate_folder_id(folder_id)
    store = LearningStore()
    try:
        folder = await asyncio.to_thread(store.rename_topic_folder, folder_id, body.name)
    except TopicFolderNameConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if folder is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    return _folder_payload(folder)


@router.delete("/folders/{folder_id}")
async def delete_topic_folder(folder_id: str):
    """Delete a folder and only its memberships. Other folders and paths remain."""
    _validate_folder_id(folder_id)
    if not await asyncio.to_thread(LearningStore().delete_topic_folder, folder_id):
        raise HTTPException(status_code=404, detail="Folder not found")
    return {"deleted": True}


@router.put("/topics/{path_id}/pin")
async def set_topic_pinned(path_id: str, body: PinTopicRequest):
    """Pin or unpin a topic in the current workspace's atlas."""
    _validate_book_id(path_id)
    if not await asyncio.to_thread(LearningStore().set_topic_pinned, path_id, body.pinned):
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    return {"pinned": body.pinned}


@router.put("/topics/{path_id}/folder")
async def move_topic_to_folder(path_id: str, body: MoveTopicFolderRequest):
    _validate_book_id(path_id)
    folder_ids = _folder_selection(body)
    store = LearningStore()
    try:
        moved = await asyncio.to_thread(store.set_topic_folders, path_id, folder_ids)
    except TopicFolderNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Folder not found") from exc
    if not moved:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    return await asyncio.to_thread(_topic_payload, store, path_id)


@router.put("/topics/{path_id}/review-strategy")
async def update_path_review_strategy(path_id: str, body: PathReviewStrategyRequest):
    """Bind which strategy a mastery path schedules with.

    The binding snapshots the template's intervals onto the path, so later
    edits to the template do not rewrite existing schedules. A strategy that
    carries a recall target applies it. Every bind or switch replays durable
    evidence under the new interval snapshot; unbinding keeps the learner's
    current target.
    """
    _validate_book_id(path_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, path_id):
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    template: ReviewStrategyTemplate | None = None
    if body.template_id:
        template = await asyncio.to_thread(_resolve_review_strategy, store, body.template_id)
        if template is None:
            raise HTTPException(status_code=404, detail="Review strategy not found")
    async with _exclusive_path_mutation(path_id):
        store = LearningStore()

        def update(tx):
            from deeptutor.learning.review_strategy import scheduler_for_progress

            retention = template.desired_retention if template is not None else None
            current = tx.progress.review_strategy
            replacement = (
                template.as_binding(bound_at=current.bound_at if current is not None else None)
                if template is not None
                else None
            )
            if current == replacement and (
                retention is None or retention == tx.progress.desired_retention
            ):
                return
            previous_scheduler = scheduler_for_progress(tx.progress)
            if template is None:
                tx.progress.review_strategy = None
            else:
                tx.progress.review_strategy = replacement
                retention = template.desired_retention
            if retention is not None:
                tx.progress.desired_retention = retention
            scheduler_for_progress(tx.progress).rebuild_from_evidence(
                tx.progress, previous_scheduler=previous_scheduler
            )
            tx.touch()
            tx.emit(
                "review.strategy_changed",
                {
                    "template_id": template.template_id if template is not None else "",
                    "name": template.name if template is not None else "",
                },
            )

        try:
            await asyncio.to_thread(store.mutate, path_id, update)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
    return await asyncio.to_thread(_topic_payload, LearningStore(), path_id)


@router.put("/topics/{path_id}/map")
async def edit_topic_map(path_id: str, body: EditTopicMapRequest):
    _validate_book_id(path_id)
    from deeptutor.learning.topic_generation import (
        TopicGenerationError,
        materialize_modules,
    )

    store = LearningStore()
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    conflict = "This learning path has changed. Reopen the editor to apply your changes to the latest outline."
    if body.expected_revision is not None and body.expected_revision != progress.version:
        raise HTTPException(status_code=409, detail=conflict)
    existing_modules = {module.id: module for module in progress.modules}
    existing_objective_ids = {
        point.id for module in progress.modules for point in module.knowledge_points
    }
    try:
        modules = materialize_modules(
            path_id,
            _module_payloads(body.modules),
            strict=True,
            existing_module_ids=set(existing_modules),
            existing_objective_ids=existing_objective_ids,
            existing_objective_counts={
                module.id: len(module.knowledge_points) for module in progress.modules
            },
            module_limit=MAX_MODULE_LIMIT,
        )
    except TopicGenerationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for module, submitted in zip(modules, body.modules, strict=True):
        if module.id in existing_modules and "objective" not in submitted.model_fields_set:
            module.objective = existing_modules[module.id].objective

    async with _exclusive_path_mutation(path_id, create_unbound_path=False):
        try:
            await asyncio.to_thread(
                LearningService(store).replace_modules_for_path,
                path_id,
                modules,
                event_type="topic.map_edited",
                expected_revision=progress.version,
                relation_refs=_relation_refs(body.modules, modules),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
        except LearningConflictError as exc:
            raise HTTPException(status_code=409, detail=conflict) from exc
        except ObjectiveRelationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await asyncio.to_thread(_topic_payload, LearningStore(), path_id)


@router.post("/topics/{path_id}/objectives/{kp_id}/override")
async def set_learner_override(
    path_id: str,
    kp_id: str,
    body: LearnerOverrideRequest,
):
    _validate_book_id(path_id)
    async with _exclusive_path_mutation(path_id):
        try:
            progress = await asyncio.to_thread(
                LearningService(LearningStore()).set_learner_mastery_override,
                path_id,
                kp_id,
                mastered=body.mastered,
                note=body.note,
            )
        except Exception as exc:
            from deeptutor.learning.service import MasteryInteractionError

            if isinstance(exc, MasteryInteractionError):
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            raise
    return {
        "status": "ok",
        "path_revision": progress.version,
        "map": learning_policy.map_summary(progress),
    }


@router.post("/topics/{path_id}/objectives/{kp_id}/defer")
async def defer_learner_objective(path_id: str, kp_id: str, body: DeferObjectiveRequest):
    """Let the learner move on even when the tutor failed to produce a usable card."""
    from deeptutor.learning.service import MasteryInteractionError

    _validate_book_id(path_id)
    store = LearningStore()
    progress = await asyncio.to_thread(store.load, path_id)
    kp = learning_policy.find_knowledge_point(progress, kp_id)[0] if progress is not None else None
    if progress is None or kp is None:
        raise HTTPException(status_code=404, detail="Objective not found")
    if learning_policy.is_mastered(progress, kp):
        raise HTTPException(
            status_code=409, detail=f"{kp.name!r} is already mastered, so there is nothing to defer"
        )
    async with _exclusive_path_mutation(path_id):
        try:
            progress, _ = await asyncio.to_thread(
                LearningService(store).defer_objective, path_id, kp_id, note=body.note
            )
        except MasteryInteractionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    deferral = progress.deferred_objectives.get(kp_id)
    payload: dict[str, object] = {
        "status": "ok",
        "path_revision": progress.version,
        "map": learning_policy.map_summary(progress),
    }
    if deferral is not None:
        payload["deferred_at"] = deferral.created_at
    return payload


@router.post("/topics/{path_id}/objectives/{kp_id}/resume")
async def resume_learner_objective(path_id: str, kp_id: str, body: ResumeObjectiveRequest):
    """Clear one deferral so the objective returns to the normal order."""
    from deeptutor.learning.service import DeferralChangedError, MasteryInteractionError

    _validate_book_id(path_id)
    store = LearningStore()
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None or learning_policy.find_knowledge_point(progress, kp_id)[0] is None:
        raise HTTPException(status_code=404, detail="Objective not found")
    deferral = progress.deferred_objectives.get(kp_id)
    service = LearningService(store)
    try:
        if deferral is None or deferral.created_at != body.deferred_at:
            # Nothing can be cleared, so do not interrupt an active lesson.
            progress = await asyncio.to_thread(
                service.resume_objective, path_id, kp_id, deferred_at=body.deferred_at
            )
        else:
            async with _exclusive_path_mutation(path_id, create_unbound_path=False):
                progress = await asyncio.to_thread(
                    service.resume_objective, path_id, kp_id, deferred_at=body.deferred_at
                )
    except DeferralChangedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (KeyError, MasteryInteractionError) as exc:
        raise HTTPException(status_code=404, detail="Objective not found") from exc
    return {
        "status": "ok",
        "path_revision": progress.version,
        "map": learning_policy.map_summary(progress),
    }


class ModuleCheckStartRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=100)
    objective_ids: list[str] = Field(default_factory=list)


class ModuleCheckActionRequest(BaseModel):
    action: Literal["resume", "pause", "finish", "cancel"]


async def _ensure_module_check_session(store, path_id: str, run, *, lease_turn_id: str) -> None:
    from deeptutor.services.session import get_session_store

    sessions = get_session_store()
    session = await sessions.get_session(run.session_id)
    if session is None:
        await sessions.create_session(title=run.module_name, session_id=run.session_id)
    bound_path = await asyncio.to_thread(store.path_id_for_session, run.session_id)
    if bound_path and bound_path != path_id:
        raise HTTPException(
            status_code=409, detail="The module check session belongs to another path"
        )
    if not await sessions.update_session_preferences(
        run.session_id,
        {
            "workspace_mode": "mastery_path",
            "mastery_path_id": path_id,
            "mastery_session_mode": "review",
            "mastery_module_check_id": run.run_id,
        },
    ):
        raise HTTPException(status_code=409, detail="The module check session could not be opened")
    await asyncio.to_thread(
        store.bind_session, path_id, run.session_id, lease_turn_id=lease_turn_id
    )


@router.post("/topics/{path_id}/modules/{module_id}/checks")
async def create_module_check(path_id: str, module_id: str, body: ModuleCheckStartRequest):
    from deeptutor.learning.module_checks import (
        ModuleCheckError,
        current_status,
        project_check,
        start_check,
    )

    _validate_book_id(path_id)
    store = LearningStore()
    async with _exclusive_path_mutation(
        path_id, create_unbound_path=False, cancel_turn=False
    ) as lease_turn_id:
        try:
            progress, run = await asyncio.to_thread(
                start_check, store, path_id, module_id, body.request_id, body.objective_ids
            )
            if current_status(progress, run) == "in_progress":
                await _ensure_module_check_session(store, path_id, run, lease_turn_id=lease_turn_id)
        except ModuleCheckError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return project_check(progress, run)


@router.get("/topics/{path_id}/module-checks")
async def list_module_checks(
    path_id: str, module_id: str = "", session_id: str = "", offset: int = 0, limit: int = 20
):
    from deeptutor.learning.module_checks import project_check

    _validate_book_id(path_id)
    progress = await asyncio.to_thread(LearningStore().load, path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    runs = [
        run
        for run in reversed(progress.module_checks)
        if (not module_id or run.module_id == module_id)
        and (not session_id or run.session_id == session_id)
    ]
    start, count = max(0, offset), max(1, min(limit, 50))
    return {
        "checks": [project_check(progress, run) for run in runs[start : start + count]],
        "total": len(runs),
    }


@router.get("/topics/{path_id}/module-checks/{run_id}")
async def get_module_check(path_id: str, run_id: str):
    from deeptutor.learning.module_checks import project_check

    _validate_book_id(path_id)
    progress = await asyncio.to_thread(LearningStore().load, path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    run = next((item for item in progress.module_checks if item.run_id == run_id), None)
    if run is None:
        raise HTTPException(status_code=404, detail="Module check not found")
    return project_check(progress, run)


@router.post("/topics/{path_id}/module-checks/{run_id}/actions")
async def update_module_check(path_id: str, run_id: str, body: ModuleCheckActionRequest):
    from deeptutor.learning.module_checks import ModuleCheckError, change_check, project_check

    _validate_book_id(path_id)
    store = LearningStore()
    async with _exclusive_path_mutation(
        path_id, create_unbound_path=False, cancel_turn=False
    ) as lease_turn_id:
        try:
            progress, run = await asyncio.to_thread(
                change_check, store, path_id, run_id, body.action
            )
            if body.action == "resume":
                await _ensure_module_check_session(store, path_id, run, lease_turn_id=lease_turn_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Module check not found") from exc
        except ModuleCheckError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return project_check(progress, run)


class WithdrawAnswerRequest(BaseModel):
    question_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    acknowledge_loss: bool = False


@router.get("/withdrawals")
async def withdrawal_status(path_id: str = "", session_id: str = ""):
    service = get_learning_service()
    if not path_id:
        path_id = await asyncio.to_thread(service.store.path_id_for_session, session_id)
    if not path_id:
        return None
    _validate_book_id(path_id)
    try:
        return await asyncio.to_thread(service.withdrawal_status, path_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Mastery topic not found") from exc


@router.post("/topics/{path_id}/withdraw-answer")
async def withdraw_answer(path_id: str, body: WithdrawAnswerRequest):
    from deeptutor.learning.assessment import sync_withdrawn_answer
    from deeptutor.learning.service import MasteryInteractionError

    _validate_book_id(path_id)
    service = get_learning_service()
    # A stale tab must never cancel an in-flight answer to the next card.
    async with _exclusive_path_mutation(path_id, create_unbound_path=False, cancel_turn=False):
        try:
            progress = await asyncio.to_thread(
                service.withdraw_answer,
                path_id,
                body.question_id,
                body.attempt_id,
                acknowledge_loss=body.acknowledge_loss,
            )
        except MasteryInteractionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if progress.pending_withdrawals.get(body.question_id) == body.attempt_id:
            await sync_withdrawn_answer(service.store, path_id, body.question_id, body.attempt_id)
        return await asyncio.to_thread(service.withdrawal_status, path_id)


@router.get("/topics/{path_id}/sessions")
async def list_topic_sessions(path_id: str):
    _validate_book_id(path_id)
    learning_store = LearningStore()
    if not await asyncio.to_thread(learning_store.exists, path_id):
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    # The same walk chat's navigation tools use (``learning.navigation``), so
    # the atlas screen and a hand-off card can never disagree about which
    # conversations a topic has.
    from deeptutor.learning.navigation import topic_sessions

    return {
        "path_id": path_id,
        "sessions": await topic_sessions(path_id, store=learning_store),
    }


class SetSessionModeRequest(BaseModel):
    mode: str = Field(..., max_length=32)


@router.put("/topics/{path_id}/sessions/{session_id}/mode")
async def set_session_mode(path_id: str, session_id: str, body: SetSessionModeRequest):
    """Change what a conversation is doing, from the learner's own buttons.

    The same move the tutor makes with ``mastery_mode``, through the same
    admission rule — so pressing "Study" on a goal with no outline is refused
    with the sentence the tutor would have said, rather than silently putting
    the conversation somewhere its tools will then refuse to work.
    """
    from deeptutor.capabilities.mastery.mode import MODES, admission_error, normalize_mode

    _validate_book_id(path_id)
    requested = str(body.mode or "").strip().lower()
    if requested not in MODES:
        raise HTTPException(
            status_code=422,
            detail=f"mode must be one of: {', '.join(MODES)}",
        )

    store = LearningStore()
    progress = await asyncio.to_thread(store.load, path_id)
    has_outline = progress is not None and any(
        module.knowledge_points for module in progress.modules
    )
    refusal = admission_error(requested, has_outline=has_outline)
    if refusal:
        raise HTTPException(status_code=409, detail=refusal)

    from deeptutor.services.session import get_session_store

    session_store = get_session_store()
    session = await session_store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    from deeptutor.learning.module_checks import session_has_open_check

    if requested != "review" and await asyncio.to_thread(session_has_open_check, store, session_id):
        raise HTTPException(
            status_code=409,
            detail="Finish or cancel this module check first, or use another learning session.",
        )
    await session_store.update_session_preferences(session_id, {"mastery_session_mode": requested})
    return {"session_id": session_id, "mode": normalize_mode(requested)}


@router.get("/topics/{path_id}/ask-hint")
async def get_topic_ask_hint(path_id: str, session_id: str = ""):
    """One question the learner could ask here, for the composer placeholder.

    Written by the task model, never blocking: an empty ``hint`` means the
    composer keeps the static placeholder it has always had.
    """
    _validate_book_id(path_id)
    from deeptutor.services.mastery_hints import get_ask_hint

    return await get_ask_hint(path_id, session_id)


@ws_router.websocket("/mastery-paths")
async def mastery_topic_websocket(ws: WebSocket) -> None:
    """Subscribe to one living topic with durable revision replay."""

    from deeptutor.api.routers.auth import ws_auth_failed, ws_require_auth
    from deeptutor.learning.event_hub import mastery_topic_event_hub
    from deeptutor.multi_user.context import reset_current_user

    user_token = await ws_require_auth(ws)
    if user_token is ws_auth_failed:
        return
    await ws.accept()
    send_lock = asyncio.Lock()
    subscription = None
    forward_task: asyncio.Task | None = None
    cursor = 0

    async def send(payload: dict) -> None:
        async with send_lock:
            await ws.send_json(payload)

    async def stop_forwarding() -> None:
        nonlocal subscription, forward_task
        if subscription is not None:
            subscription.close()
            subscription = None
        if forward_task is not None:
            forward_task.cancel()
            with suppress(asyncio.CancelledError):
                await forward_task
            forward_task = None

    async def forward(path_id: str, store: LearningStore) -> None:
        nonlocal cursor
        assert subscription is not None
        while True:
            signal = await subscription.get()
            events = await asyncio.to_thread(
                store.list_events,
                path_id,
                after_revision=cursor,
            )
            if events:
                cursor = max(cursor, max(event.revision for event in events))
            elif signal.revision <= cursor and signal.reason not in _SCREEN_ONLY_SIGNALS:
                continue
            cursor = max(cursor, signal.revision)
            await send(
                {
                    "type": "topic_event",
                    "path_id": path_id,
                    "revision": cursor,
                    "reason": signal.reason,
                    "sequence": signal.sequence,
                    "events": [event.model_dump(mode="json") for event in events],
                }
            )

    try:
        while True:
            try:
                message = await ws.receive_json()
            except WebSocketDisconnect:
                break
            message_type = str(message.get("type") or "").strip()
            if message_type != "subscribe":
                await send({"type": "error", "content": "Expected a subscribe message"})
                continue
            path_id = str(message.get("path_id") or "").strip()
            try:
                _validate_book_id(path_id)
            except HTTPException:
                await send({"type": "error", "content": "Invalid path_id"})
                continue
            store = LearningStore()
            if not await asyncio.to_thread(store.exists, path_id):
                await send({"type": "error", "content": "Mastery topic not found"})
                continue

            await stop_forwarding()
            requested_cursor = max(0, int(message.get("after_revision") or 0))
            progress = await asyncio.to_thread(store.load, path_id)
            current_revision = int(progress.version if progress else 0)
            # A stale browser cache must not be able to pin the subscription
            # beyond the server's durable head and suppress future updates.
            cursor = min(requested_cursor, current_revision)
            # Register before replay. A concurrent commit is therefore either
            # present in this DB tail, queued on the subscription, or both;
            # the cursor in ``forward`` removes the harmless overlap.
            subscription = mastery_topic_event_hub.subscribe(
                path_id,
                scope=store.event_scope,
            )
            events = await asyncio.to_thread(
                store.list_events,
                path_id,
                after_revision=cursor,
            )
            if events:
                cursor = max(cursor, max(event.revision for event in events))
            cursor = max(cursor, current_revision)
            await send(
                {
                    "type": "subscribed",
                    "path_id": path_id,
                    "revision": cursor,
                    "events": [event.model_dump(mode="json") for event in events],
                }
            )
            forward_task = asyncio.create_task(forward(path_id, store))
    finally:
        await stop_forwarding()
        reset_current_user(user_token)


@router.get("/progress")
async def list_all_progress():
    service = get_learning_service()
    return await asyncio.to_thread(service.list_progress)


@router.get("/progress/{book_id}")
async def get_progress(book_id: str):
    _validate_book_id(book_id)
    service = get_learning_service()
    progress = await asyncio.to_thread(service.store.load, book_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery progress not found")
    payload = progress.model_dump(mode="json")
    if progress.pending_question is not None:
        from deeptutor.learning.pending import public_pending_question

        payload["pending_question"] = public_pending_question(progress.pending_question).to_dict()
    return payload


@router.get("/progress/{book_id}/map")
async def get_progress_map(book_id: str):
    """The dashboard view of a path: the gate-decided next step plus a map of
    every objective's status (new / learning / mastered). The per-type gate
    lives in ``learning.policy`` so the dashboard and the tutor agree."""
    _validate_book_id(book_id)
    service = get_learning_service()
    progress = service.get_or_create(book_id)
    moment = time.time()
    progress = _read_projection(progress, now=moment)
    return {
        "book_id": book_id,
        "name": learning_policy.path_display_name(progress),
        "path_revision": progress.version,
        "next": _next_step_payload(service.store, book_id, progress),
        "map": learning_policy.map_summary(progress, now=moment),
    }


@router.get("/progress/{book_id}/board")
async def get_progress_board(book_id: str):
    """The visual learning board: every knowledge point as a card, enriched
    with its next review time and a deterministic grid position derived from
    the module order. A read-only projection of the same mastery data the
    tutor and the map view use."""
    _validate_book_id(book_id)
    service = get_learning_service()
    progress = service.get_or_create(book_id)
    moment = time.time()
    progress = _read_projection(progress, now=moment)
    summary = learning_policy.map_summary(progress, now=moment)

    due_by_kp = {task.knowledge_point_id: task.due_at for task in progress.review_queue}

    cards: list[dict] = []
    modules: list[dict] = []
    for module in summary["modules"]:
        module_cards: list[dict] = []
        for index, kp in enumerate(module["knowledge_points"]):
            card = {
                "id": kp["id"],
                "name": kp["name"],
                "type": kp["type"],
                "module_id": module["id"],
                "module_name": module["name"],
                "status": kp["status"],
                "mastery_level": kp["mastery"],
                "next_review_at": due_by_kp.get(kp["id"]),
                "position": {"column": module["order"], "row": index},
            }
            cards.append(card)
            module_cards.append(card)
        modules.append(
            {
                "id": module["id"],
                "name": module["name"],
                "order": module["order"],
                "mastered": module["mastered"],
                "total": module["total"],
                "cards": module_cards,
            }
        )

    return {
        "book_id": book_id,
        "name": summary["name"],
        "path_revision": progress.version,
        "cards": cards,
        "modules": modules,
    }


@router.get("/progress/{book_id}/objectives/{kp_id}")
async def get_objective_report(book_id: str, kp_id: str):
    """The evidence behind one objective: attempts, schedule, errors, prompts.

    ``policy.objective_report`` is pure over the aggregate, so the questions
    themselves — which live in the durable interaction log, not the aggregate —
    are joined on here, redacted of their answer keys.
    """
    _validate_book_id(book_id)
    store = LearningStore()
    progress, evidence, evidence_count = await asyncio.to_thread(
        store.load_with_learning_evidence, book_id, kp_id, limit=20
    )
    if progress is None:
        raise HTTPException(status_code=404, detail="Progress not found")
    moment = time.time()
    progress = _read_projection(progress, now=moment)
    report = learning_policy.objective_report(progress, kp_id, now=moment)
    if report is None:
        raise HTTPException(status_code=404, detail="Objective not found")

    from deeptutor.learning.pending import public_pending_question
    from deeptutor.learning.review_advice import repeated_failure_candidates

    report["repeated_failure_candidate"] = repeated_failure_candidates(progress).get(kp_id)

    interactions = await asyncio.to_thread(store.list_interactions, book_id)
    prompts = {
        interaction.interaction_id: public_pending_question(interaction.question).prompt
        for interaction in interactions
    }
    for attempt in report["attempts"]:
        attempt["prompt"] = prompts.get(attempt["question_id"], "")
    report["evidence"] = [item.model_dump(mode="json") for item in evidence]
    report["evidence_count"] = evidence_count
    return {"book_id": book_id, "path_revision": progress.version, "objective": report}


@router.get("/progress/{book_id}/events")
async def get_progress_events(book_id: str, after_revision: int = 0):
    """Ordered, redacted domain events for reconnect and incremental UI sync."""
    _validate_book_id(book_id)
    store = LearningStore()
    progress = await asyncio.to_thread(store.load, book_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Progress not found")
    events = await asyncio.to_thread(
        store.list_events,
        book_id,
        after_revision=max(0, after_revision),
    )
    return {
        "book_id": book_id,
        "events": [event.model_dump(mode="json") for event in events],
    }


@router.get("/progress/{book_id}/sessions")
async def get_progress_sessions(book_id: str):
    """Expose the explicit conversation associations for this path."""
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    session_ids = await asyncio.to_thread(store.list_session_ids, book_id)
    return {"book_id": book_id, "session_ids": session_ids}


@router.post("/progress/{book_id}/init-modules")
async def init_modules(book_id: str, body: InitModulesRequest):
    _validate_book_id(book_id)
    modules = _parse_modules(_module_payloads(body.modules))
    _validate_runnable_modules(modules)
    async with _exclusive_path_mutation(book_id):
        service = get_learning_service()
        progress = await asyncio.to_thread(service.replace_modules_for_path, book_id, modules)
    return {
        "status": "ok",
        "module_count": len(modules),
        "path_revision": progress.version,
    }


@router.post("/progress/{book_id}/import-from-book")
async def import_from_book(book_id: str, body: ImportFromBookRequest):
    _validate_book_id(book_id)
    modules = []
    for i, ch in enumerate(body.chapters):
        kps = [
            KnowledgePoint(
                id=f"{book_id}_ch{i}_kp{j}",
                name=kp_name,
                type=KnowledgeType("concept"),
                module_id=f"{book_id}_ch{i}",
            )
            for j, kp_name in enumerate(ch.knowledge_points)
        ]
        modules.append(
            LearningModule(
                id=f"{book_id}_ch{i}",
                name=ch.title or f"Chapter {i + 1}",
                order=i,
                pass_threshold=0.7,
                knowledge_points=kps,
            )
        )
    _validate_runnable_modules(modules)
    async with _exclusive_path_mutation(book_id):
        service = get_learning_service()
        progress = await asyncio.to_thread(service.replace_modules_for_path, book_id, modules)
    return {
        "status": "ok",
        "module_count": len(modules),
        "path_revision": progress.version,
    }


@router.patch("/progress/{book_id}")
async def rename_progress(book_id: str, body: RenamePathRequest):
    """Rename a path — the only edit that is the learner's rather than the tutor's.

    Guarded like every other path mutation so a rename cannot interleave with a
    tutoring turn's own commit, and emitted as an event so the activity feed
    records who called it what.
    """
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    async with _exclusive_path_mutation(book_id):
        progress = await asyncio.to_thread(LearningService(store).rename_path, book_id, body.name)
    return {
        "status": "ok",
        "name": learning_policy.path_display_name(progress),
        "path_revision": progress.version,
    }


@router.delete("/progress/{book_id}")
async def delete_progress(book_id: str):
    _validate_book_id(book_id)
    store = LearningStore()
    if await asyncio.to_thread(store.load, book_id) is None:
        raise HTTPException(status_code=404, detail="Progress not found")
    async with _exclusive_path_mutation(book_id, create_unbound_path=False):
        await asyncio.to_thread(store.delete, book_id)
    return {"status": "ok"}


@router.post("/progress/{book_id}/skip-question")
async def skip_pending_question(book_id: str):
    """Drop an outstanding question the learner can no longer answer.

    The narrow escape hatch for a path stalled on ``answer_pending``; unlike
    ``redo`` it keeps every mastery level and review the learner has earned.
    """
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    async with _exclusive_path_mutation(book_id):
        progress, skipped = await asyncio.to_thread(
            LearningService(store).abandon_active_question, book_id
        )
    return {"status": "ok", "skipped": skipped, "path_revision": progress.version}


@router.post("/progress/{book_id}/redo")
async def redo_progress(book_id: str):
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    async with _exclusive_path_mutation(book_id):
        progress = await asyncio.to_thread(LearningService(store).reset_path, book_id)
    return {"status": "ok", "path_revision": progress.version}


class NotebookRecordInput(BaseModel):
    id: str
    type: str = "note"
    title: str = ""
    output: str = ""


class GenerateFromNotebookRequest(BaseModel):
    notebook_id: str
    records: list[NotebookRecordInput]


class GenerateFromReadingRequest(BaseModel):
    workspace_id: str
    material_ids: list[str] = Field(default_factory=list, max_length=20)


@router.post("/progress/{book_id}/generate-from-notebook")
async def generate_from_notebook(book_id: str, body: GenerateFromNotebookRequest):
    _validate_book_id(book_id)
    if not body.records:
        raise HTTPException(status_code=400, detail="No records provided")

    records_data = [
        {
            "type": html.escape(r.type[:50], quote=False),
            "title": html.escape(r.title[:200], quote=False),
            "output": html.escape(r.output[:500], quote=False),
        }
        for r in body.records[:20]
    ]
    return await _generate_modules(book_id, records_data)


async def _generate_modules(book_id: str, records_data: list[dict[str, str]]) -> dict:
    records_json = json.dumps(records_data, ensure_ascii=False)
    from deeptutor.services.llm import complete

    language = get_response_language()
    system_prompt, prompt = learning_prompts.notebook_generation_prompts(language, records_json)
    response = await complete(prompt=prompt, system_prompt=system_prompt)
    # LLMs commonly fence/slightly-malform JSON; use the shared fence-stripping
    # repair parser instead of bare json.loads so the common case isn't a 502.
    data = parse_json_response(response, fallback=None)
    if not isinstance(data, dict):
        raise HTTPException(status_code=502, detail="LLM returned invalid JSON")

    modules_raw = data.get("modules", [])
    if not isinstance(modules_raw, list):
        raise HTTPException(
            status_code=502, detail="LLM returned invalid structure: modules is not a list"
        )
    _ALLOWED_KP_TYPES = {"memory", "concept", "procedure", "design"}
    modules = []
    for i, m in enumerate(modules_raw):
        if not isinstance(m, dict) or "name" not in m:
            continue
        fallback_name = learning_prompts.default_module_name(language, i + 1)
        module_name = str(m.get("name") or fallback_name).strip()[:200] or fallback_name
        kps = []
        for j, kp in enumerate(m.get("knowledge_points", [])):
            if not isinstance(kp, dict) or "name" not in kp:
                continue
            kp_name = str(kp["name"]).strip()[:200]
            if len(kp_name) < 2:
                continue
            kp_type = str(kp.get("type", "concept")).strip()
            if kp_type not in _ALLOWED_KP_TYPES:
                kp_type = "concept"
            kps.append(
                KnowledgePoint(
                    id=f"{book_id}_nb{i}_kp{j}",
                    name=kp_name,
                    type=KnowledgeType(kp_type),
                    module_id=f"{book_id}_nb{i}",
                )
            )
        modules.append(
            LearningModule(
                id=f"{book_id}_nb{i}",
                name=module_name,
                order=i,
                pass_threshold=0.7,
                knowledge_points=kps,
            )
        )
    _validate_runnable_modules(modules, status_code=502)
    async with _exclusive_path_mutation(book_id):
        service = get_learning_service()
        progress = await asyncio.to_thread(service.replace_modules_for_path, book_id, modules)
    return {
        "status": "ok",
        "module_count": len(modules),
        "modules": [m.model_dump() for m in modules],
        "path_revision": progress.version,
    }


@router.post("/progress/{book_id}/generate-from-reading")
async def generate_from_reading(book_id: str, body: GenerateFromReadingRequest):
    """Create a mastery curriculum from a private reading workspace."""
    from deeptutor.config.settings import limits
    from deeptutor.reading.knowledge_capture import mastery_source_records

    _validate_book_id(book_id)
    caps = limits.topic_generation
    try:
        records = await asyncio.to_thread(
            mastery_source_records,
            body.workspace_id,
            material_ids=body.material_ids,
            max_chars_per_material=caps.max_source_excerpt,
            max_total_chars=caps.max_source_total,
        )
    except Exception as exc:
        from deeptutor.reading import ReadingError

        if isinstance(exc, ReadingError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise
    records_data = [
        {
            "type": html.escape(record["type"][:50], quote=False),
            "title": html.escape(record["title"][:200], quote=False),
            "output": html.escape(record["output"][: caps.max_source_excerpt], quote=False),
        }
        for record in records
    ]
    return await _generate_modules(book_id, records_data)
