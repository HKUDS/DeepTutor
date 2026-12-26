"""Tests for mastery loop hooks that bind persisted pending questions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
from deeptutor.capabilities.mastery.capability import MasteryPathCapability
from deeptutor.capabilities.mastery.loop import MasteryLoopCapability
from deeptutor.capabilities.mastery.pipeline import MasteryLoopPipeline
from deeptutor.core.context import UnifiedContext
from deeptutor.learning.models import (
    InteractionStatus,
    KnowledgePoint,
    KnowledgeType,
    LearnerProfile,
    LearningModule,
    LearningProgress,
    PendingQuestion,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore
from deeptutor.runtime.stream_bus import StreamBus


def _use_store_root(monkeypatch, root: Path) -> None:
    def _init(self, root_arg=None):
        self._root = root / "learning"
        self._root.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(LearningStore, "__init__", _init)


def _context() -> UnifiedContext:
    return UnifiedContext(
        user_message="continue",
        session_id="session-1",
        metadata={"mastery_mode": True, "mastery_path_id": "path-1", "turn_id": "turn-2"},
    )


def _progress_with_objective() -> LearningProgress:
    return LearningProgress(
        book_id="path-1",
        modules=[
            LearningModule(
                id="module-1",
                name="Colours",
                order=0,
                knowledge_points=[
                    KnowledgePoint(
                        id="kp-1",
                        name="Primary colours",
                        type=KnowledgeType.CONCEPT,
                        module_id="module-1",
                    )
                ],
            )
        ],
    )


def test_mastery_assess_is_bound_to_the_answered_card() -> None:
    capability, context = MasteryLoopCapability(), _context()
    context.metadata["mastery_card_answer_question_id"] = "card-1"
    bound = capability.augment_kwargs("mastery_assess", {"knowledge_point_id": "kp-1"}, context)
    assert bound["_mastery_answer_question_id"] == "card-1"

    fallback = _context()
    fallback.metadata["mastery_card_grade"] = {"question_id": "card-2"}
    bound = capability.augment_kwargs("mastery_assess", {"knowledge_point_id": "kp-1"}, fallback)
    assert bound["_mastery_answer_question_id"] == "card-2"

    unbound = capability.augment_kwargs(
        "mastery_assess", {"knowledge_point_id": "kp-1"}, _context()
    )
    assert unbound["_mastery_answer_question_id"] == ""


@pytest.mark.parametrize("case", ["explanation", "ready", "retried", "rebound", "delivered"])
def test_settlement_delivery_requires_fresh_quiz_preparation_receipt(case, tmp_path, monkeypatch):
    _use_store_root(monkeypatch, tmp_path)
    LearningStore().save(_progress_with_objective())
    context, capability = _context(), MasteryLoopCapability()
    if case != "explanation":
        capability.augment_kwargs("mastery_quiz", {}, context)
    prepared = capability.augment_kwargs("mastery_prepare_lesson", {}, context)
    prepared["_bind_lesson_objective"]("kp-1")
    if case == "retried":
        capability.augment_kwargs("mastery_quiz", {}, context)
    elif case == "rebound":
        context.metadata["mastery_path_id"] = "another-path"
    elif case == "delivered":
        context.extension("mastery")["card_posted"] = True
    recovery = capability.settlement_recovery(context)
    if case == "ready":
        assert recovery is not None and recovery[1] == ("mastery_quiz",)
        # Even a later fresh preparation cannot purchase another final round.
        prepared["_bind_lesson_objective"]("kp-1")
        assert capability.settlement_recovery(context) is None
    else:
        assert recovery is None


def test_settlement_delivery_survives_settlement_phase_non_evidence_writes(tmp_path, monkeypatch):
    """Issue #2860: writes made during the settlement phase itself.

    The tutor re-prepares the lesson at the end of exploration, then during
    the settlement rounds records the delivered explanation
    (``mastery_note_explained``) and a learner profile update — each a benign
    write that increments ``progress.version`` without touching the prepared
    evidence. Recovery must survive successive version bumps, or a valid turn
    is discarded as ``capability_incomplete`` after the repair already
    succeeded.
    """
    _use_store_root(monkeypatch, tmp_path)
    progress = _progress_with_objective()
    progress.lesson_evidence["kp-1"] = {"id": "ev-1"}
    store = LearningStore()
    store.save(progress)
    context, capability = _context(), MasteryLoopCapability()
    capability.augment_kwargs("mastery_quiz", {}, context)
    prepared = capability.augment_kwargs("mastery_prepare_lesson", {}, context)
    prepared["_bind_lesson_objective"]("kp-1")
    evidence_id = str(store.load("path-1").lesson_evidence["kp-1"]["id"])

    def note_explained(tx):
        tx.touch()
        tx.progress.explained_objectives["kp-1"] = {
            "summary": "explained",
            "coverage": "partial",
        }

    def record_profile(tx):
        tx.touch()
        if tx.progress.learner_profile is None:
            tx.progress.learner_profile = LearnerProfile()
        tx.progress.learner_profile.preferences = "slower steps"

    store.mutate("path-1", note_explained)
    store.mutate("path-1", record_profile)
    progress = store.load("path-1")
    receipt_version = progress.version
    assert receipt_version >= 2
    assert progress.lesson_evidence["kp-1"]["id"] == evidence_id

    recovery = capability.settlement_recovery(context)
    assert recovery is not None and recovery[1] == ("mastery_quiz",)


def test_settlement_recovery_rejection_is_logged(caplog, tmp_path, monkeypatch):
    """A rejected receipt must leave a visible trace (#2860).

    Silence was how the aborted recovery stayed undiagnosable: the turn just
    ended in ``capability_incomplete`` with nothing on record about why.
    """
    import logging

    _use_store_root(monkeypatch, tmp_path)
    LearningStore().save(_progress_with_objective())
    context, capability = _context(), MasteryLoopCapability()
    capability.augment_kwargs("mastery_quiz", {}, context)
    prepared = capability.augment_kwargs("mastery_prepare_lesson", {}, context)
    prepared["_bind_lesson_objective"]("kp-1")
    # Replace the prepared evidence: a genuine source conflict.
    store = LearningStore()
    store.mutate(
        "path-1",
        lambda tx: (
            tx.touch(),
            tx.progress.lesson_evidence.update({"kp-1": {"id": "ev-replaced"}}),
        ),
    )
    with caplog.at_level(logging.INFO, logger="deeptutor.capabilities.mastery.loop"):
        assert capability.settlement_recovery(context) is None
    assert any("settlement recovery" in record.getMessage().lower() for record in caplog.records)


@pytest.mark.parametrize(
    ("mutation", "expect_recovery"),
    [
        ("non_evidence_write", True),
        ("evidence_replaced", False),
        ("evidence_cleared", False),
        ("objective_advanced", False),
        ("legacy_version_bump", False),
    ],
)
def test_settlement_delivery_tracks_lesson_evidence_id_across_non_evidence_writes(
    mutation, expect_recovery, tmp_path, monkeypatch
):
    _use_store_root(monkeypatch, tmp_path)
    progress = LearningProgress(
        book_id="path-1",
        modules=[
            LearningModule(
                id="module-1",
                name="Colours",
                order=0,
                knowledge_points=[
                    KnowledgePoint(
                        id="kp-1",
                        name="Primary colours",
                        type=KnowledgeType.CONCEPT,
                        module_id="module-1",
                    ),
                    KnowledgePoint(
                        id="kp-2",
                        name="Secondary colours",
                        type=KnowledgeType.CONCEPT,
                        module_id="module-1",
                    ),
                ],
            )
        ],
        lesson_evidence={} if mutation == "legacy_version_bump" else {"kp-1": {"id": "ev-1"}},
    )
    store = LearningStore()
    store.save(progress)
    context, capability = _context(), MasteryLoopCapability()
    capability.augment_kwargs("mastery_quiz", {}, context)
    prepared = capability.augment_kwargs("mastery_prepare_lesson", {}, context)
    prepared["_bind_lesson_objective"]("kp-1")

    before_version = store.load("path-1").version

    def mutate(tx):
        tx.touch()
        if mutation in {"non_evidence_write", "legacy_version_bump"}:
            tx.progress.explained_objectives["kp-1"] = {"summary": "explained"}
        elif mutation == "evidence_replaced":
            tx.progress.lesson_evidence["kp-1"] = {"id": "ev-2"}
        elif mutation == "evidence_cleared":
            tx.progress.lesson_evidence.pop("kp-1", None)
        elif mutation == "objective_advanced":
            tx.progress.qualitative_mastery["kp-1"] = True

    store.mutate("path-1", mutate)
    assert store.load("path-1").version == before_version + 1
    if mutation == "objective_advanced":
        from deeptutor.learning.policy import next_objective

        assert next_objective(store.load("path-1")).knowledge_point_id == "kp-2"
    recovery = capability.settlement_recovery(context)
    if expect_recovery:
        assert recovery is not None and recovery[1] == ("mastery_quiz",)
    else:
        assert recovery is None


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [None, "path", "session", "turn"])
async def test_mastery_source_presentation_callback_is_server_bound(changed, monkeypatch):
    context, capability = _context(), MasteryLoopCapability()
    calls = []

    def present(_self, path_id, sources, purpose, **kwargs):
        calls.append((path_id, sources, purpose, kwargs))
        return sources

    monkeypatch.setattr(LearningService, "present_sources", present)
    bound = capability.augment_kwargs(
        "rag",
        {"_mastery_source_context": False, "_present_mastery_sources": "model-supplied"},
        context,
    )
    assert bound["_mastery_source_context"] is True
    if changed == "path":
        context.metadata["mastery_path_id"] = "other"
    elif changed == "session":
        context.session_id = "other"
    elif changed == "turn":
        context.metadata["turn_id"] = "other"
    if changed:
        with pytest.raises(ValueError, match="context changed"):
            await bound["_present_mastery_sources"]([{"source_ref": "synthetic"}], "teaching")
        assert calls == []
    else:
        sources = [{"source_ref": "synthetic"}]
        assert await bound["_present_mastery_sources"](sources, "teaching") == sources
        assert calls == [
            ("path-1", sources, "teaching", {"session_id": "session-1", "turn_id": "turn-2"})
        ]


_GRADED_REVIEW = """回答正确！你选择的 C 正是 Agentic RAG 的核心做法。

我们逐个看其他选项为什么不对：
- A. 直接返回“没找到”就结束，等于放弃了自愈能力。
- B. 无脑降低相似度阈值，会把噪声也召回进来。
- D. goto 语句与 Agentic 架构无关，是干扰项。

接下来我们看下一个知识点。"""


def test_graded_review_may_finish_in_prose():
    """Feedback on a graded answer is the reply, not a question in disguise.

    Reviewing the options one by one matches the plain-text-quiz heuristic
    exactly, and a rejected finish is discarded — so guarding it here left the
    learner with a mastery_grade card and no explanation at all.
    """
    capability = MasteryLoopCapability()
    context = _context()

    context.extension("mastery")["quiz_awaiting_grade"] = True
    capability.augment_kwargs("mastery_grade", {}, context)

    assert capability.finish_instruction(context, _GRADED_REVIEW) is None


def test_open_question_still_allows_answering_the_learner():
    """A learner who asks something instead of answering deserves an answer.

    The card is already in front of them, so an open interaction is not proof
    that the tutor skipped a step — and the guard used to end such a turn in
    silence.
    """
    capability = MasteryLoopCapability()
    context = _context()

    context.extension("mastery")["quiz_awaiting_grade"] = True

    assert capability.finish_instruction(context, "会的，路由失败时它会重写查询再试。") is None


def test_open_question_allows_option_by_option_discussion():
    """Discussing the open question does not force grading or a new card."""
    capability = MasteryLoopCapability()
    context = _context()

    context.extension("mastery")["quiz_awaiting_grade"] = True

    instruction = capability.finish_instruction(context, _GRADED_REVIEW)
    assert instruction is None


def test_choice_prose_does_not_force_a_card():
    """Choice-shaped text is ordinary dialogue until a quiz tool is called."""
    instruction = MasteryLoopCapability().finish_instruction(_context(), _GRADED_REVIEW)
    assert instruction is None


def test_question_wording_does_not_force_a_tool():
    """A colon or question wording must not trigger mandatory tool work."""
    instruction = MasteryLoopCapability().finish_instruction(
        _context(), "让我们通过这道题来看看你对状态定义的掌握程度："
    )
    assert instruction is None


@pytest.mark.parametrize(
    "reply",
    [
        "所以这条 KP 我要考的不是「README 该有哪些章节」——那部分你已经做对了。"
        "是排序和取舍：给那个不跑项目的读者，第一样该补什么。四个选项，选一个。",
        "Four options, choose one.",
    ],
)
def test_choice_wording_does_not_control_turn_completion(reply: str) -> None:
    """Choice wording alone does not establish a pending tool operation."""
    instruction = MasteryLoopCapability().finish_instruction(_context(), reply)
    assert instruction is None


def test_existing_question_can_remind_learner_to_choose() -> None:
    """A card posted in an earlier turn is still available to answer."""
    context = _context()
    context.extension("mastery")["quiz_awaiting_grade"] = True
    assert MasteryLoopCapability().finish_instruction(context, "四个选项，选一个。") is None


@pytest.mark.parametrize(
    "reply",
    [
        "按老规矩先探一题：凭印象选就行——这题考的是它俩的区别。",
        "那就先把探底那道题放上来——凭印象选就好。",
        "这次的卡片我直接开出来——就是探底那道。",
        "卡片这次重开一遍，题面我直接写在题干里了。",
        "好，这次的卡片我直接重开一遍，一步一步来。",
        "卡片这次真挂上了。" + "冒泡排序比较相邻两个元素。" * 25,
        "卡片就在下面，选一个字母就行。",
        "卡片已经生成了，直接作答就行。",
        "这次把卡片放好了，请选择答案。",
        "上次卡片没有生成，这次我把卡片重新发出来。",
        "I've posted the question card below. Choose an option.",
        "The quiz card is ready below. Choose an option.",
        "I have reopened the card. Choose an option.",
    ],
)
def test_card_wording_does_not_control_turn_completion(reply: str) -> None:
    """Mentioning a card cannot force the tutor away from a discussion."""
    context = _context()
    # A previous grade must not exempt a promise to pose the next question.
    context.metadata["mastery_card_grade"] = {"is_correct": True}
    instruction = MasteryLoopCapability().finish_instruction(context, reply)
    assert instruction is None


@pytest.mark.parametrize(
    "reply",
    [
        "上次卡片没有生成，这次先讲冒泡排序。",
        "卡片没有放上来，我先说明原因。",
        "这次不会把卡片放上来，先讲概念。",
        "如果卡片放上来了，就可以作答。",
        "等讲完知识点，再把卡片放上来。",
        "学完以后，我会把卡片放上来。",
        "卡片暂时无法放上来，我先说明原因。",
        "卡片放上来失败了，请稍后重试。",
        "上一轮我把卡片放上来了，这次解释答案。",
        "你说卡片放上来了，但我没有看到。",
        "你看到卡片放上来了吗？",
        "“卡片就在下面”这句话不能证明出题成功。",
        "> 卡片就在下面\n\n这是之前回复的引用。",
        "```text\n卡片就在下面\n```\n\n这是日志示例。",
        "I have not posted the question card yet.",
        "If the quiz card is ready below, answer it.",
        "Earlier I posted the question card. Now let us review your answer.",
        "冒泡排序通过交换相邻元素完成排序。",
    ],
)
def test_card_discussion_is_not_a_delivery_claim(reply: str) -> None:
    """Negation, quotation, history and teaching must still finish normally."""
    assert MasteryLoopCapability().finish_instruction(_context(), reply) is None


def test_card_delivery_claim_uses_success_not_argument_binding() -> None:
    """Binding a quiz is not success; only the tool's success callback is."""
    context = _context()
    capability = MasteryLoopCapability()
    kwargs = capability.augment_kwargs("mastery_quiz", {}, context)
    reply = "卡片这次重开一遍。"
    assert capability.finish_instruction(context, reply) is not None
    kwargs["_end_turn_on_card"]()
    assert capability.finish_instruction(context, reply) is None


def test_card_delivery_claim_does_not_guard_plain_chat() -> None:
    assert MasteryLoopCapability().finish_instruction(UnifiedContext(), "卡片就在下面。") is None


@pytest.mark.parametrize(
    "reply", ["Done.", "请继续。", "", "出题失败，请稍后重试。", _GRADED_REVIEW]
)
@pytest.mark.parametrize("graded", [False, True])
def test_selected_quiz_requires_success_regardless_of_final_text(reply: str, graded: bool) -> None:
    """A selected quiz is an obligation even if a later grade clears awaiting state."""
    context = _context()
    capability = MasteryLoopCapability()
    kwargs = capability.augment_kwargs("mastery_quiz", {}, context)
    if graded:
        capability.augment_kwargs("mastery_grade", {}, context)
        context.metadata["mastery_card_grade"] = {"is_correct": True}
    instruction = capability.finish_instruction(context, reply)
    assert instruction is not None
    assert "no question card was successfully posted" in instruction
    kwargs["_end_turn_on_card"]()
    assert capability.finish_instruction(context, "Done.") is None


def test_quiz_obligation_does_not_leak_into_another_turn() -> None:
    """A failed quiz in one context does not require a quiz in another."""
    capability = MasteryLoopCapability()
    capability.augment_kwargs("mastery_quiz", {}, _context())
    other_turn = _context()
    other_turn.metadata["turn_id"] = "turn-3"
    capability.augment_kwargs("mastery_status", {}, other_turn)
    assert capability.finish_instruction(other_turn, "先解释一下冒泡排序。") is None


def _grade_round(capability, context, *, prose: str = "") -> None:
    """One model round that calls mastery_grade, and the verdict it returns."""
    capability.tool_round_output_policy(context, prose, ("mastery_grade",))
    capability.augment_kwargs("mastery_grade", {}, context)["_grade_recorded"]()


def _quiz_round(capability, context, *, prose: str = "") -> bool:
    """Whether the quiz this round would be sent back for feedback first."""
    capability.tool_round_output_policy(context, prose, ("mastery_quiz",))
    claim = capability.augment_kwargs("mastery_quiz", {}, context)["_comment_on_grade_first"]
    return claim()


def test_silent_quiz_after_a_grade_is_sent_back_once():
    """#3330: grade, then a next card in a round with no word to the learner.

    The event order from the report: the grade round and the quiz round are
    separate model calls and neither carries prose. The first quiz is sent back
    for feedback; the retry is not, so the card is still posed exactly once.
    """
    capability = MasteryLoopCapability()
    context = _context()

    _grade_round(capability, context)
    assert _quiz_round(capability, context) is True
    assert _quiz_round(capability, context) is False


def test_binding_a_quiz_does_not_spend_the_refusal():
    """The dispatcher may bind a quiz more than once before it runs.

    Only running it spends the one-shot refusal, so a re-bound call still
    carries it.
    """
    capability = MasteryLoopCapability()
    context = _context()

    _grade_round(capability, context)
    first = capability.augment_kwargs("mastery_quiz", {}, context)
    second = capability.augment_kwargs("mastery_quiz", {}, context)
    assert second["_comment_on_grade_first"]() is True
    assert first["_comment_on_grade_first"]() is False


def test_feedback_after_the_grade_lets_the_next_card_through():
    capability = MasteryLoopCapability()
    context = _context()

    _grade_round(capability, context)
    assert (
        _quiz_round(capability, context, prose="空结果的解释是对的，接下来练习参数校验。") is False
    )


def test_prose_before_the_verdict_is_not_feedback_on_it():
    """Text written in the grading round precedes the result it would discuss."""
    capability = MasteryLoopCapability()
    context = _context()

    _grade_round(capability, context, prose="Let me check your answer.")
    assert _quiz_round(capability, context) is True


def test_a_quiz_without_a_grade_this_turn_is_not_held_back():
    capability = MasteryLoopCapability()
    context = _context()

    assert _quiz_round(capability, context) is False
    # A grade that was selected but returned no verdict asks for nothing either.
    capability.augment_kwargs("mastery_grade", {}, context)
    assert _quiz_round(capability, context) is False


def test_tool_round_prose_is_never_reclassified():
    capability = MasteryLoopCapability()
    context = _context()

    assert capability.tool_round_output_policy(context, "Nice work.", ("mastery_quiz",)) == ""
    assert capability.tool_round_output_policy(UnifiedContext(), "", ("mastery_quiz",)) == ""


def test_runtime_grading_also_frees_the_review_to_finish():
    """A ruling the runtime made counts as this turn having graded.

    A card answer is graded before the turn starts, so the tutor never calls
    ``mastery_grade`` for it — and reading only the tool-call flag put the
    option-by-option review that follows back under the plain-text-quiz guard,
    which discards it.
    """
    context = _context()
    context.metadata["mastery_card_grade"] = {"is_correct": True, "result": {}}

    assert MasteryLoopCapability().finish_instruction(context, _GRADED_REVIEW) is None


def test_reviewing_a_graded_attempt_is_not_an_announcement():
    """Discussing the question just graded must not be read as promising one."""
    capability = MasteryLoopCapability()
    context = _context()

    context.extension("mastery")["quiz_awaiting_grade"] = True
    capability.augment_kwargs("mastery_grade", {}, context)

    assert capability.finish_instruction(context, "这道题的关键在于闭环反馈，你抓住了。") is None


def test_seed_hands_the_tutor_a_ruling_it_did_not_have_to_make():
    """The turn opens with the verdict already reached.

    A card answer is graded at turn start, so without this the tutor would
    open on a bare "C" with no open question to pair it with — and nothing
    left to grade.
    """
    context = _context()
    context.metadata["mastery_card_grade"] = {
        "is_correct": True,
        "mastered": False,
        "result": {"question_id": "q-1", "learner_answer": "C", "explanation": "why"},
    }

    seed = MasteryLoopCapability().pre_loop_seed(context)

    assert "already graded" in seed
    assert "correct" in seed
    assert "do not call mastery_grade" in seed
    assert "mastery_quiz" in seed


def test_seed_is_silent_when_the_turn_graded_nothing():
    assert MasteryLoopCapability().pre_loop_seed(_context()) == ""


def test_seed_tells_the_tutor_the_declined_question_is_already_gone():
    """A skipped card is settled before the turn starts, like a graded one.

    The tutor otherwise reads "let's skip this question", calls
    ``mastery_skip_question`` to find nothing open, and — not knowing the
    question was dropped — is liable to pose it again.
    """
    context = _context()
    context.metadata["mastery_card_skip"] = {"skipped": True, "question_id": "q-1"}

    seed = MasteryLoopCapability().pre_loop_seed(context)

    assert "already dropped it" in seed
    assert "do not call mastery_skip_question" in seed
    assert "no mastery credit" in seed


def test_seed_ignores_a_skip_that_dropped_nothing():
    context = _context()
    context.metadata["mastery_card_skip"] = {"skipped": False, "question_id": "q-1"}

    assert MasteryLoopCapability().pre_loop_seed(context) == ""


def test_ask_user_is_left_alone_in_mastery_mode(tmp_path, monkeypatch):
    """A clarifying card stays the card the tutor wrote.

    It used to be rewritten into whatever question the engine held open, on the
    theory that any card in this mode was really a quiz. Now the graded ones
    are posed by ``mastery_quiz``, so a card reaching ``ask_user`` is a
    clarifying question — and an open question no longer means the learner is
    mid-answer, since they are free to ask something else instead.
    """
    _use_store_root(monkeypatch, tmp_path)
    progress = _progress_with_objective()
    progress.pending_question = PendingQuestion(
        question_id="engine-question",
        knowledge_point_id="kp-1",
        prompt="Which colour is primary?",
        question_type="choice",
        options=["A: red", "B: green"],
        expected_answer="A",
    )
    LearningStore().save(progress)

    authored = {
        "questions": [
            {
                "id": "clarify-1",
                "prompt": "Which module do you want to revisit?",
                "options": [
                    {"label": "Routing", "description": "Start here (Recommended)"},
                    {"label": "Reranking", "description": "The later one"},
                ],
            }
        ]
    }

    assert MasteryLoopCapability().augment_kwargs("ask_user", authored, _context()) == authored


def test_read_source_is_owned_and_reads_the_topic_index_on_demand():
    """The tutor may call read_source itself; it must never see chat's index.

    ``read_source`` has to be mounted directly (not left to chat's
    explore_context pre-pass) so the model decides when to read a topic
    material instead of every material being force-read up front. Wiring it
    from ``source_index`` instead of ``mastery_topic_source_index`` would
    silently re-couple mastery to whatever a plain chat turn attached.
    """
    assert "read_source" in MasteryLoopCapability.owned_tools

    context = _context()
    context.metadata["source_index"] = {"nb-other": "unrelated chat attachment"}
    context.metadata["mastery_topic_source_index"] = {"bk-path-1-ch1": "chapter one text"}

    kwargs = MasteryLoopCapability().augment_kwargs(
        "read_source", {"source_id": "bk-path-1-ch1"}, context
    )

    assert kwargs["source_index"] == {"bk-path-1-ch1": "chapter one text"}


def test_navigation_tools_learn_which_topic_the_turn_is_tutoring():
    """A hand-off card must be able to tell "elsewhere" from "right here".

    The four navigation tools stay mounted inside a mastery session because
    sending the learner to another topic mid-course is a real thing to want.
    They just had no way to see the topic this conversation is already
    teaching, so a card could point back at it (#1412).
    """
    context = _context()

    bound = MasteryLoopCapability().augment_kwargs(
        "mastery_new_session", {"path_id": "path-1"}, context
    )

    assert bound["_tutoring_path_id"] == "path-1"


@pytest.mark.asyncio
async def test_mastery_sync_carries_provenance_to_question_bank(tmp_path, monkeypatch) -> None:
    from deeptutor.capabilities.mastery.tools import (
        _sync_mastery_attempt_to_question_bank,
    )
    import deeptutor.services.session as session_package
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    store = SQLiteSessionStore(db_path=tmp_path / "sessions.db")
    monkeypatch.setattr(session_package, "get_sqlite_session_store", lambda: store)
    await store.create_session(session_id="session-1", title="Mastery")
    pending = PendingQuestion(
        question_id="stable-question",
        knowledge_point_id="kp-1",
        prompt="Which colour?",
        question_type="choice",
        expected_answer="B",
        options=["A: red", "B: blue"],
    )

    await _sync_mastery_attempt_to_question_bank(
        path_id="path-1",
        session_id="session-1",
        turn_id="turn-1",
        pending=pending,
        user_answer="A",
        is_correct=False,
        choice_options={"A": "red", "B": "blue"},
        correct_answer="B",
        material_title="Path A",
        section_title="Primary colours",
    )

    entries = await store.list_notebook_entries(source="mastery_path")
    assert entries["total"] == 1
    entry = entries["items"][0]
    assert entry["material_id"] == "path-1"
    assert entry["material_title"] == "Path A"
    assert entry["section_id"] == "kp-1"
    assert entry["section_title"] == "Primary colours"
    assert entry["resolved"] is False


@pytest.mark.asyncio
async def test_direct_capability_call_holds_path_lease(tmp_path, monkeypatch):
    _use_store_root(monkeypatch, tmp_path)
    observed = {}

    async def _observe_lease(_pipeline, context, _stream):
        observed["lease"] = LearningStore().get_path_lease(context.metadata["mastery_path_id"])

    monkeypatch.setattr(MasteryLoopPipeline, "run", _observe_lease)
    context = _context()

    await MasteryPathCapability().run(context, StreamBus())

    lease = observed["lease"]
    assert lease is not None
    assert lease.session_id == "session-1"
    assert lease.turn_id == "turn-2"
    assert LearningStore().get_path_lease("path-1") is None
    assert LearningStore().list_session_ids("path-1") == ["session-1"]


def test_only_path_switching_tools_get_a_handle_on_the_live_binding(tmp_path, monkeypatch):
    """The binder is the one thing that can move a turn between paths."""
    _use_store_root(monkeypatch, tmp_path)
    LearningStore().save(_progress_with_objective())
    capability = MasteryLoopCapability()
    context = _context()

    status_kwargs = capability.augment_kwargs("mastery_status", {}, context)
    switch_kwargs = capability.augment_kwargs("mastery_switch", {"path_id": "other"}, context)

    assert "_bind_active_path" not in status_kwargs
    assert status_kwargs["_mastery_path_id"] == "path-1"
    assert callable(switch_kwargs["_bind_active_path"])

    switch_kwargs["_bind_active_path"]("other")
    assert context.metadata["mastery_path_id"] == "other"
    # And the next tool call on this turn follows the new binding.
    assert capability.augment_kwargs("mastery_status", {}, context)["_mastery_path_id"] == "other"


# ---- reads must not create paths (#909) --------------------------------------


def _built_path(path_id: str, name: str = "Algebra") -> LearningProgress:
    return LearningProgress(
        book_id=path_id,
        modules=[
            LearningModule(
                id="m1",
                name=name,
                order=0,
                knowledge_points=[
                    KnowledgePoint(
                        id=f"{path_id}-kp1",
                        name="slope",
                        type=KnowledgeType.CONCEPT,
                        module_id="m1",
                    )
                ],
            )
        ],
    )


@pytest.mark.asyncio
async def test_status_on_unknown_path_creates_nothing(tmp_path, monkeypatch):
    """A conversation that merely asks about its progress must leave no path.

    The turn's path id falls back to the conversation's own scratch id, so a
    creating read manufactured one empty path per fresh mastery chat (#909).
    """
    from deeptutor.capabilities.mastery.tools import MasteryStatusTool

    _use_store_root(monkeypatch, tmp_path)
    scratch_id = "unified_session_1787032617956"

    result = await MasteryStatusTool().execute(_mastery_path_id=scratch_id)

    assert json.loads(result.content)["status"] == "empty"
    assert LearningStore().list_all() == []
    assert LearningStore().exists(scratch_id) is False


@pytest.mark.asyncio
async def test_status_points_at_existing_paths_before_offering_to_build(tmp_path, monkeypatch):
    """With paths built elsewhere, the tutor must look for them, not replace them."""
    from deeptutor.capabilities.mastery.tools import MasteryStatusTool

    _use_store_root(monkeypatch, tmp_path)
    LearningStore().save(_built_path("algebra-101"))

    result = await MasteryStatusTool().execute(_mastery_path_id="unified_session_123")

    payload = json.loads(result.content)
    assert payload["status"] == "empty"
    assert "mastery_paths" in payload["message"] and "mastery_switch" in payload["message"]
    # Still no path invented for this conversation.
    assert LearningStore().list_all() == ["algebra-101"]


@pytest.mark.asyncio
async def test_status_asks_which_path_when_several_could_be_meant(tmp_path, monkeypatch):
    """Picking one for the learner is how a conversation lands on the wrong course."""
    from deeptutor.capabilities.mastery.tools import MasteryStatusTool

    _use_store_root(monkeypatch, tmp_path)
    LearningStore().save(_built_path("japanese-n2"))
    LearningStore().save(_built_path("english-writing"))

    result = await MasteryStatusTool().execute(_mastery_path_id="unified_session_123")

    message = json.loads(result.content)["message"]
    assert "ask the learner" in message and "do not pick for them" in message


@pytest.mark.asyncio
async def test_status_reports_no_paths_at_all_when_the_learner_has_none(tmp_path, monkeypatch):
    """The build prompt stays for a genuinely empty learner."""
    from deeptutor.capabilities.mastery.tools import MasteryStatusTool

    _use_store_root(monkeypatch, tmp_path)

    payload = json.loads((await MasteryStatusTool().execute(_mastery_path_id="fresh")).content)

    assert "mastery_build" in payload["message"]
    assert "mastery_switch" not in payload["message"]


@pytest.mark.asyncio
async def test_recording_tools_refuse_an_unbuilt_path_without_creating_it(tmp_path, monkeypatch):
    """quiz / grade / assess report the real problem instead of half-creating."""
    from deeptutor.capabilities.mastery.tools import (
        MasteryAssessTool,
        MasteryGradeTool,
        MasteryQuizTool,
    )

    _use_store_root(monkeypatch, tmp_path)

    quiz = await MasteryQuizTool().execute(
        _mastery_path_id="ghost",
        knowledge_point_id="kp-1",
        question="q?",
        expected_answer="a",
    )
    assess = await MasteryAssessTool().execute(
        _mastery_path_id="ghost", knowledge_point_id="kp-1", passed=True
    )
    grade = await MasteryGradeTool().execute(_mastery_path_id="ghost", answer="a")

    for result in (quiz, assess, grade):
        assert result.success is False
        assert "mastery_paths" in result.content
    assert LearningStore().list_all() == []


@pytest.mark.asyncio
async def test_a_switch_and_a_build_in_one_round_land_on_the_switched_path(tmp_path, monkeypatch):
    """The regression behind "my paths contaminate each other".

    Every tool call in a round has its arguments bound before any of them runs,
    so a ``mastery_switch`` + ``mastery_build`` round used to rebuild the map of
    the path the conversation was *leaving*: the learner edited path B's map and
    watched path A's map change instead. Driven through the real dispatcher so
    the ordering contract, not just the tool, is under test.
    """
    from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls

    _use_store_root(monkeypatch, tmp_path)
    LearningStore().save(_built_path("path-a", name="Path A"))
    LearningStore().save(_built_path("path-b", name="Path B"))

    context = UnifiedContext(
        user_message="switch to path B and rebuild its map",
        session_id="session-1",
        metadata={"mastery_mode": True, "mastery_path_id": "path-a", "turn_id": "turn-1"},
    )
    capability = MasteryLoopCapability()
    pipeline = AgenticChatPipeline(language="en")

    await dispatch_tool_calls(
        tool_calls=[
            {
                "id": "c1",
                "name": "mastery_build",
                "arguments": json.dumps(
                    {
                        "mode": "replace",
                        "modules": [
                            {
                                "name": "Rebuilt module",
                                "knowledge_points": [{"name": "New objective"}],
                            }
                        ],
                    }
                ),
            },
            {"id": "c2", "name": "mastery_switch", "arguments": '{"path_id": "path-b"}'},
        ],
        context=context,
        stream=StreamBus(),
        source="chat",
        stage="responding",
        iteration_index=0,
        kwarg_augmenter=pipeline._augment_tool_kwargs,
        rebinding_tools=frozenset(capability.rebinding_tools),
    )

    store = LearningStore()
    assert [m.name for m in store.load("path-b").modules] == ["Rebuilt module"]
    # The path the turn started on is untouched.
    assert [m.name for m in store.load("path-a").modules] == ["Path A"]


@pytest.mark.asyncio
async def test_a_mode_switch_and_a_quiz_in_one_round_use_the_new_mode(tmp_path, monkeypatch):
    """The regression behind "it asked a question, then answered it itself".

    ``mastery_mode`` repoints the turn exactly the way ``mastery_switch`` does,
    but it was not declared to the dispatcher as a rebinding tool — so it ran
    in the concurrent batch and ``mastery_quiz`` kept the mode bound before the
    switch. The prompt asks for precisely this round ("switch and get on with
    it"), and "继续学" at the end of an outline sitting produces it, so the
    quiz was refused for being in ``outline`` in the same round that left it.

    The tutor had already streamed the lead-in, no card appeared, and the turn
    carried on — which is one of the ways the question ends up answered in
    prose next to no card at all.
    """
    from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls

    _use_store_root(monkeypatch, tmp_path)
    LearningStore().save(_built_path("path-a"))

    context = UnifiedContext(
        user_message="let's start studying",
        session_id="session-1",
        metadata={
            "mastery_mode": True,
            "mastery_path_id": "path-a",
            "mastery_session_mode": "outline",
            "turn_id": "turn-1",
        },
    )
    capability = MasteryLoopCapability()
    pipeline = AgenticChatPipeline(language="en")

    results = await dispatch_tool_calls(
        tool_calls=[
            {
                "id": "c1",
                "name": "mastery_quiz",
                "arguments": json.dumps(
                    {
                        "knowledge_point_id": "path-a-kp1",
                        "question": "What is slope?",
                        "expected_answer": "rise over run",
                    }
                ),
            },
            {"id": "c2", "name": "mastery_mode", "arguments": '{"mode": "study"}'},
        ],
        context=context,
        stream=StreamBus(),
        source="chat",
        stage="responding",
        iteration_index=0,
        kwarg_augmenter=pipeline._augment_tool_kwargs,
        rebinding_tools=frozenset(capability.rebinding_tools),
    )

    quiz = next(message for message in results.tool_messages if message.get("tool_call_id") == "c1")
    assert "belongs to the" not in str(quiz.get("content", "")), quiz
    assert context.metadata["mastery_session_mode"] == "study"


@pytest.mark.asyncio
async def test_a_mode_switch_does_not_rebind_away_the_feedback_refusal(tmp_path, monkeypatch):
    """#3330 through the real dispatcher, in a round that re-binds the quiz.

    A grade is recorded, then the next round says nothing to the learner and
    calls ``mastery_mode`` together with ``mastery_quiz``. The dispatcher binds
    the whole round, runs the mode switch, then binds the quiz again; the
    refusal must survive that second bind, or the next card goes out with no
    word about the graded answer.
    """
    from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls

    _use_store_root(monkeypatch, tmp_path)
    LearningStore().save(_built_path("path-a"))

    context = UnifiedContext(
        user_message="继续",
        session_id="session-1",
        metadata={
            "mastery_mode": True,
            "mastery_path_id": "path-a",
            "mastery_session_mode": "study",
            "turn_id": "turn-1",
        },
    )
    capability = MasteryLoopCapability()
    pipeline = AgenticChatPipeline(language="en")
    _grade_round(capability, context)

    def silent_round():
        capability.tool_round_output_policy(context, "", ("mastery_mode", "mastery_quiz"))
        return dispatch_tool_calls(
            tool_calls=[
                {
                    "id": "c1",
                    "name": "mastery_quiz",
                    "arguments": json.dumps(
                        {
                            "knowledge_point_id": "path-a-kp1",
                            "question": "What is slope?",
                            "expected_answer": "rise over run",
                        }
                    ),
                },
                {"id": "c2", "name": "mastery_mode", "arguments": '{"mode": "study"}'},
            ],
            context=context,
            stream=StreamBus(),
            source="chat",
            stage="responding",
            iteration_index=0,
            kwarg_augmenter=pipeline._augment_tool_kwargs,
            rebinding_tools=frozenset(capability.rebinding_tools),
        )

    def quiz_content(results) -> str:
        quiz = next(m for m in results.tool_messages if m.get("tool_call_id") == "c1")
        return str(quiz.get("content", ""))

    refused = quiz_content(await silent_round())
    assert "No question was posed" in refused, refused
    # Sent back once only: the retry poses the card.
    assert "No question was posed" not in quiz_content(await silent_round())


@pytest.mark.parametrize(
    "extra, expected",
    [
        ({}, False),
        ({"mastery_card_answered": True}, True),
        ({"mastery_card_grade": {"is_correct": True, "result": {"learner_answer": "A"}}}, True),
        ({"mastery_card_grade": {}}, False),
        ({"mastery_card_skip": {"skipped": True}}, True),
        ({"mastery_card_skip": {}}, False),
    ],
)
def test_card_turns_skip_the_kb_seed(extra: dict, expected: bool) -> None:
    """#1624: a card pick ("A") must not be sent to the KB as a search query."""
    context = _context()
    context.metadata.update(extra)
    assert MasteryLoopCapability().skip_kb_seed(context) is expected


def test_kb_seed_is_left_alone_outside_mastery_mode() -> None:
    context = UnifiedContext(
        user_message="A",
        session_id="session-1",
        metadata={"mastery_card_answered": True},
    )
    assert MasteryLoopCapability().skip_kb_seed(context) is False


def test_seed_names_the_option_the_learner_picked_not_just_its_letter():
    """A bare letter is ambiguous once the card shuffles the options.

    The tutor registered the options in its own order; the card shows (and the
    engine persists) a shuffled one. "D" therefore means a different option in
    the tutor's context than on the learner's screen (HKUDS/DeepTutor#1993),
    so the picked option's body has to travel with the letter.
    """
    from deeptutor.learning.question_card import build_grade_result

    shuffled = {
        "A": "Each instance remembers request ids in local memory",
        "B": "Disable the send button while waiting",
        "C": "SELECT first, then INSERT",
        "D": "Idempotency key plus an atomic claim in the backend",
    }
    result = build_grade_result(
        question_id="q-1",
        is_correct=True,
        learner_answer="D",
        correct_label="D",
        choice_options=shuffled,
        explanation="why",
    )
    context = _context()
    context.metadata["mastery_card_grade"] = {"is_correct": True, "result": result}

    seed = MasteryLoopCapability()._grade_seed(context)

    assert "Idempotency key plus an atomic claim in the backend" in seed


def test_delivered_teaching_after_a_failed_quiz_completes_the_turn():
    """A quiz that could not be posed must not discard a delivered explanation.

    The tutor selected mastery_quiz, the card never posted, and it pivoted to
    teaching: the explanation was delivered in the visible reply and recorded
    against the objective. Rejecting that turn as an incomplete interactive step
    threw away real work (#2860).
    """
    capability = MasteryLoopCapability()
    context = _context()

    capability.augment_kwargs("mastery_quiz", {}, context)
    assert capability.finish_instruction(context, "先讲清楚这一定义。") is not None

    note_kwargs = capability.augment_kwargs("mastery_note_explained", {}, context)
    note_kwargs["_mark_teaching_pivot"]()

    assert capability.finish_instruction(context, "先讲清楚这一定义。") is None
    state = context.extension("mastery")
    assert state["quiz_requested"] is False
    assert state["quiz_awaiting_grade"] is False


def test_a_later_quiz_attempt_after_the_teaching_pivot_needs_its_card():
    """Retrying the quiz re-arms the requirement; the pivot only covers the
    attempt that was already abandoned."""
    capability = MasteryLoopCapability()
    context = _context()

    capability.augment_kwargs("mastery_quiz", {}, context)
    capability.augment_kwargs("mastery_note_explained", {}, context)["_mark_teaching_pivot"]()

    capability.augment_kwargs("mastery_quiz", {}, context)
    assert capability.finish_instruction(context, "先讲清楚这一定义。") is not None


def test_quiz_attempt_without_delivered_teaching_still_fails():
    """No explanation was recorded, so the selected quiz stays outstanding."""
    capability = MasteryLoopCapability()
    context = _context()

    capability.augment_kwargs("mastery_quiz", {}, context)

    instruction = capability.finish_instruction(context, "先讲清楚这一定义。")
    assert instruction is not None
    assert "mastery_quiz" in instruction
