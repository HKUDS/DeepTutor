"""End-to-end integration test for TurnExecutor post-DONE math verification scheduling."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from deeptutor.app.container import RuntimeRegistry
from deeptutor.app.service import TurnApplicationService
from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.runtime.coordination import MemoryCoordinator
from deeptutor.services.math_verify import METADATA_KEY, get_math_verify_coordinator
from deeptutor.services.path_service import PathService
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turns.title_service import SessionTitleService


class _FixedStoreProvider:
    def __init__(self, store: SQLiteSessionStore) -> None:
        self.store = store

    def get(self) -> SQLiteSessionStore:
        return self.store


def _setup_turn_service(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    answer_text: str,
) -> tuple[TurnApplicationService, SQLiteSessionStore]:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setattr(PathService, "_instance", PathService(workspace_root=tmp_path / "data"))

    class Builder:
        def __init__(self, *args, **kwargs):
            pass

        async def build(self, **kwargs):
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    class Orchestrator:
        async def handle(self, context):
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                content=answer_text,
                source="chat",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    async def noop(*args, **kwargs):
        pass

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr("deeptutor.services.session.context_builder.ContextBuilder", Builder)
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", Orchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(emit=noop),
    )
    monkeypatch.setattr(SessionTitleService, "_maybe_generate_session_title", noop)

    store = SQLiteSessionStore(tmp_path / "executor_math.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    registry = RuntimeRegistry(coordinator, "worker-math")
    service = TurnApplicationService(_FixedStoreProvider(store), registry, coordinator)
    return service, store


@pytest.mark.asyncio
async def test_turn_emits_pending_tail_event_and_persists_final_verdicts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service, store = _setup_turn_service(
        monkeypatch,
        tmp_path,
        "Expansion: $$(a+b)^2 = a^2 + 2ab + b^2$$, not $(a+b)^2 = a^2 + b^2$.",
    )
    from deeptutor.services.math_verify.settings import MathVerifySettings

    monkeypatch.setattr(
        "deeptutor.services.math_verify.service.load_math_verify_settings",
        lambda: MathVerifySettings(enabled=True),
    )
    mv_coord = get_math_verify_coordinator()
    try:
        session = await store.ensure_session(None)
        sid = session["id"]
        _, turn = await service.start_turn({"session_id": sid, "content": "Expand (a+b)^2"})
        events = [event async for event in service.subscribe_turn(turn["id"])]

        done_idx = next(i for i, e in enumerate(events) if e["type"] == "done")
        asst_mid = events[done_idx]["metadata"]["assistant_message_id"]
        assert asst_mid

        # Post-DONE session_meta tail event notifies frontend that math_verify is pending
        tail_events = [
            e
            for e in events[done_idx + 1 :]
            if e["type"] == "session_meta" and e.get("source") == "math_verify"
        ]
        assert len(tail_events) == 1
        assert tail_events[0]["metadata"]["assistant_message_id"] == asst_mid
        assert tail_events[0]["metadata"]["math_verify"]["status"] == "pending"

        # Wait for detached background verification to finish and check session history reload
        await mv_coord.wait_for_job(sid, asst_mid)
        full_session = await store.get_session_with_messages(sid)
        assert full_session is not None
        asst_row = next(m for m in full_session["messages"] if m["id"] == asst_mid)
        persisted = asst_row["metadata"][METADATA_KEY]
        assert persisted["status"] == "done"
        assert persisted["summary"]["valid"] == 1
        assert persisted["summary"]["invalid"] == 1
    finally:
        await mv_coord.shutdown()


@pytest.mark.asyncio
async def test_math_verify_exception_never_breaks_turn(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service, store = _setup_turn_service(
        monkeypatch,
        tmp_path,
        "$$2 + 2 = 4$$",
    )

    async def boom(**kwargs):
        raise RuntimeError("simulated math_verify scheduler crash")

    monkeypatch.setattr(get_math_verify_coordinator(), "maybe_schedule_post_turn", boom)

    session = await store.ensure_session(None)
    _, turn = await service.start_turn({"session_id": session["id"], "content": "2+2"})
    events = [event async for event in service.subscribe_turn(turn["id"])]
    done = next(e for e in events if e["type"] == "done")
    assert done["metadata"]["status"] == "completed"
