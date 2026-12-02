"""CoCo points: earned from what she has learned, spent on the parent's rewards.

Points are never stored, only counted from the learning records, so they
cannot be edited or farmed:

* +10 for every video watched to the end (once per video),
* +5 for every practice question answered correctly at least once
  (graded where possible, see grading.py),
* +2 for every study day that follows another study day.

Spending is the redemption ledger in her own CoCo database; a refunded
redemption gives its points back.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

from deeptutor.coco.progress import (
    WATCHED_AT,
    LearnerDatabases,
    read_lessons,
    read_messages,
    read_practice,
    read_video_progress,
    study_days,
    study_times,
)
from deeptutor.coco.store import CocoStore

POINTS_PER_VIDEO = 10
POINTS_PER_QUESTION = 5
POINTS_PER_STREAK_DAY = 2


def earned_points(databases: LearnerDatabases, zone: ZoneInfo) -> dict[str, Any]:
    videos = read_video_progress(databases.mastery)
    _lessons, session_material = read_lessons(databases.catalog)
    messages = read_messages(databases.chat, set(session_material))
    practice = read_practice(databases.chat)
    days = study_days(study_times(databases, videos, messages, practice), zone)
    counts = (
        (
            "video",
            "看完的视频",
            POINTS_PER_VIDEO,
            sum(1 for fraction, _at in videos.values() if fraction >= WATCHED_AT),
        ),
        (
            "question",
            "做对的题",
            POINTS_PER_QUESTION,
            sum(1 for entry in practice if any(review.correct for review in entry.reviews)),
        ),
        (
            "streak_day",
            "连续学习的天数",
            POINTS_PER_STREAK_DAY,
            sum(1 for day in days if day - timedelta(days=1) in days),
        ),
    )
    items = [
        {"kind": kind, "label": label, "each": each, "count": count, "points": each * count}
        for kind, label, each, count in counts
    ]
    return {"items": items, "total": sum(item["points"] for item in items)}


def _learner_store(databases: LearnerDatabases) -> CocoStore:
    if databases.coco is None:
        raise ValueError("learner databases need a CoCo database path")
    return CocoStore(databases.coco)


def points_report(
    databases: LearnerDatabases, rewards: CocoStore, zone: ZoneInfo
) -> dict[str, Any]:
    earned = earned_points(databases, zone)
    learner = _learner_store(databases)
    spent = learner.spent()
    return {
        "earned": earned,
        "spent": spent,
        "balance": earned["total"] - spent,
        "rewards": [asdict(reward) for reward in rewards.rewards()],
        "redemptions": [asdict(row) for row in learner.redemptions()],
    }


def redeem(
    databases: LearnerDatabases, rewards: CocoStore, reward_id: str, zone: ZoneInfo
) -> dict[str, Any]:
    reward = rewards.reward(reward_id)
    if reward is None:
        raise LookupError("这个奖励已经没有了")
    earned = earned_points(databases, zone)["total"]
    return asdict(_learner_store(databases).redeem(reward, earned))
