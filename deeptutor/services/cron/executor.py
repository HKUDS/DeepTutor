"""Run a due cron job for its owner (chat session or partner conversation)."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import sys
import time
from typing import Any
import uuid

from deeptutor.services.cron.service import CHAT_TURN_BUSY, CronJob

logger = logging.getLogger(__name__)

# A one-shot reminder sent this long after its time says that it is late.
_LATE_AFTER_MS = 5 * 60_000


async def execute_job(job: CronJob) -> tuple[str, str | None]:
    """Returns ``(status, error)``.

    Status is ``ok``, ``skipped`` (it did not run), ``undelivered`` (it ran, but
    nothing reached the user) or ``error`` (running it again could repeat
    something, or cannot help). The scheduler may retry the middle two.
    """
    if job.owner.kind == "partner":
        return await _execute_partner_job(job)
    return await _execute_chat_job(job)


def _late_note(job: CronJob) -> str:
    due = job.schedule.at_ms if job.schedule.kind == "at" else None
    if not due or time.time() * 1000 - due < _LATE_AFTER_MS:
        return ""
    when = datetime.fromtimestamp(due / 1000).astimezone().strftime("%Y-%m-%d %H:%M (UTC%z)")
    return (
        f"\n\nThis reminder is late: it was due at {when}. Tell the user that it is late "
        "and when it was due. If doing what it asks no longer makes sense, say so "
        "instead of doing it."
    )


def _reminder_prompt(job: CronJob) -> str:
    return (
        "The scheduled time has arrived. Deliver this reminder to the user now, "
        "as a brief and natural message in their language. Speak directly to them; "
        "do not narrate scheduler status or mention internal job ids.\n\n"
        f"Reminder: {job.message}"
        f"{_late_note(job)}"
    )


def _notification_text(text: str, *, limit: int = 240) -> str:
    compact = " ".join(str(text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "…"


async def _maybe_send_desktop_notification(job: CronJob, text: str) -> None:
    """Best-effort local desktop notification for interactive reminders.

    DeepTutor still persists/delivers through its normal chat or partner
    channel. This is only a convenience for local macOS runs; failures are
    deliberately non-fatal because launchd/headless servers often cannot
    show notifications.
    """
    if sys.platform != "darwin":
        return
    if not text.strip():
        return
    if job.owner.kind == "partner" and (job.owner.channel or "web") != "web":
        return

    title = f"DeepTutor: {job.name or 'Reminder'}"
    body = _notification_text(text)
    try:
        proc = await asyncio.create_subprocess_exec(
            "osascript",
            "-e",
            "on run argv",
            "-e",
            "display notification (item 1 of argv) with title (item 2 of argv)",
            "-e",
            "end run",
            body,
            title,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=5)
        if proc.returncode:
            logger.debug("macOS notification failed: %s", stderr.decode(errors="ignore"))
    except Exception:
        logger.debug("macOS notification failed", exc_info=True)


async def _execute_partner_job(job: CronJob) -> tuple[str, str | None]:
    """Run the partner turn and publish the reply through the original channel."""
    from deeptutor.modules.catalog import require_module

    require_module("partners")
    from deeptutor.partners.bus.events import InboundMessage
    from deeptutor.services.partners import get_partner_manager

    instance = get_partner_manager().get_partner(job.owner.partner_id)
    if not instance or not instance.running or not instance.runner:
        return "skipped", "partner not running"

    metadata = dict(job.owner.channel_meta or {})
    metadata["_cron_job_id"] = job.id
    metadata["_scheduled_description"] = job.message
    msg = InboundMessage(
        channel=job.owner.channel or "web",
        sender_id="cron",
        chat_id=job.owner.chat_id or "cron",
        content=_reminder_prompt(job),
        metadata=metadata,
        session_key_override=job.owner.session_key or None,
    )
    delivery_meta: dict[str, Any] = dict(job.owner.channel_meta or {})
    try:
        final = await instance.runner.process_message(msg, delivery_meta=delivery_meta)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Partner cron job %s failed", job.id)
        return "error", f"{type(exc).__name__}: {exc}"

    final = final.strip()
    if not final:
        return "error", "turn produced no answer"

    if not delivery_meta.get("_streamed"):
        from deeptutor.partners.bus.events import OutboundMessage

        delivery_meta["_cron_job_id"] = job.id
        delivery_meta["_scheduled_description"] = job.message
        delivery_meta["_cron_session_key"] = msg.session_key
        await instance.runner.bus.publish_outbound(
            OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content=final,
                metadata=delivery_meta,
            )
        )
    await _maybe_send_desktop_notification(job, final)
    return "ok", None


async def _execute_chat_job(job: CronJob) -> tuple[str, str | None]:
    """Run one chat turn in the owner's scope and append the exchange to the
    originating session, so the result is waiting in their chat history."""
    from deeptutor.multi_user.models import LOCAL_ADMIN_ID, CurrentUser
    from deeptutor.multi_user.paths import local_admin_user, scope_for_user, user_context
    from deeptutor.services.auth import POCKETBASE_ENABLED, _load_users
    from deeptutor.services.workspace.context import resolve_workspace_scope, workspace_context
    from deeptutor.services.workspace.models import WorkspaceError

    if job.owner.user_id in {"", LOCAL_ADMIN_ID} and job.owner.is_admin:
        user = local_admin_user()
    else:
        record = next(
            (
                (username, record)
                for username, record in _load_users().items()
                if record.get("id") == job.owner.user_id and not record.get("disabled")
            ),
            None,
        )
        if record is None and not POCKETBASE_ENABLED:
            return "error", "account no longer exists"
        username, account = record or (job.owner.user_id, {})
        role = account.get("role", "user")
        user_scope = scope_for_user(job.owner.user_id, is_admin=role == "admin")
        user = CurrentUser(id=job.owner.user_id, username=username, role=role, scope=user_scope)

    prompt = _reminder_prompt(job)
    with user_context(user):
        # The session lives in the store of the workspace it was scheduled from.
        try:
            scope = resolve_workspace_scope(job.owner.workspace_id)
        except WorkspaceError:
            return "error", "workspace no longer exists"
        with workspace_context(scope):
            return await _run_chat_turn(job, prompt)


async def _run_chat_turn(job: CronJob, prompt: str) -> tuple[str, str | None]:
    from deeptutor.core.context import UnifiedContext
    from deeptutor.core.stream import StreamEventType
    from deeptutor.runtime.turn_engine import get_turn_engine
    from deeptutor.services.session import get_sqlite_session_store
    from deeptutor.services.session.message_branches import visible_branch

    store = get_sqlite_session_store()
    session = await store.get_session(job.owner.session_id)
    if session is None:
        return "error", "session no longer exists"

    messages = await store.get_messages(job.owner.session_id)
    metadata: dict[str, Any] = {"cron_job_id": job.id}
    occurrence = job.state.pending_occurrence_at_ms or job.state.next_run_at_ms
    if occurrence is not None:
        metadata["cron_due_at_ms"] = occurrence
        if any(
            row["role"] == "assistant"
            and all(
                (row.get("metadata") or {}).get(key) == value for key, value in metadata.items()
            )
            for row in messages
        ):
            return "ok", None
    history = visible_branch(messages, session.get("preferences") or {})
    context = UnifiedContext(
        session_id=job.owner.session_id,
        user_message=prompt,
        conversation_history=[
            {"role": m.get("role"), "content": m.get("content")}
            for m in history
            if m.get("role") in {"user", "assistant"} and m.get("content")
        ],
        active_capability="chat",
        language=job.owner.language or "en",
        metadata={
            "turn_id": f"cron-{job.id}-{uuid.uuid4().hex[:8]}",
            "source": "cron",
            "cron_job_id": job.id,
        },
    )

    final_text = ""
    errors: list[str] = []
    can_rerun = True
    try:
        async for event in get_turn_engine().execute(context):
            meta: dict[str, Any] = event.metadata or {}
            if event.type == StreamEventType.RESULT and event.source == "chat":
                final_text = str(meta.get("response") or "")
            elif event.type in (StreamEventType.TOOL_CALL, StreamEventType.TOOL_RESULT):
                can_rerun = False  # A second run would repeat what the tool did.
            elif event.type == StreamEventType.ERROR:
                if meta.get("retryable") is False:
                    can_rerun = False
                if event.content:
                    errors.append(event.content)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Chat cron job %s failed", job.id)
        if getattr(exc, "retryable", None) is False:
            can_rerun = False
        errors.append(f"{type(exc).__name__}: {exc}")

    if not final_text.strip():
        reason = errors[-1] if errors else "turn produced no answer"
        return ("undelivered" if can_rerun else "error"), reason

    try:
        delivery = await store.append_chat_reminder(
            job.owner.session_id,
            history[-1]["id"] if history else None,
            prompt,
            final_text,
            metadata,
        )
    except Exception as exc:
        logger.exception("Could not save chat reminder %s", job.id)
        return ("undelivered" if can_rerun else "error"), str(exc)
    if delivery == "missing":
        return "error", "session or reminder branch no longer exists"
    if delivery == "busy":
        return ("undelivered" if can_rerun else "error"), CHAT_TURN_BUSY
    if delivery == "saved":
        await _maybe_send_desktop_notification(job, final_text)
    return "ok", None


__all__ = ["execute_job"]
