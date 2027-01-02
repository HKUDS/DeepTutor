"""Semantic decisions are bounded, fenced, and never manufactured from a failure."""

import pytest

from deeptutor.learning.models import InteractionStatus
from deeptutor.learning.service import MasteryInteractionError
from tests.capabilities.test_mastery_adapted_source_binding import supported_source_decision
from tests.capabilities.test_mastery_question_groups import group, leaf
from tests.capabilities.test_mastery_question_groups import service as service


@pytest.mark.asyncio
@pytest.mark.parametrize("result,quality", [("partial", 0.5), ("incorrect", 0.0)])
async def test_qualitative_bank_preserves_typed_result(monkeypatch, result, quality):
    from deeptutor.capabilities.mastery.tools import _sync_qualitative_to_question_bank

    captured = []

    async def record(value):
        captured.append(value)

    monkeypatch.setattr("deeptutor.learning.assessment.record_assessment", record)
    await _sync_qualitative_to_question_bank(
        path_id="p",
        session_id="s",
        turn_id="t",
        knowledge_point_id="kp",
        knowledge_point_name="Explain",
        passed=False,
        evidence="Actual learner reply",
        result=result,
        quality=quality,
    )
    assert captured[0].result == result
    assert captured[0].quality == quality


@pytest.mark.parametrize("grouped", [False, True])
def test_loop_seed_preserves_partial_and_clarification_receipts(grouped):
    from deeptutor.capabilities.mastery.loop import MasteryLoopCapability
    from deeptutor.core.context import UnifiedContext

    receipt = {
        "question_id": "q1",
        "result": "partial",
        "is_correct": None,
        "final": True,
        "feedback": "One relationship is missing.",
    }
    context = UnifiedContext(user_message="my reply")
    context.metadata["mastery_card_grade"] = {
        "is_correct": None,
        "result": {"results": [receipt], "complete": True} if grouped else receipt,
    }
    seed = MasteryLoopCapability()._grade_seed(context)
    assert "partial" in seed and "One relationship is missing." in seed
    receipt.update(result="ungraded", final=False, needs_clarification=True)
    if grouped:
        context.metadata["mastery_card_grade"]["result"].update(
            complete=False, remaining_question_ids=["q1"]
        )
    seed = MasteryLoopCapability()._grade_seed(context)
    assert "ungraded" in seed and "clarif" in seed
    assert "incorrect" not in seed
    assert "correct option" not in seed and "pose the next question" not in seed


@pytest.mark.asyncio
async def test_corrected_key_does_not_inherit_old_aliases(service, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    question = leaf(expected="alpha")
    question.accepted_answers = ["alpha", "first letter"]
    service.register_question("p", question)
    await service.grade_interaction_semantic("p", answer="first letter", question_id="q1")

    async def judge(config, items):
        assert items[0]["expected_answer"] == "beta"
        assert items[0]["accepted_answers"] == []
        return {
            "q1": semantic.Verdict(
                result="incorrect",
                confidence=0.99,
                feedback="The corrected question asks for beta.",
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    progress, receipt = await service.repair_question_semantic(
        "p", "q1", action="correct", expected_answer="beta", reason="Corrected the mistaken key."
    )
    assert receipt["is_correct"] is False
    assert progress.quiz_attempts[0].result == "incorrect"


@pytest.mark.asyncio
async def test_challenged_group_grade_reassesses_saved_answer_and_repairs_all_receipts(
    service, monkeypatch
):
    from deeptutor.learning import semantic_assessment as semantic

    service.register_question("p", group())
    # Historical lexical judgment incorrectly rejected a correct explanation.
    service.grade_interaction(
        "p",
        answer="",
        question_id="g",
        answers={"q1": "The first Greek letter is alpha.", "q2": "beta"},
    )

    async def judge(config, items):
        assert items[0]["answer"] == "The first Greek letter is alpha."
        return {
            "q1": semantic.Verdict(
                result="correct", confidence=0.99, feedback="The longer explanation is equivalent."
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    progress, receipt = await service.repair_question_semantic(
        "p",
        "q1",
        action="correct",
        expected_answer="alpha",
        reason="The learner challenged the lexical rejection.",
    )
    assert receipt["is_correct"] is True and receipt["result"] == "correct"
    assert progress.quiz_attempts[0].result == "correct"
    corrected = next(
        event for event in service.store.list_learning_evidence("p") if event.question_id == "q1"
    )
    assert corrected.result == "correct"
    assert corrected.feedback == "The longer explanation is equivalent."
    assert corrected.confidence == 0.99
    parent = service.store.get_interaction("p", "g")
    assert parent.result["result"] == "correct"
    assert parent.result["results"][0]["feedback"] == "The longer explanation is equivalent."
    assert len(progress.quiz_attempts) == 2


@pytest.mark.asyncio
async def test_paraphrase_is_semantic_and_replay_is_free(service, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    calls = []

    async def judge(config, items):
        calls.append(items)
        return {
            item["question_id"]: semantic.Verdict(
                result="correct", confidence=0.96, feedback="Same meaning."
            )
            for item in items
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    service.register_question("p", leaf(expected="photosynthesis"))
    progress, interaction, _ = await service.grade_interaction_semantic(
        "p", answer="Plants turn sunlight into stored chemical energy.", question_id="q1"
    )
    assert interaction.result["is_correct"] is True
    assert progress.quiz_attempts[0].user_answer.startswith("Plants")
    await service.grade_interaction_semantic("p", answer="anything", question_id="q1")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_uncertain_group_keeps_only_unfinished_leaf_revisable(service, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    async def judge(config, items):
        return {
            item["question_id"]: semantic.Verdict(
                result="ungraded", confidence=0.4, feedback="Explain the mechanism."
            )
            for item in items
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    service.register_question("p", group())
    progress, interaction, _ = await service.grade_interaction_semantic(
        "p", answer="", question_id="g", answers={"q1": "alpha", "q2": "maybe"}
    )
    assert interaction.result["remaining_question_ids"] == ["q2"]
    assert len(progress.quiz_attempts) == 1
    assert service.store.get_interaction("p", "q2").status == InteractionStatus.GRADED
    service.record_question_answer("p", "", interaction_id="g", answers={"q2": "beta"})
    progress, interaction, _ = await service.grade_interaction_semantic(
        "p", answer="", question_id="g"
    )
    assert interaction.result["complete"]
    assert len(progress.quiz_attempts) == 2
    with pytest.raises(MasteryInteractionError):
        service.record_question_answer("p", "", interaction_id="g", answers={"q1": "changed"})


@pytest.mark.asyncio
async def test_provider_failure_does_not_save_wrong_answer(service, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    async def judge(config, items):
        raise semantic.AssessmentUnavailable("Retry connection")

    monkeypatch.setattr(semantic, "judge_answers", judge)
    service.register_question("p", leaf())
    with pytest.raises(MasteryInteractionError, match="Retry"):
        await service.grade_interaction_semantic("p", answer="a paraphrase", question_id="q1")
    assert not service.store.load("p").quiz_attempts


@pytest.mark.asyncio
async def test_partial_has_own_evidence_without_error_record(service, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    async def judge(config, items):
        return {
            item["question_id"]: semantic.Verdict(
                result="partial", confidence=0.95, feedback="Missing the second part."
            )
            for item in items
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    service.register_question("p", leaf())
    progress, interaction, _ = await service.grade_interaction_semantic(
        "p", answer="some of it", question_id="q1"
    )
    assert interaction.result["result"] == "partial"
    assert interaction.result["is_correct"] is None
    assert progress.quiz_attempts[0].result == "partial"
    assert progress.learning_evidence[0].result == "partial"
    assert progress.mastery_levels["kp1"] == 0.5
    assert not progress.error_records


@pytest.mark.asyncio
async def test_changed_contract_while_judging_cannot_commit(service, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    async def judge(config, items):
        def change(tx):
            row = tx.get_interaction("q1")
            row.question.expected_answer = "different key"
            tx.put_interaction(row)

        service.store.mutate("p", change)
        return {"q1": semantic.Verdict(result="correct", confidence=0.95, feedback="Matches")}

    monkeypatch.setattr(semantic, "judge_answers", judge)
    service.register_question("p", leaf())
    with pytest.raises(MasteryInteractionError, match="changed"):
        await service.grade_interaction_semantic("p", answer="paraphrase", question_id="q1")
    assert not service.store.load("p").quiz_attempts


@pytest.mark.asyncio
async def test_permission_rechecked_after_judgment(service, monkeypatch):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    allowed = True

    def validate(*args, **kwargs):
        if not allowed:
            raise lesson_evidence.LessonUnavailable("Source access changed")

    async def judge(config, items):
        nonlocal allowed
        allowed = False
        return {"q1": semantic.Verdict(result="correct", confidence=0.95, feedback="Matches")}

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(lesson_evidence, "validate_evidence", validate)
    service.register_question("p", leaf())
    with pytest.raises(MasteryInteractionError, match="access"):
        await service.grade_interaction_semantic("p", answer="paraphrase", question_id="q1")
    assert not service.store.load("p").quiz_attempts


@pytest.mark.asyncio
async def test_single_uncertain_answer_revises_without_reopening_lifecycle(service, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    async def judge(config, items):
        return {
            "q1": semantic.Verdict(result="correct", confidence=0.3, feedback="Please clarify.")
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    service.register_question("p", leaf())
    service.record_question_answer("p", "unclear", interaction_id="q1")
    progress, row, _ = await service.grade_interaction_semantic(
        "p", answer="invented", question_id="q1"
    )
    assert row.status == InteractionStatus.ANSWERED
    assert row.user_answer == "unclear"
    assert not progress.quiz_attempts
    service.record_question_answer("p", "alpha", interaction_id="q1")
    progress, row, _ = await service.grade_interaction_semantic(
        "p", answer="ignored", question_id="q1"
    )
    assert row.result["final"] and row.result["is_correct"] is True
    assert len(progress.quiz_attempts) == 1


@pytest.mark.asyncio
async def test_negation_is_not_a_lexical_fast_pass(service, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    async def judge(config, items):
        assert items[0]["answer"] == "not alpha"
        return {
            "q1": semantic.Verdict(
                result="incorrect", confidence=0.98, feedback="The negation contradicts the key."
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    service.register_question("p", leaf())
    progress, row, _ = await service.grade_interaction_semantic(
        "p", answer="not alpha", question_id="q1"
    )
    assert row.result["result"] == "incorrect"
    assert len(progress.error_records) == 1


@pytest.mark.asyncio
async def test_qualitative_grades_actual_explanation_not_passed_flag(service, monkeypatch):
    from deeptutor.capabilities.mastery import tools
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.learning.models import KnowledgeType

    def concept(tx):
        tx.progress.modules[0].knowledge_points[0].type = KnowledgeType.CONCEPT
        tx.touch()

    service.store.mutate("p", concept)

    async def judge(config, items):
        assert items[0]["answer"] == "I do not know"
        return {
            "kp1": semantic.Verdict(
                result="incorrect", confidence=0.99, feedback="An explanation is still needed."
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(tools, "_new_service", lambda: service)
    result = await tools.MasteryAssessTool().execute(
        _mastery_path_id="p",
        knowledge_point_id="kp1",
        passed=True,
        feedback="Great!",
        _learner_message="I do not know",
    )
    assert result.success
    progress = service.store.load("p")
    assert progress.qualitative_mastery["kp1"] is False
    assert progress.feynman_explanations["kp1"] == "I do not know"
    assert progress.learning_evidence[0].result == "incorrect"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "probe",
        "shared_snapshot",
        "changed_lesson",
        "mismatched_reply",
        "stale",
        "other_path",
        "other_objective",
        "same_focus",
        "other_focus",
        "active_module_check",
        "finished_module_check",
        "rebound",
        "card",
        "clarification",
        "empty",
        "untagged",
    ],
)
async def test_qualitative_probe_uses_only_the_bound_tutor_turn(service, monkeypatch, case):
    import json
    from unittest.mock import AsyncMock

    from deeptutor.capabilities.mastery import tools
    from deeptutor.capabilities.mastery.history import SNAPSHOT_HEADER, project_mastery_replay
    from deeptutor.capabilities.mastery.loop import MasteryLoopCapability
    from deeptutor.core.context import UnifiedContext
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.learning.models import KnowledgeType
    from deeptutor.services.session.model_history import (
        MODEL_TURN_KEY,
        MODEL_TURN_VERSION,
        replay_history,
    )

    def concept(tx):
        kp = tx.progress.modules[0].knowledge_points[0]
        kp.type = KnowledgeType.CONCEPT
        kp.name = "样本空间"
        if case == "same_focus":
            tx.progress.modules[0].knowledge_points[1].prerequisite_ids = ["kp1"]
        tx.touch()

    service.store.mutate("p", concept)
    if case == "same_focus":
        from deeptutor.learning.prerequisite_check import change_prerequisite_check

        progress = service.set_learner_mastery_override("p", "kp1", mastered=True)
        change_prerequisite_check(
            service.store,
            "p",
            action="start",
            request_id="start",
            expected_revision=progress.version,
            origin_id="kp2",
            prerequisite_id="kp1",
            session_id="s",
        )
    question = "等概率选一枚 **“双正面”** 硬币或公平硬币，固定选中币连抛两次，结果等可能吗？"
    raw = question.replace("** 硬币", "**硬币") + "\n" if case == "probe" else question
    answer = "{HH,HT,TH,TT}，P(HH)=0.5+0.5×0.5×0.5=5/8，其它各1/8"
    status = {
        "path_id": "other" if case == "other_path" else "p",
        "next": {"knowledge_point_id": "kp2" if case == "other_objective" else "kp1"},
    }
    if case == "other_focus":
        status["study_focus"] = {"knowledge_point_id": "kp2"}
    elif case in {"active_module_check", "finished_module_check"}:
        status["module_check"] = {
            "status": "in_progress" if case == "active_module_check" else "finished"
        }
    snapshot = {"role": "user", "content": SNAPSHOT_HEADER + json.dumps(status)}
    if case != "untagged":
        snapshot["_context_snapshot"] = "mastery_status_snapshot"
    context = UnifiedContext(
        session_id="s",
        metadata={"mastery_mode": True, "mastery_path_id": "p", "turn_id": "t"},
        user_message=answer,
        conversation_history=[
            {"role": "user", "content": "Test me"},
            {"role": "assistant", "content": question},
        ],
    )
    monkeypatch.setattr(tools, "_new_service", lambda: service)
    if case in {"probe", "same_focus"}:
        block = await MasteryLoopCapability().pre_loop(context, None)
        assert block is not None
        snapshot["content"] = block.content
    # Session replay stores raw model text separately from the displayed reply.
    messages = [snapshot]
    if case == "shared_snapshot":
        messages.extend([{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hi"}])
    messages.append({"role": "user", "content": "Test me"})
    if case == "changed_lesson":
        call = {"name": "mastery_prepare_lesson", "arguments": '{"knowledge_point_id":"kp2"}'}
        messages.extend(
            [
                {"role": "assistant", "tool_calls": [{"id": "a", "function": call}]},
                {"role": "tool", "tool_call_id": "a", "content": "Prepared kp2"},
            ]
        )
    messages.append(
        {
            "role": "assistant",
            "content": "Different question" if case == "mismatched_reply" else raw,
        }
    )
    turn = {"version": MODEL_TURN_VERSION, "messages": messages}
    rows = [
        context.conversation_history[0],
        {**context.conversation_history[-1], "metadata": {MODEL_TURN_KEY: turn}},
    ]
    context.runtime.model_history = project_mastery_replay(
        replay_history(rows), keep_snapshots=True
    )
    expected = answer
    if case == "stale":
        context.conversation_history.append({"role": "user", "content": "Change topic"})
    elif case == "empty":
        context.conversation_history.clear()
    elif case == "card":
        context.metadata["mastery_card_answer_question_id"] = "q"
    elif case == "clarification":
        service.store.mutate(
            "p",
            lambda tx: tx.record_pending_explanation(
                "kp1", "Earlier reply", base="", session_id="s", turn_id="previous"
            ),
        )
        expected = "Earlier reply\n\n" + answer

    async def request(config, instruction, payload, **kwargs):
        question_item = payload[0]
        assert "answer" not in question_item and "learner_turns" not in question_item
        response = json.loads(kwargs["trailing"])["answers"][0]
        assert response["question_id"] == question_item["question_id"]
        item = {**question_item, **response}
        if case == "clarification":
            assert "answer" not in item
            assert item["learner_turns"] == [
                {"turn": 1, "text": "Earlier reply"},
                {"turn": 2, "text": answer},
            ]
        else:
            assert item["answer"] == expected
            assert "learner_turns" not in item
        assert question not in instruction
        assert "ungraded" in instruction and "missing premises" in instruction
        if case in {"probe", "shared_snapshot", "same_focus", "finished_module_check"}:
            assert item["tutor_prompt"] == question
            assert "tutor_prompt" in instruction and "learner evidence" in instruction
        else:
            assert "tutor_prompt" not in item and question not in str(item)
        if case == "empty":
            return {
                "verdicts": [
                    {
                        "question_id": "kp1",
                        "result": "ungraded",
                        "confidence": 0.4,
                        "feedback": "Which coin was chosen?",
                    }
                ]
            }
        return {
            "verdicts": [
                {
                    "question_id": "kp1",
                    "result": "correct",
                    "confidence": 0.99,
                    "feedback": "Correct.",
                    "reference_answer": "P(HH)=5/8.",
                }
            ]
        }

    record = AsyncMock()
    monkeypatch.setattr("deeptutor.learning.assessment.record_assessment", record)
    monkeypatch.setattr(semantic, "_request", request)
    args = {"knowledge_point_id": "kp1"}
    bound = MasteryLoopCapability().augment_kwargs("mastery_assess", args, context)
    if case == "rebound":
        context.metadata["mastery_path_id"] = "other"
    result = await tools.MasteryAssessTool().execute(**bound)
    assert result.success, result.content
    if case == "empty":
        assert not json.loads(result.content)["final"]
        assert not service.store.load("p").learning_evidence
        record.assert_not_awaited()
        return
    assert service.store.load("p").learning_evidence[0].learner_answer == expected
    assert record.await_args.args[0].user_answer == expected


@pytest.mark.asyncio
async def test_partial_packet_binds_only_exact_question_and_rejects_forged_original(
    service, monkeypatch
):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    progress.lesson_evidence["kp1"] = {
        "coverage": {"scope": "focus", "complete": False},
        "sources": [
            {
                "ref": {},
                "text": "alpha is the first letter",
                "quote": "alpha",
                "supports": "letter order",
            }
        ],
    }
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)

    async def request(*args, **kwargs):
        return supported_source_decision("alpha is the first letter", provenance="original")

    monkeypatch.setattr(semantic, "_request", request)
    question = leaf()
    await semantic.bind_question(service.store, progress, question)
    assert question.source_evidence["assessment_contract"]["provenance"] == "adapted"
    semantic.validate_question(service.store, progress, question)
    question.expected_answer = "beta"
    with pytest.raises(lesson_evidence.LessonUnavailable, match="changed"):
        semantic.validate_question(service.store, progress, question)


@pytest.mark.asyncio
async def test_question_support_must_quote_real_evidence(service, monkeypatch):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    progress.lesson_evidence["kp1"] = {"sources": [{"ref": {}, "text": "unrelated material"}]}
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)

    async def request(*args, **kwargs):
        return supported_source_decision("fabricated fact")

    monkeypatch.setattr(semantic, "_request", request)
    with pytest.raises(semantic.AssessmentUnavailable, match="absent"):
        await semantic.bind_question(service.store, progress, leaf())


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["mismatch", "bare", "repeated"])
async def test_question_support_retries_a_mismatched_quote(service, monkeypatch, failure):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    source = "alpha is the first letter"
    progress.lesson_evidence["kp1"] = {"sources": [{"ref": {}, "text": source}]}
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)
    instructions, notes = [], []

    async def request(config, instruction, *args, trailing=None, **kwargs):
        instructions.append(instruction)
        notes.append(trailing)
        if failure == "repeated" or (failure == "bare" and len(instructions) == 1):
            return supported_source_decision(citations=[source])
        quote = "alpha comes first" if len(instructions) == 1 else source
        return supported_source_decision(quote)

    monkeypatch.setattr(semantic, "_request", request)
    question = leaf()
    if failure == "repeated":
        with pytest.raises(semantic.SourceQuoteMismatch):
            await semantic.bind_question(service.store, progress, question)
        assert len(instructions) == 2
        assert "assessment_contract" not in question.source_evidence
        return
    await semantic.bind_question(service.store, progress, question)
    assert len(instructions) == 2
    assert instructions[0] == instructions[1]
    assert notes[0] is None
    assert "prior citation did not match" in notes[1]
    assert question.source_evidence["assessment_contract"]["citations"] == [
        {"index": 0, "quote": source}
    ]


def _source_packet(*texts):
    return {"sources": [{"ref": {}, "text": text} for text in texts]}


@pytest.mark.asyncio
async def test_restated_correct_question_is_refused_without_spending_a_request(
    service, monkeypatch
):
    """A question already answered correctly must not be re-registered.

    When novel questions fail source verification the tutor falls back on the
    one item that always binds and re-poses what the learner already got right.
    That is not fresh evidence, so ``bind_questions`` refuses the restatement
    before the bounded source request is even attempted.
    """
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    progress.lesson_evidence["kp1"] = _source_packet("alpha is the first letter")
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)
    prior = leaf(expected="alpha")
    prior.source_evidence = _source_packet("alpha is the first letter")
    service.store.save(progress)
    service.register_question("p", prior)
    service.grade_interaction("p", answer="alpha", question_id="q1")
    assert service.store.load("p").quiz_attempts[0].is_correct

    calls = []

    async def request(*args, **kwargs):
        calls.append(args)
        return supported_source_decision("alpha is the first letter")

    monkeypatch.setattr(semantic, "_request", request)
    restated = leaf("q2")
    restated.prompt = prior.prompt  # Exact source-backed exercise, not a fuzzy match.
    with pytest.raises(semantic.AssessmentUnavailable, match="already answered correctly"):
        await semantic.bind_question(service.store, progress, restated)
    assert not calls


@pytest.mark.asyncio
async def test_distinct_question_on_the_same_objective_is_not_refused(service, monkeypatch):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    progress.lesson_evidence["kp1"] = _source_packet("alpha and beta are letters")
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)
    service.register_question("p", leaf(expected="alpha"))
    service.grade_interaction("p", answer="alpha", question_id="q1")

    async def request(*args, **kwargs):
        return supported_source_decision("alpha and beta are letters")

    monkeypatch.setattr(semantic, "_request", request)
    distinct = leaf("q2", expected="beta")
    distinct.prompt = "How many distinct letters follow the open relationship?"
    await semantic.bind_question(service.store, progress, distinct)
    assert distinct.source_evidence["assessment_contract"]["provenance"] == "adapted"


@pytest.mark.asyncio
async def test_same_answer_key_with_a_different_stem_is_not_refused(service, monkeypatch):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    progress.lesson_evidence["kp1"] = _source_packet("alpha is the first letter")
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)
    service.register_question("p", leaf(expected="alpha"))
    service.grade_interaction("p", answer="alpha", question_id="q1")

    async def request(*args, **kwargs):
        return supported_source_decision("alpha is the first letter")

    monkeypatch.setattr(semantic, "_request", request)
    same_key = leaf("q2", expected="alpha")
    same_key.prompt = "How many moons does Jupiter have?"
    await semantic.bind_question(service.store, progress, same_key)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source_text, quote",
    [
        # A PDF line wrap and indentation split the parsed words.
        (
            "…看出如何組織、表達與連結數學想\n   法；…",
            "…看出如何組織、表達與連結數學想法；…",
        ),
        # HTML table markup is present only in the parsed text.
        (
            "<tr><td>alpha</td><td>is</td></tr> the first letter",
            "alpha is the first letter",
        ),
        # Full-width parentheses in the parsed text vs. half-width in the quote.
        (
            "The set （alpha, beta） is ordered",
            "The set (alpha, beta) is ordered",
        ),
    ],
)
async def test_faithful_citation_tolerates_formatting_only_differences(
    service, monkeypatch, source_text, quote
):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    progress.lesson_evidence["kp1"] = {"sources": [{"ref": {}, "text": source_text}]}
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)

    async def request(*args, **kwargs):
        return supported_source_decision(quote)

    monkeypatch.setattr(semantic, "_request", request)
    question = leaf()
    await semantic.bind_question(service.store, progress, question)
    assert question.source_evidence["assessment_contract"]["citations"] == [
        {"index": 0, "quote": quote}
    ]


@pytest.mark.asyncio
async def test_whitespace_only_quote_still_rejected_after_normalization(service, monkeypatch):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    progress.lesson_evidence["kp1"] = {"sources": [{"ref": {}, "text": "alpha and beta"}]}
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)

    async def request(*args, **kwargs):
        return supported_source_decision(" \n\t*_`| ")

    monkeypatch.setattr(semantic, "_request", request)
    with pytest.raises(semantic.AssessmentUnavailable, match="absent"):
        await semantic.bind_question(service.store, progress, leaf())


@pytest.mark.asyncio
@pytest.mark.parametrize("all_supported", [True, False])
async def test_group_source_binding_is_one_call_with_individual_contracts(
    service, monkeypatch, all_supported
):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    packet = {"sources": [{"ref": {}, "text": "alpha and beta are letters"}]}
    progress.lesson_evidence = {"kp1": packet, "kp2": packet}
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)
    calls = []

    async def request(config, instruction, payload, **kwargs):
        calls.append(payload)
        contracts = [
            {
                "question_id": item["question"]["question_id"],
                **supported_source_decision("alpha and beta are letters"),
            }
            for item in payload["questions"]
        ]
        if not all_supported:
            contracts[-1]["requirements"]["asserted_answer_claim"]["outcome"] = "unsupported"
        return {"contracts": contracts}

    monkeypatch.setattr(semantic, "_request", request)
    question = group()
    if all_supported:
        await semantic.bind_questions(service.store, progress, question.questions)
        assert (
            question.questions[0].source_evidence["assessment_contract"]["fingerprint"]
            != question.questions[1].source_evidence["assessment_contract"]["fingerprint"]
        )
    else:
        with pytest.raises(semantic.AssessmentUnavailable, match="Verify the factual conclusion"):
            await semantic.bind_questions(service.store, progress, question.questions)
        assert all(
            "assessment_contract" not in child.source_evidence for child in question.questions
        )
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_source_assessment_sends_pixels_with_no_silent_fallback(monkeypatch):
    from contextlib import nullcontext

    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.services.llm import factory
    from deeptutor.services.workspace import knowledge

    source = {"ref": {"kb_ref": "test-kb"}}
    image = {
        "role": "user",
        "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,synthetic"}}],
    }
    monkeypatch.setattr(lesson_evidence, "image_message", lambda sources: image)
    monkeypatch.setattr(knowledge, "learning_source_access", lambda names: nullcontext())

    async def complete(**kwargs):
        assert kwargs["allow_image_fallback"] is False
        # The answer follows the page image, so the image stays reusable.
        assert [message["role"] for message in kwargs["messages"]] == [
            "system",
            "user",
            "user",
            "user",
        ]
        assert [
            part for part in kwargs["messages"][-2]["content"] if part["type"] == "image_url"
        ] == image["content"]
        return '{"verdicts":[{"question_id":"q","result":"correct","confidence":0.99,"feedback":"The visual relationship matches."}]}'

    monkeypatch.setattr(factory, "complete_with_config", complete)
    result = await semantic.judge_answers(
        object(), [{"question_id": "q", "source_evidence": {"sources": [source]}}]
    )
    assert result["q"].result == "correct"


@pytest.mark.asyncio
@pytest.mark.parametrize("shared", [True, False])
async def test_group_visual_assessment_budgets_unique_pixels_and_retains_source_labels(
    monkeypatch, shared
):
    from copy import deepcopy
    import json

    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.services.llm import factory

    items = [
        {
            "question_id": f"q{i}",
            "answer": "The membrane separates the two compartments.",
            "_visual_images": [
                part
                for page in range(2)
                for part in (
                    {"type": "text", "text": f"Question q{i}, source page {page}"},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,page-{page if shared else i * 2 + page}"
                        },
                    },
                )
            ],
        }
        for i in range(4)
    ]
    before = deepcopy(items)
    requests = []

    async def complete(**kwargs):
        requests.append(kwargs)
        parts = [
            part
            for message in kwargs["messages"]
            if isinstance(message["content"], list)
            for part in message["content"]
        ]
        assert sum(part["type"] == "image_url" for part in parts) == 2
        for i in range(4):
            assert any(f"Question q{i}, source page" in part.get("text", "") for part in parts)
        assert kwargs["allow_image_fallback"] is False
        return json.dumps(
            {
                "verdicts": [
                    {
                        "question_id": f"q{i}",
                        "result": "correct",
                        "confidence": 0.99,
                        "feedback": "The relationship matches.",
                    }
                    for i in range(4)
                ]
            }
        )

    monkeypatch.setattr(factory, "complete_with_config", complete)
    if shared:
        verdicts = await semantic.judge_answers(object(), items)
        assert len(verdicts) == 4 and len(requests) == 1
    else:
        with pytest.raises(semantic.AssessmentUnavailable, match="split the group"):
            await semantic.judge_answers(object(), items)
        assert not requests
    assert items == before


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_binding", [False, True])
async def test_scoped_group_clarification_resume_and_exactly_once_credit(
    service, monkeypatch, legacy_binding
):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.learning.pending import public_pending_question

    packet = {
        "id": "scoped-source",
        "coverage": {"scope": "focus", "complete": False},
        "sources": [
            {
                "ref": {},
                "text": "alpha and beta are letters",
                "quote": "alpha and beta",
                "supports": "letter names",
            }
        ],
    }

    def source_check(store, progress, kp_id, evidence, *, allow_partial=False, **_flags):
        assert evidence["id"] == "scoped-source"
        if not allow_partial:
            raise lesson_evidence.LessonUnavailable("Only this focused teaching slice is covered")

    monkeypatch.setattr(lesson_evidence, "validate_evidence", source_check)

    async def support(*args, **kwargs):
        return supported_source_decision("alpha and beta are letters")

    monkeypatch.setattr(semantic, "_request", support)
    progress = service.store.load("p")
    progress.lesson_evidence = {"kp1": packet, "kp2": packet}
    service.save(progress)
    question = group()
    for child in question.questions:
        await semantic.bind_question(service.store, progress, child)
        if legacy_binding:
            del child.source_evidence["assessment_contract"]["requirements"]
    service.register_question("p", question)
    assert "assessment_contract" not in str(public_pending_question(question).to_dict())
    calls = []

    async def judge(config, items):
        calls.append(items)
        return {
            "q2": semantic.Verdict(
                result="ungraded", confidence=0.4, feedback="Please clarify the second letter."
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    service.record_question_answer(
        "p", "", interaction_id="g", answers={"q1": "alpha", "q2": "maybe"}
    )
    progress, interaction, _ = await service.grade_interaction_semantic(
        "p", answer="", question_id="g"
    )
    assert interaction.status == InteractionStatus.ANSWERED
    assert interaction.result["remaining_question_ids"] == ["q2"]
    service.register_question("p", None, pending_action="resume", resume_question_id="g")
    service.record_question_answer("p", "", interaction_id="g", answers={"q2": "beta"})
    progress, interaction, _ = await service.grade_interaction_semantic(
        "p", answer="", question_id="g"
    )
    assert interaction.result["complete"]
    assert [attempt.question_id for attempt in progress.quiz_attempts] == ["q1", "q2"]
    replay, _, replayed = await service.grade_interaction_semantic("p", answer="", question_id="g")
    assert replayed and len(replay.learning_evidence) == 2 and len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source_text, quote",
    [
        ("x_1", "x1"),
        ("a*b", "ab"),
        ("x < 0 and y > 1", "x1"),
        ("x₂", "x2"),
        ("x²", "x2"),
        ("not able", "notable"),
        ("|x|", "||"),
    ],
)
async def test_citation_normalization_does_not_accept_changed_math_or_words(
    service, monkeypatch, source_text, quote
):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    progress.lesson_evidence["kp1"] = {"sources": [{"ref": {}, "text": source_text}]}
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)

    async def request(*args, **kwargs):
        return supported_source_decision(quote)

    monkeypatch.setattr(semantic, "_request", request)
    with pytest.raises(semantic.AssessmentUnavailable, match="absent"):
        await semantic.bind_question(service.store, progress, leaf())


def test_same_answer_does_not_make_different_math_a_duplicate():
    from deeptutor.learning import semantic_assessment as semantic

    prior = leaf(expected="4")
    prior.prompt = "What is 2+2?"
    prior.source_evidence = _source_packet("Exercise sheet")
    candidate = prior.model_copy(deep=True)
    candidate.prompt = "What is 2*2?"
    semantic._refuse_restatement(candidate, [prior])


def test_repeated_prompt_on_another_objective_or_source_is_allowed():
    from deeptutor.learning import semantic_assessment as semantic

    prior = leaf(expected="4")
    prior.source_evidence = _source_packet("First exercise")
    candidate = prior.model_copy(deep=True)
    candidate.knowledge_point_id = "another-objective"
    semantic._refuse_restatement(candidate, [prior])
    candidate.knowledge_point_id = prior.knowledge_point_id
    candidate.source_evidence = _source_packet("Another exercise")
    semantic._refuse_restatement(candidate, [prior])


@pytest.mark.asyncio
async def test_review_stage_can_repeat_an_answered_question(service, monkeypatch):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("p")
    progress.current_stage = "review"
    progress.lesson_evidence["kp1"] = _source_packet("alpha is the first letter")
    prior = leaf(expected="alpha")
    prior.source_evidence = progress.lesson_evidence["kp1"]
    service.register_question("p", prior)
    service.grade_interaction("p", answer="alpha", question_id="q1")
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *a, **kw: None)

    async def support(*a, **kw):
        return supported_source_decision("alpha is the first letter")

    monkeypatch.setattr(semantic, "_request", support)
    await semantic.bind_question(service.store, progress, leaf("review", expected="alpha"))


@pytest.mark.asyncio
async def test_qualitative_reference_survives_grading_persistence_and_replay(service, monkeypatch):
    from deeptutor.capabilities.mastery import tools
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.learning.models import KnowledgeType

    def concept(tx):
        tx.progress.modules[0].knowledge_points[0].type = KnowledgeType.CONCEPT
        tx.touch()

    service.store.mutate("p", concept)
    reference = "Alpha is the first letter of the Greek alphabet."

    async def request(config, instruction, payload, **kwargs):
        assert payload[0]["assessment_type"] == "qualitative"
        assert "not feedback" in instruction
        return {
            "verdicts": [
                {
                    "question_id": "kp1",
                    "result": "correct",
                    "confidence": 0.99,
                    "feedback": "Your explanation is accurate.",
                    "reference_answer": reference,
                }
            ]
        }

    monkeypatch.setattr(semantic, "_request", request)
    monkeypatch.setattr(tools, "_new_service", lambda: service)
    captured = []

    async def record(value):
        captured.append(value)

    monkeypatch.setattr("deeptutor.learning.assessment.record_assessment", record)
    kwargs = dict(
        _mastery_path_id="p",
        knowledge_point_id="kp1",
        _session_id="session",
        _turn_id="turn",
        _learner_message="alpha comes first",
    )
    for _ in range(2):
        result = await tools.MasteryAssessTool().execute(**kwargs)
        assert result.success, result.content
        assert captured[-1].correct_answer == reference
        assert captured[-1].user_answer == "alpha comes first"
    evidence = service.store.load("p").learning_evidence
    assert len(evidence) == 1
    assert evidence[0].reference_answer == reference
    assert evidence[0].feedback != reference


@pytest.mark.asyncio
async def test_final_qualitative_grade_without_reference_is_not_saved(monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    async def request(*args, **kwargs):
        return {
            "verdicts": [
                {
                    "question_id": "objective",
                    "result": "correct",
                    "confidence": 0.99,
                    "feedback": "Correct.",
                }
            ]
        }

    monkeypatch.setattr(semantic, "_request", request)
    with pytest.raises(semantic.AssessmentUnavailable, match="No grade was saved"):
        await semantic.judge_answers(
            None, [{"question_id": "objective", "assessment_type": "qualitative"}]
        )


@pytest.mark.asyncio
async def test_citation_correction_is_measured_as_verification_not_grading(monkeypatch):
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.services.llm.metrics import CallMeasurement

    seen = []

    async def capture(config, **kwargs):
        seen.append((CallMeasurement().stage, kwargs.get("temperature")))
        return {}

    monkeypatch.setattr(lesson_evidence, "_complete_json", capture)
    await semantic._request(object(), "check", {}, trailing="correct the citations")
    await semantic._request(object(), "grade", [], stage="grading", trailing="answer")
    assert seen == [("question_check", 0), ("grading", None)]
