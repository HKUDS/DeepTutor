"""Extra knowledge bases attached for a mastery turn are still seeded.

The objective-bound lesson packet owns the topic's own selected sources, so
the mastery loop skips the generic whole-library seed when that scope exists.
A knowledge base the learner explicitly attaches in the composer for the turn
is outside that scope — it must not be silently dropped from retrieval.
"""

from __future__ import annotations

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


def _create_pdf_topic() -> None:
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
            book_id=PATH_ID,
            modules=[LearningModule(id="m1", name="Module", order=0, knowledge_points=[objective])],
        )
    )
    store.put_topic(
        TopicMetadata(path_id=PATH_ID, goal="Understand regression"),
        [
            TopicSource(
                id="src-kb",
                kind=TopicSourceKind.KNOWLEDGE_BASE,
                source_id=TOPIC_KB,
                label="Handbook",
            )
        ],
    )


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
        pipeline._seed_search_one_kb = fake_seed
        block = await pipeline._retrieve_kb_seed_block(context, None)
    finally:
        reset_scoped_llm_config(token)

    assert seeded == [EXTRA_KB]
    assert f"## {EXTRA_KB}" in block
    assert f"## {TOPIC_KB}" not in block
