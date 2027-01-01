"""Extra knowledge bases attached for a mastery turn are still seeded.

The objective-bound lesson packet owns the topic's own selected sources, so
the mastery loop skips the generic whole-library seed when that scope exists.
A knowledge base the learner explicitly attaches in the composer for the turn
is outside that scope — it must not be silently dropped from retrieval.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from deeptutor.capabilities.mastery.pipeline import MasteryLoopPipeline
from deeptutor.core.context import UnifiedContext
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
    TopicMetadata,
    TopicSource,
    TopicSourceKind,
)
from deeptutor.learning.storage import LearningStore
from deeptutor.multi_user.knowledge_access import current_kb_manager
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.multi_user.paths import get_account_path_service, user_context
from deeptutor.services.llm.config import (
    LLMConfig,
    reset_scoped_llm_config,
    set_scoped_llm_config,
)
from deeptutor.services.workspace import ContentWorkspaceService
from deeptutor.services.workspace.context import workspace_context
from deeptutor.services.workspace.knowledge import _move_aliases_path, qualified_kb_id

TOPIC_KB = "handbook"
EXTRA_KB = "lecture-notes"
PATH_ID = "extra_kb_101"


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    user = CurrentUser("extra-kb", "extra-kb", "admin", UserScope("admin", "extra-kb", tmp_path))
    with user_context(user):
        get_account_path_service().ensure_all_directories()
        yield


def _register_kb(name: str, filename: str) -> None:
    manager = current_kb_manager()
    folder = manager.base_dir / name
    (folder / "raw").mkdir(parents=True)
    (folder / "raw" / filename).write_text("Source text", encoding="utf-8")
    manager.config = manager._load_config()
    manager.config.setdefault("knowledge_bases", {})[name] = {"path": name, "status": "ready"}
    manager._save_config()


def _create_pdf_topic(
    *,
    path_id: str = PATH_ID,
    sources: list[TopicSource] | None = None,
) -> None:
    _register_kb(TOPIC_KB, "lesson.pdf")
    _register_kb(EXTRA_KB, "notes.md")
    store = LearningStore()
    objective = KnowledgePoint(
        id="kp1",
        name="Regression",
        type=KnowledgeType.PROCEDURE,
        module_id="m1",
        topic_source_ids=["src-kb"],
    )
    store.save(
        LearningProgress(
            book_id=path_id,
            modules=[LearningModule(id="m1", name="Module", order=0, knowledge_points=[objective])],
        )
    )
    store.put_topic(
        TopicMetadata(path_id=path_id, goal="Understand regression"),
        sources
        if sources is not None
        else [
            TopicSource(
                id="src-kb",
                kind=TopicSourceKind.KNOWLEDGE_BASE,
                source_id=TOPIC_KB,
                label="Handbook",
            )
        ],
    )


async def _seeded_kbs(context: UnifiedContext) -> list[str]:
    seeded: list[str] = []

    async def fake_seed(kb_name, query, stream):
        seeded.append(kb_name)
        return f"content from {kb_name}", []

    token = set_scoped_llm_config(LLMConfig(model="test-model", api_key="sk-test"))
    try:
        pipeline = MasteryLoopPipeline()
        with patch.object(pipeline, "_seed_search_one_kb", fake_seed):
            await pipeline._retrieve_kb_seed_block(context, None)
    finally:
        reset_scoped_llm_config(token)
    return seeded


@pytest.mark.asyncio
async def test_mastery_seeds_only_the_extra_kb_outside_the_topic_scope(account):
    _create_pdf_topic()
    seeded: list[str] = []

    async def fake_seed(kb_name, query, stream):
        seeded.append(kb_name)
        return f"content from {kb_name}", []

    context = UnifiedContext(
        metadata={"mastery_path_id": PATH_ID},
        user_message="Explain the new objective",
        knowledge_bases=[TOPIC_KB, EXTRA_KB],
    )
    token = set_scoped_llm_config(LLMConfig(model="test-model", api_key="sk-test"))
    try:
        pipeline = MasteryLoopPipeline()
        with patch.object(pipeline, "_seed_search_one_kb", fake_seed):
            block = await pipeline._retrieve_kb_seed_block(context, None)
    finally:
        reset_scoped_llm_config(token)

    assert seeded == [EXTRA_KB]
    assert f"## {EXTRA_KB}" in block
    assert f"## {TOPIC_KB}" not in block


@pytest.mark.asyncio
async def test_same_name_kb_in_another_store_is_still_seeded(account):
    row = ContentWorkspaceService().create_workspace("Lab")
    wid = str(row["workspace_id"])
    with workspace_context(wid):
        _create_pdf_topic(
            sources=[
                TopicSource(
                    id="src-kb",
                    kind=TopicSourceKind.KNOWLEDGE_BASE,
                    source_id=qualified_kb_id(TOPIC_KB, wid),
                    label="Handbook",
                    metadata={"content_workspace_id": wid},
                )
            ]
        )
        seeded = await _seeded_kbs(
            UnifiedContext(
                metadata={"mastery_path_id": PATH_ID},
                user_message="Explain the new objective",
                knowledge_bases=[
                    qualified_kb_id(TOPIC_KB, wid),
                    qualified_kb_id(EXTRA_KB, wid),
                    qualified_kb_id(TOPIC_KB),
                ],
            )
        )

    assert seeded == [qualified_kb_id(EXTRA_KB, wid), qualified_kb_id(TOPIC_KB)]


@pytest.mark.asyncio
async def test_bare_topic_source_matches_its_recorded_workspace(account):
    row = ContentWorkspaceService().create_workspace("Lab")
    wid = str(row["workspace_id"])
    _create_pdf_topic(
        sources=[
            TopicSource(
                id="src-kb",
                kind=TopicSourceKind.KNOWLEDGE_BASE,
                source_id=TOPIC_KB,
                label="Handbook",
                metadata={"content_workspace_id": wid},
            )
        ]
    )
    seeded = await _seeded_kbs(
        UnifiedContext(
            metadata={"mastery_path_id": PATH_ID},
            user_message="Explain the new objective",
            knowledge_bases=[
                qualified_kb_id(TOPIC_KB, wid),
                qualified_kb_id(TOPIC_KB),
                qualified_kb_id(EXTRA_KB),
            ],
        )
    )

    assert seeded == [qualified_kb_id(TOPIC_KB), qualified_kb_id(EXTRA_KB)]


@pytest.mark.asyncio
async def test_bare_topic_source_follows_its_move_alias(account):
    row = ContentWorkspaceService().create_workspace("Lab")
    wid = str(row["workspace_id"])
    _create_pdf_topic(
        sources=[
            TopicSource(
                id="src-kb",
                kind=TopicSourceKind.KNOWLEDGE_BASE,
                source_id=TOPIC_KB,
                label="Handbook",
                metadata={"content_workspace_id": wid},
            )
        ]
    )
    aliases_path = _move_aliases_path()
    aliases_path.parent.mkdir(parents=True, exist_ok=True)
    aliases_path.write_text(
        json.dumps({qualified_kb_id(TOPIC_KB, wid): qualified_kb_id(TOPIC_KB)}),
        encoding="utf-8",
    )
    seeded = await _seeded_kbs(
        UnifiedContext(
            metadata={"mastery_path_id": PATH_ID},
            user_message="Explain the new objective",
            knowledge_bases=[
                qualified_kb_id(TOPIC_KB),
                qualified_kb_id(EXTRA_KB),
            ],
        )
    )

    assert seeded == [qualified_kb_id(EXTRA_KB)]


def test_bare_legacy_name_matches_its_admin_assigned_base(account, monkeypatch):
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access._assigned_admin_names",
        lambda: {"assigned-notes"},
    )
    _create_pdf_topic(
        sources=[
            TopicSource(
                id="src-kb",
                kind=TopicSourceKind.KNOWLEDGE_BASE,
                source_id="assigned-notes",
                label="Assigned notes",
                metadata={"content_workspace_id": ""},
            )
        ]
    )
    topic = LearningStore().get_topic(PATH_ID)
    context = UnifiedContext(
        metadata={"mastery_path_id": PATH_ID},
        user_message="Explain the new objective",
        knowledge_bases=["admin:kb:assigned-notes", "account:kb:assigned-notes"],
    )

    token = set_scoped_llm_config(LLMConfig(model="test-model", api_key="sk-test"))
    try:
        extra = MasteryLoopPipeline()._extra_kb_refs(context, topic)
    finally:
        reset_scoped_llm_config(token)

    assert extra == ["account:kb:assigned-notes"]
