"""Exercise the HTTP queue boundary separately from the background worker."""

import asyncio
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("fastapi")
from fastapi import BackgroundTasks, HTTPException

from deeptutor.api.routers import knowledge as api
from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.progress_tracker import ProgressTracker
from deeptutor.knowledge.source_progress import active_source
from deeptutor.services.github_source.client import GitHubClient, TreeEntry
from deeptutor.services.github_source.sync import SyncResult
from deeptutor.services.web_source.crawler import CrawledPage, CrawlResult
from deeptutor.services.web_source.sync import WebSyncResult


@pytest.fixture
def manager(tmp_path, monkeypatch):
    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    (tmp_path / "demo").mkdir()
    manager.register_knowledge_base("demo")
    monkeypatch.setattr(api, "kb_manager", manager)
    return manager


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["github", "web"])
async def test_sync_returns_before_fetch_and_holds_one_lease(manager, monkeypatch, kind):
    entered, release = asyncio.Event(), asyncio.Event()

    async def sync(**kwargs):
        entered.set()
        await release.wait()
        return SyncResult(ok=True, skipped=True) if kind == "github" else WebSyncResult(ok=True)

    manager.add_github_source("demo", "owner/docs")
    manager.add_web_source("demo", "https://example.org/")
    monkeypatch.setattr(f"deeptutor.services.{kind}_source.sync.sync_source", sync)
    queue = BackgroundTasks()
    submit = getattr(api, f"sync_{kind}_sources")
    accepted = await asyncio.wait_for(submit("demo", queue), 2)
    task_id = accepted["task_id"]
    assert task_id.startswith(f"kb_sync_{kind}_")
    assert not entered.is_set()
    assert manager.get_kb_status("demo")["progress"]["task_id"] == task_id
    task = asyncio.create_task(queue())
    try:
        await asyncio.wait_for(entered.wait(), 2)
        for other in (api.sync_github_sources, api.sync_web_sources, api.reindex_knowledge_base):
            with pytest.raises(HTTPException) as caught:
                await other("demo", BackgroundTasks())
            assert caught.value.status_code == 409
    finally:
        release.set()
        await task
    snapshot = ProgressTracker("demo", manager.base_dir).get_progress()
    assert snapshot["stage"] == "completed"
    assert snapshot["task_id"] == task_id
    assert snapshot["results"][0]["ok"]
    assert manager.get_kb_status("demo")["status"] == "ready"
    assert api.TaskIDManager.get_instance().get_task_metadata(task_id)["status"] == "completed"
    events = [item async for item in api.get_task_stream_manager().stream(task_id)]
    assert "complete" in events[-1]


@pytest.mark.asyncio
async def test_github_partial_failure_continues_and_aggregates_index_progress(manager, monkeypatch):
    manager.add_github_source("demo", "owner/bad")
    manager.add_github_source("demo", "owner/docs")
    disabled = manager.add_github_source("demo", "owner/off")
    manager.update_github_source_state("demo", disabled["id"], enabled=False)
    monkeypatch.setattr(
        GitHubClient,
        "get_latest_commit_sha",
        AsyncMock(side_effect=[RuntimeError("token=secret"), "head"]),
    )
    monkeypatch.setattr(
        GitHubClient,
        "get_tree",
        AsyncMock(return_value=[TreeEntry("a.md", "1", "blob"), TreeEntry("b.md", "2", "blob")]),
    )
    monkeypatch.setattr(GitHubClient, "download_file", AsyncMock(side_effect=[b"# A", b"# B"]))
    progress = []
    original = ProgressTracker._notify

    def record(self, event):
        progress.append(event)
        original(self, event)

    monkeypatch.setattr(ProgressTracker, "_notify", record)

    async def index(self, kb_name, paths, **kwargs):
        kwargs["progress_callback"](1, 2)
        kwargs["indexed_file_callback"](paths)
        return True

    monkeypatch.setattr("deeptutor.services.rag.service.RAGService.add_documents", index)
    queue = BackgroundTasks()
    accepted = await api.sync_github_sources("demo", queue)
    await queue()
    assert accepted["source_count"] == 2
    terminal = progress[-1]
    assert "secret" not in str(terminal)
    assert [r["ok"] for r in terminal["results"]] == [False, True], terminal
    assert terminal["results"][1]["files_added"] == 2
    assert terminal["message_params"] == {"succeeded": 1, "failed": 1}
    assert all(event["task_id"] == accepted["task_id"] for event in progress)
    assert any("Downloaded" in event["message"] for event in progress)
    assert any("Indexing 1/2" in event["message"] for event in progress)
    assert all(event["stage"] not in {"completed", "error"} for event in progress[:-1])
    percentages = [event["progress_percent"] for event in progress]
    assert percentages == sorted(percentages)
    assert percentages[-1] == 100
    assert active_source.get() is None


@pytest.mark.asyncio
async def test_web_no_sources_failure_and_retry(manager, monkeypatch):
    queue = BackgroundTasks()
    assert (await api.sync_web_sources("demo", queue))["task_id"] is None
    assert not queue.tasks
    manager.add_web_source("demo", "https://example.org/docs/", max_pages=7)
    crawl = AsyncMock(
        side_effect=[
            RuntimeError("offline"),
            CrawlResult(pages=[CrawledPage("https://example.org/docs/", "Docs", "# Docs", "hash")]),
        ]
    )
    monkeypatch.setattr("deeptutor.services.web_source.crawler.crawl_docs_site", crawl)
    monkeypatch.setattr(
        "deeptutor.knowledge.add_documents.add_documents", AsyncMock(return_value=1)
    )
    monkeypatch.setattr(
        "deeptutor.services.web_source.scheduler.get_web_source_sync_scheduler", lambda: None
    )
    first = await api.sync_web_sources("demo", queue)
    await queue()
    tracker = ProgressTracker("demo", manager.base_dir)
    assert tracker.get_progress()["stage"] == "error"
    retry = BackgroundTasks()
    second = await api.sync_web_sources("demo", retry)
    await retry()
    assert first["task_id"] != second["task_id"]
    assert crawl.await_args.kwargs["max_pages"] == 7
    last = tracker.get_progress()
    assert last["stage"] == "completed", last
    assert last["results"][0]["page_count"] == 1


@pytest.mark.asyncio
async def test_response_body_precedes_sync_and_cancellation_releases_owner(manager, monkeypatch):
    import json

    from fastapi import FastAPI

    from deeptutor.multi_user.context import get_current_user_or_none
    from deeptutor.services.web_source.ownership import SyncOwnership

    manager.add_web_source("demo", "https://example.org/docs/")
    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    frames = []
    started = asyncio.Event()

    async def send(frame):
        frames.append(frame)

    async def receive():
        return {"type": "http.request", "body": b""}

    async def stall(**kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("deeptutor.services.web_source.sync.sync_source", stall)
    owner = get_current_user_or_none()
    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "http",
        "path": "/api/knowledge-bases/demo/sync-web",
        "query_string": b"",
        "headers": [],
    }
    request = asyncio.create_task(app(scope, receive, send))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        assert frames[0]["status"] == 200
        assert frames[-1]["type"] == "http.response.body"
        assert not frames[-1].get("more_body")
        body = json.loads(frames[-1]["body"])
        assert body["task_id"].startswith("kb_sync_web_")
        assert body["source_count"] == 1
    finally:
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
    assert get_current_user_or_none() == owner
    async with SyncOwnership(manager.base_dir / "demo"):
        snapshot = ProgressTracker("demo", manager.base_dir).get_progress()
        assert snapshot["stage"] == "error"
        assert snapshot["task_id"] == body["task_id"]


def test_prepared_child_publication_does_not_complete_source_task(manager):
    from deeptutor.knowledge.progress_tracker import ProgressStage

    tracker = ProgressTracker("demo", manager.base_dir)
    tracker.task_id = "kb_sync_github_test"
    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "Downloading", current=45, total=100)
    parent = tracker.get_progress()
    tracker.update(
        ProgressStage.COMPLETED,
        "Indexed",
        current=1,
        total=1,
        indexed_count=1,
        index_changed=True,
        index_action="upload",
        publication_version="candidate",
        parent_progress=parent,
    )
    tracker.verify_terminal(
        current=1, total=1, indexed_count=1, index_action="upload", publication_version="candidate"
    )
    assert tracker.get_progress() == parent
    assert manager.get_kb_status("demo")["status"] == "processing"
