"""Read-only summaries of valid independent mastery question attempts."""

from deeptutor.learning.models import LearningProgress, QuizAttempt


def independent_question_attempts(progress: LearningProgress, point_id: str) -> list[QuizAttempt]:
    """One valid independent outcome per durable question, in time order."""
    hinted = {
        evidence.question_id
        for evidence in progress.learning_evidence
        if evidence.knowledge_point_id == point_id and evidence.hints_used
    }
    unique = {}
    for attempt in sorted(progress.quiz_attempts, key=lambda item: item.timestamp):
        if (
            attempt.knowledge_point_id == point_id
            and attempt.question_id
            and not attempt.voided
            and attempt.independent
            and not attempt.assistance_used
            and not attempt.completes_question_id
            and attempt.question_id not in hinted
        ):
            unique[attempt.question_id] = attempt
    return sorted(unique.values(), key=lambda item: item.timestamp)


def attempt_result(attempt: QuizAttempt) -> str:
    return attempt.result or ("correct" if attempt.is_correct else "incorrect")
