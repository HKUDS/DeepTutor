"""Deep Question prompts keep per-question state out of the cached prefix.

Every question of a turn runs its own ``quiz_step`` loop. Providers cache
the request prefix, so the system prompt must be byte-identical across the
questions of one turn, and the shared exploration trace + plan must come
before anything that differs per question. Likewise the explore system
prompt must not carry the per-turn output folder.
"""

from __future__ import annotations

from typing import Any

import pytest

from deeptutor.agents.question.pipeline import QuestionPipeline, QuizPair, QuizPlan, QuizTemplate
from deeptutor.core.context import TurnRuntimeContext, UnifiedContext, WorkspaceRuntimeContext
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm.config import LLMConfig

pytestmark = pytest.mark.asyncio


class _Captured(Exception):
    pass


@pytest.fixture(autouse=True)
def _stub_llm_config(monkeypatch) -> None:
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.get_llm_config",
        lambda: LLMConfig(model="test-model", api_key="test-key"),
    )


def _capture_loop(monkeypatch) -> list[list[dict[str, Any]]]:
    calls: list[list[dict[str, Any]]] = []

    async def fake_loop(*, initial_messages, **_kwargs):
        calls.append([dict(m) for m in initial_messages])
        raise _Captured

    monkeypatch.setattr("deeptutor.agents.question.pipeline.run_agentic_loop", fake_loop)
    return calls


def _context(turn: str) -> UnifiedContext:
    return UnifiedContext(
        session_id="s1",
        user_message="Quiz me on Newton's laws",
        runtime=TurnRuntimeContext(
            workspace=WorkspaceRuntimeContext(
                workspace_id="ws",
                root="/host/root",
                output_dir=f"/host/root/outputs/deep_question/s1/{turn}",
                logical_output_dir=f"outputs/deep_question/s1/{turn}",
            )
        ),
    )


_PLAN = QuizPlan(
    analysis="three angles",
    templates=[
        QuizTemplate("q_1", "first law", "choice", "easy"),
        QuizTemplate("q_2", "second law", "short_answer", "medium"),
        QuizTemplate("q_3", "third law", "concept", "hard"),
    ],
)


async def _quiz_messages(pipeline: QuestionPipeline, monkeypatch) -> list[list[dict[str, Any]]]:
    calls = _capture_loop(monkeypatch)
    context = _context("t-1")
    previous: list[QuizPair] = []
    for index, template in enumerate(_PLAN.templates):
        with pytest.raises(_Captured):
            await pipeline._quiz_one(
                template=template,
                question_number=index + 1,
                total_questions=len(_PLAN.templates),
                exploration_trace="EXPLORATION TRACE BODY",
                plan=_PLAN,
                previous_pairs=list(previous),
                image_attachments=[],
                context=context,
                stream=StreamBus(),
                client=None,
            )
        previous.append(
            QuizPair(
                question_id=template.question_id,
                question=f"generated question {index + 1}",
                question_type=template.question_type,
                correct_answer="A",
                explanation="because",
            )
        )
    return calls


@pytest.mark.parametrize("language", ["en", "zh"])
async def test_quiz_step_system_is_identical_across_questions(monkeypatch, language) -> None:
    pipeline = QuestionPipeline(language=language)
    calls = await _quiz_messages(pipeline, monkeypatch)

    systems = {call[0]["content"] for call in calls}
    assert len(calls) == 3
    assert len(systems) == 1, "quiz_step system prompt must not vary per question"
    system = systems.pop()
    assert "{" + "question_number" not in system
    assert "q_1" not in system and "first law" not in system


@pytest.mark.parametrize("language", ["en", "zh"])
async def test_quiz_step_user_puts_shared_context_first(monkeypatch, language) -> None:
    pipeline = QuestionPipeline(language=language)
    calls = await _quiz_messages(pipeline, monkeypatch)
    users = [call[1]["content"] for call in calls]

    for number, (user, template) in enumerate(zip(users, _PLAN.templates, strict=True), 1):
        trace_at = user.index("EXPLORATION TRACE BODY")
        plan_at = user.index("[q_3]")
        own_at = user.index(f"- topic: {template.topic}")
        assert trace_at < plan_at < own_at
        assert f"{number}" in user[own_at - 80 : own_at]  # "#n of 3" / "第 n/3 道"
        assert "{question_number}" not in user and "{exploration_trace}" not in user

    # Everything before the "already generated" list is the same for every
    # question, so consecutive questions share the trace + plan as prefix.
    def shared(a: str, b: str) -> int:
        n = 0
        while n < min(len(a), len(b)) and a[n] == b[n]:
            n += 1
        return n

    for a, b in zip(users, users[1:], strict=False):
        assert shared(a, b) > a.index("[q_3]")


@pytest.mark.parametrize("language", ["en", "zh"])
async def test_explore_system_is_identical_across_turns(monkeypatch, language) -> None:
    calls = _capture_loop(monkeypatch)
    pipeline = QuestionPipeline(language=language)
    for turn in ("t-1", "t-2"):
        with pytest.raises(_Captured):
            await pipeline._explore(
                context=_context(turn),
                user_message="Quiz me on Newton's laws",
                num_questions=3,
                difficulty="",
                allowed_types=[],
                per_type_counts={},
                conversation_context="",
                attachments=[],
                image_attachments=[],
                quiz_history=[],
                stream=StreamBus(),
                client=None,
            )

    (sys1, user1), (sys2, user2) = ((c[0]["content"], c[1]["content"]) for c in calls)
    assert sys1 == sys2
    assert "outputs/deep_question/s1" not in sys1
    # The standing workspace rules are still in the system prompt ...
    assert "workspace_read" in sys1
    # ... and the exact per-turn folder rides at the end of the user message.
    assert user1.rstrip().endswith("]")
    assert "outputs/deep_question/s1/t-1/" in user1.rsplit("\n\n", 1)[-1]
    assert "outputs/deep_question/s1/t-2/" in user2.rsplit("\n\n", 1)[-1]
