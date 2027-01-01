"""After a final partial grade, the missing part completes the explanation (#2249)."""

from __future__ import annotations

import json

import pytest

from deeptutor.capabilities.mastery.mode import STUDY
from deeptutor.learning import semantic_assessment
from deeptutor.learning.storage import LearningStore
from deeptutor.tools.mastery_tool import (
    MasteryAssessTool,
    MasteryBuildTool,
    MasteryDeferObjectiveTool,
)

FIRST_HALF = "A noise schedule sets how much Gaussian noise is added at each forward step."
SECOND_HALF = "The variance grows with t, so x_T is close to pure noise."
UNRELATED = "Sampling runs the learned reverse process from noise."


def _graded(item: dict) -> str:
    """The text the judge graded; several replies arrive as ordered turns (#3539)."""
    if "learner_turns" in item:
        return "\n\n".join(turn["text"] for turn in item["learner_turns"])
    return item["answer"]


@pytest.fixture
def path_id(tmp_path, monkeypatch):
    def _init(self, root_arg=None):
        self._root = tmp_path / "learning"
        self._root.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(LearningStore, "__init__", _init)
    return "partial_path"


@pytest.fixture
def judged(monkeypatch):
    """Grade an explanation correct only when it covers both halves."""
    answers: list[str] = []

    async def judge(_config, items):
        verdicts = {}
        for item in items:
            answers.append(_graded(item))
            complete = FIRST_HALF in _graded(item) and SECOND_HALF in _graded(item)
            verdicts[item["question_id"]] = semantic_assessment.Verdict(
                result="correct" if complete else "partial",
                confidence=0.95,
                feedback="Complete." if complete else "One part is missing.",
            )
        return verdicts

    monkeypatch.setattr(semantic_assessment, "judge_answers", judge)
    return answers


async def _build(path_id):
    await MasteryBuildTool().execute(
        _mastery_path_id=path_id,
        _mastery_session_mode="outline",
        path_name="Diffusion",
        modules=[
            {
                "name": "Forward process",
                "objective": "Explain how noise is added",
                "knowledge_points": [
                    {"name": "Noise schedule", "type": "concept"},
                    {"name": "Reverse process", "type": "concept"},
                ],
            }
        ],
    )
    return f"{path_id}_m0_kp0", f"{path_id}_m0_kp1"


async def _assess(path_id, kp, message, *, session="s1", turn):
    result = await MasteryAssessTool().execute(
        _mastery_path_id=path_id,
        _mastery_session_mode=STUDY,
        _session_id=session,
        _turn_id=turn,
        knowledge_point_id=kp,
        _learner_message=message,
    )
    assert result.success, result.content
    return json.loads(result.content)


@pytest.mark.asyncio
async def test_missing_part_is_graded_together_with_the_partial_explanation(path_id, judged):
    kp, _ = await _build(path_id)

    first = await _assess(path_id, kp, FIRST_HALF, turn="t1")
    assert first["result"] == "partial" and first["final"] is True

    second = await _assess(path_id, kp, SECOND_HALF, turn="t2")
    assert second["result"] == "correct" and second["mastered"] is True
    assert judged[1] == f"{FIRST_HALF}\n\n{SECOND_HALF}"

    evidence = LearningStore().load(path_id).learning_evidence
    assert [item.learner_answer for item in evidence] == [FIRST_HALF, judged[1]]

    # A pass ends it: the next explanation is graded on its own.
    await _assess(path_id, kp, UNRELATED, turn="t3")
    assert judged[2] == UNRELATED


@pytest.mark.asyncio
@pytest.mark.parametrize("interleaved", [False, True], ids=["immediate", "other-session"])
async def test_resend_after_reply_failure_reuses_the_graded_explanation(
    path_id, judged, tmp_path, monkeypatch, interleaved
):
    from deeptutor.capabilities.mastery.loop import MasteryLoopCapability
    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.services.llm.config import LLMConfig
    from deeptutor.services.path_service import PathService
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore
    from deeptutor.services.session.turn_runtime import TurnRuntimeManager

    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setattr(PathService, "_instance", PathService(workspace_root=tmp_path / "data"))
    bank = SQLiteSessionStore(tmp_path / "sessions.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: bank)
    monkeypatch.setattr(
        "deeptutor.services.llm.config.get_llm_config",
        lambda: LLMConfig(model="test", api_key="test"),
    )
    await bank.create_session(title="Study", session_id="study")
    kp, _ = await _build(path_id)
    verdicts = []

    class Tutor:
        async def execute(self, context):
            args = MasteryLoopCapability().augment_kwargs(
                "mastery_assess", {"knowledge_point_id": kp}, context
            )
            result = await MasteryAssessTool().execute(**args)
            assert result.success, result.content
            verdicts.append(json.loads(result.content)["result"])
            # The provider fails after grading the clarification but before delivering feedback.
            if len(verdicts) == 2:
                yield StreamEvent(
                    type=StreamEventType.ERROR,
                    source="mastery_path",
                    content="Unavailable",
                    metadata={"turn_terminal": True, "status": "failed", "retryable": True},
                )
            else:
                yield StreamEvent(
                    type=StreamEventType.CONTENT, source="mastery_path", content="Feedback"
                )
            yield StreamEvent(type=StreamEventType.DONE, source="mastery_path")

    runtime = TurnRuntimeManager(bank, turn_engine=Tutor())

    async def run(content=None):
        if content is None:
            _, turn = await runtime.regenerate_last_turn(
                "study", overrides={"replay_snapshot": True}
            )
        else:
            _, turn = await runtime.start_turn(
                {
                    "session_id": "study",
                    "capability": "mastery_path",
                    "mastery_path_id": path_id,
                    "mastery_session_mode": STUDY,
                    "content": content,
                }
            )
        async for _ in runtime.subscribe_turn(turn["id"]):
            pass
        return await bank.get_turn(turn["id"])

    await run(FIRST_HALF)
    failed = await run(SECOND_HALF)
    assert failed["status"] == "failed"
    complete = f"{FIRST_HALF}\n\n{SECOND_HALF}"
    expected = [FIRST_HALF, complete]
    if interleaved:
        # The latest assessment on this path need not be the one being retried.
        await bank.create_session(title="Review", session_id="review")
        await _assess(path_id, kp, UNRELATED, session="review", turn="later")
        expected.append(UNRELATED)
    before = LearningStore().load(path_id).learning_evidence
    retry = await run()
    assert retry["status"] == "completed" and retry["id"] != failed["id"]
    assert judged == expected
    assert verdicts == ["partial", "correct", "correct"]
    assert LearningStore().load(path_id).learning_evidence == before
    attempts = await bank.list_assessment_attempts("study", question_id=f"qual:{kp}")
    assert len(attempts) == 2
    card = await bank.find_notebook_entry("study", f"qual:{kp}", turn_id=failed["id"])
    assert card["user_answer"] == complete

    # Sending the same text as a new message is a separate attempt.
    await run(SECOND_HALF)
    assert judged == [*expected, SECOND_HALF]
    assert len(await bank.list_assessment_attempts("study", question_id=f"qual:{kp}")) == 3
    await runtime.close()


@pytest.mark.asyncio
async def test_repeated_partials_accumulate_without_grading_a_message_twice(path_id, judged):
    kp, _ = await _build(path_id)
    await _assess(path_id, kp, UNRELATED, turn="t1")
    await _assess(path_id, kp, FIRST_HALF, turn="t2")
    # A retried turn replays its saved verdict instead of judging again.
    await _assess(path_id, kp, FIRST_HALF, turn="t2")
    third = await _assess(path_id, kp, SECOND_HALF, turn="t3")

    assert third["result"] == "correct"
    assert judged == [
        UNRELATED,
        f"{UNRELATED}\n\n{FIRST_HALF}",
        f"{UNRELATED}\n\n{FIRST_HALF}\n\n{SECOND_HALF}",
    ]


@pytest.mark.asyncio
async def test_another_session_starts_fresh(path_id, judged):
    kp, _ = await _build(path_id)
    await _assess(path_id, kp, FIRST_HALF, turn="t1")
    await _assess(path_id, kp, SECOND_HALF, session="s2", turn="t2")
    assert judged[1] == SECOND_HALF


@pytest.mark.asyncio
async def test_moving_to_another_objective_drops_the_partial(path_id, judged):
    kp, other = await _build(path_id)
    await _assess(path_id, kp, FIRST_HALF, turn="t1")
    await _assess(path_id, other, UNRELATED, turn="t2")
    await _assess(path_id, kp, SECOND_HALF, turn="t3")
    assert judged[2] == SECOND_HALF


@pytest.mark.asyncio
async def test_deferring_the_objective_drops_the_partial(path_id, judged):
    kp, _ = await _build(path_id)
    await _assess(path_id, kp, FIRST_HALF, turn="t1")
    deferred = await MasteryDeferObjectiveTool().execute(
        _mastery_path_id=path_id,
        _mastery_session_mode=STUDY,
        _session_id="s1",
        _turn_id="t2",
        knowledge_point_id=kp,
    )
    assert deferred.success, deferred.content
    await _assess(path_id, kp, SECOND_HALF, turn="t3")
    assert judged[1] == SECOND_HALF


@pytest.mark.asyncio
async def test_an_incorrect_grade_is_not_kept(path_id, monkeypatch):
    answers: list[str] = []

    async def judge(_config, items):
        answers.extend(_graded(item) for item in items)
        verdict = semantic_assessment.Verdict(
            result="incorrect", confidence=0.95, feedback="This is not what the schedule does."
        )
        return {item["question_id"]: verdict for item in items}

    monkeypatch.setattr(semantic_assessment, "judge_answers", judge)
    kp, _ = await _build(path_id)
    await _assess(path_id, kp, UNRELATED, turn="t1")
    await _assess(path_id, kp, FIRST_HALF, turn="t2")
    assert answers[1] == FIRST_HALF


@pytest.mark.asyncio
async def test_an_expired_partial_is_dropped(path_id, judged, monkeypatch):
    from deeptutor.learning import storage

    kp, _ = await _build(path_id)
    await _assess(path_id, kp, FIRST_HALF, turn="t1")
    monkeypatch.setattr(storage, "PENDING_EXPLANATION_TTL_SECONDS", -1)
    await _assess(path_id, kp, SECOND_HALF, turn="t2")
    assert judged[1] == SECOND_HALF
