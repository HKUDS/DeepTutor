"""持续关注。用户确认的周期定时器是授权，临时复查引用同一份授权。"""

from datetime import datetime, timedelta
import json
import sqlite3
import uuid

from deeptutor.services.companion.channels import Channels
from deeptutor.services.companion.contracts import Revisit, Trigger
from deeptutor.services.companion.events import Event, Target
from deeptutor.services.companion.queue import QueuedEvent
from deeptutor.services.companion.schedule import Schedule, next_run_at_ms, zone
from deeptutor.services.companion.timers import Timer, TimerService

# 周期日程和临时复查都要核对原授权及其有效期。
ATTENTION_SOURCE = """
 SELECT events.*, json_extract(a.schedule_json,'$.tz') AS timezone,
        json_extract(a.schedule_json,'$.until_ms') AS until_ms,
        a.timer_id AS grant_id, a.created_at_ms AS granted_ms, t.created_at_ms AS planned_ms,
        a.next_fire_at_ms AS next_check, json_extract(a.payload_json,'$.content') AS purpose,
        json_extract(events.payload_json,'$.content') AS reason
 FROM events JOIN timers t ON t.timer_id=events.timer_id
 JOIN timers a ON a.timer_id=COALESCE(NULLIF(t.origin_ref,''), t.timer_id)
 WHERE events.event_id=? AND events.trigger_type='heartbeat_due' AND t.event_type='heartbeat_due'
   AND t.user_id=events.user_id AND t.companion_id=events.companion_id AND t.topic=events.topic
   AND t.revision=events.timer_revision AND t.status IN ('active','done')
   AND t.payload_json=events.payload_json AND events.event_id=t.timer_id || ':' || events.scheduled_at_ms
   AND a.timer_id GLOB 'attention:*' AND a.event_type='heartbeat_due'
   AND a.status IN ('active','done') AND a.user_id=events.user_id
   AND a.companion_id=events.companion_id AND a.topic=events.topic
   AND (t.timer_id=a.timer_id OR
       (t.timer_id GLOB 'revisit:*' AND t.status='done' AND a.revision=json_extract(t.payload_json,'$.revision')))
   AND json_extract(a.schedule_json,'$.until_ms') > ?
"""


MIN_INTERVAL_MINUTES = 15

_GRANTS = """SELECT * FROM timers WHERE event_type='heartbeat_due'
             AND timer_id GLOB 'attention:*' AND user_id=? AND companion_id=?
             AND status!='deleted' AND json_extract(schedule_json,'$.until_ms')>?"""


def _receipt(timer: Timer) -> dict:
    return dict(
        id=timer.timer_id,
        topic=timer.target.topic,
        content=timer.event.payload["content"],
        status="paused" if timer.status == "paused" else "active",
        revisit_at_ms=None,
        revision=timer.revision,
        at=timer.schedule.local_time,
        timezone=timer.schedule.tz,
        until_ms=timer.schedule.until_ms,
        next_run_at_ms=timer.next_fire_at_ms if timer.status == "active" else None,
    )


class AttentionService:
    daily_limit = 12

    def __init__(self, timers: TimerService):
        self.timers = timers
        self.store = timers.store
        self.now_ms = timers.now_ms

    def list_for_user(self, user_id: str, partner_id: str) -> list[dict]:
        rows = self.store.query(
            _GRANTS + " ORDER BY created_at_ms,rowid", (user_id, partner_id, self.now_ms())
        )
        pending = {
            r["origin_ref"]: r["next_fire_at_ms"]
            for r in self.store.query(
                "SELECT origin_ref,next_fire_at_ms FROM timers WHERE user_id=? AND companion_id=? AND event_type='heartbeat_due' AND timer_id GLOB 'revisit:*' AND status='active'",
                (user_id, partner_id),
            )
        }
        return [
            dict(_receipt(Timer.from_row(row)), revisit_at_ms=pending.get(row["timer_id"]))
            for row in rows
        ]

    def grant(self, target: Target, content: str, at: str, timezone: str, until: str) -> dict:
        tz = zone(timezone)
        end = datetime.fromisoformat(until).replace(tzinfo=tz)
        if datetime.fromtimestamp(end.timestamp(), tz) != end or not content.strip():
            raise ValueError("Invalid end time or purpose.")
        schedule = Schedule(
            "daily", timezone, local_time=at, until_ms=round(end.timestamp() * 1000)
        )
        with self.store.tx() as conn:
            Channels(self.store, target.user_id, target.agent_id).require(target.topic, conn)
            for row in conn.execute(
                _GRANTS + " AND topic=?",
                (target.user_id, target.agent_id, self.now_ms(), target.topic),
            ):
                old = Timer.from_row(row)
                if old.event.payload["content"] == content and old.schedule == schedule:
                    return _receipt(old)
            timer = self.timers.insert(
                conn,
                target,
                schedule,
                Event("heartbeat_due", {"content": content}),
                timer_id="attention:" + uuid.uuid4().hex,
            )
            return _receipt(timer)

    def change(self, target: Target, key: str, revision: int, action: str) -> dict:
        with self.store.tx() as conn:
            now = self.now_ms()
            row = conn.execute(
                _GRANTS + " AND topic=? AND timer_id=? AND revision=?",
                (target.user_id, target.agent_id, now, target.topic, key, revision),
            ).fetchone()
            if not row:
                raise LookupError(key)
            timer = Timer.from_row(row)
            due = None
            if action == "resume" and timer.status == "paused":
                Channels(self.store, target.user_id, target.agent_id).require(target.topic, conn)
                due = next_run_at_ms(timer.schedule, now)
                if due is None:
                    raise LookupError(key)
                status = "active"
            elif action == "pause" and timer.status != "paused":
                status = "paused"
            elif action == "revoke":
                status = "deleted"
            else:
                raise LookupError(key)
            conn.execute(
                "UPDATE timers SET revision=revision+1,status=?,next_fire_at_ms=?,updated_at_ms=? WHERE timer_id=?",
                (status, due, now, key),
            )
            conn.execute(
                "UPDATE timers SET status='deleted',next_fire_at_ms=NULL,revision=revision+1,updated_at_ms=? "
                "WHERE event_type='heartbeat_due' AND origin_ref=? AND status!='deleted'",
                (now, key),
            )
            conn.execute(
                """UPDATE outbox SET next_try_ms=0 WHERE im_status IN ('pending','retry')
                         AND event_id IN (SELECT e.event_id FROM events e JOIN timers t USING(timer_id)
                            WHERE t.event_type='heartbeat_due' AND (t.timer_id=? OR t.origin_ref=?))""",
                (key, key),
            )
            if status == "deleted":
                return {"revoked": True}
            return _receipt(
                Timer.from_row(
                    conn.execute("SELECT * FROM timers WHERE timer_id=?", (key,)).fetchone()
                )
            )

    @staticmethod
    def _leased_source(
        conn: sqlite3.Connection, event_id: str, token: str, now: int
    ) -> sqlite3.Row | None:
        row = conn.execute(ATTENTION_SOURCE, (event_id, now)).fetchone()
        if (
            row is None
            or row["status"] != "running"
            or row["lease_token"] != token
            or row["lease_until_ms"] <= now
        ):
            return None
        return row

    def source(self, event_id: str, token: str) -> sqlite3.Row | None:
        """只承认当前执行者领取的真实到期事件。"""
        with self.store.tx(write=False) as conn:
            return self._leased_source(conn, event_id, token, self.now_ms())

    def _today(self, conn: sqlite3.Connection, user: str, partner: str) -> int:
        # 所有频道按同一学伴的时区统计。尚未设置时统一使用 UTC。
        row = conn.execute(
            "SELECT timezone FROM settings WHERE companion_id=?", (partner,)
        ).fetchone()
        tz = zone((row and row[0]) or "UTC")
        start = datetime.fromtimestamp(self.now_ms() / 1000, tz).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return conn.execute(
            "SELECT count(*) FROM attention_calls WHERE user_id=? AND companion_id=? AND called_at_ms>=? AND called_at_ms<?",
            (
                user,
                partner,
                round(start.timestamp() * 1000),
                round((start + timedelta(days=1)).timestamp() * 1000),
            ),
        ).fetchone()[0]

    def usage(self, user: str, partner: str) -> dict:
        with self.store.tx() as conn:
            return dict(calls=self._today(conn, user, partner), limit=self.daily_limit)

    def reserve(self, trigger: Trigger) -> bool:
        """只给本次仍有效的执行者分配一次请求。工具后的下一次请求重新计费。"""
        with self.store.tx() as conn:
            now = self.now_ms()
            row = self._leased_source(conn, trigger.event_id, trigger.lease_token, now)
            if (
                not row
                or row["user_id"] != trigger.user_id
                or row["companion_id"] != trigger.companion_id
            ):
                return False
            if self._today(conn, trigger.user_id, trigger.companion_id) >= self.daily_limit:
                return False
            conn.execute(
                """INSERT INTO attention_calls(event_id,user_id,companion_id,called_at_ms)
                   VALUES (?,?,?,?)""",
                (trigger.event_id, trigger.user_id, trigger.companion_id, now),
            )
            return True

    def record_usage(self, trigger: Trigger, summary: dict) -> None:
        with self.store.tx() as conn:
            conn.execute(
                """UPDATE attention_calls SET usage_json=? WHERE rowid=(
                SELECT max(rowid) FROM attention_calls WHERE event_id=?
                AND EXISTS(SELECT 1 FROM events WHERE event_id=? AND lease_token=?))""",
                (
                    json.dumps(summary, default=str),
                    trigger.event_id,
                    trigger.event_id,
                    trigger.lease_token,
                ),
            )

    def revisit_limit(self, source: sqlite3.Row) -> int:
        if source["timer_id"] != source["grant_id"]:
            return 0
        # 与原周期只差一个窗口时，沿用原周期。
        end = source["until_ms"] - 1
        if source["next_check"]:
            end = min(end, source["next_check"] - MIN_INTERVAL_MINUTES * 60000)
        minutes = (end - self.now_ms()) // 60000
        return minutes if minutes >= MIN_INTERVAL_MINUTES else 0

    def schedule_revisit(
        self, conn: sqlite3.Connection, event: QueuedEvent, proposal: Revisit
    ) -> bool:
        row = conn.execute(
            """SELECT timer_id,timer_id AS grant_id,next_fire_at_ms AS next_check,
            json_extract(schedule_json,'$.until_ms') AS until_ms,json_extract(schedule_json,'$.tz') AS timezone
            FROM timers WHERE timer_id=? AND timer_id GLOB 'attention:*' AND event_type='heartbeat_due'
            AND status IN ('active','done') AND revision=?""",
            (event.timer_id, event.timer_revision),
        ).fetchone()
        if (
            not row
            or type(proposal.after_minutes) is not int
            or not MIN_INTERVAL_MINUTES <= proposal.after_minutes <= self.revisit_limit(row)
            or not isinstance(proposal.reason, str)
            or not 0 < len(proposal.reason.strip()) <= 500
        ):
            return False
        due = self.now_ms() + proposal.after_minutes * 60000
        self.timers.insert(
            conn,
            event.target,
            Schedule("once", row["timezone"], at_ms=due),
            Event(
                "heartbeat_due",
                dict(content=proposal.reason.strip(), revision=event.timer_revision),
            ),
            timer_id="revisit:" + event.event_id,
            origin_ref=event.timer_id,
        )
        return True

    def covered(self, event: QueuedEvent) -> bool:
        """延后执行可能令复查撞上下一次周期检查。每个频道串行，优先处理周期。"""
        if not event.timer_id:
            return False
        timer = self.timers.get(event.timer_id)
        if not timer:
            return False
        grant = timer.origin_ref or timer.timer_id
        now = self.now_ms()
        window = MIN_INTERVAL_MINUTES * 60_000
        # 同源只看已保存的引用。文字相似的约定交给学伴结合上下文判断。
        rows = self.store.query(
            """
            SELECT t.event_type, t.timer_id, e.status, e.detail, e.input_version,
                   e.scheduled_at_ms, e.not_before_ms, e.finished_at_ms
              FROM events e JOIN timers t ON t.timer_id=e.timer_id
             WHERE e.user_id=:user AND e.companion_id=:partner AND e.topic=:topic
               AND e.event_id<>:event AND t.revision=e.timer_revision
               AND t.status IN ('active','done')
               AND (e.not_before_ms BETWEEN :start AND :end OR e.finished_at_ms>:start)
               AND (
                   (t.event_type='agreement_due' AND t.origin_ref=:grant
                     AND COALESCE(json_extract(t.payload_json,'$.delivery'),'required')='required')
                OR (t.timer_id=:grant AND t.revision=:revision)
                OR (t.event_type='heartbeat_due' AND t.origin_ref=:grant
                     AND json_extract(t.payload_json,'$.revision')=:revision)
               )
            """,
            dict(
                user=event.user_id,
                partner=event.companion_id,
                topic=event.topic,
                event=event.event_id,
                start=now - window,
                end=now + window,
                grant=grant,
                revision=event.payload.get("revision", event.timer_revision),
            ),
        )
        for row in rows:
            if row["event_type"] == "agreement_due" and row["status"] in {
                "pending",
                "turn_done",
                "delivered",
            }:
                return True
            if (
                row["timer_id"] == grant
                and row["scheduled_at_ms"] >= event.scheduled_at_ms
                and row["status"] in {"pending", "turn_done"}
            ):
                return True
            if (
                row["input_version"] == event.version
                and (row["finished_at_ms"] or 0) > now - window
                and (row["status"] == "delivered" or row["detail"] in {"silent", "revisit"})
            ):
                return True
        return False
