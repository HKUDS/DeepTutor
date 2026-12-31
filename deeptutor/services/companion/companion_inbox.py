"""用户对话和主动消息在持久收件箱上的提交规则。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, replace
import hashlib
import json
import sqlite3
from typing import Any

from deeptutor.services.companion.agreements import agreement_id_for
from deeptutor.services.companion.attention import ATTENTION_SOURCE
from deeptutor.services.companion.channels import Channels
from deeptutor.services.companion.contracts import (
    COMPANION_SESSION_KEY,
    CompanionMessage,
    CompanionSettings,
    FollowUp,
    Trigger,
    delivery_message_id,
)
from deeptutor.services.companion.follow_ups import FOLLOW_UP_SOURCE, FollowUpService
from deeptutor.services.companion.queue import (
    LEASE_MS,
    EventQueue,
    QueuedEvent,
    Receipt,
    _row_to_event,
)
from deeptutor.services.companion.schedule import parse_hhmm, zone


def _message_key(*parts: str) -> str:
    key = json.dumps(parts, ensure_ascii=False)
    return "user:" + hashlib.sha256(key.encode()).hexdigest()


class CompanionInbox(EventQueue):
    def _allows_commit(
        self, conn: sqlite3.Connection, event_id: str, trigger_type: str, now: int
    ) -> bool:
        """在结果写入的同一事务内检查用户插话、暂停和授权变化。"""
        if trigger_type in {"agreement_due", "follow_up_due", "heartbeat_due"}:
            current = conn.execute(
                """SELECT 1 FROM events WHERE event_id=?
                   AND input_version=COALESCE((
                       SELECT version FROM topic_versions WHERE user_id=events.user_id
                       AND companion_id=events.companion_id AND topic=events.topic
                   ), 0)
                   AND NOT EXISTS (
                       SELECT 1 FROM settings s WHERE s.companion_id=events.companion_id AND s.paused=1
                   )""",
                (event_id,),
            ).fetchone()
            if not current:
                return False
        if trigger_type == "follow_up_due":
            return conn.execute(FOLLOW_UP_SOURCE, (event_id,)).fetchone() is not None
        if trigger_type == "heartbeat_due":
            return conn.execute(ATTENTION_SOURCE, (event_id, now)).fetchone() is not None
        if trigger_type == "task_completed":
            return (
                conn.execute(
                    """SELECT 1 FROM events JOIN background_tasks b ON b.reply_event=events.event_id
                   WHERE events.event_id=? AND b.user_id=events.user_id
                   AND b.companion_id=events.companion_id AND b.topic=events.topic
                   AND b.revision=json_extract(events.payload_json,'$.revision')
                   AND b.status IN ('completed','failed')""",
                    (event_id,),
                ).fetchone()
                is not None
            )
        return True

    @staticmethod
    def _public_row(row: dict[str, Any]) -> dict[str, Any]:
        # 兼容约定管理及历史查询使用的字段。通用事件没有约定编号。
        row["agreement_id"] = agreement_id_for(row["timer_id"])
        if row["trigger_type"] == "agreement_due" and row["agreement_id"]:
            row["agreement_version"] = row["timer_revision"]
            row["prompt"] = json.loads(row["payload_json"])["content"]
        return row

    def matches_agreement(self, trigger: Trigger, revision: int) -> bool:
        """按事件编号核对这次领取的来源和内容。周期日程可以继续往前走。"""
        event = self.get(trigger.event_id)
        return (
            event is not None
            and event["status"] == "running"
            and event["lease_until_ms"] > self._now_ms()
            and event["trigger_type"] == trigger.trigger_type == "agreement_due"
            and event["user_id"] == trigger.user_id
            and event["companion_id"] == trigger.companion_id
            and event["topic"] == trigger.topic
            and event["agreement_id"] == trigger.agreement_id
            and event["timer_revision"] == revision
            and event["scheduled_at_ms"] == round(trigger.scheduled_at.timestamp() * 1000)
            and event["prompt"] == trigger.prompt
            and event["is_late"] == trigger.is_late
        )

    def can_notify(self, conn: sqlite3.Connection, event_id: str, trigger_type: str) -> bool:
        """已发布的跟进沿用发布时的输入版本，重试通知前再次核对授权。"""
        row = self._current_event(conn, event_id)
        if not row or row["trigger_type"] != trigger_type:
            return False
        if trigger_type in {"follow_up_due", "heartbeat_due", "task_completed"}:
            return self._allows_commit(conn, event_id, trigger_type, self._now_ms())
        return True

    def enqueue_user(
        self,
        *,
        user_id: str,
        companion_id: str,
        channel: str,
        session_key: str,
        submission_id: str,
        content: str,
        payload: dict[str, Any],
        topic: str = COMPANION_SESSION_KEY,
        reserved: bool = False,
    ) -> Receipt:
        """同一来源的重发沿用原收件记录，输入版本只随新消息增长。"""
        if not submission_id.strip() or len(submission_id) > 256:
            raise ValueError("Invalid submission ID")
        scope = (user_id, companion_id, topic)
        scoped_id = _message_key(*scope, channel, session_key, submission_id)
        event_id = scoped_id
        if (
            channel != "web"
            and session_key.startswith("companion:")
            and payload.get("metadata", {}).get("message_id")
        ):
            # IM 消息在原私聊中已有编号。重投时引用变化也只能处理一次。
            event_id = _message_key(
                user_id, companion_id, channel, payload.get("chat_id", ""), submission_id
            )
        now = self._now_ms()
        with self._store.tx() as conn:
            if topic.startswith("companion:"):
                Channels(self._store, user_id, companion_id).require(topic, conn)
            # 旧版本的私聊按频道生成编号，重启后仍沿用已接收的事件。
            old = conn.execute(
                "SELECT event_id,topic,session_key,prompt,payload_json,input_version FROM events"
                " WHERE event_id IN (?,?)",
                (event_id, scoped_id),
            ).fetchone()
            if old:
                original = json.loads(old["payload_json"])
                if (
                    old["topic"] != topic
                    or old["session_key"] != session_key
                    or old["prompt"] != content
                    or original.get("metadata", {}).get("parent_id", "")
                    != payload.get("metadata", {}).get("parent_id", "")
                    or original.get("digest") != payload.get("digest")
                    or original.get("workspace_id") != payload.get("workspace_id")
                ):
                    raise ValueError("Submission ID already used for a different message")
                return Receipt(old["event_id"], old["input_version"], False)
            conn.execute(
                "INSERT INTO topic_versions VALUES (?,?,?,1)"
                " ON CONFLICT(user_id,companion_id,topic) DO UPDATE SET version=version+1",
                scope,
            )
            version = conn.execute(
                "SELECT version FROM topic_versions WHERE user_id=? AND companion_id=? AND topic=?",
                scope,
            ).fetchone()[0]
            # 同一次触发可能被多次打断。保留首次打断前的输入版本，供重算时使用。
            conn.execute(
                """UPDATE events SET payload_json=json_insert(payload_json,'$.interrupted_after',input_version)
                   WHERE user_id=? AND companion_id=? AND topic=? AND trigger_type='agreement_due'
                     AND status IN ('running','turn_done')
                     AND NOT EXISTS(SELECT 1 FROM outbox o WHERE o.event_id=events.event_id
                                    AND o.web_at_ms IS NOT NULL)""",
                scope,
            )
            conn.execute(
                "INSERT INTO events (event_id,user_id,companion_id,topic,lane_key,kind,trigger_type,priority,"
                " prompt,scheduled_at_ms,not_before_ms,created_at_ms,input_version,channel,session_key,payload_json,reserved_until_ms)"
                " VALUES (?,?,?,?,?,'user_message','user_message',?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    *scope,
                    f"channel:{topic}",
                    0,
                    content,
                    now,
                    now,
                    now,
                    version,
                    channel,
                    session_key,
                    json.dumps(payload, ensure_ascii=False),
                    now + LEASE_MS if reserved else 0,
                ),
            )
            return Receipt(event_id, version, True)

    def quoted_message(
        self,
        user_id: str,
        companion_id: str,
        workspace_id: str,
        sender_id: str,
        parent_id: str,
        target: dict[str, str],
    ) -> tuple[str, str] | None:
        """每段飞书回执都能定位原消息。重新绑定后，旧回执失效。"""
        if (
            target["channel"] != "feishu"
            or target["recipient"] != sender_id
            or not target["linked_at"]
        ):
            return None
        rows = self._store.query(
            """SELECT DISTINCT e.topic,o.message_id FROM outbox_parts p
               JOIN outbox o USING(message_id) JOIN events e ON e.event_id=o.event_id
               WHERE p.im_receipt=? AND p.status='delivered' AND o.web_at_ms IS NOT NULL
                 AND o.user_id=? AND o.companion_id=? AND o.workspace_id=?
                 AND o.channel='feishu' AND o.recipient=? AND o.linked_at=? LIMIT 2""",
            (parent_id, user_id, companion_id, workspace_id, sender_id, target["linked_at"]),
        )
        return (rows[0]["topic"], rows[0]["message_id"]) if len(rows) == 1 else None

    def intervening_inputs(
        self, event_id: str, user_id: str, companion_id: str, workspace_id: str
    ) -> list[dict[str, Any]]:
        """只读取本次主动轮被打断后，主人在当前工作区同频道已提交的要求。"""
        rows = self._store.query(
            """SELECT u.prompt FROM events e JOIN events u USING(user_id,companion_id,topic)
               WHERE e.event_id=? AND e.user_id=? AND e.companion_id=? AND e.status='running'
                 AND u.kind='user_message' AND u.status='delivered' AND u.session_key=e.topic
                 AND json_extract(u.payload_json,'$.workspace_id')=?
                 AND u.input_version>json_extract(e.payload_json,'$.interrupted_after')
                 AND u.input_version<=e.input_version ORDER BY u.input_version""",
            (event_id, user_id, companion_id, workspace_id),
        )
        return [{"role": "user", "content": row["prompt"]} for row in rows if row["prompt"]]

    def submission_state(self, event_id: str) -> sqlite3.Row:
        """前台重连只查看执行状态。接手过期的执行时一并恢复它消费的子消息。"""
        row = self._store.query(
            "SELECT e.status, e.turn_content, e.detail,"
            " COALESCE(p.lease_until_ms,e.lease_until_ms) AS lease_until_ms"
            " FROM events e LEFT JOIN events p ON p.event_id=e.parent_id AND p.status='running'"
            " WHERE e.event_id=?",
            (event_id,),
        )[0]
        if row["status"] in {"running", "steering"} and row["lease_until_ms"] <= self._now_ms():
            self.requeue_running()
        return row

    def get_message(
        self,
        owner_id: str,
        *,
        message_id: str = "",
        event_id: str = "",
    ) -> CompanionMessage | None:
        """只读一条已生成正文的学伴消息；只返回当前主人自己的记录。"""
        if not owner_id or bool(message_id) == bool(event_id):
            raise ValueError("Provide an owner and exactly one message or event id.")
        select = """SELECT e.event_id,e.user_id,e.companion_id,e.turn_content,e.channel AS event_channel,
                       e.learning_events_json,e.delivery_status,o.message_id,o.web_at_ms,
                       o.channel AS delivery_channel
                FROM events e JOIN outbox o ON o.event_id=e.event_id
                WHERE e.user_id=? AND """
        if message_id:
            rows = self._store.query(select + "o.message_id=?", (owner_id, message_id))
        else:
            rows = self._store.query(select + "e.event_id=?", (owner_id, event_id))
        if not rows:
            return None
        row = rows[0]
        return CompanionMessage(
            event_id=row["event_id"],
            message_id=row["message_id"],
            user_id=row["user_id"],
            companion_id=row["companion_id"],
            channel=row["delivery_channel"] or row["event_channel"],
            content=row["turn_content"] or "",
            learning_events=json.loads(row["learning_events_json"] or "[]"),
            delivery_status=row["delivery_status"],
            web_at_ms=row["web_at_ms"],
        )

    def recent_learning_events(
        self, owner_id: str, kind: str, limit: int = 7
    ) -> list[dict[str, Any]]:
        """最近已投递消息里的某类 learning_events，按新到旧返回；只查当前主人。"""
        if not owner_id or not kind or limit <= 0:
            return []
        rows = self._store.query(
            """SELECT je.value AS event_json
               FROM events e JOIN outbox o ON o.event_id=e.event_id
               JOIN json_each(e.learning_events_json) AS je
               WHERE e.user_id=?
                 AND (o.web_at_ms IS NOT NULL OR e.status='delivered')
                 AND json_extract(je.value, '$.kind')=?
               ORDER BY COALESCE(o.web_at_ms, e.finished_at_ms, e.scheduled_at_ms) DESC,
                        e.rowid DESC, je.key DESC
               LIMIT ?""",
            (owner_id, kind, max(1, min(int(limit), 100))),
        )
        return [json.loads(row["event_json"]) for row in rows]

    def delivered_messages(
        self,
        owner_id: str,
        *,
        session_key: str = "",
        message_id: str = "",
        kind: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """当前主人已投递的消息（web_at_ms 有值或事件状态 delivered），按新到旧。

        可按会话、消息编号和 learning_events 里的 kind 过滤；只读当前主人自己的记录。
        """
        if not owner_id:
            return []
        params: list[Any] = [owner_id]
        sql = (
            "SELECT e.event_id,e.user_id,e.companion_id,e.session_key,e.topic,e.turn_content,"
            " e.learning_events_json,e.delivery_status,e.status,"
            " o.message_id,o.web_at_ms,o.channel AS delivery_channel"
            " FROM events e JOIN outbox o ON o.event_id=e.event_id"
            " WHERE e.user_id=? AND (o.web_at_ms IS NOT NULL OR e.status='delivered')"
        )
        if session_key:
            sql += " AND COALESCE(NULLIF(e.session_key, ''), e.topic)=?"
            params.append(session_key)
        if message_id:
            sql += " AND o.message_id=?"
            params.append(message_id)
        if kind:
            sql += (
                " AND EXISTS (SELECT 1 FROM json_each(e.learning_events_json) AS je"
                " WHERE json_extract(je.value, '$.kind')=?)"
            )
            params.append(kind)
        sql += (
            " ORDER BY COALESCE(o.web_at_ms, e.finished_at_ms, e.scheduled_at_ms) DESC,"
            " e.rowid DESC LIMIT ?"
        )
        params.append(max(1, min(int(limit), 100)))
        rows = self._store.query(sql, tuple(params))
        return [
            {
                "event_id": row["event_id"],
                "message_id": row["message_id"],
                "session_key": row["session_key"] or row["topic"],
                "user_id": row["user_id"],
                "companion_id": row["companion_id"],
                "content": row["turn_content"] or "",
                "learning_events": json.loads(row["learning_events_json"] or "[]"),
                "status": row["status"],
                "delivery_status": row["delivery_status"],
                "web_at_ms": row["web_at_ms"],
                "channel": row["delivery_channel"] or "",
            }
            for row in rows
        ]

    def cancel_pending(self, event_ids: set[str]) -> None:
        """停止按钮只撤销该实时流已经接收、仍在等待的消息。"""
        with self._store.tx() as conn:
            now = self._now_ms()
            conn.executemany(
                "UPDATE events SET status='skipped',detail='stopped',finished_at_ms=?"
                " WHERE event_id=? AND kind='user_message' AND status='pending'",
                ((now, event_id) for event_id in event_ids),
            )

    def session_busy(self, user_id: str, companion_id: str, session_key: str) -> bool:
        return bool(
            self._store.query(
                "SELECT 1 FROM events WHERE user_id=? AND companion_id=? AND session_key=?"
                " AND kind='user_message' AND status IN ('pending','steering','running','turn_done') LIMIT 1",
                (user_id, companion_id, session_key),
            )
        )

    def read_inputs(self, event: QueuedEvent) -> list[QueuedEvent]:
        """在模型请求边界领取连续的同源文本。附件和其他会话仍按收件顺序另开一轮。"""
        with self._store.tx() as conn:
            if not conn.execute(
                "SELECT 1 FROM events WHERE event_id=? AND lease_token=? AND lease_until_ms>? AND status='running'",
                self._owns(event, self._now_ms()),
            ).fetchone():
                raise RuntimeError("The companion turn lost its lease.")
            rows = conn.execute(
                "SELECT * FROM events WHERE user_id=? AND companion_id=? AND topic=?"
                " AND status='pending' AND kind='user_message' AND input_version>? ORDER BY input_version",
                (event.user_id, event.companion_id, event.topic, event.version),
            ).fetchall()
            inputs = []
            for row in rows:
                item = _row_to_event(row)
                if (
                    item.channel != event.channel
                    or item.session_key != event.session_key
                    or item.payload.get("workspace_id") != event.payload.get("workspace_id")
                    or item.payload.get("metadata", {}).get("parent_id", "")
                    != event.payload.get("metadata", {}).get("parent_id", "")
                    or item.payload.get("media")
                ):
                    break
                conn.execute(
                    "UPDATE events SET status='steering',parent_id=? WHERE event_id=?",
                    (event.event_id, item.event_id),
                )
                inputs.append(item)
            return inputs

    def reserve(self, event_id: str) -> None:
        with self._store.tx() as conn:
            conn.execute(
                "UPDATE events SET reserved_until_ms=? WHERE event_id=? AND status='pending'",
                (self._now_ms() + LEASE_MS, event_id),
            )

    def begin_tool(self, event: QueuedEvent, tool_name: str) -> bool:
        """在操作发生前登记风险。进程消失时只自动重放已知的只读操作。"""
        if tool_name in {"partner_read", "partner_search"}:
            return self.is_current(event)
        with self._store.tx() as conn:
            return bool(
                conn.execute(
                    "UPDATE events SET effects_started=1 WHERE event_id=? AND lease_token=? AND lease_until_ms>? AND status='running'",
                    self._owns(event, self._now_ms()),
                ).rowcount
            )

    def record_turn(
        self,
        event: QueuedEvent,
        content: str | None,
        learning_events: list[dict[str, Any]],
        *,
        projection: list[dict[str, Any]] | None = None,
        follow_up: FollowUp | None = None,
    ) -> bool:
        """保存结果，继续持有执行权直到本次投递返回。"""
        with self._store.tx() as conn:
            if not self.owns_current(conn, event):
                return False
            changed = bool(
                conn.execute(
                    "UPDATE events SET detail='turn_done',turn_content=?,learning_events_json=?,projection_json=? WHERE "
                    "event_id=? AND lease_token=? AND lease_until_ms>? AND status='running'",
                    (
                        content,
                        json.dumps(learning_events, ensure_ascii=False),
                        json.dumps(projection or [], ensure_ascii=False),
                        *self._owns(event, self._now_ms()),
                    ),
                ).rowcount
            )
            if (
                changed
                and event.trigger_type
                in {"agreement_due", "follow_up_due", "heartbeat_due", "task_completed"}
                and content
            ):
                if event.trigger_type == "agreement_due":
                    FollowUpService.save(conn, event, follow_up)
                self.enqueue_delivery(conn, event)
            return changed

    @staticmethod
    def enqueue_delivery(conn: sqlite3.Connection, event: QueuedEvent) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO outbox(message_id,event_id,user_id,companion_id) VALUES (?,?,?,?)",
            (
                delivery_message_id(event.event_id),
                event.event_id,
                event.user_id,
                event.companion_id,
            ),
        )

    reconcile: Callable[[sqlite3.Connection, sqlite3.Row], None] | None = None

    def _recover(self, conn: sqlite3.Connection, now: int) -> int:
        # SQLite 无法回滚 JSONL。先检查已落盘的可见消息，再决定能否重领。
        if self.reconcile:
            drafts = conn.execute(
                """SELECT o.* FROM outbox o JOIN events e USING(event_id)
                   WHERE o.web_at_ms IS NULL AND
                     ((e.status='running' AND e.lease_until_ms<=?) OR
                      (e.status='turn_done' AND e.not_before_ms<=?))""",
                (now, now),
            ).fetchall()
            for row in drafts:
                self.reconcile(conn, row)
        published = conn.execute(
            "UPDATE events SET status='delivered',detail='',"
            " delivery_status=CASE WHEN o.channel='' THEN 'web_only' ELSE 'pending' END,"
            " finished_at_ms=o.web_at_ms,message_id=o.message_id,lease_token='',lease_until_ms=0"
            " FROM outbox AS o WHERE events.event_id=o.event_id AND o.web_at_ms IS NOT NULL"
            " AND events.status IN ('running','turn_done') AND lease_until_ms<=?",
            (now,),
        ).rowcount
        from .tasks import recover_tasks

        recover_tasks(conn, now)
        recovered = super()._recover(conn, now)
        # 重新领取会更新输入版本，先丢弃旧版本尚未发布的候选。
        stale = conn.execute(
            """SELECT e.event_id FROM events e JOIN topic_versions v
               USING (user_id,companion_id,topic)
               JOIN outbox o ON e.event_id=o.event_id
               WHERE e.status='turn_done' AND e.trigger_type IN ('agreement_due','follow_up_due','heartbeat_due')
                 AND e.input_version < v.version AND o.web_at_ms IS NULL AND e.not_before_ms<=?""",
            (now,),
        ).fetchall()
        for row in stale:
            conn.execute("DELETE FROM outbox WHERE event_id=?", (row["event_id"],))
            conn.execute(
                "UPDATE events SET status='pending',detail='',turn_content=NULL,"
                " learning_events_json='[]',not_before_ms=? WHERE event_id=?",
                (now, row["event_id"]),
            )
        return published + recovered

    # ── settings ────────────────────────────────────────────────────

    def get_settings(self, companion_id: str) -> CompanionSettings:
        rows = self._store.query("SELECT * FROM settings WHERE companion_id = ?", (companion_id,))
        return self._settings_from_row(companion_id, rows[0] if rows else None)

    @staticmethod
    def _settings_from_row(companion_id: str, row: sqlite3.Row | None) -> CompanionSettings:
        if row is None:
            return CompanionSettings(companion_id=companion_id)
        return CompanionSettings(
            companion_id=companion_id,
            paused=bool(row["paused"]),
            quiet_start=row["quiet_start"],
            quiet_end=row["quiet_end"],
            timezone=row["timezone"],
            history_search=bool(row["history_search"]),
        )

    def save_settings(self, settings: CompanionSettings) -> CompanionSettings:
        return self.patch_settings(**asdict(settings))

    def patch_settings(self, companion_id: str, **changes: Any) -> CompanionSettings:
        """只合并本次提交的字段，避免另一页面保存免打扰设置时重新打开历史检索。"""
        with self._store.tx() as conn:
            row = conn.execute(
                "SELECT * FROM settings WHERE companion_id = ?", (companion_id,)
            ).fetchone()
            settings = replace(self._settings_from_row(companion_id, row), **changes)
            parse_hhmm(settings.quiet_start)
            parse_hhmm(settings.quiet_end)
            if settings.timezone:
                zone(settings.timezone)
            conn.execute(
                "INSERT INTO settings (companion_id, paused, quiet_start, quiet_end, timezone,"
                " history_search, updated_at_ms) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(companion_id) DO UPDATE"
                " SET paused = excluded.paused, quiet_start = excluded.quiet_start,"
                " quiet_end = excluded.quiet_end, timezone = excluded.timezone,"
                " history_search = excluded.history_search, updated_at_ms = excluded.updated_at_ms",
                (
                    settings.companion_id,
                    int(settings.paused),
                    settings.quiet_start,
                    settings.quiet_end,
                    settings.timezone,
                    int(settings.history_search),
                    self._now_ms(),
                ),
            )
        return settings
