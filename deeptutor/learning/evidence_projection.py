"""Read-only summaries of valid independent mastery question attempts."""

from deeptutor.learning.models import LearningProgress, QuizAttempt


def independent_question_attempts(progress: LearningProgress, point_id: str) -> list[QuizAttempt]:
    """One valid independent outcome per durable question, in time order."""
    return independent_attempts_by_objective(progress).get(point_id, [])


def independent_attempts_by_objective(progress: LearningProgress) -> dict[str, list[QuizAttempt]]:
    """Group independent outcomes in one pass for a path-wide projection."""
    hinted = {
        (evidence.knowledge_point_id, evidence.question_id)
        for evidence in progress.learning_evidence
        if evidence.hints_used
    }
    return {
        point_id: [
            attempt
            for attempt in attempts
            if (
                not attempt.voided
                and attempt.independent
                and not attempt.assistance_used
                # Legacy records can default to independent even for a correct
                # completion. Failed and partial completions remain evidence.
                and not (attempt.completes_question_id and attempt_result(attempt) == "correct")
                and not attempt.visual_context.get("hints_used")
                and (point_id, attempt.question_id) not in hinted
            )
        ]
        for point_id, attempts in latest_question_attempts_by_objective(progress).items()
    }


def latest_question_attempts_by_objective(
    progress: LearningProgress,
) -> dict[str, list[QuizAttempt]]:
    """Resolve durable question identity before inspecting its final status."""
    grouped: dict[str, dict[str, QuizAttempt]] = {}
    for attempt in sorted(progress.quiz_attempts, key=lambda item: item.timestamp):
        if attempt.question_id:
            grouped.setdefault(attempt.knowledge_point_id, {})[attempt.question_id] = attempt
    return {
        point_id: sorted(attempts.values(), key=lambda item: item.timestamp)
        for point_id, attempts in grouped.items()
    }


def attempt_result(attempt: QuizAttempt) -> str:
    return attempt.result or ("correct" if attempt.is_correct else "incorrect")
