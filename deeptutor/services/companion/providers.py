"""在收件箱的执行权内发布 Web 消息，提交后推送实时更新。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import logging
import sqlite3
from typing import Any

from deeptutor.services.companion.companion_inbox import CompanionInbox
from deeptutor.services.companion.contracts import DeliveryResult
from deeptutor.services.companion.follow_ups import FollowUpService
from deeptutor.services.companion.queue import QueuedEvent, _row_to_event
from deeptutor.services.companion.store import CompanionStore

logger = logging.getLogger(__name__)


class PartnerDeliveryAdapter:
    def __init__(
        self,
        store: CompanionStore,
        inbox: CompanionInbox,
        now_ms: Callable[[], int],
        follow_ups: FollowUpService,
    ) -> None:
        self.store = store
        self.inbox = inbox
        self.now_ms = now_ms
        self.follow_ups = follow_ups

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self.now_ms() / 1000, timezone.utc)

    def get_proactive_count_today(
        self, companion_id: str, *, user_id: str, timezone_name: str | None = None
    ) -> int | None:
        from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

        try:
            return get_companion_delivery_service().get_proactive_count_today(
                companion_id, user_id, timezone_name, self._now()
            )
        except Exception:
            logger.warning("Companion quota unavailable for %s", companion_id, exc_info=True)
            return None

    def _save(self, conn: sqlite3.Connection, mid: str, snapshot: dict[str, Any]) -> None:
        conn.execute(
            """UPDATE outbox SET web_at_ms=:web_at_ms,timezone=:timezone,workspace_id=:workspace_id,
               channel=:channel,recipient=:recipient,linked_at=:linked_at,im_status=:status
               WHERE message_id=:mid AND web_at_ms IS NULL""",
            {**snapshot, "mid": mid, "status": "pending" if snapshot["channel"] else "none"},
        )

        source = conn.execute(
            """SELECT e.* FROM events e JOIN outbox o USING(event_id)
               JOIN follow_ups f ON f.source_event_id=e.event_id
               WHERE o.message_id=? AND e.trigger_type='agreement_due' AND f.revoked=0""",
            (mid,),
        ).fetchone()
        if source:
            self.follow_ups.schedule(
                conn, _row_to_event(source), snapshot["web_at_ms"], snapshot["timezone"]
            )

    def reconcile(self, conn: sqlite3.Connection, row: sqlite3.Row) -> None:
        from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

        try:
            saved = get_companion_delivery_service().recover_publication(
                row["companion_id"], row["user_id"], row["message_id"]
            )
        except PermissionError:
            return
        except Exception:
            # 单个账户文件不可读时，保留草稿，其他账户仍可领取。
            logger.exception("Failed to reconcile %s", row["message_id"])
            conn.execute(
                "UPDATE events SET status='turn_done',lease_token='',lease_until_ms=0,not_before_ms=?"
                " WHERE event_id=?",
                (self.now_ms() + 60_000, row["event_id"]),
            )
            return
        if saved:
            snapshot, content = saved
            self._save(conn, row["message_id"], snapshot)
            conn.execute(
                "UPDATE events SET turn_content=? WHERE event_id=?", (content, row["event_id"])
            )

    async def deliver(
        self,
        companion_id: str,
        content: str,
        *,
        message_id: str,
        user_id: str,
        trigger_type: str,
        timezone_name: str | None = None,
        event: QueuedEvent | None = None,
    ) -> DeliveryResult:
        from deeptutor.services.partners.companion_delivery import (
            SourceUnavailable,
            get_companion_delivery_service,
        )

        service = get_companion_delivery_service()
        try:
            with self.store.tx() as conn:
                if (
                    event is None
                    or not self.inbox.owns_current(conn, event)
                    or not conn.execute(
                        """SELECT 1 FROM outbox o JOIN events e USING (event_id)
                       WHERE o.message_id=? AND o.event_id=? AND o.user_id=? AND o.companion_id=?
                         AND e.turn_content=? AND e.trigger_type=? AND o.web_at_ms IS NULL""",
                        (message_id, event.event_id, user_id, companion_id, content, trigger_type),
                    ).fetchone()
                ):
                    return DeliveryResult(
                        False, "failed_fallback_web", message_id, error_code="superseded"
                    )
                workspace_id = None
                attachments = []
                if trigger_type == "task_completed":
                    from deeptutor.services.companion.tasks import result_files

                    task = conn.execute(
                        "SELECT workspace_id,progress_json FROM background_tasks WHERE reply_event=?",
                        (event.event_id,),
                    ).fetchone()
                    workspace_id = task["workspace_id"]
                    attachments = result_files(task)
                now = self._now()
                result = service.publish(
                    companion_id,
                    user_id,
                    message_id,
                    content,
                    trigger_type,
                    timezone_name or "UTC",
                    now,
                    topic=event.topic,
                    counted=trigger_type != "task_completed",
                    expected_workspace=workspace_id,
                    attachments=attachments,
                    source_message_id=event.payload.get("source_message_id")
                    if trigger_type == "follow_up_due"
                    else None,
                )
                if result is None:
                    return DeliveryResult(False, "rate_limited", message_id)
                actor_id, snapshot, metadata = result
                self._save(conn, message_id, snapshot)
        except SourceUnavailable:
            return DeliveryResult(
                False, "failed_fallback_web", message_id, error_code="source_unavailable"
            )
        except PermissionError:
            return DeliveryResult(
                False, "failed_fallback_web", message_id, error_code="partner_not_found"
            )
        except Exception:
            logger.exception("Web publication failed for %s", message_id)
            return DeliveryResult(
                False, "failed_fallback_web", message_id, error_code="publication_failed"
            )
        try:
            service.announce(
                companion_id, actor_id, content, metadata, now, attachments=attachments
            )
        except Exception:
            logger.exception("Web push failed for published message %s", message_id)
        return DeliveryResult(True, "pending" if snapshot["channel"] else "web_only", message_id)
