"""CoCo's own small database, one per account: ``workspace/coco/coco.sqlite3``.

* ``video_days``: which days each video was watched. Upstream keeps only the
  latest position per video, so a video watched over three evenings would
  count as one study day.
* ``rewards``: the parent's reward list (kept in the admin account's database).
* ``redemptions``: rewards a learner exchanged points for (in her database).
* ``notices``: reminders already sent to the parent (admin database), so a
  restart never sends the evening summary twice.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
import logging
from pathlib import Path
import sqlite3
import time
from typing import Any
import uuid
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

DB_NAME = "coco.sqlite3"
DAY_ZONE = ZoneInfo("Asia/Shanghai")
TITLE_MAX = 60
COST_MAX = 100_000
STATUSES = ("pending", "fulfilled", "refunded")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS video_days(
    day TEXT NOT NULL, material_id TEXT NOT NULL, max_fraction REAL NOT NULL,
    first_at REAL NOT NULL, last_at REAL NOT NULL, PRIMARY KEY(day, material_id));
CREATE TABLE IF NOT EXISTS rewards(
    reward_id TEXT PRIMARY KEY, title TEXT NOT NULL, cost INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS redemptions(
    redemption_id TEXT PRIMARY KEY, reward_id TEXT NOT NULL, title TEXT NOT NULL,
    cost INTEGER NOT NULL, status TEXT NOT NULL, requested_at REAL NOT NULL, decided_at REAL);
CREATE TABLE IF NOT EXISTS notices(
    kind TEXT NOT NULL, key TEXT NOT NULL, sent_at REAL NOT NULL, PRIMARY KEY(kind, key));
"""


class InsufficientPoints(ValueError):
    """The learner does not have enough points for the reward."""


def db_path(paths: Any) -> Path:
    return paths.get_workspace_dir() / "coco" / DB_NAME


@dataclass(frozen=True)
class Reward:
    reward_id: str
    title: str
    cost: int
    active: bool


@dataclass(frozen=True)
class Redemption:
    redemption_id: str
    reward_id: str
    title: str
    cost: int
    status: str
    requested_at: float
    decided_at: float | None


def validate_reward(title: str, cost: int) -> tuple[str, int]:
    title = " ".join(str(title or "").split())
    if not title or len(title) > TITLE_MAX:
        raise ValueError(f"奖励名称要写 1 到 {TITLE_MAX} 个字")
    if not isinstance(cost, int) or not 1 <= cost <= COST_MAX:
        raise ValueError(f"所需积分要在 1 到 {COST_MAX} 之间")
    return title, cost


class CocoStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(_SCHEMA)
            with conn:
                yield conn

    # -- video days ---------------------------------------------------------
    def record_video_day(self, material_id: str, fraction: float, now: float | None = None) -> None:
        now = time.time() if now is None else now
        day = datetime.fromtimestamp(now, DAY_ZONE).date().isoformat()
        fraction = min(max(float(fraction), 0.0), 1.0)
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO video_days VALUES(?, ?, ?, ?, ?) ON CONFLICT(day, material_id) DO UPDATE "
                "SET max_fraction = MAX(max_fraction, excluded.max_fraction), last_at = excluded.last_at",
                (day, material_id, fraction, now, now),
            )

    # -- rewards (admin database) ------------------------------------------
    def rewards(self, *, include_inactive: bool = False) -> list[Reward]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM rewards WHERE active = 1 OR ? ORDER BY cost, created_at",
                (int(include_inactive),),
            ).fetchall()
        return [Reward(r["reward_id"], r["title"], r["cost"], bool(r["active"])) for r in rows]

    def reward(self, reward_id: str) -> Reward | None:
        return next((r for r in self.rewards() if r.reward_id == reward_id), None)

    def add_reward(self, title: str, cost: int, now: float | None = None) -> Reward:
        title, cost = validate_reward(title, cost)
        now = time.time() if now is None else now
        reward = Reward(f"rwd_{uuid.uuid4().hex[:12]}", title, cost, True)
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO rewards VALUES(?, ?, ?, 1, ?, ?)",
                (reward.reward_id, title, cost, now, now),
            )
        return reward

    def update_reward(self, reward_id: str, title: str, cost: int) -> Reward:
        title, cost = validate_reward(title, cost)
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE rewards SET title = ?, cost = ?, updated_at = ? "
                "WHERE reward_id = ? AND active = 1",
                (title, cost, time.time(), reward_id),
            ).rowcount
        if not changed:
            raise LookupError("奖励不存在")
        return Reward(reward_id, title, cost, True)

    def remove_reward(self, reward_id: str) -> None:
        """Hide a reward; past redemptions keep their own title and cost."""
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE rewards SET active = 0, updated_at = ? WHERE reward_id = ? AND active = 1",
                (time.time(), reward_id),
            ).rowcount
        if not changed:
            raise LookupError("奖励不存在")

    # -- redemptions (learner database) -------------------------------------
    def redemptions(self) -> list[Redemption]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM redemptions ORDER BY requested_at DESC").fetchall()
        return [Redemption(**dict(row)) for row in rows]

    def spent(self) -> int:
        """Points taken by pending and fulfilled redemptions."""
        with self.connect() as conn:
            (total,) = conn.execute(
                "SELECT COALESCE(SUM(cost), 0) FROM redemptions WHERE status != 'refunded'"
            ).fetchone()
        return int(total)

    def redeem(self, reward: Reward, earned: int, now: float | None = None) -> Redemption:
        """Exchange points for ``reward`` if ``earned`` minus what is spent covers it."""
        now = time.time() if now is None else now
        redemption = Redemption(
            f"rdm_{uuid.uuid4().hex[:12]}",
            reward.reward_id,
            reward.title,
            reward.cost,
            "pending",
            now,
            None,
        )
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")  # two taps at once must not both spend
            (spent,) = conn.execute(
                "SELECT COALESCE(SUM(cost), 0) FROM redemptions WHERE status != 'refunded'"
            ).fetchone()
            if earned - int(spent) < reward.cost:
                raise InsufficientPoints("积分不够")
            conn.execute(
                "INSERT INTO redemptions VALUES(?, ?, ?, ?, ?, ?, ?)",
                (
                    redemption.redemption_id,
                    reward.reward_id,
                    reward.title,
                    reward.cost,
                    "pending",
                    now,
                    None,
                ),
            )
        return redemption

    def decide(self, redemption_id: str, status: str, now: float | None = None) -> Redemption:
        """Mark a pending redemption fulfilled, or refund its points."""
        if status not in ("fulfilled", "refunded"):
            raise ValueError("status must be fulfilled or refunded")
        now = time.time() if now is None else now
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE redemptions SET status = ?, decided_at = ? "
                "WHERE redemption_id = ? AND status = 'pending'",
                (status, now, redemption_id),
            ).rowcount
            row = conn.execute(
                "SELECT * FROM redemptions WHERE redemption_id = ?", (redemption_id,)
            ).fetchone()
        if row is None:
            raise LookupError("兑换记录不存在")
        if not changed:
            raise ValueError("这条兑换已经处理过了")
        return Redemption(**dict(row))

    # -- notices (admin database) -------------------------------------------
    def claim_notice(self, kind: str, key: str, now: float | None = None) -> bool:
        """Reserve a reminder; False if it was already sent (or is being sent)."""
        now = time.time() if now is None else now
        with self.connect() as conn:
            return (
                conn.execute(
                    "INSERT OR IGNORE INTO notices VALUES(?, ?, ?)", (kind, key, now)
                ).rowcount
                == 1
            )

    def release_notice(self, kind: str, key: str) -> None:
        """Undo a claim whose message could not be sent, so it is tried again."""
        with self.connect() as conn:
            conn.execute("DELETE FROM notices WHERE kind = ? AND key = ?", (kind, key))


def record_video_day(material_id: str, fraction: float) -> None:
    """Hook for the reading position save: never lets a failure reach the caller."""
    try:
        from deeptutor.multi_user.paths import get_current_path_service

        CocoStore(db_path(get_current_path_service())).record_video_day(material_id, fraction)
    except Exception as exc:  # the video position itself is already saved
        logger.warning("CoCo video day not recorded: %s", type(exc).__name__)


def read_video_day_times(path: Path) -> list[float]:
    """Last watch time of each (day, video), read-only; empty if never recorded."""
    if not path.exists():
        return []
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
        found = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'video_days'"
        ).fetchone()
        if not found:
            return []
        return [
            float(at)
            for (at,) in conn.execute("SELECT last_at FROM video_days WHERE max_fraction > 0")
        ]


def read_video_days(path: Path | None, day: str) -> dict[str, float]:
    """material_id -> furthest fraction watched on ``day`` (YYYY-MM-DD, Asia/Shanghai)."""
    if path is None or not path.exists():
        return {}
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
        found = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'video_days'"
        ).fetchone()
        if not found:
            return {}
        return {
            str(material_id): float(fraction)
            for material_id, fraction in conn.execute(
                "SELECT material_id, max_fraction FROM video_days "
                "WHERE day = ? AND max_fraction > 0 ORDER BY first_at",
                (day,),
            )
        }
