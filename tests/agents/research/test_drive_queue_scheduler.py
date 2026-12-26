"""Deterministic regression tests for ``ResearchPipeline._drive_queue()``.

Uses explicit ``asyncio.Event`` gates for concurrency ordering, cancellation
drain, and duplicate-dispatch assertions rather than wall-clock sleep
thresholds, paired with state/counter assertions for queue contracts.
"""

from __future__ import annotations

import asyncio
from collections import Counter
import gc
import logging
import types
from typing import Any
from unittest.mock import patch

import pytest

from deeptutor.agents.research.data_structures import DynamicTopicQueue, TopicStatus
from deeptutor.agents.research.pipeline import (
    LABEL_APPEND,
    ResearchedBlock,
    ResearchPipeline,
    SubTopicItem,
    _BlockLoopHost,
)
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.stream_bus import StreamBus

pytestmark = pytest.mark.asyncio

_DEADLOCK_TIMEOUT = 2.0


class _FakeLLM:
    binding = "openai"
    model = "gpt-x"
    api_key = "k"
    base_url = "u"
    api_version = None
    extra_headers: dict[str, str] = {}
    reasoning_effort = None


class _FakeRegistry:
    def build_openai_schemas(self, _names: list[str]) -> list[dict[str, Any]]:
        return []

    def build_prompt_text(self, _names: list[str], **_kwargs: Any) -> str:
        return "- none"

    def get(self, _name: str) -> None:
        return None

    def get_enabled(self, _names: list[str]) -> list[Any]:
        return []


class _FakeCitationManager:
    def get_all_citations(self) -> dict[str, Any]:
        return {}


class _SyntheticAbort(BaseException):
    """Custom non-Exception BaseException used to test fatal cleanup paths."""


def _make_pipeline(
    *,
    execution_mode: str = "parallel",
    max_parallel_topics: int = 3,
    queue_max_length: int = 8,
) -> ResearchPipeline:
    with (
        patch("deeptutor.agents.research.pipeline.get_llm_config", lambda: _FakeLLM()),
        patch("deeptutor.agents.research.pipeline.get_tool_registry", lambda: _FakeRegistry()),
    ):
        return ResearchPipeline(
            language="en",
            runtime_config={
                "researching": {
                    "execution_mode": execution_mode,
                    "max_parallel_topics": max_parallel_topics,
                },
                "queue": {"max_length": queue_max_length},
            },
        )


def _make_queue(count: int, *, max_length: int | None = 8) -> DynamicTopicQueue:
    queue = DynamicTopicQueue("test-scheduler", max_length=max_length)
    titles = [
        "Quantum error correction",
        "Distributed consensus protocols",
        "Protein folding kinetics",
        "Compiler register allocation",
        "Microgrid inverter stability",
        "Ocean thermohaline circulation",
        "Graph neural message passing",
        "Semiconductor lithography physics",
    ]
    for idx in range(count):
        title = titles[idx] if idx < len(titles) else f"Distinct research topic {idx + 1}"
        queue.add_block(title, f"Overview {idx + 1}")
    return queue


async def _drive(pipeline: ResearchPipeline, queue: DynamicTopicQueue) -> list[ResearchedBlock]:
    return await pipeline._drive_queue(
        queue=queue,
        citations=_FakeCitationManager(),  # type: ignore[arg-type]
        topic="Scheduler test",
        context=UnifiedContext(session_id="s1", user_message="m"),
        image_attachments=[],
        stream=StreamBus(),
        client=None,
    )


async def _cancel_if_running(task: asyncio.Task[Any]) -> None:
    if not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _make_block_host(
    pipeline: ResearchPipeline,
    block: Any,
    queue: DynamicTopicQueue,
    *,
    topic: str,
    stream: StreamBus | None = None,
    context: UnifiedContext | None = None,
    citations: _FakeCitationManager | None = None,
) -> _BlockLoopHost:
    return _BlockLoopHost(
        pipeline=pipeline,
        block=block,
        queue=queue,
        citations=(citations or _FakeCitationManager()),  # type: ignore[arg-type]
        topic=topic,
        stream=stream or StreamBus(),
        context=context or UnifiedContext(session_id="s1", user_message="m"),
        client=None,
    )


async def test_refills_slot_before_slow_peer_finishes() -> None:
    """When B1 finishes while B3 is still running, B4 starts before B3 releases."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(5)

    wave1_started = 0
    wave1_ready = asyncio.Event()
    b1_release = asyncio.Event()
    b2_release = asyncio.Event()
    b3_release = asyncio.Event()
    b4_started = asyncio.Event()
    b4_started_before_b3_released = False

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal wave1_started, b4_started_before_b3_released
        queue.mark_researching(block.block_id)
        if block.block_id in {"block_1", "block_2", "block_3"}:
            wave1_started += 1
            if wave1_started == 3:
                wave1_ready.set()
        if block.block_id == "block_1":
            await b1_release.wait()
        elif block.block_id == "block_2":
            await b2_release.wait()
        elif block.block_id == "block_3":
            await b3_release.wait()
        elif block.block_id == "block_4":
            b4_started_before_b3_released = not b3_release.is_set()
            b4_started.set()
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]

    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(wave1_ready.wait(), timeout=_DEADLOCK_TIMEOUT)
        b1_release.set()
        await asyncio.wait_for(b4_started.wait(), timeout=_DEADLOCK_TIMEOUT)
        b2_release.set()
        b3_release.set()
        results = await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        b1_release.set()
        b2_release.set()
        b3_release.set()
        await _cancel_if_running(drive_task)

    assert b4_started_before_b3_released is True
    assert [rb.block.block_id for rb in results] == [f"block_{i}" for i in range(1, 6)]


async def test_parallel_limit_never_exceeded() -> None:
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=2, queue_max_length=8)
    queue = _make_queue(6)
    active = 0
    max_active = 0
    gates = {f"block_{i}": asyncio.Event() for i in range(1, 7)}
    started = {f"block_{i}": asyncio.Event() for i in range(1, 7)}

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal active, max_active
        queue.mark_researching(block.block_id)
        active += 1
        max_active = max(max_active, active)
        started[block.block_id].set()
        await gates[block.block_id].wait()
        active -= 1
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(started["block_1"].wait(), timeout=_DEADLOCK_TIMEOUT)
        await asyncio.wait_for(started["block_2"].wait(), timeout=_DEADLOCK_TIMEOUT)
        gates["block_2"].set()
        await asyncio.wait_for(started["block_3"].wait(), timeout=_DEADLOCK_TIMEOUT)
        gates["block_3"].set()
        await asyncio.wait_for(started["block_4"].wait(), timeout=_DEADLOCK_TIMEOUT)
        for gate in gates.values():
            gate.set()
        results = await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        for gate in gates.values():
            gate.set()
        await _cancel_if_running(drive_task)

    assert max_active == 2
    assert len(results) == 6
    assert all(rb.block.status == TopicStatus.COMPLETED for rb in results)


async def test_series_remains_strictly_serial() -> None:
    pipeline = _make_pipeline(execution_mode="series", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(5)
    active = 0
    max_active = 0
    start_order: list[str] = []

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal active, max_active
        queue.mark_researching(block.block_id)
        start_order.append(block.block_id)
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0)
        active -= 1
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    results = await _drive(pipeline, queue)

    assert max_active == 1
    assert start_order == ["block_1", "block_2", "block_3", "block_4", "block_5"]
    assert [rb.block.block_id for rb in results] == start_order


async def test_pending_in_flight_block_not_redispatched() -> None:
    """If B1 has not yet called mark_researching when B2 triggers refill, B1 is not re-dispatched."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=2, queue_max_length=8)
    queue = _make_queue(3)

    b1_entered = asyncio.Event()
    allow_b1_mark = asyncio.Event()
    b3_started = asyncio.Event()
    counts: Counter[str] = Counter()

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        counts[block.block_id] += 1
        if block.block_id == "block_1":
            b1_entered.set()
            await allow_b1_mark.wait()
            queue.mark_researching(block.block_id)
        else:
            queue.mark_researching(block.block_id)
            if block.block_id == "block_2":
                await b1_entered.wait()
            elif block.block_id == "block_3":
                b3_started.set()
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        # B1 is still PENDING while B2 finishes and B3 refills the freed slot.
        await asyncio.wait_for(b3_started.wait(), timeout=_DEADLOCK_TIMEOUT)
        assert counts["block_1"] == 1
        assert queue.get_block_by_id("block_1").status == TopicStatus.PENDING  # type: ignore[union-attr]
        allow_b1_mark.set()
        results = await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        allow_b1_mark.set()
        await _cancel_if_running(drive_task)

    assert len(results) == 3
    assert counts == {"block_1": 1, "block_2": 1, "block_3": 1}


async def test_outer_cancel_waits_for_async_cleanup() -> None:
    """Enclosing cancellation must cancel running blocks and await their async cleanup before exit."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(5)

    all_three_started = asyncio.Event()
    cleanup_entered = asyncio.Event()
    allow_cleanup = asyncio.Event()
    cleanup_finished = asyncio.Event()
    started: list[str] = []

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        started.append(block.block_id)
        if len(started) == 3:
            all_three_started.set()
        try:
            await asyncio.Event().wait()
            return ResearchedBlock(block=block, knowledge="")
        finally:
            if block.block_id == "block_1":
                cleanup_entered.set()
                await allow_cleanup.wait()
                cleanup_finished.set()

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(all_three_started.wait(), timeout=_DEADLOCK_TIMEOUT)
        drive_task.cancel("enclosing-stop")
        await asyncio.wait_for(cleanup_entered.wait(), timeout=_DEADLOCK_TIMEOUT)
        # Scheduler must NOT return until in-flight async cleanup finishes.
        assert not drive_task.done()
        assert not cleanup_finished.is_set()
        allow_cleanup.set()
        with pytest.raises(asyncio.CancelledError, match="enclosing-stop"):
            await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        allow_cleanup.set()
        await _cancel_if_running(drive_task)

    assert cleanup_finished.is_set()
    assert "block_4" not in started
    assert "block_5" not in started


async def test_cleanup_exception_preserves_outer_cancel() -> None:
    """A child raising during cancellation cleanup must not mask the enclosing CancelledError."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=2, queue_max_length=8)
    queue = _make_queue(3)

    b1_started = asyncio.Event()
    cleanup_entered = asyncio.Event()
    allow_cleanup = asyncio.Event()

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        if block.block_id == "block_1":
            b1_started.set()
        try:
            await asyncio.Event().wait()
            return ResearchedBlock(block=block, knowledge="")
        finally:
            if block.block_id == "block_1":
                cleanup_entered.set()
                await allow_cleanup.wait()
                raise RuntimeError("cleanup boom")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(b1_started.wait(), timeout=_DEADLOCK_TIMEOUT)
        drive_task.cancel("first")
        await asyncio.wait_for(cleanup_entered.wait(), timeout=_DEADLOCK_TIMEOUT)
        allow_cleanup.set()
        with pytest.raises(asyncio.CancelledError, match="first"):
            await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        allow_cleanup.set()
        await _cancel_if_running(drive_task)


async def test_fatal_block_drains_other_done_and_pending_tasks() -> None:
    """Non-Exception BaseException propagates after draining done & pending siblings with no loop warnings."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(4)

    all_started = asyncio.Event()
    b3_cleanup_done = asyncio.Event()
    started = 0

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal started
        queue.mark_researching(block.block_id)
        started += 1
        if started == 3:
            all_started.set()
        await all_started.wait()
        # Two sibling tasks raise fatal BaseException on the same tick so whichever
        # is popped first from ``done``, the other remains done-but-unretrieved in
        # ``in_flight`` and must still be drained by the cleanup ``gather``.
        if block.block_id in {"block_1", "block_2"}:
            raise _SyntheticAbort(f"fatal-control-flow:{block.block_id}")
        try:
            await asyncio.Event().wait()
            return ResearchedBlock(block=block, knowledge="")
        finally:
            await asyncio.sleep(0)
            b3_cleanup_done.set()

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    loop = asyncio.get_running_loop()
    loop_errors: list[str] = []
    orig_handler = loop.get_exception_handler()

    def _capture_handler(_loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        loop_errors.append(str(context.get("message", "")))

    loop.set_exception_handler(_capture_handler)
    try:
        with pytest.raises(_SyntheticAbort, match="fatal-control-flow"):
            await asyncio.wait_for(_drive(pipeline, queue), timeout=_DEADLOCK_TIMEOUT)
        gc.collect()
        await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(orig_handler)

    assert b3_cleanup_done.is_set()
    assert loop_errors == []


async def test_individual_cancel_preserves_partial_report() -> None:
    """A single block cancelling itself stays isolated and preserves the partial report contract."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        if block.block_id == "block_1":
            raise asyncio.CancelledError("single block cancelled")
        await asyncio.sleep(0)
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    async def fake_write_report(self: ResearchPipeline, **_kwargs: Any) -> str:
        return "PARTIAL_REPORT_OK"

    async def fake_emit(*_args: Any, **_kwargs: Any) -> None:
        return None

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    pipeline._write_report = types.MethodType(fake_write_report, pipeline)  # type: ignore[method-assign]

    with patch("deeptutor.agents.research.pipeline.emit_capability_result", fake_emit):
        result = await pipeline._run_inner(
            context=UnifiedContext(session_id="s1", user_message="research"),
            topic="Topic",
            image_attachments=[],
            confirmed_outline=[
                SubTopicItem(title="A"),
                SubTopicItem(title="B"),
                SubTopicItem(title="C"),
                SubTopicItem(title="D"),
            ],
            stream=StreamBus(),
            client=None,
        )

    assert result["response"] == "PARTIAL_REPORT_OK"
    assert result["metadata"]["partial"] is True
    assert result["metadata"]["failed_block_count"] == 1
    assert result["metadata"]["failed_block_titles"] == ["A"]
    assert result["metadata"]["block_count"] == 4


async def test_cancel_before_first_execution_marks_failed() -> None:
    """A dispatched block cancelled before its coroutine ever runs must transition to FAILED, not PENDING."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=2, queue_max_length=8)
    queue = _make_queue(2)

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]

    loop = asyncio.get_running_loop()
    orig_factory = loop.get_task_factory()
    cancelled_first = False

    def _cancel_first_block_factory(loop_arg: asyncio.AbstractEventLoop, coro: Any, **kw: Any):
        nonlocal cancelled_first
        task = (
            orig_factory(loop_arg, coro, **kw)
            if orig_factory is not None
            else asyncio.Task(coro, loop=loop_arg, **kw)
        )
        if not cancelled_first and getattr(coro, "__name__", "") == "fake_research_block":
            cancelled_first = True
            task.cancel("cancelled-before-start")
        return task

    loop.set_task_factory(_cancel_first_block_factory)
    try:
        results = await _drive(pipeline, queue)
    finally:
        loop.set_task_factory(orig_factory)

    assert cancelled_first is True
    assert results[0].block.status == TopicStatus.FAILED
    assert results[1].block.status == TopicStatus.COMPLETED
    stats = queue.get_statistics()
    assert stats["pending"] == 0
    assert stats["failed"] == 1
    assert stats["completed"] == 1


async def test_failure_before_mark_researching_marks_failed() -> None:
    """A block raising before calling mark_researching must converge to FAILED, not stay PENDING."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=2, queue_max_length=8)
    queue = _make_queue(2)

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        if block.block_id == "block_1":
            raise RuntimeError("failed-before-mark")
        queue.mark_researching(block.block_id)
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    results = await _drive(pipeline, queue)

    assert results[0].block.status == TopicStatus.FAILED
    assert results[1].block.status == TopicStatus.COMPLETED
    assert queue.get_statistics()["pending"] == 0


async def test_exception_isolated_from_siblings(caplog: pytest.LogCaptureFixture) -> None:
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(5)

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        await asyncio.sleep(0)
        if block.block_id == "block_2":
            raise RuntimeError("synthetic boom")
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR, logger="deeptutor.agents.research.pipeline"):
        results = await _drive(pipeline, queue)

    assert [rb.block.block_id for rb in results] == [f"block_{i}" for i in range(1, 6)]
    assert [rb.block.status for rb in results] == [
        TopicStatus.COMPLETED,
        TopicStatus.FAILED,
        TopicStatus.COMPLETED,
        TopicStatus.COMPLETED,
        TopicStatus.COMPLETED,
    ]
    assert results[1].knowledge == ""
    assert any(
        rec.name == "deeptutor.agents.research.pipeline"
        and "block_2" in rec.getMessage()
        and rec.exc_info is not None
        and isinstance(rec.exc_info[1], RuntimeError)
        and str(rec.exc_info[1]) == "synthetic boom"
        and rec.exc_info[2] is not None
        for rec in caplog.records
    )


async def test_results_follow_final_queue_order() -> None:
    """Blocks completing out of order still return in final queue.blocks order."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(5)
    gates = {f"block_{i}": asyncio.Event() for i in range(1, 6)}
    started = {f"block_{i}": asyncio.Event() for i in range(1, 6)}

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        started[block.block_id].set()
        await gates[block.block_id].wait()
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"knowledge:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(started["block_3"].wait(), timeout=_DEADLOCK_TIMEOUT)
        gates["block_3"].set()
        await asyncio.wait_for(started["block_4"].wait(), timeout=_DEADLOCK_TIMEOUT)
        gates["block_2"].set()
        await asyncio.wait_for(started["block_5"].wait(), timeout=_DEADLOCK_TIMEOUT)
        gates["block_5"].set()
        gates["block_4"].set()
        gates["block_1"].set()
        results = await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        for gate in gates.values():
            gate.set()
        await _cancel_if_running(drive_task)

    assert [rb.block.block_id for rb in results] == [f"block_{i}" for i in range(1, 6)]
    assert [rb.knowledge for rb in results] == [f"knowledge:block_{i}" for i in range(1, 6)]


async def test_appended_block_eligible_at_next_refill() -> None:
    """An APPEND-ed child becomes eligible as soon as any running block finishes."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(3)

    b1_appended = asyncio.Event()
    b1_release = asyncio.Event()
    b2_release = asyncio.Event()
    b3_release = asyncio.Event()
    child_started = asyncio.Event()
    child_started_before_b3_released = False

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal child_started_before_b3_released
        queue.mark_researching(block.block_id)
        if block.block_id == "block_1":
            queue.append_child(parent=block, sub_topic="Orchid reproduction", overview="Botany")
            b1_appended.set()
            await b1_release.wait()
        elif block.block_id == "block_2":
            await b2_release.wait()
        elif block.block_id == "block_3":
            await b3_release.wait()
        elif block.block_id == "block_4":
            child_started_before_b3_released = not b3_release.is_set()
            child_started.set()
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(b1_appended.wait(), timeout=_DEADLOCK_TIMEOUT)
        b2_release.set()
        await asyncio.wait_for(child_started.wait(), timeout=_DEADLOCK_TIMEOUT)
        b1_release.set()
        b3_release.set()
        results = await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        b1_release.set()
        b2_release.set()
        b3_release.set()
        await _cancel_if_running(drive_task)

    assert child_started_before_b3_released is True
    assert [rb.block.block_id for rb in results] == ["block_1", "block_2", "block_3", "block_4"]
    assert results[-1].block.sub_topic == "Orchid reproduction"


async def test_append_competes_for_last_slot() -> None:
    """Real _BlockLoopHost.on_intermediate enforces queue max_length under concurrent APPEND."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=4)
    queue = _make_queue(3, max_length=4)
    stream = StreamBus()
    ctx = UnifiedContext(session_id="s1", user_message="m")
    citations = _FakeCitationManager()
    feedbacks: dict[str, str | None] = {}

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        host = _make_block_host(
            self,
            block,
            queue,
            topic="Capacity test",
            stream=stream,
            context=ctx,
            citations=citations,
        )
        if block.block_id == "block_1":
            feedbacks["block_1"] = await host.on_intermediate(
                LABEL_APPEND, "Orchid reproduction\nPollination mechanisms"
            )
        elif block.block_id == "block_2":
            await asyncio.sleep(0)
            feedbacks["block_2"] = await host.on_intermediate(
                LABEL_APPEND, "Statistical inference\nBayesian methods"
            )
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    results = await _drive(pipeline, queue)

    assert len(queue.blocks) == 4
    assert len(results) == 4
    assert all(rb.block.status == TopicStatus.COMPLETED for rb in results)
    accepted = [fb for fb in feedbacks.values() if fb and "appended block" in fb.lower()]
    rejected = [fb for fb in feedbacks.values() if fb and "capacity" in fb.lower()]
    assert len(accepted) == 1
    assert len(rejected) == 1


async def test_append_duplicate_rejected_by_real_host() -> None:
    """Real _BlockLoopHost.on_intermediate rejects near-duplicate APPEND titles."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(3, max_length=8)
    stream = StreamBus()
    ctx = UnifiedContext(session_id="s1", user_message="m")
    citations = _FakeCitationManager()
    b1_appended = asyncio.Event()
    feedbacks: dict[str, str | None] = {}

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        host = _make_block_host(
            self,
            block,
            queue,
            topic="Dedup test",
            stream=stream,
            context=ctx,
            citations=citations,
        )
        if block.block_id == "block_1":
            feedbacks["block_1"] = await host.on_intermediate(
                LABEL_APPEND, "Child of B1\nFirst child"
            )
            b1_appended.set()
        elif block.block_id == "block_2":
            await asyncio.wait_for(b1_appended.wait(), timeout=_DEADLOCK_TIMEOUT)
            feedbacks["block_2"] = await host.on_intermediate(
                LABEL_APPEND, "Child of B2\nNear-duplicate title"
            )
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    results = await asyncio.wait_for(_drive(pipeline, queue), timeout=_DEADLOCK_TIMEOUT)

    assert len(results) == 4
    assert [rb.block.sub_topic for rb in results][-1] == "Child of B1"
    assert feedbacks["block_2"] is not None
    assert "similar" in feedbacks["block_2"].lower()


async def test_report_waits_for_all_research_tasks() -> None:
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    active = 0
    active_when_report_started = -1
    slow_started = asyncio.Event()
    slow_release = asyncio.Event()
    report_started = asyncio.Event()

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal active
        queue.mark_researching(block.block_id)
        active += 1
        try:
            if block.block_id == "block_3":
                slow_started.set()
                await slow_release.wait()
            queue.mark_completed(block.block_id)
            return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")
        finally:
            active -= 1

    async def fake_write_report(self: ResearchPipeline, **_kwargs: Any) -> str:
        nonlocal active_when_report_started
        active_when_report_started = active
        report_started.set()
        return "REPORT_OK"

    async def fake_emit(*_args: Any, **_kwargs: Any) -> None:
        return None

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    pipeline._write_report = types.MethodType(fake_write_report, pipeline)  # type: ignore[method-assign]

    with patch("deeptutor.agents.research.pipeline.emit_capability_result", fake_emit):
        run_task = asyncio.create_task(
            pipeline._run_inner(
                context=UnifiedContext(session_id="s1", user_message="research"),
                topic="Topic",
                image_attachments=[],
                confirmed_outline=[SubTopicItem(title=f"T{i}") for i in range(5)],
                stream=StreamBus(),
                client=None,
            )
        )
        try:
            await asyncio.wait_for(slow_started.wait(), timeout=_DEADLOCK_TIMEOUT)
            await asyncio.sleep(0)
            assert not report_started.is_set()
            slow_release.set()
            await asyncio.wait_for(run_task, timeout=_DEADLOCK_TIMEOUT)
        finally:
            slow_release.set()
            await _cancel_if_running(run_task)

    assert active_when_report_started == 0


async def test_unified_dispatch_cap_exact_boundary(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Unified sliding-window dispatch cap matches ``safety_cap + 1`` exactly."""
    # safety_cap = max(20, 1 * 4) = 20 -> max_dispatched = 21 (independent of concurrency).
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=1)

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]

    # Exactly 21 blocks: all 21 complete, no false abort warning.
    q21 = _make_queue(21, max_length=30)
    with caplog.at_level(logging.WARNING, logger="deeptutor.agents.research.pipeline"):
        res21 = await _drive(pipeline, q21)
    assert all(rb.block.status == TopicStatus.COMPLETED for rb in res21)
    assert not any("aborted after dispatching" in r.getMessage() for r in caplog.records)

    # 22 blocks: 21 complete, 1 remains PENDING, abort warning emitted.
    caplog.clear()
    q22 = _make_queue(22, max_length=30)
    with caplog.at_level(logging.WARNING, logger="deeptutor.agents.research.pipeline"):
        res22 = await _drive(pipeline, q22)
    assert sum(1 for rb in res22 if rb.block.status == TopicStatus.COMPLETED) == 21
    assert sum(1 for rb in res22 if rb.block.status == TopicStatus.PENDING) == 1
    assert any("aborted after dispatching 21" in r.getMessage() for r in caplog.records)

    # Larger queue_max_length scales safety_cap = 8 * 4 = 32 -> max_dispatched = 33.
    pipeline_deep = _make_pipeline(
        execution_mode="parallel", max_parallel_topics=3, queue_max_length=8
    )
    pipeline_deep._research_block = types.MethodType(fake_research_block, pipeline_deep)  # type: ignore[method-assign]
    caplog.clear()
    q34 = _make_queue(34, max_length=40)
    with caplog.at_level(logging.WARNING, logger="deeptutor.agents.research.pipeline"):
        res34 = await _drive(pipeline_deep, q34)
    assert sum(1 for rb in res34 if rb.block.status == TopicStatus.COMPLETED) == 33
    assert sum(1 for rb in res34 if rb.block.status == TopicStatus.PENDING) == 1
    assert any("aborted after dispatching 33" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("max_length", [0, -1])
async def test_unbounded_queue_enforces_unified_dispatch_cap(max_length: int) -> None:
    """Unbounded queues (0 / negative) use the unified ``safety_cap + 1`` (21) cap in both modes."""
    pipeline = _make_pipeline(
        execution_mode="parallel", max_parallel_topics=3, queue_max_length=max_length
    )

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]

    q21 = _make_queue(21, max_length=max_length)
    res21 = await _drive(pipeline, q21)
    assert sum(1 for rb in res21 if rb.block.status == TopicStatus.COMPLETED) == 21

    q22 = _make_queue(22, max_length=max_length)
    res22 = await _drive(pipeline, q22)
    assert sum(1 for rb in res22 if rb.block.status == TopicStatus.COMPLETED) == 21
    assert sum(1 for rb in res22 if rb.block.status == TopicStatus.PENDING) == 1

    series_pipeline = _make_pipeline(
        execution_mode="series", max_parallel_topics=3, queue_max_length=max_length
    )
    series_pipeline._research_block = types.MethodType(fake_research_block, series_pipeline)  # type: ignore[method-assign]
    q22_series = _make_queue(22, max_length=max_length)
    res22_series = await _drive(series_pipeline, q22_series)
    assert sum(1 for rb in res22_series if rb.block.status == TopicStatus.COMPLETED) == 21
    assert sum(1 for rb in res22_series if rb.block.status == TopicStatus.PENDING) == 1


@pytest.mark.parametrize("max_length", [0, -2])
async def test_unbounded_sparse_append_chain_preserves_21_round_cap(max_length: int) -> None:
    """Sparse chained APPEND on an unbounded queue must stop at 21 blocks (never inflate to 63)."""
    pipeline = _make_pipeline(
        execution_mode="parallel", max_parallel_topics=3, queue_max_length=max_length
    )
    queue = _make_queue(1, max_length=max_length)
    stream = StreamBus()
    ctx = UnifiedContext(session_id="s1", user_message="m")
    citations = _FakeCitationManager()
    distinct_words = [
        "Albatross",
        "Beryllium",
        "Catamaran",
        "Dandelion",
        "Eucalyptus",
        "Flamingo",
        "Gargoyle",
        "Harpsichord",
        "Iguana",
        "Juggernaut",
        "Kangaroo",
        "Labyrinth",
        "Marigold",
        "Nautilus",
        "Obsidian",
        "Pangolin",
        "Quasar",
        "Rhododendron",
        "Salamander",
        "Tangerine",
        "Ukulele",
        "Valkyrie",
        "Wolverine",
        "Xylophone",
        "Yacht",
        "Zeppelin",
    ]
    step = 0

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal step
        queue.mark_researching(block.block_id)
        host = _BlockLoopHost(
            pipeline=self,
            block=block,
            queue=queue,
            citations=citations,  # type: ignore[arg-type]
            topic="Sparse chain",
            stream=stream,
            context=ctx,
            client=None,
        )
        word = distinct_words[step % len(distinct_words)]
        step += 1
        await host.on_intermediate(LABEL_APPEND, f"{word} taxonomy study {step}\nDistinct topic")
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    results = await _drive(pipeline, queue)

    stats = queue.get_statistics()
    assert stats["completed"] == 21
    assert stats["pending"] == 1
    assert stats["total_blocks"] == 22
    assert len(results) == 22


async def test_cancel_during_second_refill() -> None:
    """Outer cancellation after the first refill wave drains active block tasks and stops refills."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=2, queue_max_length=8)
    queue = _make_queue(5)

    b3_started = asyncio.Event()
    cleanup_entered = asyncio.Event()
    allow_cleanup = asyncio.Event()
    started: list[str] = []
    cancelled: list[str] = []

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        started.append(block.block_id)
        try:
            if block.block_id == "block_1":
                queue.mark_completed(block.block_id)
                return ResearchedBlock(block=block, knowledge="done:1")
            if block.block_id == "block_3":
                b3_started.set()
            await asyncio.Event().wait()
            return ResearchedBlock(block=block, knowledge="")
        except asyncio.CancelledError:
            cancelled.append(block.block_id)
            raise
        finally:
            if block.block_id == "block_3":
                cleanup_entered.set()
                await allow_cleanup.wait()

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(b3_started.wait(), timeout=_DEADLOCK_TIMEOUT)
        drive_task.cancel()
        await asyncio.wait_for(cleanup_entered.wait(), timeout=_DEADLOCK_TIMEOUT)
        assert not drive_task.done()
        allow_cleanup.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        allow_cleanup.set()
        await _cancel_if_running(drive_task)

    assert sorted(cancelled) == ["block_2", "block_3"]
    assert "block_4" not in started
    assert "block_5" not in started


async def test_simultaneous_completions() -> None:
    """Same-tick mixed success, exception, and single-block cancel refill all freed slots at once."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(6)
    wave1_ready = asyncio.Event()
    wave1_release = asyncio.Event()
    wave2_ready = asyncio.Event()
    wave2_release = asyncio.Event()
    wave1_started = 0
    wave2_started: set[str] = set()

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal wave1_started
        queue.mark_researching(block.block_id)
        if block.block_id in {"block_1", "block_2", "block_3"}:
            wave1_started += 1
            if wave1_started == 3:
                wave1_ready.set()
            await wave1_release.wait()
            if block.block_id == "block_2":
                raise RuntimeError("wave1 failure")
            if block.block_id == "block_3":
                raise asyncio.CancelledError("wave1 single cancel")
        else:
            wave2_started.add(block.block_id)
            if len(wave2_started) == 3:
                wave2_ready.set()
            await wave2_release.wait()
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(wave1_ready.wait(), timeout=_DEADLOCK_TIMEOUT)
        wave1_release.set()
        # All three freed slots must be refilled concurrently before any wave-2 block finishes.
        await asyncio.wait_for(wave2_ready.wait(), timeout=_DEADLOCK_TIMEOUT)
        assert wave2_started == {"block_4", "block_5", "block_6"}
        wave2_release.set()
        results = await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        wave1_release.set()
        wave2_release.set()
        await _cancel_if_running(drive_task)

    assert [rb.block.block_id for rb in results] == [f"block_{i}" for i in range(1, 7)]
    assert [rb.block.status for rb in results] == [
        TopicStatus.COMPLETED,
        TopicStatus.FAILED,
        TopicStatus.FAILED,
        TopicStatus.COMPLETED,
        TopicStatus.COMPLETED,
        TopicStatus.COMPLETED,
    ]


async def test_empty_queue_exits_cleanly() -> None:
    """An empty queue returns immediately without waiting or dispatching."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(0)
    called = False

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal called
        called = True
        return ResearchedBlock(block=block, knowledge="")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    results = await asyncio.wait_for(_drive(pipeline, queue), timeout=_DEADLOCK_TIMEOUT)

    assert results == []
    assert called is False


async def test_failed_and_cancelled_blocks_refill_slot_before_slow_peer_finishes() -> None:
    """Failed and single-cancelled blocks mark FAILED and refill independently before slow peers finish."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=8)
    queue = _make_queue(5)

    wave1_started = 0
    wave1_ready = asyncio.Event()
    b1_fail_gate = asyncio.Event()
    b2_cancel_gate = asyncio.Event()
    b3_release = asyncio.Event()
    b4_release = asyncio.Event()
    b4_started = asyncio.Event()
    b5_started = asyncio.Event()
    b4_before_b3 = False
    b5_before_b3_and_b4 = False

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal wave1_started, b4_before_b3, b5_before_b3_and_b4
        queue.mark_researching(block.block_id)
        if block.block_id in {"block_1", "block_2", "block_3"}:
            wave1_started += 1
            if wave1_started == 3:
                wave1_ready.set()
        if block.block_id == "block_1":
            await b1_fail_gate.wait()
            raise RuntimeError("block_1 failed")
        if block.block_id == "block_2":
            await b2_cancel_gate.wait()
            raise asyncio.CancelledError("block_2 cancelled")
        if block.block_id == "block_3":
            await b3_release.wait()
        elif block.block_id == "block_4":
            b4_before_b3 = not b3_release.is_set()
            b4_started.set()
            # Hold slot so block_5 can only start via block_2's cancellation refill.
            await b4_release.wait()
        elif block.block_id == "block_5":
            b5_before_b3_and_b4 = (not b3_release.is_set()) and (not b4_release.is_set())
            b5_started.set()
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(wave1_ready.wait(), timeout=_DEADLOCK_TIMEOUT)
        b1_fail_gate.set()
        await asyncio.wait_for(b4_started.wait(), timeout=_DEADLOCK_TIMEOUT)
        # block_1 must already be FAILED when block_4 refills its slot.
        assert queue.get_block_by_id("block_1").status == TopicStatus.FAILED  # type: ignore[union-attr]
        b2_cancel_gate.set()
        await asyncio.wait_for(b5_started.wait(), timeout=_DEADLOCK_TIMEOUT)
        # block_2 must already be FAILED when block_5 refills its slot (with b3 & b4 still running).
        assert queue.get_block_by_id("block_2").status == TopicStatus.FAILED  # type: ignore[union-attr]
        b3_release.set()
        b4_release.set()
        results = await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        b1_fail_gate.set()
        b2_cancel_gate.set()
        b3_release.set()
        b4_release.set()
        await _cancel_if_running(drive_task)

    assert b4_before_b3 is True
    assert b5_before_b3_and_b4 is True
    assert [rb.block.block_id for rb in results] == [f"block_{i}" for i in range(1, 6)]
    assert [rb.block.status for rb in results] == [
        TopicStatus.FAILED,
        TopicStatus.FAILED,
        TopicStatus.COMPLETED,
        TopicStatus.COMPLETED,
        TopicStatus.COMPLETED,
    ]
    assert results[0].knowledge == ""
    assert results[1].knowledge == ""


async def test_dispatch_cap_drains_in_flight_without_cancelling_them(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Hitting ``max_dispatched`` stops new dispatches but drains in-flight tasks cleanly."""
    # safety_cap = 20 -> max_dispatched = 21.
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=1)
    queue = _make_queue(23, max_length=30)

    b1_started = asyncio.Event()
    b21_started = asyncio.Event()
    release_in_flight = asyncio.Event()
    cancelled_blocks: list[str] = []

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        queue.mark_researching(block.block_id)
        try:
            if block.block_id == "block_1":
                b1_started.set()
                await release_in_flight.wait()
            elif block.block_id == "block_21":
                b21_started.set()
                await release_in_flight.wait()
            queue.mark_completed(block.block_id)
            return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")
        except asyncio.CancelledError:
            cancelled_blocks.append(block.block_id)
            raise

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    with caplog.at_level(logging.WARNING, logger="deeptutor.agents.research.pipeline"):
        drive_task = asyncio.create_task(_drive(pipeline, queue))
        try:
            await asyncio.wait_for(b1_started.wait(), timeout=_DEADLOCK_TIMEOUT)
            await asyncio.wait_for(b21_started.wait(), timeout=_DEADLOCK_TIMEOUT)
            # Both block_1 and block_21 are still in flight while cap=21 is already reached.
            await asyncio.sleep(0)
            assert not drive_task.done()
            assert queue.get_block_by_id("block_22").status == TopicStatus.PENDING  # type: ignore[union-attr]
            assert queue.get_block_by_id("block_23").status == TopicStatus.PENDING  # type: ignore[union-attr]
            release_in_flight.set()
            results = await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
        finally:
            release_in_flight.set()
            await _cancel_if_running(drive_task)

    assert cancelled_blocks == []
    assert sum(1 for rb in results if rb.block.status == TopicStatus.COMPLETED) == 21
    assert sum(1 for rb in results if rb.block.status == TopicStatus.PENDING) == 2
    assert results[0].knowledge == "ok:block_1"
    assert results[20].knowledge == "ok:block_21"
    assert results[21].knowledge == ""
    assert results[22].knowledge == ""
    assert any("aborted after dispatching 21" in r.getMessage() for r in caplog.records)


async def test_concurrent_append_same_tick_enforces_capacity_and_parent_order() -> None:
    """Two blocks racing on APPEND in the same tick respect max_length and parent-before-child order."""
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=3, queue_max_length=4)
    queue = _make_queue(3, max_length=4)
    stream = StreamBus()
    ctx = UnifiedContext(session_id="s1", user_message="m")
    citations = _FakeCitationManager()
    both_ready = asyncio.Event()
    ready_count = 0
    go_append = asyncio.Event()
    feedbacks: dict[str, str | None] = {}

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        nonlocal ready_count
        queue.mark_researching(block.block_id)
        host = _make_block_host(
            self,
            block,
            queue,
            topic="Same-tick race",
            stream=stream,
            context=ctx,
            citations=citations,
        )
        if block.block_id in {"block_1", "block_2"}:
            ready_count += 1
            if ready_count == 2:
                both_ready.set()
            await go_append.wait()
            payload = (
                "Orchid reproduction\nPollination mechanisms"
                if block.block_id == "block_1"
                else "Statistical inference\nBayesian methods"
            )
            feedbacks[block.block_id] = await host.on_intermediate(LABEL_APPEND, payload)
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    drive_task = asyncio.create_task(_drive(pipeline, queue))
    try:
        await asyncio.wait_for(both_ready.wait(), timeout=_DEADLOCK_TIMEOUT)
        go_append.set()
        results = await asyncio.wait_for(drive_task, timeout=_DEADLOCK_TIMEOUT)
    finally:
        go_append.set()
        await _cancel_if_running(drive_task)

    assert len(queue.blocks) == 4
    assert len(results) == 4
    assert all(rb.block.status == TopicStatus.COMPLETED for rb in results)
    accepted_parents = [
        bid for bid, fb in feedbacks.items() if fb and "appended block" in fb.lower()
    ]
    rejected_parents = [bid for bid, fb in feedbacks.items() if fb and "capacity" in fb.lower()]
    assert len(accepted_parents) == 1
    assert len(rejected_parents) == 1
    winner_id = accepted_parents[0]
    child = results[-1].block
    assert child.metadata.get("parent_block_id") == winner_id
    ids = [rb.block.block_id for rb in results]
    assert ids.index(winner_id) < ids.index(child.block_id)


async def test_dispatch_cap_preserves_partial_report_metadata() -> None:
    """Truncated PENDING blocks, exceptions, and single-block cancels all surface in partial report metadata."""
    # Unbounded queue (max_length=0) -> safety_cap = 20 -> max_dispatched = 21.
    pipeline = _make_pipeline(execution_mode="parallel", max_parallel_topics=4, queue_max_length=0)
    received_blocks: list[ResearchedBlock] = []

    async def fake_research_block(
        self: ResearchPipeline, *, block: Any, queue: DynamicTopicQueue, **_kwargs: Any
    ) -> ResearchedBlock:
        if block.block_id == "block_2":
            raise RuntimeError("pre-mark failure")
        queue.mark_researching(block.block_id)
        if block.block_id == "block_7":
            raise asyncio.CancelledError("single-block cancel")
        queue.mark_completed(block.block_id)
        return ResearchedBlock(block=block, knowledge=f"ok:{block.block_id}")

    async def fake_write_report(
        self: ResearchPipeline, *, blocks: list[ResearchedBlock], **_kwargs: Any
    ) -> str:
        received_blocks.extend(blocks)
        return "PARTIAL_CAP_REPORT"

    async def fake_emit(*_args: Any, **_kwargs: Any) -> None:
        return None

    pipeline._research_block = types.MethodType(fake_research_block, pipeline)  # type: ignore[method-assign]
    pipeline._write_report = types.MethodType(fake_write_report, pipeline)  # type: ignore[method-assign]

    with patch("deeptutor.agents.research.pipeline.emit_capability_result", fake_emit):
        result = await pipeline._run_inner(
            context=UnifiedContext(session_id="s1", user_message="research"),
            topic="Topic",
            image_attachments=[],
            confirmed_outline=[SubTopicItem(title=f"T{i}") for i in range(1, 24)],
            stream=StreamBus(),
            client=None,
        )

    assert result["response"] == "PARTIAL_CAP_REPORT"
    meta = result["metadata"]
    assert meta["partial"] is True
    assert meta["block_count"] == 23
    assert meta["failed_block_count"] == 4
    assert meta["failed_block_titles"] == ["T2", "T7", "T22", "T23"]
    assert [rb.block.block_id for rb in received_blocks] == [f"block_{i}" for i in range(1, 24)]
    assert received_blocks[1].block.status == TopicStatus.FAILED
    assert received_blocks[1].knowledge == ""
    assert received_blocks[6].block.status == TopicStatus.FAILED
    assert received_blocks[6].knowledge == ""
    assert received_blocks[21].block.status == TopicStatus.PENDING
    assert received_blocks[21].knowledge == ""
    assert received_blocks[22].block.status == TopicStatus.PENDING
    assert received_blocks[22].knowledge == ""
