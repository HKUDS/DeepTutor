from deeptutor.learning.models import (
    KnowledgeType,
    LearningEvidence,
    LearningProgress,
    QuizAttempt,
    RepetitionState,
    ReviewTask,
)
from deeptutor.learning.review_advice import (
    recommended_due_review_ranks,
    repeated_failure_candidates,
)


def _attempt(question_id, timestamp, **kwargs):
    return QuizAttempt(
        question_id=question_id,
        knowledge_point_id="p",
        is_correct=kwargs.pop("is_correct", False),
        timestamp=timestamp,
        **kwargs,
    )


def test_repeated_failure_candidate_counts_only_distinct_valid_independent_failures():
    progress = LearningProgress(
        book_id="path",
        quiz_attempts=[
            _attempt("q1", 1),
            _attempt("q1", 2),
            _attempt("q2", 3, result="partial"),
            _attempt("wrong-key", 4, voided=True),
            _attempt("hint", 5, independent=False),
            _attempt("assisted", 6, assistance_used=True),
            _attempt("completion", 7, completes_question_id="q2", is_correct=True),
            _attempt("hinted-evidence", 8),
            _attempt("visual-hint", 9, visual_context={"hints_used": 1}),
        ],
        learning_evidence=[
            LearningEvidence(knowledge_point_id="p", question_id="hinted-evidence", hints_used=1)
        ],
    )
    before = progress.model_dump()
    assert repeated_failure_candidates(progress) == {
        "p": {"count": 2, "question_ids": ["q1", "q2"]}
    }
    assert progress.model_dump() == before
    progress.quiz_attempts[2].voided = True
    assert not repeated_failure_candidates(progress)


def _task(point, due, risk):
    return ReviewTask(
        id=f"review_{point}",
        knowledge_point_id=point,
        knowledge_type=KnowledgeType.MEMORY,
        due_at=due,
        priority=1,
        state=RepetitionState(next_review_at=due),
        forgetting_risk=risk,
    )


def test_suggested_order_only_reorders_same_risk_band_and_never_changes_due_or_risk():
    tasks = [
        _task("high", 1, 0.81),
        _task("plain", 1, 0.74),
        _task("repeat", 2, 0.72),
        _task("future", 100, 0.9),
    ]
    original = [task.model_dump() for task in tasks]
    ranks = recommended_due_review_ranks(
        tasks, {"repeat": {"count": 3}, "future": {"count": 4}}, now=10
    )
    assert ranks == {"review_high": 0, "review_repeat": 1, "review_plain": 2}
    assert [task.model_dump() for task in tasks] == original


def test_latest_record_supersedes_earlier_valid_question_before_filtering():
    from deeptutor.learning.evidence_projection import independent_question_attempts

    progress = LearningProgress(
        book_id="path",
        quiz_attempts=[
            _attempt("void-latest", 1),
            _attempt("assisted-latest", 2),
            _attempt("completion-latest", 3),
            _attempt("visual-hint-latest", 3),
            _attempt("unchanged", 4),
            _attempt("void-latest", 5, voided=True),
            _attempt("assisted-latest", 6, assistance_used=True),
            _attempt("completion-latest", 7, completes_question_id="unchanged", is_correct=True),
            _attempt("visual-hint-latest", 8, visual_context={"hints_used": 1}),
        ],
    )
    assert [attempt.question_id for attempt in independent_question_attempts(progress, "p")] == [
        "unchanged"
    ]
    assert not repeated_failure_candidates(progress)
