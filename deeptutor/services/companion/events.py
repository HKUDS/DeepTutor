"""单个事件的投递目标和内容。队列与定时器共用同一个入队操作。"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import sqlite3
from typing import Any


@dataclass(frozen=True)
class Target:
    user_id: str
    agent_id: str
    topic: str


@dataclass(frozen=True)
class Event:
    type: str
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.type.strip() or self.type == "user_message":
            raise ValueError("A custom event needs a non-reserved type.")


def insert_event(
    conn: sqlite3.Connection,
    target: Target,
    event: Event,
    *,
    event_id: str,
    scheduled_at_ms: int,
    now_ms: int,
    timer_id: str | None = None,
    timer_revision: int = 0,
    is_late: bool = False,
    skipped: str = "",
    lane_key: str = "",
) -> bool:
    """只忽略同一事件的重放。其他写入错误应让整个事务回滚。"""
    cursor = conn.execute(
        "INSERT INTO events (event_id,user_id,companion_id,topic,lane_key,kind,trigger_type,"
        " payload_json,priority,prompt,timer_id,timer_revision,scheduled_at_ms,not_before_ms,"
        " is_late,status,detail,created_at_ms,finished_at_ms)"
        " VALUES (?,?,?,?,?,?,?,?,10,'',?,?,?,?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING",
        (
            event_id,
            target.user_id,
            target.agent_id,
            target.topic,
            lane_key or f"channel:{target.topic}",
            "timer" if timer_id else "event",
            event.type,
            json.dumps(event.payload, ensure_ascii=False),
            timer_id,
            timer_revision,
            scheduled_at_ms,
            max(scheduled_at_ms, now_ms),
            int(is_late),
            "skipped" if skipped else "pending",
            skipped,
            now_ms,
            now_ms if skipped else None,
        ),
    )
    return cursor.rowcount == 1
