from __future__ import annotations

import json

import pytest

from deeptutor.knowledge import progress_tracker as progress_tracker_module
from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.progress_tracker import ProgressStage, ProgressTracker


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


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _count_persistence_calls(monkeypatch):
    kb_calls: list[dict] = []
    file_writes: list[dict] = []

    orig_update_kb_status = KnowledgeBaseManager.update_kb_status
    orig_atomic_write_json = progress_tracker_module.atomic_write_json

    def wrapped_update_kb_status(self, name: str, status: str, progress: dict | None = None):
        kb_calls.append({"name": name, "status": status, "progress": progress})
        return orig_update_kb_status(self, name=name, status=status, progress=progress)

    def wrapped_atomic_write_json(path, payload):
        file_writes.append({"path": path, "payload": dict(payload)})
        return orig_atomic_write_json(path, payload)

    monkeypatch.setattr(KnowledgeBaseManager, "update_kb_status", wrapped_update_kb_status)
    monkeypatch.setattr(progress_tracker_module, "atomic_write_json", wrapped_atomic_write_json)
    return kb_calls, file_writes


def test_rapid_non_terminal_updates_throttle_disk_writes_but_keep_live_signals(
    tmp_path, monkeypatch
) -> None:
    clock = _FakeClock()
    kb_calls, file_writes = _count_persistence_calls(monkeypatch)
    emitted: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "deeptutor.knowledge.progress_events.emit_task_progress",
        lambda task_id, payload: emitted.append((task_id, payload)),
    )

    seen: list[dict] = []
    tracker = ProgressTracker("demo-kb", tmp_path, persist_interval=0.5, clock=clock)
    tracker.task_id = "task-1"
    tracker.set_callback(seen.append)

    for current in range(1, 6):
        tracker.update(
            ProgressStage.PROCESSING_FILE,
            f"Indexing file {current}",
            current=current,
            total=10,
        )
        clock.advance(0.05)

    # Only the first write hit disk; the subsequent 4 updates stayed inside 0.5s.
    assert len(kb_calls) == 1
    assert len(file_writes) == 1
    assert file_writes[0]["payload"]["current"] == 1

    # Callbacks, task stream events, and same-instance get_progress stay live.
    assert [event["current"] for event in seen] == [1, 2, 3, 4, 5]
    assert [event["current"] for _, event in emitted] == [1, 2, 3, 4, 5]
    latest = tracker.get_progress()
    assert latest is not None
    assert latest["current"] == 5

    # Advancing past the throttle interval allows the next update to persist.
    clock.advance(0.5)
    tracker.update(
        ProgressStage.PROCESSING_FILE,
        "Indexing file 6",
        current=6,
        total=10,
    )
    assert len(kb_calls) == 2
    assert len(file_writes) == 2
    assert file_writes[-1]["payload"]["current"] == 6


def test_must_persist_whitelist_bypasses_throttle(tmp_path, monkeypatch) -> None:
    clock = _FakeClock()
    kb_calls, file_writes = _count_persistence_calls(monkeypatch)
    tracker = ProgressTracker("demo-kb", tmp_path, persist_interval=10.0, clock=clock)
    tracker.task_id = "task-1"

    # 1. First write always persists.
    tracker.update(ProgressStage.INITIALIZING, "init", current=0, total=10)
    # 2. Stage transition always persists.
    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "docs 1", current=1, total=10)
    # Throttled mid-stage update (should not persist).
    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "docs 2", current=2, total=10)
    # 3. 100% completion (current == total with total > 0) always persists.
    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "docs 10", current=10, total=10)
    # 4. task_id change always persists.
    tracker.task_id = "task-2"
    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "new task", current=1, total=10)
    # 5. results metadata always persists.
    tracker.update(
        ProgressStage.PROCESSING_DOCUMENTS,
        "partial results",
        current=2,
        total=10,
        results=[{"ok": True}],
    )
    # 6. parent_progress metadata always persists.
    tracker.update(
        ProgressStage.PROCESSING_DOCUMENTS,
        "parent carry",
        current=3,
        total=10,
        parent_progress={"stage": "processing_documents", "current": 3, "total": 10},
    )
    # 7. publication_version metadata always persists.
    tracker.update(
        ProgressStage.PROCESSING_DOCUMENTS,
        "prepared",
        current=4,
        total=10,
        publication_version="version-2",
    )
    # 8. error_code / retryable metadata always persists.
    tracker.update(
        ProgressStage.PROCESSING_DOCUMENTS,
        "structured warning",
        current=5,
        total=10,
        error_code="transient",
        retryable=True,
    )
    # 9. ERROR / error always persists.
    tracker.update(ProgressStage.ERROR, "failed", error="boom")
    # 10. COMPLETED always persists.
    tracker.update(
        ProgressStage.COMPLETED,
        "done",
        current=10,
        total=10,
        indexed_count=10,
        index_changed=True,
        index_action="upload",
    )

    assert len(kb_calls) == 10
    assert len(file_writes) == 10
    tracker.verify_terminal(current=10, total=10, indexed_count=10, index_action="upload")


def test_unknown_total_zero_of_zero_does_not_bypass_throttle(tmp_path, monkeypatch) -> None:
    clock = _FakeClock()
    kb_calls, file_writes = _count_persistence_calls(monkeypatch)
    tracker = ProgressTracker("demo-kb", tmp_path, persist_interval=1.0, clock=clock)

    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "step 1", current=0, total=0)
    clock.advance(0.1)
    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "step 2", current=0, total=0)

    assert len(kb_calls) == 1
    assert len(file_writes) == 1


def test_persist_interval_zero_disables_throttling(tmp_path, monkeypatch) -> None:
    clock = _FakeClock()
    kb_calls, file_writes = _count_persistence_calls(monkeypatch)
    tracker = ProgressTracker("demo-kb", tmp_path, persist_interval=0.0, clock=clock)

    for current in range(1, 5):
        tracker.update(ProgressStage.PROCESSING_FILE, f"file {current}", current=current, total=10)

    assert len(kb_calls) == 4
    assert len(file_writes) == 4


@pytest.mark.parametrize("failing_sink", ["progress_file", "kb_status"])
def test_forced_persist_failure_inside_window_retries_on_next_normal_update(
    tmp_path, monkeypatch, failing_sink: str
) -> None:
    clock = _FakeClock()
    tracker = ProgressTracker("demo-kb", tmp_path, persist_interval=1.0, clock=clock)
    tracker.task_id = "task-1"

    # Initial write succeeds and opens the 1.0s throttle window.
    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "step 1", current=1, total=10)
    clock.advance(0.1)

    should_fail = True
    orig_update_kb_status = KnowledgeBaseManager.update_kb_status
    orig_atomic_write_json = progress_tracker_module.atomic_write_json
    write_attempts = 0

    if failing_sink == "progress_file":

        def flaky_write(path, payload):
            nonlocal write_attempts
            write_attempts += 1
            if should_fail:
                raise OSError("disk full")
            return orig_atomic_write_json(path, payload)

        monkeypatch.setattr(progress_tracker_module, "atomic_write_json", flaky_write)
    else:

        def flaky_status(self, name: str, status: str, progress: dict | None = None):
            nonlocal write_attempts
            write_attempts += 1
            if should_fail:
                raise OSError("catalog locked")
            return orig_update_kb_status(self, name=name, status=status, progress=progress)

        monkeypatch.setattr(KnowledgeBaseManager, "update_kb_status", flaky_status)

    # Forced persist (100%) inside the throttle window fails.
    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "forced 100%", current=10, total=10)
    assert write_attempts == 1
    if failing_sink == "progress_file":
        # Failure must not be masked by an in-memory unflushed snapshot.
        assert tracker.get_progress()["current"] == 1

    # Still well inside the original 1.0s window: next normal update must retry.
    should_fail = False
    clock.advance(0.05)
    tracker.update(ProgressStage.PROCESSING_DOCUMENTS, "retry normal", current=2, total=10)
    assert write_attempts == 2

    with open(tracker.progress_file, encoding="utf-8") as handle:
        persisted = json.load(handle)
    assert persisted["current"] == 2
    assert persisted["message"] == "retry normal"
    status = KnowledgeBaseManager(base_dir=str(tmp_path)).get_kb_status("demo-kb")
    assert status is not None
    assert status["progress"]["current"] == 2


def test_external_write_and_clear_invalidate_unflushed_snapshot(tmp_path) -> None:
    clock = _FakeClock()
    tracker = ProgressTracker("demo-kb", tmp_path, persist_interval=5.0, clock=clock)
    tracker.task_id = "task-1"

    tracker.update(ProgressStage.PROCESSING_FILE, "file 1", current=1, total=10)
    tracker.update(ProgressStage.PROCESSING_FILE, "file 2", current=2, total=10)
    assert tracker.get_progress()["current"] == 2

    # Another tracker instance writes newer state to disk.
    other = ProgressTracker("demo-kb", tmp_path, persist_interval=0.0, clock=clock)
    other.task_id = "task-2"
    other.update(ProgressStage.PROCESSING_FILE, "external", current=7, total=10)

    snapshot = tracker.get_progress()
    assert snapshot is not None
    assert snapshot["task_id"] == "task-2"
    assert snapshot["current"] == 7

    # clear() wipes disk snapshot and resets throttle state so next update persists.
    tracker.clear()
    assert not tracker.progress_file.exists()
    tracker.update(ProgressStage.PROCESSING_FILE, "after clear", current=3, total=10)
    assert tracker.progress_file.exists()
    with open(tracker.progress_file, encoding="utf-8") as handle:
        assert json.load(handle)["current"] == 3
