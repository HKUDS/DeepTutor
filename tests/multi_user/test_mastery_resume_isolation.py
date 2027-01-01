"""Resuming a deferred objective only reaches the caller's own user and workspace data."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi import HTTPException
import pytest

from deeptutor.api.routers import mastery_path
from deeptutor.api.routers.auth import _learning_surface_for_path
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.multi_user.paths import user_context
from deeptutor.services.workspace import ContentWorkspaceService
from deeptutor.services.workspace.context import workspace_context


def _user(root: Path, user_id: str) -> CurrentUser:
    return CurrentUser(
        id=user_id,
        username=user_id,
        role="user",
        scope=UserScope(kind="user", user_id=user_id, root=root / "users" / user_id),
    )


def _deferred_path(note: str) -> tuple[LearningStore, float]:
    store = LearningStore()
    point = KnowledgePoint(id="kp1", name="KP1", type=KnowledgeType.CONCEPT, module_id="m1")
    module = LearningModule(id="m1", name="M1", order=0, knowledge_points=[point])
    store.save(LearningProgress(book_id="shared", name="Shared", modules=[module]))
    progress, _ = LearningService(store).defer_objective("shared", "kp1", note=note)
    return store, progress.deferred_objectives["kp1"].created_at


def _resume(deferred_at: float) -> dict:
    body = mastery_path.ResumeObjectiveRequest(deferred_at=deferred_at)
    return asyncio.run(mastery_path.resume_learner_objective("shared", "kp1", body))


def _report() -> dict:
    return asyncio.run(mastery_path.get_objective_report("shared", "kp1"))["objective"]


@pytest.fixture(autouse=True)
def _no_active_lesson(mu_isolated_root, monkeypatch):
    monkeypatch.setattr(mastery_path, "_cancel_active_learning_turn", AsyncMock())


def test_resume_cannot_reach_another_users_path(mu_isolated_root: Path) -> None:
    alice, bob, carol = (_user(mu_isolated_root, f"u_{name}") for name in ("alice", "bob", "carol"))
    with user_context(alice):
        alice_store, alice_deferral = _deferred_path("alice note")
    with user_context(bob):
        bob_store, bob_deferral = _deferred_path("bob note")
        with pytest.raises(HTTPException) as stale:
            _resume(alice_deferral)
        assert stale.value.status_code == 409
        assert _report()["deferred_note"] == "bob note"
        _resume(bob_deferral)
    with user_context(carol):
        with pytest.raises(HTTPException) as missing:
            _resume(alice_deferral)
        assert missing.value.status_code == 404
        assert LearningStore().load("shared") is None

    assert alice_store.db_path != bob_store.db_path
    assert bob_store.load("shared").deferred_objectives == {}
    assert alice_store.load("shared").deferred_objectives["kp1"].note == "alice note"


def test_resume_cannot_reach_another_workspace_of_the_same_user(mu_isolated_root: Path) -> None:
    alice = _user(mu_isolated_root, "u_alice")
    with user_context(alice):
        service = ContentWorkspaceService()
        first, second = (
            service.create_workspace(name)["workspace_id"] for name in ("First", "Second")
        )
        with workspace_context(first):
            first_store, first_deferral = _deferred_path("first note")
        with workspace_context(second):
            with pytest.raises(HTTPException) as missing:
                _resume(first_deferral)
            assert missing.value.status_code == 404
            second_store, second_deferral = _deferred_path("second note")
            _resume(second_deferral)

    assert first_store.db_path != second_store.db_path
    assert second_store.load("shared").deferred_objectives == {}
    assert first_store.load("shared").deferred_objectives["kp1"].note == "first note"


def test_learner_accounts_reach_resume_through_the_chat_permission() -> None:
    path = "/api/mastery-paths/topics/shared/objectives/kp1/resume"
    assert _learning_surface_for_path(path, "POST") == "chat"
