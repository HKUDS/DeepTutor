"""Tests for MathVerifyCoordinator scheduling, gating, cancellation, and stale recovery."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from deeptutor.services.math_verify.pool import MathVerifyWorkerPool
from deeptutor.services.math_verify.service import (
    METADATA_KEY,
    MathVerifyCoordinator,
    normalize_math_verify_record,
    start_math_verify,
    stop_math_verify,
)
from deeptutor.services.math_verify.settings import MathVerifySettings


class _FakeMetadataStore:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def update_message_metadata(
        self,
        message_id: int | str,
        patch: dict[str, Any],
        *,
        session_id: str | None = None,
    ) -> bool:
        key = f"{session_id}:{message_id}"
        existing = dict(self.rows.get(key) or {})
        existing.update(patch)
        self.rows[key] = existing
        return True

    def get_record(self, session_id: str, message_id: int | str) -> dict[str, Any] | None:
        return (self.rows.get(f"{session_id}:{message_id}") or {}).get(METADATA_KEY)


@pytest.mark.asyncio
async def test_post_turn_whitelist_and_completion() -> None:
    store = _FakeMetadataStore()
    coordinator = MathVerifyCoordinator(pool=MathVerifyWorkerPool(max_workers=1))
    settings = MathVerifySettings(
        enabled=True,
        capabilities=("chat", "deep_solve"),
        max_formulas_per_message=10,
        per_formula_timeout_s=5.0,
    )
    try:
        # 1. Capability outside whitelist -> not scheduled
        skipped = await coordinator.maybe_schedule_post_turn(
            store=store,
            session_id="s1",
            message_id=1,
            content="$$2 + 2 = 4$$",
            capability="visualize",
            settings=settings,
        )
        assert skipped is None
        assert store.get_record("s1", 1) is None

        # 2. Global disabled -> not scheduled
        disabled = await coordinator.maybe_schedule_post_turn(
            store=store,
            session_id="s1",
            message_id=2,
            content="$$2 + 2 = 4$$",
            capability="chat",
            settings=MathVerifySettings(),
        )
        assert disabled is None

        # 3. Eligible message -> immediately persists pending, finishes in background
        pending = await coordinator.maybe_schedule_post_turn(
            store=store,
            session_id="s1",
            message_id=3,
            content="Identity $(a+b)^2 = a^2 + 2ab + b^2$ and error $(a+b)^2 = a^2 + b^2$.",
            capability="deep_solve",
            settings=settings,
        )
        assert pending is not None
        assert pending["status"] == "pending"

        await coordinator.wait_for_job("s1", 3)
        final = store.get_record("s1", 3)
        assert final is not None
        assert final["status"] == "done"
        assert final["summary"] == {
            "valid": 1,
            "invalid": 1,
            "undecidable": 0,
            "unchecked": 0,
        }
    finally:
        await coordinator.shutdown()


@pytest.mark.asyncio
async def test_manual_trigger_bypasses_toggle_and_handles_no_formulas() -> None:
    store = _FakeMetadataStore()
    coordinator = MathVerifyCoordinator(pool=MathVerifyWorkerPool(max_workers=1))
    disabled_settings = MathVerifySettings(enabled=False, capabilities=())
    try:
        rec = await coordinator.trigger_manual(
            store=store,
            session_id="s2",
            message_id=10,
            content="Research note: $\\sin^2 x + \\cos^2 x = 1$.",
            settings=disabled_settings,
        )
        assert rec["status"] == "pending"
        assert rec["trigger"] == "manual"
        await coordinator.wait_for_job("s2", 10)
        done = store.get_record("s2", 10)
        assert done is not None and done["status"] == "done"
        assert done["summary"]["valid"] == 1

        # Message with no verifiable relational formulas resolves immediately to empty done
        empty = await coordinator.trigger_manual(
            store=store,
            session_id="s2",
            message_id=11,
            content="Just a definition $f(x) = x^2 + 1$ and prose.",
            settings=disabled_settings,
        )
        assert empty["status"] == "done"
        assert empty["items"] == []
    finally:
        await coordinator.shutdown()


@pytest.mark.asyncio
async def test_regenerate_cancels_previous_message_job() -> None:
    store = _FakeMetadataStore()
    coordinator = MathVerifyCoordinator(pool=MathVerifyWorkerPool(max_workers=1))
    try:
        await coordinator.maybe_schedule_post_turn(
            store=store,
            session_id="s3",
            message_id=100,
            settings=MathVerifySettings(enabled=True),
            content=" ".join(f"${k} + {k} = {2 * k}$" for k in range(1, 20)),
            capability="chat",
        )
        old_task = coordinator._tasks.get(("s3", "100"))
        assert old_task is not None

        # Regenerate replaces message 100 with 101
        await coordinator.maybe_schedule_post_turn(
            store=store,
            session_id="s3",
            message_id=101,
            settings=MathVerifySettings(enabled=True),
            content="$1 + 1 = 2$",
            capability="chat",
            replaced_message_id=100,
        )
        await asyncio.sleep(0.02)
        assert old_task.cancelled() or old_task.done()
        await coordinator.wait_for_job("s3", 101)
        final_new = store.get_record("s3", 101)
        assert final_new is not None and final_new["status"] == "done"
    finally:
        await coordinator.shutdown()


def test_stale_pending_or_running_record_recovers_as_failed() -> None:
    now = time.time()
    stale = {
        "version": 1,
        "status": "running",
        "trigger": "auto",
        "updated_at": now - 400.0,
        "summary": {"valid": 0, "invalid": 0, "undecidable": 0, "unchecked": 0},
        "items": [],
    }
    recovered = normalize_math_verify_record(stale, now=now, stale_after_s=300.0)
    assert recovered is not None
    assert recovered["status"] == "failed"
    assert recovered["error"] == "stale_timeout"

    fresh = dict(stale, updated_at=now - 10.0)
    still_running = normalize_math_verify_record(fresh, now=now, stale_after_s=300.0)
    assert still_running is not None
    assert still_running["status"] == "running"


@pytest.mark.asyncio
async def test_module_service_lifecycle_hooks_accept_owner_container() -> None:
    container_sentinel = object()
    await start_math_verify(container_sentinel)
    await stop_math_verify(container_sentinel)


def test_capabilities_settings_omits_untouched_defaults_and_persists_edits(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    from deeptutor.services.config import capabilities_settings as cs
    from deeptutor.services.math_verify.settings import load_math_verify_settings
    from deeptutor.services.path_service import PathService

    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setattr(PathService, "_instance", PathService(workspace_root=tmp_path / "data"))

    initial = cs.capabilities_settings_dict()
    assert "math_verify" not in initial
    assert load_math_verify_settings().enabled is False

    # Unrelated save must not freeze math_verify defaults onto disk
    after_unrelated = cs.save_capabilities_settings(initial)
    assert "math_verify" not in after_unrelated

    cs.save_capabilities_settings({"math_verify": {"enabled": True}})
    assert load_math_verify_settings().enabled is True

    # Explicit edit persists and is read by load_math_verify_settings
    updated = cs.save_capabilities_settings(
        {
            "math_verify": {
                "enabled": False,
                "capabilities": ["deep_solve", "invalid_cap_ignored"],
                "show_undecidable": True,
                "max_formulas_per_message": 25,
                "per_formula_timeout_s": 3.5,
            }
        }
    )
    assert updated["math_verify"] == {
        "enabled": False,
        "capabilities": ["deep_solve"],
        "show_undecidable": True,
        "max_formulas_per_message": 25,
        "per_formula_timeout_s": 3.5,
    }
    loaded = load_math_verify_settings()
    assert loaded.enabled is False
    assert loaded.capabilities == ("deep_solve",)
    assert loaded.show_undecidable is True
    assert loaded.max_formulas_per_message == 25
    assert loaded.per_formula_timeout_s == 3.5


@pytest.mark.asyncio
async def test_relation_budget_counts_chain_tail_and_overflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.math_verify import service

    monkeypatch.setattr(service, "MAX_RELATIONS_PER_MESSAGE", 2)
    store = _FakeMetadataStore()
    coordinator = MathVerifyCoordinator()
    try:
        pending = await coordinator.trigger_manual(
            store=store,
            session_id="budget",
            message_id=1,
            content="$1=1=1=2$ and $2=2=3$",
            settings=MathVerifySettings(max_formulas_per_message=1, per_formula_timeout_s=5),
        )
        assert pending["summary"]["unchecked"] == 5
        await coordinator.wait_for_job("budget", 1)
        record = store.get_record("budget", 1)
        assert record is not None and record["status"] == "done"
        assert record["summary"] == {"valid": 2, "invalid": 0, "undecidable": 0, "unchecked": 3}
        assert [item["relation_count"] for item in record["items"]] == [3, 3]
        assert normalize_math_verify_record(record) == record
    finally:
        await coordinator.shutdown()


@pytest.mark.asyncio
async def test_deadline_includes_worker_queue_and_retains_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.math_verify import service
    from deeptutor.services.math_verify.models import RelationClaim, Verdict, VerifyItem

    monkeypatch.setattr(service, "MESSAGE_TIMEOUT_SECONDS", 0.15)
    monkeypatch.setattr(service, "PROGRESS_INTERVAL_SECONDS", 0)
    store = _FakeMetadataStore()
    coordinator = MathVerifyCoordinator()
    waiting = asyncio.Event()
    cancelled = asyncio.Event()

    async def verify(key: str, claim: RelationClaim, *, timeout_s: float) -> VerifyItem:
        if claim.relation_index == 0:
            return VerifyItem(key, claim.raw_tex, 0, Verdict.VALID)
        waiting.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
        raise AssertionError("Expected cancellation")

    monkeypatch.setattr(coordinator.pool, "verify_claim", verify)
    try:
        await coordinator.maybe_schedule_post_turn(
            store=store,
            session_id="deadline",
            message_id=2,
            content="$1=1=1=1$ and $2=2$",
            settings=MathVerifySettings(enabled=True, capabilities=("chat",)),
            capability="chat",
        )
        await asyncio.wait_for(waiting.wait(), 1)
        progress = store.get_record("deadline", 2)
        assert progress is not None and progress["status"] == "running"
        assert progress["summary"]["valid"] == 1
        assert progress["summary"]["unchecked"] == 3
        await asyncio.wait_for(coordinator.wait_for_job("deadline", 2), 2)
        assert cancelled.is_set()
        done = store.get_record("deadline", 2)
        assert done is not None and done["status"] == "done"
        assert done["summary"] == progress["summary"]
        assert done["items"] == progress["items"]
    finally:
        await coordinator.shutdown()


@pytest.mark.asyncio
async def test_manual_retrigger_cancels_previous_job_before_persisting_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.math_verify.models import RelationClaim, Verdict, VerifyItem

    events: list[str] = []

    class _RecordingStore(_FakeMetadataStore):
        async def update_message_metadata(
            self,
            message_id: int | str,
            patch: dict[str, Any],
            *,
            session_id: str | None = None,
        ) -> bool:
            record = patch.get(METADATA_KEY) or {}
            events.append(f"persist:{record.get('status')}:{record.get('trigger')}")
            return await super().update_message_metadata(message_id, patch, session_id=session_id)

    store = _RecordingStore()
    coordinator = MathVerifyCoordinator()
    first_started = asyncio.Event()
    calls = 0

    async def verify(key: str, claim: RelationClaim, *, timeout_s: float) -> VerifyItem:
        nonlocal calls
        calls += 1
        if calls == 1:
            first_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                events.append("first_cancelled")
                raise
        return VerifyItem(key, claim.raw_tex, claim.relation_index, Verdict.VALID)

    monkeypatch.setattr(coordinator.pool, "verify_claim", verify)
    try:
        await coordinator.maybe_schedule_post_turn(
            store=store,
            session_id="race",
            message_id=7,
            content="$1 + 1 = 2$",
            capability="chat",
            settings=MathVerifySettings(enabled=True, capabilities=("chat",)),
        )
        await asyncio.wait_for(first_started.wait(), 1)

        await coordinator.trigger_manual(
            store=store,
            session_id="race",
            message_id=7,
            content="$1 + 1 = 2$",
            settings=MathVerifySettings(enabled=True),
        )
        await asyncio.wait_for(coordinator.wait_for_job("race", 7), 2)

        assert events.index("first_cancelled") < events.index("persist:pending:manual")
        final = store.get_record("race", 7)
        assert final is not None
        assert final["status"] == "done"
        assert final["trigger"] == "manual"
    finally:
        await coordinator.shutdown()
