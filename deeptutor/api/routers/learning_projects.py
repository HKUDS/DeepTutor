"""Authenticated learning projects in the active content workspace."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import sqlite3
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from pydantic import ValidationError

from deeptutor.services.learning_projects.models import (
    LearningProject,
    ProjectRequest,
    ProjectSummary,
    Replan,
    Revision,
    StoredProject,
    Submission,
)
from deeptutor.services.learning_projects.planner import InvalidPlan, ModelUnavailable, plan_project
from deeptutor.services.learning_projects.review import assess
from deeptutor.services.learning_projects.store import LearningProjectStore, ProjectConflict

router = APIRouter()
Identifier = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]


class ArchiveProject(Revision):
    archived: bool


@contextmanager
def _errors():
    try:
        yield
    except KeyError as exc:
        raise HTTPException(404, "Project not found") from exc
    except ProjectConflict as exc:
        raise HTTPException(409, "Refresh the project before continuing") from exc
    except PermissionError as exc:
        raise HTTPException(403, "Project model unavailable for this account") from exc
    except InvalidPlan as exc:
        raise HTTPException(
            422, "The model could not connect the subjects and verify the checks"
        ) from exc
    except ModelUnavailable as exc:
        raise HTTPException(503, "The model could not complete this request") from exc
    except (sqlite3.Error, OSError, ValidationError) as exc:
        raise HTTPException(500, "Project storage unavailable") from exc


def _load(store: LearningProjectStore, project_id: str, request: Revision) -> StoredProject:
    state = store.get(project_id)
    if state.project.revision != request.revision or (
        state.project.archived and not isinstance(request, ArchiveProject)
    ):
        raise ProjectConflict
    return state


@router.get("")
def list_projects(archived: bool = False) -> list[ProjectSummary]:
    with _errors():
        return LearningProjectStore().summaries(archived=archived)


@router.get("/{project_id}")
def get_project(project_id: Identifier) -> LearningProject:
    with _errors():
        return LearningProjectStore().get(project_id).project


@router.post("", status_code=201)
async def create_project(body: ProjectRequest) -> LearningProject:
    with _errors():
        state = await plan_project(body)
        await asyncio.to_thread(LearningProjectStore().save, state)
        return state.project


@router.post("/{project_id}/replan")
async def replan_project(project_id: Identifier, body: Replan) -> LearningProject:
    with _errors():
        store = LearningProjectStore()
        state = await asyncio.to_thread(_load, store, project_id, body)
        project = state.project
        if project.completed == len(project.milestones):
            raise ProjectConflict
        request = ProjectRequest(
            prompt=project.prompt, example=project.example, use_progress=body.use_progress
        )
        updated = await plan_project(request, state, body.update or project.update)
        await asyncio.to_thread(store.save, updated, expected_revision=body.revision)
        return updated.project


@router.post("/{project_id}/milestones/{milestone_id}/submit")
async def submit_work(
    project_id: Identifier, milestone_id: Identifier, body: Submission
) -> LearningProject:
    with _errors():
        store = LearningProjectStore()
        state = await asyncio.to_thread(_load, store, project_id, body)
        try:
            attempt = await assess(state, milestone_id, body)
        except ValueError as exc:
            raise HTTPException(422, "Select one of the current choices") from exc
        state.project.attempts.append(attempt)
        await asyncio.to_thread(store.save, state, expected_revision=body.revision)
        return state.project


@router.patch("/{project_id}")
def archive_project(project_id: Identifier, body: ArchiveProject) -> LearningProject:
    with _errors():
        store = LearningProjectStore()
        state = _load(store, project_id, body)
        state.project.archived = body.archived
        return store.save(state, expected_revision=body.revision).project
