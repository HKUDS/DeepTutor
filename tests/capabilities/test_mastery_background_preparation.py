"""Slow tutoring work runs after the reply, once, and never overrides the tutor."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from deeptutor.learning import lesson_evidence, lesson_prewarm
from deeptutor.services.session.turns.post_turn import PostTurnPreparation

CONFIGS = [
    SimpleNamespace(binding="claude_code", model="claude-sonnet-5-6"),
    SimpleNamespace(binding="openai", model="gpt-6.1-terra"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("config", CONFIGS)
async def test_parallel_requests_share_one_preparation(monkeypatch, config):
    gate = asyncio.Event()

    async def slow(*args, **kwargs):
        await gate.wait()
        return {"id": "e"}

    work = AsyncMock(side_effect=slow)
    monkeypatch.setattr(lesson_evidence, "_prepare_lesson", work)
    store = SimpleNamespace(_root="r")
    first = asyncio.create_task(
        lesson_evidence.prepare_lesson(store, "p", "k", config, background=True)
    )
    await asyncio.sleep(0)
    second = asyncio.create_task(lesson_evidence.prepare_lesson(store, "p", "k", config))
    await asyncio.sleep(0)
    gate.set()
    assert await first == await second == {"id": "e"}
    assert work.await_count == 1
    assert not lesson_evidence._preparing


@pytest.mark.asyncio
async def test_focused_request_neither_waits_nor_shares(monkeypatch):
    async def work(*args, focus="", **kwargs):
        if not focus:
            await asyncio.Event().wait()
        return {"focus": focus}

    monkeypatch.setattr(lesson_evidence, "_prepare_lesson", work)
    store = SimpleNamespace(_root="r")
    running = asyncio.create_task(lesson_evidence.prepare_lesson(store, "p", "k", CONFIGS[0]))
    await asyncio.sleep(0)
    result = await asyncio.wait_for(
        lesson_evidence.prepare_lesson(store, "p", "k", CONFIGS[0], focus="2.1"), 1
    )
    assert result == {"focus": "2.1"}
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    assert not lesson_evidence._preparing


@pytest.mark.asyncio
async def test_failed_shared_attempt_is_retried_by_the_tutor(monkeypatch):
    gate = asyncio.Event()
    calls = []

    async def work(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            await gate.wait()
            raise lesson_evidence.LessonUnavailable("x")
        return {"id": "ok"}

    monkeypatch.setattr(lesson_evidence, "_prepare_lesson", work)
    store = SimpleNamespace(_root="r")
    first = asyncio.create_task(lesson_evidence.prepare_lesson(store, "p", "k", CONFIGS[0]))
    await asyncio.sleep(0)
    second = asyncio.create_task(lesson_evidence.prepare_lesson(store, "p", "k", CONFIGS[0]))
    await asyncio.sleep(0)
    gate.set()
    with pytest.raises(lesson_evidence.LessonUnavailable):
        await first
    assert await second == {"id": "ok"}


@pytest.mark.asyncio
async def test_prewarm_skips_current_evidence_and_backs_off(monkeypatch):
    lesson_prewarm._failures.clear()
    progress = SimpleNamespace(modules=[1])
    store = SimpleNamespace(load=Mock(return_value=progress), get_topic=Mock())
    monkeypatch.setattr(lesson_prewarm, "upcoming_objectives", lambda p: ["a", "b"])
    monkeypatch.setattr(lesson_evidence, "selected_scope", lambda *a: {"s": 1})
    monkeypatch.setattr(
        lesson_evidence, "cached_lesson", lambda s, p, kp, c: {"id": 1} if kp == "a" else None
    )
    prepare = AsyncMock(side_effect=lesson_evidence.LessonUnavailable("no"))
    monkeypatch.setattr(lesson_evidence, "prepare_lesson", prepare)
    for _ in range(2):
        await lesson_prewarm.prewarm_lessons(store, "p", CONFIGS[1])
    assert [call.args[2] for call in prepare.await_args_list] == ["b"]
    assert prepare.await_args.kwargs["background"] is True


@pytest.mark.asyncio
async def test_active_review_objective_is_prepared_first(monkeypatch):
    lesson_prewarm._failures.clear()
    events = [
        {"type": "tool_call", "metadata": {"args": {"knowledge_point_id": "review"}}},
        {"type": "tool_call", "metadata": {"args": {"query": "x"}}},
        {"type": "tool_result", "metadata": {}},
    ]
    active = lesson_prewarm.active_objective(events)
    store = SimpleNamespace(load=Mock(return_value=SimpleNamespace(modules=[1])), get_topic=Mock())
    monkeypatch.setattr(lesson_prewarm, "upcoming_objectives", lambda p: ["a", "b"])
    monkeypatch.setattr(lesson_prewarm, "find_knowledge_point", lambda p, k: (k, "", ""))
    monkeypatch.setattr(lesson_evidence, "selected_scope", lambda *a: {"s": 1})
    monkeypatch.setattr(lesson_evidence, "cached_lesson", lambda *a: None)
    prepare = AsyncMock()
    monkeypatch.setattr(lesson_evidence, "prepare_lesson", prepare)
    await lesson_prewarm.prewarm_lessons(store, "p", CONFIGS[1], active=active)
    assert [call.args[2] for call in prepare.await_args_list] == ["review", "a", "b"]


class Runtime(PostTurnPreparation):
    def __init__(self, build):
        self._accepting_turns = True
        self._background, self._condensing = set(), {}
        self.builder = SimpleNamespace(build=build)

    def _create_context_builder(self, *, tutoring=False):
        assert tutoring
        return self.builder


@pytest.mark.asyncio
async def test_next_turn_joins_condensation_and_shutdown_cancels(monkeypatch):
    monkeypatch.setattr(
        "deeptutor.services.workspace.activity.workspace_writer", lambda function: function
    )
    gate, done = asyncio.Event(), []

    async def build(**kwargs):
        await gate.wait()
        done.append(kwargs["leaf_message_id"])

    runtime = Runtime(build)
    start = dict(session_id="s", leaf_message_id=7, path_id="", llm_config=None, language="de")
    runtime._start_post_turn_preparation(**start)
    waiting = asyncio.create_task(runtime._await_condensation("s"))
    await asyncio.sleep(0)
    assert not waiting.done()
    gate.set()
    await waiting
    assert done == [7]
    await asyncio.sleep(0)
    assert not runtime._condensing and not runtime._background
    gate.clear()
    runtime._start_post_turn_preparation(**start)
    await asyncio.sleep(0)
    await runtime._stop_background()
    await asyncio.sleep(0)
    assert done == [7] and not runtime._background
