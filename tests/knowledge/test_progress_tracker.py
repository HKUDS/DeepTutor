from __future__ import annotations

import asyncio
import json
from threading import get_ident

import pytest

from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.progress_tracker import ProgressStage, ProgressTracker


@pytest.mark.asyncio
async def test_async_update_persists_on_worker_and_notifies_on_loop(tmp_path, monkeypatch):
    tracker = ProgressTracker("kb", tmp_path)
    loop_thread = get_ident()
    save_threads = []
    notifications = []
    save_progress = tracker._save_progress

    def record_persistence(progress):
        save_threads.append(get_ident())
        save_progress(progress)

    def record_notification(progress):
        notifications.append((get_ident(), progress["stage"]))

    monkeypatch.setattr(tracker, "_save_progress", record_persistence)
    tracker.set_callback(record_notification)

    await tracker.update_async(ProgressStage.PROCESSING_DOCUMENTS)
    await asyncio.sleep(0)

    assert len(save_threads) == 1 and save_threads[0] != loop_thread
    assert notifications == [(loop_thread, "processing_documents")]
    assert tracker.progress_file.is_file()


def test_progress_tracker_persists_snapshot_and_config(tmp_path) -> None:
    tracker = ProgressTracker("demo-kb", tmp_path)

    tracker.update(
        ProgressStage.PROCESSING_DOCUMENTS,
        "Embedding batches: 2/8 complete",
        current=2,
        total=8,
    )

    assert tracker.progress_file.exists()

    with open(tracker.progress_file, encoding="utf-8") as f:
        payload = json.load(f)

    assert payload["stage"] == "processing_documents"
    assert payload["progress_percent"] == 25
    assert payload["message"] == "Embedding batches: 2/8 complete"

    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    status = manager.get_kb_status("demo-kb")

    assert status is not None
    assert status["status"] == "processing"
    assert status["progress"]["message"] == "Embedding batches: 2/8 complete"


def test_progress_tracker_get_progress_falls_back_to_config(tmp_path) -> None:
    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    manager.update_kb_status(
        name="demo-kb",
        status="processing",
        progress={
            "stage": "processing_documents",
            "message": "Recovered from kb_config",
            "percent": 60,
            "current": 3,
            "total": 5,
        },
    )

    tracker = ProgressTracker("demo-kb", tmp_path)

    assert tracker.get_progress() == {
        "stage": "processing_documents",
        "message": "Recovered from kb_config",
        "percent": 60,
        "current": 3,
        "total": 5,
    }


def test_progress_tracker_persists_structured_failure_metadata(tmp_path) -> None:
    tracker = ProgressTracker("demo-kb", tmp_path)

    tracker.update(
        ProgressStage.ERROR,
        "GraphRAG model is incompatible",
        error="Choose a chat model that supports structured output.",
        error_code="graphrag_model_incompatible",
        retryable=False,
    )

    with open(tracker.progress_file, encoding="utf-8") as handle:
        payload = json.load(handle)

    assert payload["error_code"] == "graphrag_model_incompatible"
    assert payload["retryable"] is False

    status = KnowledgeBaseManager(base_dir=str(tmp_path)).get_kb_status("demo-kb")
    assert status is not None
    assert status["progress"]["error_code"] == "graphrag_model_incompatible"
    assert status["progress"]["retryable"] is False


def test_update_carries_a_translatable_template(tmp_path) -> None:
    """Progress lines render in the browser, which is where the language is.

    So the payload carries the English template plus its values; ``message``
    stays populated for every consumer that has no i18n of its own, rendered
    from that same template rather than duplicated at the call site.
    """
    from deeptutor.knowledge.progress_tracker import ProgressStage, ProgressTracker

    seen: list[dict] = []
    tracker = ProgressTracker("kb", tmp_path)
    tracker.set_callback(seen.append)

    tracker.update(
        ProgressStage.PROCESSING_DOCUMENTS,
        message_key="Describing images: {{current}}/{{total}}",
        message_params={"current": 3, "total": 7},
        current=3,
        total=7,
    )

    payload = seen[-1]
    assert payload["message_key"] == "Describing images: {{current}}/{{total}}"
    assert payload["message_params"] == {"current": 3, "total": 7}
    assert payload["message"] == "Describing images: 3/7"


def test_update_keeps_an_explicit_message_verbatim(tmp_path) -> None:
    from deeptutor.knowledge.progress_tracker import ProgressStage, ProgressTracker

    seen: list[dict] = []
    tracker = ProgressTracker("kb", tmp_path)
    tracker.set_callback(seen.append)

    tracker.update(ProgressStage.INITIALIZING, "already rendered")

    assert seen[-1]["message"] == "already rendered"
    assert "message_key" not in seen[-1]
