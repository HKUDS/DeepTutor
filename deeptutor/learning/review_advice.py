"""Advisory review order based on distinct, recent independent failures."""

from __future__ import annotations

from deeptutor.learning.evidence_projection import attempt_result, independent_attempts_by_objective
from deeptutor.learning.models import LearningProgress, ReviewTask
from deeptutor.learning.scheduler import review_sort_key


def repeated_failure_candidates(progress: LearningProgress) -> dict[str, dict]:
    """Two failed or partial independent checks among the last five.

    The result identifies repeated difficulty with an objective. It does not
    infer that the mistakes had the same cause or change mastery/retention.
    """
    candidates = {}
    for point_id, attempts in independent_attempts_by_objective(progress).items():
        failed = [attempt for attempt in attempts[-5:] if attempt_result(attempt) != "correct"]
        if len(failed) >= 2:
            candidates[point_id] = {
                "count": len(failed),
                "question_ids": [attempt.question_id for attempt in failed],
            }
    return candidates


def recommended_due_review_ranks(
    tasks: list[ReviewTask], failures: dict[str, dict], *, now: float
) -> dict[str, int]:
    """Optional presentation order; preserve eligibility and original risk.

    Group similar risks in five-percentage-point bands and favor an objective
    with recurring independent failures within its band. Ties fall back to
    the scheduler's existing order. A fixed band is transitive and stable.
    """
    due = [task for task in tasks if task.due_at <= now]
    due.sort(
        key=lambda task: (
            -int(task.forgetting_risk * 20),
            -failures.get(task.knowledge_point_id, {}).get("count", 0),
            *review_sort_key(task, now=now),
            task.id,
        )
    )
    return {task.id: index for index, task in enumerate(due)}
