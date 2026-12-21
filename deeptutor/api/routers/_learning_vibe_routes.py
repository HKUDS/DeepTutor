"""Service handlers and request schemas for branch learning, L0-L3 Artifacts, and retell diff."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from deeptutor.learning.artifacts.models import ArtifactLayer
from deeptutor.learning.artifacts.store import ArtifactStore
from deeptutor.learning.construct.service import KnowledgeConstructService
from deeptutor.learning.timeline.engine import CommitConflictError, TimelineNotFoundError


class ForkBranchRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_commit_id: str | None = None
    anchor_step: int | str | None = None
    concept: str = ""
    subject: str = "general"
    kp_id: str = ""
    seed_if_empty: bool = True


class MergeBranchRequest(BaseModel):
    source_branch: str = Field(min_length=1, max_length=120)
    target_branch: str = "main"
    summary: str = ""
    summary_blob_sha256: str | None = None


class PromoteBranchRequest(BaseModel):
    branch: str = Field(min_length=1, max_length=120)
    target_main: str = "main"


class SaveArtifactRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    layer: ArtifactLayer = "L1_model"
    subject: str = Field(default="general", max_length=120)
    kp_id: str = Field(default="", max_length=160)
    kind: str = Field(default="steps_card", max_length=80)
    terms: list[str] = Field(default_factory=list, max_length=100)
    steps: list[dict[str, Any] | str] = Field(default_factory=list, max_length=100)
    content: str = Field(default="", max_length=200_000)
    source_commit_id: str | None = None
    branch_name: str = Field(default="main", max_length=120)
    parent_artifact_ids: list[str] = Field(default_factory=list, max_length=50)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExtractArtifactRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=120)
    step_indices: list[int] | None = None
    title: str | None = None
    layer: ArtifactLayer | None = None
    kind: str = "extract"
    terms: list[str] | None = None
    branch_name: str | None = None


class CombineArtifactsRequest(BaseModel):
    source_ids: list[str] = Field(min_length=1)
    title: str = "Combined Review Deck"
    subject: str | None = None
    layer: ArtifactLayer = "L2_practice"
    kp_id: str | None = None
    kind: str = "review-deck"
    branch_name: str = "main"


class RetellDiffRequest(BaseModel):
    title: str = Field(default="Teach Others Retell Diff", max_length=200)
    reference_artifact_id: str | None = None
    reference_steps: list[dict[str, Any] | str] | None = Field(default=None, max_length=100)
    learner_steps: list[dict[str, Any] | str] = Field(default_factory=list, max_length=100)
    subject: str = Field(default="general", max_length=120)
    kp_id: str = Field(default="", max_length=160)
    branch_name: str = Field(default="main", max_length=120)
    save_as_l3: bool = True


def _services() -> tuple[KnowledgeConstructService, ArtifactStore]:
    svc = KnowledgeConstructService()
    return svc, ArtifactStore(engine=svc.engine)


async def list_vibe_branches() -> dict[str, Any]:
    svc, _ = _services()
    branches = await asyncio.to_thread(svc.engine.list_branches)
    return {"branches": [b.model_dump() for b in branches]}


async def fork_vibe_branch(body: ForkBranchRequest) -> dict[str, Any]:
    svc, _ = _services()

    def _run():
        if body.seed_if_empty and body.parent_commit_id is None and svc.engine.head("main") is None:
            if svc.engine.head() is None:
                svc.engine.commit(
                    {f"sessions/{body.subject}/origin.md": f"# {body.concept or body.subject}\n"},
                    subject=body.subject,
                    kp_id=body.kp_id,
                    action="seed",
                    summary=f"Start learning session: {body.concept or body.subject}",
                    ref="main",
                )
        return svc.engine.fork_branch(
            body.name,
            parent_commit_id=body.parent_commit_id,
            anchor_step=body.anchor_step,
            concept=body.concept,
        )

    try:
        branch = await asyncio.to_thread(_run)
    except TimelineNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CommitConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"branch": branch.model_dump()}


async def merge_vibe_branch(body: MergeBranchRequest) -> dict[str, Any]:
    svc, _ = _services()
    try:
        commit = await asyncio.to_thread(
            svc.engine.merge_branch,
            body.source_branch,
            target_branch=body.target_branch,
            summary=body.summary,
            summary_blob_sha256=body.summary_blob_sha256,
        )
    except TimelineNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"commit": commit.model_dump()}


async def promote_vibe_branch(body: PromoteBranchRequest) -> dict[str, Any]:
    svc, _ = _services()
    try:
        result = await asyncio.to_thread(
            svc.engine.promote_branch, body.branch, target_main=body.target_main
        )
    except TimelineNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"result": result.model_dump()}


async def list_vibe_artifacts(
    layer: ArtifactLayer | None = None,
    subject: str | None = None,
    kp_id: str | None = None,
    branch_name: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    _, store = _services()
    items = await asyncio.to_thread(
        store.list_artifacts,
        layer=layer,
        subject=subject,
        kp_id=kp_id,
        branch_name=branch_name,
        limit=max(1, min(limit, 200)),
    )
    return {"artifacts": [item.model_dump() for item in items]}


async def save_vibe_artifact(body: SaveArtifactRequest) -> dict[str, Any]:
    _, store = _services()
    item = await asyncio.to_thread(
        store.save_artifact,
        title=body.title,
        layer=body.layer,
        subject=body.subject,
        kp_id=body.kp_id,
        kind=body.kind,
        terms=body.terms,
        steps=body.steps,
        content=body.content,
        source_commit_id=body.source_commit_id,
        branch_name=body.branch_name,
        parent_artifact_ids=body.parent_artifact_ids,
        metadata=body.metadata,
    )
    return {"artifact": item.model_dump()}


async def extract_vibe_artifact(body: ExtractArtifactRequest) -> dict[str, Any]:
    _, store = _services()
    try:
        item = await asyncio.to_thread(
            store.extract_artifact,
            body.source_id,
            step_indices=body.step_indices,
            title=body.title,
            layer=body.layer,
            kind=body.kind,
            terms=body.terms,
            branch_name=body.branch_name,
        )
    except TimelineNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (IndexError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"artifact": item.model_dump()}


async def combine_vibe_artifacts(body: CombineArtifactsRequest) -> dict[str, Any]:
    _, store = _services()
    try:
        item = await asyncio.to_thread(
            store.combine_artifacts,
            body.source_ids,
            title=body.title,
            subject=body.subject,
            layer=body.layer,
            kp_id=body.kp_id,
            kind=body.kind,
            branch_name=body.branch_name,
        )
    except TimelineNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"artifact": item.model_dump()}


async def create_vibe_retell_diff(body: RetellDiffRequest) -> dict[str, Any]:
    _, store = _services()
    try:
        diff = await asyncio.to_thread(
            store.build_retell_diff,
            body.learner_steps,
            reference_artifact_id=body.reference_artifact_id,
            reference_steps=body.reference_steps,
            title=body.title,
        )
    except TimelineNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    saved = None
    if body.save_as_l3:
        parents = [body.reference_artifact_id] if body.reference_artifact_id else []
        saved = await asyncio.to_thread(
            store.save_artifact,
            title=body.title,
            layer="L3_retell",
            subject=body.subject,
            kp_id=body.kp_id,
            kind="retell_diff",
            steps=[n.model_dump() for n in diff.learner_model.nodes],
            content=json.dumps(diff.model_dump(), ensure_ascii=False),
            branch_name=body.branch_name,
            parent_artifact_ids=parents,
            metadata={"is_mastered": diff.is_mastered, "error_count": diff.error_count},
        )
    return {"diff": diff.model_dump(), "artifact": saved.model_dump() if saved else None}
