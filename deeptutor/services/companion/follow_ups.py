"""一次许可绑定一次约定到期。提议随候选保存，排期随 Web 发布提交。"""

from __future__ import annotations

import sqlite3

from deeptutor.services.companion.contracts import (
    Agreement,
    FollowUp,
    Trigger,
    agreement_event_id,
    delivery_message_id,
)
from deeptutor.services.companion.events import Event
from deeptutor.services.companion.queue import QueuedEvent
from deeptutor.services.companion.schedule import Schedule
from deeptutor.services.companion.timers import TimerService

# 模型执行、结果提交和通知重试共用同一份授权检查。
FOLLOW_UP_SOURCE = """
        SELECT events.*, t.origin_ref, json_extract(t.schedule_json,'$.tz') AS timezone,
               json_extract(events.payload_json,'$.content') AS reason
        FROM events JOIN timers t ON t.timer_id=events.timer_id
        JOIN follow_ups f ON f.source_event_id=t.origin_ref
        JOIN events src ON src.event_id=f.source_event_id
        JOIN timers a ON a.timer_id=src.timer_id
        JOIN outbox o ON o.event_id=src.event_id
        WHERE events.event_id=? AND events.trigger_type='follow_up_due'
          AND t.timer_id='follow_up:' || f.source_event_id
          AND t.event_type='follow_up_due' AND t.status='done' AND t.revision=events.timer_revision
          AND events.event_id=t.timer_id || ':' || events.scheduled_at_ms
          AND t.payload_json=events.payload_json
          AND f.revoked=0 AND f.user_id=events.user_id AND f.source_revision=src.timer_revision
          AND json_extract(t.payload_json,'$.source_message_id')=o.message_id
          AND json_extract(t.payload_json,'$.source_turn_id')=f.source_turn_id
          AND json_extract(t.payload_json,'$.content')=f.reason
          AND events.scheduled_at_ms=o.web_at_ms+f.after_minutes*60000
          AND src.trigger_type='agreement_due' AND o.web_at_ms IS NOT NULL
          AND src.user_id=events.user_id AND src.companion_id=events.companion_id AND src.topic=events.topic
          AND t.topic=events.topic AND a.topic=events.topic
          AND a.status IN ('active','done') AND a.revision=src.timer_revision
"""


class FollowUpService:
    def __init__(self, timers: TimerService):
        self.timers = timers
        self.store = timers.store

    def authorize_once(self, user_id: str, agreement: Agreement) -> str:
        """服务端用本人确认的约定版本和下次触发时刻授权。"""
        if agreement.next_run_at_ms is None or agreement.next_run_at_ms <= self.timers.now_ms():
            raise LookupError("No upcoming occurrence.")
        source = agreement_event_id(agreement.agreement_id, agreement.next_run_at_ms)
        with self.store.tx() as conn:
            timer = conn.execute(
                "SELECT revision FROM timers WHERE timer_id=? AND user_id=? AND companion_id=? AND topic=?"
                " AND event_type='agreement_due' AND status='active' AND next_fire_at_ms=?"
                " AND revision=? AND NOT EXISTS (SELECT 1 FROM events WHERE event_id=?)"
                " AND NOT EXISTS (SELECT 1 FROM follow_ups WHERE source_event_id=?"
                " AND (revoked=1 OR source_revision!=timers.revision))",
                (
                    f"agreement:{agreement.agreement_id}",
                    user_id,
                    agreement.companion_id,
                    agreement.topic,
                    agreement.next_run_at_ms,
                    agreement.revision,
                    source,
                    source,
                ),
            ).fetchone()
            if not timer:
                raise LookupError("The selected occurrence is unavailable.")
            conn.execute(
                "INSERT INTO follow_ups(source_event_id,user_id,source_revision) VALUES(?,?,?)"
                " ON CONFLICT(source_event_id) DO NOTHING",
                (source, user_id, timer["revision"]),
            )
        return source

    def available(self, user_id: str, companion_id: str) -> set[str]:
        """用户撤回的那一次不再展示授权入口，下一期独立判断。"""
        return {
            row[0].removeprefix("agreement:")
            for row in self.store.query(
                """
             SELECT timer_id FROM timers t WHERE user_id=? AND companion_id=?
              AND event_type='agreement_due' AND status='active' AND next_fire_at_ms>?
              AND NOT EXISTS (SELECT 1 FROM follow_ups WHERE source_event_id=t.timer_id || ':' || t.next_fire_at_ms)
              AND NOT EXISTS (SELECT 1 FROM events WHERE event_id=t.timer_id || ':' || t.next_fire_at_ms)
        """,
                (user_id, companion_id, self.timers.now_ms()),
            )
        }

    def pending(self, user_id: str, companion_id: str) -> list[dict]:
        """展示下一次许可及原消息已发布、尚可撤回的跟进。"""
        rows = self.store.query(
            """
            SELECT f.source_event_id AS source,a.topic,
                   json_extract(a.payload_json,'$.content') AS content,
                   COALESCE(t.next_fire_at_ms,t.last_fired_at_ms) AS check_at_ms
              FROM follow_ups f JOIN timers a ON
                   substr(f.source_event_id,1,length(a.timer_id)+1)=a.timer_id || ':'
              LEFT JOIN events src ON src.event_id=f.source_event_id
              LEFT JOIN timers t ON t.timer_id='follow_up:' || f.source_event_id
              LEFT JOIN events e ON e.timer_id=t.timer_id
              LEFT JOIN outbox o ON o.event_id=e.event_id
             WHERE f.user_id=? AND a.user_id=f.user_id AND a.companion_id=?
               AND a.event_type='agreement_due' AND a.status IN ('active','done')
               AND a.revision=f.source_revision AND f.revoked=0
               AND ((src.event_id IS NULL AND f.source_event_id=a.timer_id || ':' || a.next_fire_at_ms)
                    OR src.status IN ('pending','running','turn_done')
                    OR t.status='active' OR e.status IN ('pending','running','turn_done')
                    OR o.im_status IN ('pending','retry'))
             ORDER BY f.rowid
        """,
            (user_id, companion_id),
        )
        return [dict(row) for row in rows]

    def revoke(self, user_id: str, source_event_id: str) -> bool:
        """撤回一次授权，保留已发布的原题，停止尚未发出的跟进。"""
        with self.store.tx() as conn:
            if not conn.execute(
                "UPDATE follow_ups SET revoked=1 WHERE source_event_id=? AND user_id=? AND revoked=0",
                (source_event_id, user_id),
            ).rowcount:
                return False
            timer_id = f"follow_up:{source_event_id}"
            conn.execute(
                "UPDATE timers SET status='deleted',revision=revision+1,next_fire_at_ms=NULL,updated_at_ms=?"
                " WHERE timer_id=? AND status='active'",
                (self.timers.now_ms(), timer_id),
            )
            conn.execute(
                "UPDATE outbox SET next_try_ms=0 WHERE im_status IN ('pending','retry')"
                " AND event_id IN (SELECT event_id FROM events WHERE timer_id=?)",
                (timer_id,),
            )
        return True

    def allowed(self, trigger: Trigger) -> bool:
        return trigger.trigger_type == "agreement_due" and bool(
            self.store.query(
                "SELECT 1 FROM follow_ups f JOIN events e ON e.event_id=f.source_event_id"
                " WHERE e.event_id=? AND f.user_id=e.user_id AND e.user_id=? AND e.companion_id=?"
                " AND e.topic=? AND f.source_revision=e.timer_revision AND f.revoked=0 AND e.status='running'",
                (trigger.event_id, trigger.user_id, trigger.companion_id, trigger.topic),
            )
        )

    def source(self, event_id: str) -> sqlite3.Row | None:
        rows = self.store.query(FOLLOW_UP_SOURCE, (event_id,))
        if not rows:
            return None
        row = rows[0]
        if row["status"] != "running" or row["lease_until_ms"] <= self.timers.now_ms():
            return None
        return row

    @staticmethod
    def save(conn: sqlite3.Connection, event: QueuedEvent, proposal: FollowUp | None) -> None:
        conn.execute(
            "UPDATE follow_ups SET after_minutes=?,reason=?,source_turn_id=?"
            " WHERE source_event_id=? AND user_id=? AND source_revision=? AND revoked=0",
            (
                proposal.after_minutes if proposal else None,
                proposal.reason if proposal else None,
                proposal.source_turn_id if proposal else None,
                event.event_id,
                event.user_id,
                event.timer_revision,
            ),
        )

    def schedule(
        self, conn: sqlite3.Connection, event: QueuedEvent, visible_ms: int, tz: str
    ) -> None:
        row = conn.execute(
            "SELECT * FROM follow_ups WHERE source_event_id=? AND user_id=? AND source_revision=?"
            " AND revoked=0 AND after_minutes IS NOT NULL",
            (event.event_id, event.user_id, event.timer_revision),
        ).fetchone()
        if row:
            self.timers.insert(
                conn,
                event.target,
                Schedule("once", tz, at_ms=visible_ms + row["after_minutes"] * 60_000),
                Event(
                    "follow_up_due",
                    {
                        "content": row["reason"],
                        "source_message_id": delivery_message_id(event.event_id),
                        "source_turn_id": row["source_turn_id"],
                    },
                ),
                timer_id=f"follow_up:{event.event_id}",
                origin_ref=event.event_id,
                created_at_ms=visible_ms,
            )
