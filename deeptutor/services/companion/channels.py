"""私人学伴的平级频道。默认频道沿用原有历史键，无需搬移旧数据。"""

import sqlite3
from uuid import uuid4

from deeptutor.utils.filenames import safe_filename

from .contracts import COMPANION_SESSION_KEY as MAIN
from .store import CompanionStore


def is_channel_key(key: str) -> bool:
    """旧会话入口也要识别会落到频道历史文件的键。"""
    return safe_filename(key).startswith("companion_")


class Channels:
    def __init__(self, store: CompanionStore, user_id: str, companion_id: str):
        self.store = store
        self.owner = (user_id, companion_id)

    def list(self) -> list[dict]:
        rows = self.store.query(
            "SELECT topic,name,notes,archived FROM companion_channels WHERE user_id=? AND companion_id=? ORDER BY rowid",
            self.owner,
        )
        channels = {MAIN: dict(topic=MAIN, name="", notes="", archived=False)}
        for row in rows:
            channels[row["topic"]] = {**row, "archived": bool(row["archived"])}
        return list(channels.values())

    def active(self, topic: str) -> dict:
        rows = self.store.query(
            "SELECT topic,name,notes FROM companion_channels WHERE user_id=? AND companion_id=? AND topic=? AND archived=0",
            (*self.owner, topic),
        )
        if rows:
            return dict(rows[0])
        if topic == MAIN:
            return {"name": "", "topic": MAIN, "notes": ""}
        raise PermissionError("Channel unavailable")

    def require(
        self, topic: str, conn: sqlite3.Connection | None = None, *, include_archived: bool = False
    ) -> None:
        if topic == MAIN:
            return
        sql = "SELECT 1 FROM companion_channels WHERE user_id=? AND companion_id=? AND topic=?"
        if not include_archived:
            sql += " AND archived=0"
        params = (*self.owner, topic)
        if not (
            conn.execute(sql, params).fetchone()
            if conn is not None
            else self.store.query(sql, params)
        ):
            raise PermissionError("Channel unavailable")

    def create(self, name: str) -> str:
        topic = f"companion:{uuid4().hex}"
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO companion_channels(user_id,companion_id,topic,name) VALUES(?,?,?,?)",
                (*self.owner, topic, name),
            )
        return topic

    def update(
        self,
        topic: str,
        *,
        name: str | None = None,
        notes: str | None = None,
        archived: bool | None = None,
        append_note: str | None = None,
    ) -> None:
        key = (*self.owner, topic)
        with self.store.tx() as conn:
            if topic == MAIN:
                if name is not None or archived is not None:
                    raise ValueError("The default channel stays open")
                conn.execute(
                    "INSERT OR IGNORE INTO companion_channels(user_id,companion_id,topic,name) VALUES(?,?,?,'')",
                    key,
                )
            current = conn.execute(
                "SELECT archived,notes FROM companion_channels WHERE user_id=? AND companion_id=? AND topic=?",
                key,
            ).fetchone()
            if not current:
                raise LookupError("Channel unavailable")
            if current["archived"] and archived is not False:
                raise ValueError("Restore the channel first")
            if append_note:
                notes = "\n".join(filter(None, (current["notes"], append_note)))
                if len(notes) > 4000:
                    raise ValueError("Channel notes exceed 4000 characters")
            # 与入队和创建约定共用写事务，避免归档后又进入新的工作。
            if (
                archived
                and conn.execute(
                    "SELECT 1 FROM timers WHERE user_id=? AND companion_id=? AND topic=? AND status='active'"
                    " UNION ALL SELECT 1 FROM events e LEFT JOIN outbox o USING(event_id)"
                    " WHERE e.user_id=? AND e.companion_id=? AND e.topic=?"
                    " AND (e.status IN ('pending','running','steering','turn_done') OR o.im_status IN ('pending','sending','retry') OR (o.im_status='unknown' AND o.next_try_ms>0)) LIMIT 1",
                    (*key, *key),
                ).fetchone()
            ):
                raise ValueError("Pause active agreements and finish pending turns first")
            conn.execute(
                "UPDATE companion_channels SET name=COALESCE(?,name),notes=COALESCE(?,notes),archived=COALESCE(?,archived)"
                " WHERE user_id=? AND companion_id=? AND topic=?",
                (name, notes, archived, *key),
            )
