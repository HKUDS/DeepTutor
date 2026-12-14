"""Timeline-driven retention curve R(t) = exp(-(t - t_last) / S) for any knowledge point."""

from __future__ import annotations

from collections.abc import Sequence
import math
import time

from pydantic import BaseModel, ConfigDict

from .objects import LearningCommit

_SECONDS_PER_DAY = 86400.0
_MIN_STABILITY_DAYS = 0.5
_MAX_STABILITY_DAYS = 365.0
_SAME_SESSION_DAYS = 0.25  # < 6 hours is immediate practice, not delayed retrieval


class RetentionSnapshot(BaseModel):
    """Computed retention state derived solely by replaying a KP's commit timeline."""

    model_config = ConfigDict(extra="ignore")

    kp_id: str
    stability_days: float
    retrievability: float
    forgetting_risk: float
    desired_retention: float
    review_count: int
    lapse_count: int
    last_event_at: float | None = None
    next_due_at: float | None = None
    is_due: bool = False
    recurring_lapse_warning: bool = False


def compute_kp_retention(
    commits: Sequence[LearningCommit],
    *,
    kp_id: str = "",
    now: float | None = None,
    desired_retention: float = 0.9,
) -> RetentionSnapshot:
    """Replay chronological timeline commits to derive personal stability S and R(t)."""
    effective_now = float(now if now is not None else time.time())
    target_retention = min(max(float(desired_retention), 0.7), 0.99)

    ordered = sorted(
        (
            c
            for c in commits
            if c.action != "revert" and c.trailers.outcome in {"correct", "partial", "incorrect"}
        ),
        key=lambda c: (c.timestamp, c.seq),
    )
    resolved_kp = kp_id or (ordered[0].kp_id if ordered else "")

    if not ordered:
        return RetentionSnapshot(
            kp_id=resolved_kp,
            stability_days=1.0,
            retrievability=0.0,
            forgetting_risk=1.0,
            desired_retention=target_retention,
            review_count=0,
            lapse_count=0,
            last_event_at=None,
            next_due_at=effective_now,
            is_due=True,
            recurring_lapse_warning=False,
        )

    stability = 1.0
    review_count = 0
    lapse_count = 0
    last_ts: float | None = None

    for commit in ordered:
        outcome = commit.trailers.outcome
        independent = commit.trailers.independent is not False and commit.trailers.hints_used == 0
        elapsed_days = (
            max(0.0, (commit.timestamp - last_ts) / _SECONDS_PER_DAY)
            if last_ts is not None
            else 0.0
        )
        review_count += 1

        if outcome == "incorrect":
            lapse_count += 1
            stability = max(_MIN_STABILITY_DAYS, stability * 0.45)
        elif outcome == "partial":
            stability = max(_MIN_STABILITY_DAYS, stability * 0.85)
        elif outcome == "correct":
            if last_ts is None:
                stability = 2.0 if independent else 1.0
            elif elapsed_days < _SAME_SESSION_DAYS:
                # Same-session repetition does not artificially inflate long-term stability.
                stability = min(_MAX_STABILITY_DAYS, stability * (1.05 if independent else 1.0))
            else:
                # Delayed independent retrieval grows stability faster when retrieved near decay.
                retrievability_at_review = math.exp(
                    -elapsed_days / max(stability, _MIN_STABILITY_DAYS)
                )
                spacing_bonus = 1.0 + (1.0 - retrievability_at_review) * 1.4
                gain = (1.65 if independent else 1.15) * spacing_bonus
                stability = min(_MAX_STABILITY_DAYS, max(stability + 0.5, stability * gain))

        last_ts = commit.timestamp

    elapsed_now_days = max(0.0, (effective_now - (last_ts or effective_now)) / _SECONDS_PER_DAY)
    retrievability = math.exp(-elapsed_now_days / max(stability, _MIN_STABILITY_DAYS))
    forgetting_risk = max(0.0, min(1.0, 1.0 - retrievability))
    # Solve exp(-dt / S) = desired_retention  =>  dt = -S * ln(desired_retention)
    interval_days = max(0.25, -stability * math.log(target_retention))
    next_due_at = (last_ts or effective_now) + interval_days * _SECONDS_PER_DAY

    return RetentionSnapshot(
        kp_id=resolved_kp,
        stability_days=round(stability, 3),
        retrievability=round(retrievability, 4),
        forgetting_risk=round(forgetting_risk, 4),
        desired_retention=target_retention,
        review_count=review_count,
        lapse_count=lapse_count,
        last_event_at=last_ts,
        next_due_at=next_due_at,
        is_due=effective_now >= next_due_at,
        recurring_lapse_warning=lapse_count >= 2,
    )
