import threading

import pytest

from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.multi_user import paths
from deeptutor.multi_user.context import get_current_user
from deeptutor.services.web_source.repository import SQLiteWebSourceSyncRepository
from deeptutor.services.web_source.scheduler import WebSourceSyncScheduler


@pytest.mark.asyncio
async def test_scheduler_discovers_new_libraries_without_initializing_idle_accounts(
    mu_isolated_root, monkeypatch
):
    idle = paths.USERS_ROOT / "idle"
    idle.mkdir(parents=True)
    empty_library = paths.USERS_ROOT / "learner" / "knowledge_bases"
    empty_library.mkdir(parents=True)
    repo = SQLiteWebSourceSyncRepository(mu_isolated_root / "jobs.sqlite")
    scheduler = WebSourceSyncScheduler(repository=repo)
    repo.reconcile_sources({("learner", "course", "old-source")})
    reads = []
    list_sources = KnowledgeBaseManager.get_all_web_sources
    loop_thread = threading.get_ident()

    def record_read(manager):
        reads.append((get_current_user().id, threading.get_ident()))
        return list_sources(manager)

    monkeypatch.setattr(KnowledgeBaseManager, "get_all_web_sources", record_read)
    await scheduler._synchronize_sources()
    assert reads == []
    assert list(idle.iterdir()) == []
    assert repo.list_jobs("learner", "course") == []

    # The next tick must discover a previously empty account's first source.
    manager = KnowledgeBaseManager(base_dir=str(empty_library))
    (empty_library / "course").mkdir()
    manager.register_knowledge_base("course")
    source = manager.add_web_source("course", "https://example.com/notes")
    await scheduler._synchronize_sources()
    assert [job.source_id for job in repo.list_jobs("learner", "course")] == [source["id"]]
    assert [owner for owner, _thread in reads] == ["learner"]
    assert all(thread != loop_thread for _owner, thread in reads)
    assert list(idle.iterdir()) == []
