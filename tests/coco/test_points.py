from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sqlite3
import threading

import pytest

from deeptutor.coco.points import earned_points, points_report, redeem
from deeptutor.coco.store import CocoStore, InsufficientPoints, read_video_day_times
from tests.coco.test_progress import TZ, at, seed


@pytest.fixture
def databases(tmp_path: Path):
    return replace(seed(tmp_path), coco=tmp_path / "coco" / "coco.sqlite3")


@pytest.fixture
def rewards(tmp_path: Path) -> CocoStore:
    return CocoStore(tmp_path / "admin" / "coco.sqlite3")


def points_of(earned: dict) -> dict[str, tuple[int, int]]:
    return {item["kind"]: (item["count"], item["points"]) for item in earned["items"]}


def test_points_count_videos_questions_and_streak_days(databases) -> None:
    earned = earned_points(databases, TZ)
    # m1 watched; entry 1 answered right once (9 for 8 and 30 for 36 are wrong);
    # studied 11-30, 12-01, 12-02: two days follow another.
    assert points_of(earned) == {"video": (1, 10), "question": (1, 5), "streak_day": (2, 4)}
    assert earned["total"] == 19


def test_video_days_extend_the_streak(databases) -> None:
    store = CocoStore(databases.coco)
    store.record_video_day("m2", 0.2, now=at("2026-11-28"))
    store.record_video_day("m2", 0.3, now=at("2026-11-29"))
    assert points_of(earned_points(databases, TZ))["streak_day"] == (4, 8)


def test_video_day_keeps_the_furthest_point_and_skips_unplayed(tmp_path: Path) -> None:
    store = CocoStore(tmp_path / "coco.sqlite3")
    store.record_video_day("m1", 0.6, now=at("2026-12-01", 19))
    store.record_video_day("m1", 0.2, now=at("2026-12-01", 20))
    store.record_video_day("m2", 0.0, now=at("2026-12-01", 20))
    with sqlite3.connect(store.path) as conn:
        rows = conn.execute("SELECT material_id, max_fraction, last_at FROM video_days").fetchall()
    assert ("m1", 0.6, at("2026-12-01", 20)) in rows
    assert read_video_day_times(store.path) == [at("2026-12-01", 20)]


def test_redeeming_spends_points_and_refunds_give_them_back(databases, rewards) -> None:
    movie = rewards.add_reward("周末看电影", 15)
    redeemed = redeem(databases, rewards, movie.reward_id, TZ)
    assert redeemed["status"] == "pending" and redeemed["cost"] == 15
    report = points_report(databases, rewards, TZ)
    assert (report["spent"], report["balance"]) == (15, 4)
    with pytest.raises(InsufficientPoints):
        redeem(databases, rewards, movie.reward_id, TZ)
    CocoStore(databases.coco).decide(redeemed["redemption_id"], "refunded")
    assert points_report(databases, rewards, TZ)["balance"] == 19


def test_fulfilled_redemption_stays_spent_and_is_decided_once(databases, rewards) -> None:
    sticker = rewards.add_reward("贴纸", 5)
    redeemed = redeem(databases, rewards, sticker.reward_id, TZ)
    learner = CocoStore(databases.coco)
    assert learner.decide(redeemed["redemption_id"], "fulfilled").status == "fulfilled"
    with pytest.raises(ValueError):
        learner.decide(redeemed["redemption_id"], "refunded")
    with pytest.raises(LookupError):
        learner.decide("rdm_missing", "fulfilled")
    assert points_report(databases, rewards, TZ)["balance"] == 14


def test_two_taps_at_once_cannot_overspend(databases, rewards) -> None:
    big = rewards.add_reward("大奖", 12)
    outcomes: list[str] = []

    def tap() -> None:
        try:
            redeem(databases, rewards, big.reward_id, TZ)
            outcomes.append("ok")
        except InsufficientPoints:
            outcomes.append("refused")

    threads = [threading.Thread(target=tap) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes) == ["ok", "refused", "refused", "refused"]


def test_removed_reward_cannot_be_redeemed_but_history_keeps_it(databases, rewards) -> None:
    toy = rewards.add_reward("小玩具", 5)
    redeem(databases, rewards, toy.reward_id, TZ)
    rewards.remove_reward(toy.reward_id)
    report = points_report(databases, rewards, TZ)
    assert report["rewards"] == []
    assert report["redemptions"][0]["title"] == "小玩具"
    with pytest.raises(LookupError):
        redeem(databases, rewards, toy.reward_id, TZ)


@pytest.mark.parametrize(("title", "cost"), [("", 5), ("x" * 61, 5), ("ok", 0), ("ok", 100_001)])
def test_reward_validation(rewards, title: str, cost: int) -> None:
    with pytest.raises(ValueError):
        rewards.add_reward(title, cost)


def test_reward_update_and_unknown_ids(rewards) -> None:
    toy = rewards.add_reward("  小   玩具 ", 5)
    assert toy.title == "小 玩具"
    assert rewards.update_reward(toy.reward_id, "大玩具", 50).cost == 50
    assert [r.title for r in rewards.rewards()] == ["大玩具"]
    with pytest.raises(LookupError):
        rewards.update_reward("rwd_missing", "x", 1)
    with pytest.raises(LookupError):
        rewards.remove_reward("rwd_missing")
