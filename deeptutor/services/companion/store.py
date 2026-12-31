"""所有后端进程共用的学伴数据库。按账户、学伴和主题隔离事件与执行权。"""

from __future__ import annotations

from collections.abc import Iterator
import contextlib
from pathlib import Path
import sqlite3
import threading

_SCHEMA = """
CREATE TABLE IF NOT EXISTS companion_channels (
    user_id TEXT NOT NULL,
    companion_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    name TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, companion_id, topic)
);
CREATE TABLE IF NOT EXISTS timers (
    timer_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    companion_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    schedule_json TEXT NOT NULL,
    next_fire_at_ms INTEGER,
    last_fired_at_ms INTEGER,
    status TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    origin_ref TEXT NOT NULL DEFAULT '',
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS timers_due ON timers(status, next_fire_at_ms);
CREATE INDEX IF NOT EXISTS timers_user ON timers(user_id, event_type, status);
CREATE TABLE IF NOT EXISTS attention_calls (
    event_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    companion_id TEXT NOT NULL,
    called_at_ms INTEGER NOT NULL,
    usage_json TEXT
);
CREATE INDEX IF NOT EXISTS attention_day ON attention_calls(user_id,companion_id,called_at_ms);
CREATE INDEX IF NOT EXISTS attention_source ON attention_calls(event_id);
CREATE TABLE IF NOT EXISTS follow_ups (
    source_event_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    source_revision INTEGER NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    after_minutes INTEGER,
    reason TEXT,
    source_turn_id TEXT
);
CREATE TABLE IF NOT EXISTS background_tasks (
    task_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    companion_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    source_event TEXT NOT NULL,
    request_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    start_event TEXT NOT NULL UNIQUE,
    revision INTEGER NOT NULL DEFAULT 1,
    applied INTEGER NOT NULL DEFAULT 0,
    progress_json TEXT NOT NULL DEFAULT '[]',
    result TEXT NOT NULL DEFAULT '',
    reply_event TEXT UNIQUE,
    created_at_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS background_by_owner ON background_tasks(user_id,companion_id,topic);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    companion_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    trigger_type TEXT NOT NULL,
    priority INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    timer_id TEXT,
    scheduled_at_ms INTEGER NOT NULL,
    not_before_ms INTEGER NOT NULL,
    is_late INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    detail TEXT NOT NULL DEFAULT '',
    turn_content TEXT,
    learning_events_json TEXT NOT NULL DEFAULT '[]',
    message_id TEXT NOT NULL DEFAULT '',
    delivery_status TEXT NOT NULL DEFAULT '',
    created_at_ms INTEGER NOT NULL,
    started_at_ms INTEGER,
    finished_at_ms INTEGER
);
CREATE INDEX IF NOT EXISTS events_queue ON events (companion_id, status, priority, not_before_ms);
CREATE INDEX IF NOT EXISTS events_status ON events (status, not_before_ms);
CREATE TABLE IF NOT EXISTS topic_versions (
    user_id TEXT NOT NULL,
    companion_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (user_id, companion_id, topic)
);
CREATE TABLE IF NOT EXISTS outbox (
    message_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE REFERENCES events(event_id),
    user_id TEXT NOT NULL,
    companion_id TEXT NOT NULL,
    web_at_ms INTEGER,
    channel TEXT NOT NULL DEFAULT '',
    workspace_id TEXT NOT NULL DEFAULT '',
    recipient TEXT NOT NULL DEFAULT '',
    linked_at TEXT NOT NULL DEFAULT '',
    im_status TEXT NOT NULL DEFAULT 'none',
    im_attempts INTEGER NOT NULL DEFAULT 0,
    first_attempt_at_ms INTEGER,
    error_code TEXT NOT NULL DEFAULT '',
    next_try_ms INTEGER NOT NULL DEFAULT 0,
    timezone TEXT NOT NULL DEFAULT 'UTC'
);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox(im_status,next_try_ms);
CREATE TABLE IF NOT EXISTS outbox_parts (
    message_id TEXT NOT NULL REFERENCES outbox(message_id) ON DELETE CASCADE,
    part_index INTEGER NOT NULL,
    request_uuid TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    first_attempt_at_ms INTEGER NOT NULL,
    status TEXT NOT NULL,
    im_receipt TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (message_id,part_index)
);
CREATE INDEX IF NOT EXISTS outbox_receipt ON outbox_parts(im_receipt) WHERE im_receipt != '';
CREATE INDEX IF NOT EXISTS outbox_web ON outbox(user_id,companion_id,web_at_ms);
CREATE TABLE IF NOT EXISTS settings (
    companion_id TEXT PRIMARY KEY,
    paused INTEGER NOT NULL DEFAULT 0,
    quiet_start TEXT NOT NULL DEFAULT '23:00',
    quiet_end TEXT NOT NULL DEFAULT '08:00',
    timezone TEXT NOT NULL DEFAULT '',
    history_search INTEGER NOT NULL DEFAULT 1,
    updated_at_ms INTEGER NOT NULL
);
"""

# 旧库只包含到期事件，均归入主会话。先拿写锁再检查字段，支持多个进程同时启动。
_EVENT_COLUMNS = {
    "lane_key": "TEXT NOT NULL DEFAULT ''",
    "topic": "TEXT NOT NULL DEFAULT 'companion:main'",
    "input_version": "INTEGER NOT NULL DEFAULT 0",
    "channel": "TEXT NOT NULL DEFAULT ''",
    "session_key": "TEXT NOT NULL DEFAULT ''",
    "timer_revision": "INTEGER NOT NULL DEFAULT 0",
    "lease_token": "TEXT NOT NULL DEFAULT ''",
    "lease_until_ms": "INTEGER NOT NULL DEFAULT 0",
    "reserved_until_ms": "INTEGER NOT NULL DEFAULT 0",
    "effects_started": "INTEGER NOT NULL DEFAULT 0",
    "parent_id": "TEXT NOT NULL DEFAULT ''",
    "projection_json": "TEXT NOT NULL DEFAULT '[]'",
    "payload_json": "TEXT NOT NULL DEFAULT '{}'",
}


def _migrate_timers(conn: sqlite3.Connection) -> None:
    """在同一写事务内迁移旧约定和收件箱。沿用事件 ID 和投递 ID。"""
    legacy = {r["name"] for r in conn.execute("PRAGMA table_info(agreements)")}
    if not legacy:
        return
    if "revision" not in legacy:
        conn.execute("ALTER TABLE agreements ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
    conn.execute(
        "INSERT INTO timers(timer_id,user_id,companion_id,topic,event_type,payload_json,"
        " schedule_json,next_fire_at_ms,last_fired_at_ms,status,revision,origin_ref,created_at_ms,updated_at_ms)"
        " SELECT 'agreement:' || agreement_id,user_id,companion_id,'companion:main','agreement_due',"
        " json_object('content',content,'source',source),schedule_json,next_run_at_ms,last_fired_at_ms,"
        " status,revision,origin_ref,created_at_ms,updated_at_ms FROM agreements"
    )
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(events)")}
    if "agreement_id" in columns:
        conn.execute("ALTER TABLE events RENAME COLUMN agreement_id TO timer_id")
        if "agreement_version" in columns:
            conn.execute("ALTER TABLE events RENAME COLUMN agreement_version TO timer_revision")
        if "payload_json" not in columns:
            conn.execute("ALTER TABLE events ADD COLUMN payload_json TEXT NOT NULL DEFAULT '{}'")
        conn.execute(
            "UPDATE events SET timer_id='agreement:' || timer_id, kind='timer',"
            " trigger_type='agreement_due',payload_json=json_set(payload_json,'$.content',prompt)"
            " WHERE timer_id IS NOT NULL"
        )
    # 旧版可能已生成正文但尚未确认投递。与新事件使用相同的消息 ID。
    conn.execute(
        """INSERT OR IGNORE INTO outbox(message_id,event_id,user_id,companion_id)
           SELECT 'cmp-' || replace(event_id, ':', '-'),event_id,user_id,companion_id FROM events
           WHERE trigger_type='agreement_due' AND status IN ('running','turn_done')
             AND turn_content IS NOT NULL"""
    )
    conn.execute("DROP TABLE agreements")


class CompanionStore:
    """Thin transactional wrapper around ``companion.sqlite3``."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(_SCHEMA)
            finally:
                conn.close()
        with self.tx() as conn:
            _migrate_timers(conn)
            if not any(
                r["name"] == "history_search" for r in conn.execute("PRAGMA table_info(settings)")
            ):
                conn.execute(
                    "ALTER TABLE settings ADD COLUMN history_search INTEGER NOT NULL DEFAULT 1"
                )
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(events)")}
            for name, definition in _EVENT_COLUMNS.items():
                if name not in columns:
                    conn.execute(f"ALTER TABLE events ADD COLUMN {name} {definition}")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS events_timer_due ON events(timer_id,scheduled_at_ms)"
                " WHERE timer_id IS NOT NULL"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS events_parent ON events(parent_id) WHERE status='steering'"
            )
            if "lane_key" not in columns:
                conn.execute("UPDATE events SET lane_key='channel:'||topic")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS events_lane ON events"
                " (companion_id, user_id, lane_key, status, input_version)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS events_topic ON events"
                " (companion_id, user_id, topic, status, priority, input_version)"
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @contextlib.contextmanager
    def tx(self, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        """写入前先取得写锁，纯读取在同一快照内完成多次检查。"""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                try:
                    yield conn
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
            finally:
                conn.close()

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            conn = self._connect()
            try:
                return list(conn.execute(sql, params))
            finally:
                conn.close()


__all__ = ["CompanionStore"]
