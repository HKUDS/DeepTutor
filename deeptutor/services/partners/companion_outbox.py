"""只领取已在主会话发布的通知。网络调用在事务外，旧执行者不能覆盖新回执。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import hashlib
import logging
import sqlite3
from typing import Any
import uuid

from deeptutor.partners.channels.base import ChannelDeliveryError
from deeptutor.services.companion.store import CompanionStore
from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

logger = logging.getLogger(__name__)

_RETRY_MS = (60_000, 300_000)
_DEDUP_MS = 3_600_000
_LEASE_MS = 60_000
_CANCEL = {
    "ineligible",
    "owner_unavailable",
    "target_changed",
    "recipient_not_linked",
    "channel_not_configured",
    "recipient_missing",
}
_UNKNOWN = {"network_timeout", "missing_receipt", "unverified_request", "outcome_unknown"}


class FeishuParts:
    """在实际分段后登记请求。只允许复用完全相同的创建请求。"""

    def __init__(
        self, store: CompanionStore, now_ms: Callable[[], int], row: dict[str, Any]
    ) -> None:
        self.store = store
        self.now_ms = now_ms
        self.mid = row["message_id"]
        self.attempt = row["im_attempts"]

    def _check(self, conn: sqlite3.Connection) -> None:
        if not conn.execute(
            """SELECT 1 FROM outbox WHERE message_id=? AND im_status='sending'
               AND im_attempts=? AND next_try_ms>?""",
            (self.mid, self.attempt, self.now_ms()),
        ).fetchone():
            raise ChannelDeliveryError("outcome_unknown", "Notification lease expired")

    def begin(self, index: int, msg_type: str, content: str) -> str | None:
        # 原消息 ID 末尾包含本次到期时间。先对完整 ID 取摘要，再拼接段号。
        key = f"{uuid.uuid5(uuid.NAMESPACE_URL, self.mid).hex}-p{index}"
        digest = hashlib.sha256(f"{msg_type}\0{content}".encode()).hexdigest()
        with self.store.tx() as conn:
            self._check(conn)
            part = conn.execute(
                "SELECT * FROM outbox_parts WHERE message_id=? AND part_index=?", (self.mid, index)
            ).fetchone()
            now = self.now_ms()
            if part:
                if part["content_hash"] != digest or part["request_uuid"] != key:
                    raise ChannelDeliveryError("unverified_request", "Message segment changed")
                if part["status"] == "delivered":
                    return None
                if (
                    part["status"] != "failed"
                    and not 0 <= now - part["first_attempt_at_ms"] < _DEDUP_MS
                ):
                    raise ChannelDeliveryError("unverified_request", "Deduplication window expired")
            conn.execute(
                """INSERT INTO outbox_parts(message_id,part_index,request_uuid,content_hash,
                    first_attempt_at_ms,status) VALUES(?,?,?,?,?,'sending')
                    ON CONFLICT(message_id,part_index) DO UPDATE SET status='sending'""",
                (self.mid, index, key, digest, now),
            )
        return key

    def confirm(self, index: int, receipt: str) -> None:
        with self.store.tx() as conn:
            self._check(conn)
            conn.execute(
                """UPDATE outbox_parts SET status='delivered',im_receipt=?
                            WHERE message_id=? AND part_index=? AND status='sending'""",
                (receipt, self.mid, index),
            )


class CompanionOutbox:
    def __init__(
        self,
        store: CompanionStore,
        now_ms: Callable[[], int],
        can_notify: Callable[[sqlite3.Connection, str], tuple[str, int]],
    ) -> None:
        self.store = store
        self.now_ms = now_ms
        self.can_notify = can_notify
        self.service = get_companion_delivery_service()

    @staticmethod
    def _safe_retry(conn: sqlite3.Connection, row: dict[str, Any], at: int) -> bool:
        if row["channel"] != "feishu":
            return False
        parts = conn.execute(
            "SELECT * FROM outbox_parts WHERE message_id=?", (row["message_id"],)
        ).fetchall()
        return bool(parts) and all(
            p["request_uuid"]
            and p["content_hash"]
            and (p["status"] == "delivered" or 0 <= at - p["first_attempt_at_ms"] < _DEDUP_MS)
            for p in parts
        )

    def _claim(self, mid: str) -> dict[str, Any] | None:
        with self.store.tx() as conn:
            now = self.now_ms()
            found = conn.execute(
                """SELECT o.*,e.turn_content,e.trigger_type FROM outbox o JOIN events e USING(event_id)
                    WHERE o.message_id=? AND e.status='delivered' AND o.web_at_ms IS NOT NULL AND o.next_try_ms<=?
                      AND (o.im_status IN ('pending','retry','sending') OR
                           (o.im_status='unknown' AND o.next_try_ms>0))""",
                (mid, now),
            ).fetchone()
            if not found:
                return None
            row = dict(found)
            attempts = row["im_attempts"]
            status = row["im_status"]
            if status == "sending":
                # 进程退出或租约到期。先记为结果未知，再由下一次扫描复核。
                return self._complete(conn, row, {"ok": False, "error_code": "outcome_unknown"})
            decision, next_try = self.can_notify(conn, row["event_id"])
            if decision == "cancel":
                return self._complete(conn, row, {"ok": False, "error_code": "ineligible"})
            if decision == "defer":
                conn.execute("UPDATE outbox SET next_try_ms=? WHERE message_id=?", (next_try, mid))
                return None
            if status == "unknown" and not self._safe_retry(conn, row, now):
                conn.execute("UPDATE outbox SET next_try_ms=0 WHERE message_id=?", (mid,))
                return None
            if not conn.execute(
                """UPDATE outbox SET im_status='sending',im_attempts=im_attempts+1,
                   first_attempt_at_ms=COALESCE(first_attempt_at_ms,?), next_try_ms=?
                   WHERE message_id=? AND im_status=? AND im_attempts=?""",
                (now, now + _LEASE_MS, mid, status, attempts),
            ).rowcount:
                return None
            return {**row, "im_status": "sending", "im_attempts": attempts + 1}

    def _complete(
        self, conn: sqlite3.Connection, row: dict[str, Any], result: dict[str, Any]
    ) -> dict[str, Any] | None:
        mid, attempt = row["message_id"], row["im_attempts"]
        code = result.get("error_code") or ""
        next_try = 0
        now = self.now_ms()
        if result["ok"] and row["channel"] == "feishu":
            parts = conn.execute(
                "SELECT status FROM outbox_parts WHERE message_id=?", (mid,)
            ).fetchall()
            if not parts or any(p["status"] != "delivered" for p in parts):
                code = "missing_receipt"
        if result["ok"] and not code:
            status = "delivered"
        elif code in _CANCEL:
            status = "cancelled"
        elif code in _UNKNOWN:
            status = "unknown"
            if code != "unverified_request" and 0 < attempt <= len(_RETRY_MS):
                retry_at = now + _RETRY_MS[attempt - 1]
                if self._safe_retry(conn, row, retry_at):
                    next_try = retry_at
        elif (result.get("retryable") or code == "channel_not_running") and 0 < attempt <= len(
            _RETRY_MS
        ):
            status, next_try = "retry", now + _RETRY_MS[attempt - 1]
        else:
            status = "failed"
        if not conn.execute(
            """UPDATE outbox SET im_status=?,error_code=?,next_try_ms=?
               WHERE message_id=? AND im_status=? AND im_attempts=?""",
            (status, code, next_try, mid, row["im_status"], attempt),
        ).rowcount:
            return None
        conn.execute(
            "UPDATE outbox_parts SET status=? WHERE message_id=? AND status='sending'",
            ("unknown" if status == "unknown" else "failed", mid),
        )
        return {**row, "im_status": status, "error_code": code, "next_try_ms": next_try}

    async def _notify(self, mid: str) -> None:
        row = self._claim(mid)
        if not row:
            return
        if row["im_status"] == "sending":
            parts = (
                FeishuParts(self.store, self.now_ms, row) if row["channel"] == "feishu" else None
            )
            try:
                result = await asyncio.wait_for(self.service.send_once(row, parts), timeout=45)
            except Exception:
                logger.exception("Unknown notification result for %s", mid)
                result = {"ok": False, "error_code": "outcome_unknown"}
            with self.store.tx() as conn:
                row = self._complete(conn, row, result)
        if row:
            self.service.notify_result(row)

    async def flush(self) -> None:
        rows = self.store.query(
            """SELECT o.message_id FROM outbox o JOIN events e USING(event_id)
                WHERE e.status='delivered' AND o.web_at_ms IS NOT NULL AND o.next_try_ms<=?
                      AND (o.im_status IN ('pending','retry','sending') OR
                           (o.im_status='unknown' AND o.next_try_ms>0)) ORDER BY o.next_try_ms,o.web_at_ms,o.rowid LIMIT 32""",
            (self.now_ms(),),
        )
        for row in rows:
            try:
                await self._notify(row["message_id"])
            except Exception:
                logger.exception("Notification processing failed for %s", row["message_id"])
