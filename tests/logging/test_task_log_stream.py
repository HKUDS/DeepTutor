import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

from deeptutor.api.utils.task_log_stream import (
    KnowledgeTaskStreamManager,
    capture_task_logs,
    get_task_stream_manager,
)
from deeptutor.logging import PROCESS_LOG_PRIVATE_ATTR


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", ["complete", "failed"])
@pytest.mark.parametrize("evicted", [False, True])
async def test_reconnecting_to_finished_task_closes_after_late_worker_logs(
    monkeypatch, terminal, evicted
):
    from fastapi import FastAPI
    import httpx

    from deeptutor.api.routers import knowledge
    from deeptutor.api.utils import task_log_stream

    manager = KnowledgeTaskStreamManager()
    # Both completions can share a timer tick. Task IDs sort in reverse
    # completion order here, so a lexical tie-break would evict the wrong one.
    monkeypatch.setattr(
        task_log_stream, "time", SimpleNamespace(monotonic=lambda: 1.0, time=lambda: 1.0)
    )
    monkeypatch.setattr(knowledge, "get_task_stream_manager", lambda: manager)
    monkeypatch.setattr(manager, "_schedule_memory_reclaim", lambda: None)
    manager._MAX_RETAINED_TASKS = 1
    manager.emit_log("upload", "Starting parser.")
    manager.emit("upload", terminal, {"detail": "Parser finished.", "task_id": "upload"})
    if evicted:
        manager.emit_complete("other-upload")
        assert "upload" in manager._terminal_tombstones

    # Background parser threads can still be unwinding when the task reports
    # its outcome. The reader reconnects after a late cleanup diagnostic.
    await asyncio.to_thread(manager.emit_log, "upload", "Closing parser worker.")
    app = FastAPI()
    app.add_api_route("/knowledge-bases/tasks/{task_id}/stream", knowledge.stream_task_logs)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await asyncio.wait_for(client.get("/knowledge-bases/tasks/upload/stream"), 1)

    assert response.status_code == 200
    assert response.text.count(f"event: {terminal}\n") == 1
    assert "Closing parser worker." not in response.text
    assert response.text.rstrip().endswith('"task_id": "upload"}')


@pytest.mark.asyncio
async def test_knowledge_task_stream_emits_process_log_sse_event():
    manager = KnowledgeTaskStreamManager()
    manager.ensure_task("task-1")
    manager.emit_log("task-1", "Indexing started")

    stream = manager.stream("task-1")
    try:
        chunk = await anext(stream)
    finally:
        await stream.aclose()

    lines = chunk.splitlines()
    header, data_line = lines[:2]
    assert header == "event: process_log"
    payload = json.loads(data_line.removeprefix("data: "))
    assert payload["type"] == "process_log"
    assert payload["message"] == "Indexing started"
    assert payload["context"]["task_id"] == "task-1"


@pytest.mark.asyncio
async def test_knowledge_task_stream_keeps_idle_sse_connection_alive():
    manager = KnowledgeTaskStreamManager()
    manager._HEARTBEAT_SECONDS = 0.01
    manager.ensure_task("task-idle")

    stream = manager.stream("task-idle")
    try:
        heartbeat = await asyncio.wait_for(anext(stream), timeout=0.2)
        assert heartbeat == ": keep-alive\n\n"

        manager.emit_log("task-idle", "Indexing resumed")
        # Deliver the thread-safe callback before starting the next heartbeat.
        await asyncio.sleep(0)
        event = await asyncio.wait_for(anext(stream), timeout=0.2)
        assert "event: process_log" in event
        assert "Indexing resumed" in event
    finally:
        await stream.aclose()


def test_knowledge_task_stream_emits_structured_failure_metadata():
    manager = KnowledgeTaskStreamManager()
    manager.ensure_task("task-failed")

    manager.emit_failed(
        "task-failed",
        "Choose a compatible chat model.",
        details="internal traceback",
        error_code="graphrag_model_incompatible",
        retryable=False,
    )

    event = list(manager._buffers["task-failed"])[-1]
    assert event["event"] == "failed"
    assert event["payload"]["detail"] == "Choose a compatible chat model."
    assert event["payload"]["details"] == "internal traceback"
    assert event["payload"]["error_code"] == "graphrag_model_incompatible"
    assert event["payload"]["retryable"] is False


def test_capture_task_logs_forwards_lightrag_non_propagating_logger():
    original_instance = KnowledgeTaskStreamManager._instance
    lightrag_logger = logging.getLogger("lightrag")
    original_handlers = list(lightrag_logger.handlers)
    original_propagate = lightrag_logger.propagate
    original_level = lightrag_logger.level
    try:
        KnowledgeTaskStreamManager._instance = KnowledgeTaskStreamManager()
        lightrag_logger.handlers = []
        lightrag_logger.propagate = False
        lightrag_logger.setLevel(logging.INFO)

        with capture_task_logs("task-native"):
            lightrag_logger.info("Chunk 1 of 1 extracted 14 Ent + 13 Rel")

        manager = get_task_stream_manager()
        events = list(manager._buffers["task-native"])
    finally:
        KnowledgeTaskStreamManager._instance = original_instance
        lightrag_logger.handlers = original_handlers
        lightrag_logger.propagate = original_propagate
        lightrag_logger.setLevel(original_level)

    assert any(
        event["event"] == "process_log"
        and event["payload"]["logger"] == "lightrag"
        and event["payload"]["message"] == "Chunk 1 of 1 extracted 14 Ent + 13 Rel"
        and event["payload"]["context"]["task_id"] == "task-native"
        for event in events
    )


def test_capture_task_logs_forwards_graphrag_propagating_logger_once():
    original_instance = KnowledgeTaskStreamManager._instance
    graphrag_logger = logging.getLogger("graphrag.api.query")
    original_handlers = list(graphrag_logger.handlers)
    original_propagate = graphrag_logger.propagate
    original_level = graphrag_logger.level
    try:
        KnowledgeTaskStreamManager._instance = KnowledgeTaskStreamManager()
        graphrag_logger.handlers = []
        graphrag_logger.propagate = True
        graphrag_logger.setLevel(logging.INFO)

        with capture_task_logs("task-graphrag"):
            graphrag_logger.info("GraphRAG local search selected 3 text units")

        manager = get_task_stream_manager()
        events = list(manager._buffers["task-graphrag"])
    finally:
        KnowledgeTaskStreamManager._instance = original_instance
        graphrag_logger.handlers = original_handlers
        graphrag_logger.propagate = original_propagate
        graphrag_logger.setLevel(original_level)

    matches = [
        event
        for event in events
        if event["event"] == "process_log"
        and event["payload"]["logger"] == "graphrag.api.query"
        and event["payload"]["message"] == "GraphRAG local search selected 3 text units"
        and event["payload"]["context"]["task_id"] == "task-graphrag"
    ]
    assert len(matches) == 1


def test_capture_task_logs_excludes_private_non_propagating_library_diagnostics():
    original_instance = KnowledgeTaskStreamManager._instance
    graphrag_logger = logging.getLogger("graphrag")
    original_handlers = list(graphrag_logger.handlers)
    original_propagate = graphrag_logger.propagate
    original_level = graphrag_logger.level
    try:
        KnowledgeTaskStreamManager._instance = KnowledgeTaskStreamManager()
        graphrag_logger.handlers = []
        graphrag_logger.propagate = False
        graphrag_logger.setLevel(logging.INFO)

        with capture_task_logs("task-private"):
            graphrag_logger.error(
                "Stack trace contains sk-secret-must-not-leak",
                extra={PROCESS_LOG_PRIVATE_ATTR: True},
            )

        manager = get_task_stream_manager()
        events = list(manager._buffers["task-private"])
    finally:
        KnowledgeTaskStreamManager._instance = original_instance
        graphrag_logger.handlers = original_handlers
        graphrag_logger.propagate = original_propagate
        graphrag_logger.setLevel(original_level)

    assert events == []


def test_capture_task_logs_keeps_user_stages_and_drops_runtime_noise():
    original_instance = KnowledgeTaskStreamManager._instance
    loggers = {
        name: logging.getLogger(name)
        for name in (
            "root",
            "asyncio",
            "deeptutor.knowledge.progress_tracker",
            "deeptutor.services.rag.pipelines.pageindex.pipeline",
        )
    }
    original_levels = {name: logger.level for name, logger in loggers.items()}
    try:
        KnowledgeTaskStreamManager._instance = KnowledgeTaskStreamManager()
        for logger in loggers.values():
            logger.setLevel(logging.INFO)
        with capture_task_logs("task-curated"):
            loggers["root"].error("Request timed out")
            loggers["asyncio"].error("Event loop is closed")
            loggers["deeptutor.knowledge.progress_tracker"].info("duplicate progress")
            loggers["deeptutor.services.rag.pipelines.pageindex.pipeline"].info(
                "PageIndex: submitting manual.pdf"
            )
        events = list(get_task_stream_manager()._buffers["task-curated"])
    finally:
        KnowledgeTaskStreamManager._instance = original_instance
        for name, logger in loggers.items():
            logger.setLevel(original_levels[name])

    messages = [event["payload"]["message"] for event in events]
    assert messages == ["PageIndex: submitting manual.pdf"]


def test_completed_task_buffers_are_bounded_and_restore_terminal_event():
    manager = KnowledgeTaskStreamManager()
    manager._MAX_RETAINED_TASKS = 3

    for index in range(8):
        task_id = f"task-{index}"
        manager.ensure_task(task_id)
        manager.emit_log(task_id, "x" * 100)
        manager.emit_complete(task_id)

    assert manager.retained_task_count() == 3
    assert len(manager._terminal_tombstones) == 5

    manager.ensure_task("task-0")
    restored = list(manager._buffers["task-0"])
    assert restored[-1]["event"] == "complete"


def test_task_buffer_has_approximate_byte_ceiling():
    manager = KnowledgeTaskStreamManager()
    manager._MAX_BYTES_PER_TASK = 2_000
    manager.ensure_task("large-task")

    for _ in range(20):
        manager.emit_log("large-task", "x" * 500)

    assert manager._buffer_bytes["large-task"] <= manager._MAX_BYTES_PER_TASK
    assert len(manager._buffers["large-task"]) < 20


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", ["complete", "failed"])
@pytest.mark.parametrize("log_count", [3, 200, 205])
async def test_subscribed_streams_finish_after_a_log_burst(terminal, log_count, monkeypatch):
    manager = KnowledgeTaskStreamManager()
    monkeypatch.setattr(manager, "_schedule_memory_reclaim", lambda: None)
    manager.emit("task-burst", "started", {})
    streams = [manager.stream("task-burst"), manager.stream("task-burst")]

    async def collect(stream):
        return [chunk async for chunk in stream]

    try:
        for stream in streams:
            assert (await anext(stream)).startswith("event: started\n")
        for index in range(log_count):
            manager.emit("task-burst", "process_log", {"index": index})
        if terminal == "complete":
            manager.emit_complete("task-burst", "Finished")
        else:
            manager.emit_failed("task-burst", "Finished")
        # Deliver the scheduled callbacks before either subscriber drains its queue.
        await asyncio.sleep(0)

        for stream in streams:
            chunks = await asyncio.wait_for(collect(stream), timeout=1)
            assert chunks[-1].startswith(f"event: {terminal}\n")
            payloads = [
                json.loads(chunk.splitlines()[1].removeprefix("data: ")) for chunk in chunks
            ]
            assert payloads[-1] == {"detail": "Finished", "task_id": "task-burst"}
            # A full subscriber sacrifices only its oldest log to fit the terminal.
            indices = list(range(1, 200)) if log_count >= 200 else list(range(log_count))
            assert [payload["index"] for payload in payloads[:-1]] == indices
    finally:
        for stream in streams:
            await stream.aclose()
