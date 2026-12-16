"""私人学伴的收件与执行。在提交进程保留实时输出，SQLite 决定执行归属。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
import hashlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any
import uuid

from deeptutor.capabilities.partner.scope import PartnerScope
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.services.companion.agreement_intent import skip_intent
from deeptutor.services.companion.companion_inbox import CompanionInbox
from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY, PartnerCandidate, Trigger
from deeptutor.services.companion.module_service import get_scheduler
from deeptutor.services.companion.queue import QueuedEvent, Receipt
from deeptutor.services.partners.interaction import session_store_for
from deeptutor.services.session.turns.inbox import TurnInbox

if TYPE_CHECKING:
    from deeptutor.services.partners.runtime import EventCallback, PartnerRunner, PartnerTurnOptions


def admit(msg: InboundMessage, scope: PartnerScope, *, extra_context: str = "") -> Receipt:
    meta = msg.metadata
    key = (
        meta.get("client_submission_id")
        if msg.channel == "web"
        else meta.get("message_id") or meta.get("event_id")
    )
    slack = meta.get("slack") if msg.channel == "slack" else None
    if isinstance(slack, dict) and isinstance(event := slack.get("event"), dict):
        # Slack timestamps are unique within a conversation.
        key = (
            key
            or event.get("client_msg_id")
            or (f"{msg.chat_id}:{event['ts']}" if event.get("ts") else None)
        )
    if not key:
        key = msg.metadata.setdefault("_submission_id", uuid.uuid4().hex)
    payload: dict[str, Any] = {
        "workspace_id": scope.workspace_id,
        "sender_id": msg.sender_id,
        "chat_id": msg.chat_id,
        "media": list(msg.media),
        "metadata": {
            k: meta[k]
            for k in (
                "message_id",
                "event_id",
                "chat_type",
                "channel_type",
                "is_group",
                "guild_id",
                "conversation_type",
                "msteams",
                "msg_type",
                "display_recipient",
                "message_thread_id",
                "_web_activity_id",
            )
            if k in meta
        },
    }
    if isinstance(slack, dict):
        payload["metadata"]["slack"] = {"channel_type": slack.get("channel_type")}
    if extra_text := str(extra_context or "").strip():
        payload["extra_context"] = extra_text
    if not msg.media and (intent := skip_intent(msg.content)):
        payload["skip_once"] = intent
    if msg.channel == "web" and msg.media:
        digests = []
        for path in msg.media:
            digest = hashlib.sha256()
            with Path(path).open("rb") as source:
                for chunk in iter(lambda: source.read(256 * 1024), b""):
                    digest.update(chunk)
            digests.append(digest.hexdigest())
        payload["digest"] = digests
    scheduler = get_scheduler()
    receipt = scheduler.queue.enqueue_user(
        user_id=scope.owner_id,
        companion_id=scope.partner_id,
        session_key=scope.session_key,
        channel=msg.channel,
        submission_id=str(key),
        content=msg.content,
        payload=payload,
        reserved=True,
    )
    if receipt.created and scope.session_key == COMPANION_SESSION_KEY:
        from deeptutor.services.partners.companion_delivery import on_user_reply

        try:
            on_user_reply(scope.partner_id, msg.actor, source=msg.channel)
        except Exception:
            logging.getLogger(__name__).exception("Failed to sync companion reply")
    scheduler.wake()
    return receipt


async def submit_user(
    runner: PartnerRunner,
    msg: InboundMessage,
    options: PartnerTurnOptions,
    on_event: EventCallback | None,
    delivery_meta: dict[str, Any] | None,
) -> str:
    if options.companion is None:
        raise PermissionError("Private companion scope required.")
    receipt = admit(msg, options.companion, extra_context=options.extra_context)
    scheduler = get_scheduler()
    queue = scheduler.queue
    renew_at = asyncio.get_running_loop().time() + 15
    try:
        while True:
            row = queue.submission_state(receipt.event_id)
            if row["status"] == "delivered":
                return row["turn_content"] or ""
            if row["status"] in {"skipped", "failed"}:
                raise RuntimeError(row["detail"])
            if row["status"] in {"pending", "turn_done"}:
                event = queue.claim_next(runner.partner_id, event_id=receipt.event_id)
                if event:
                    async with queue.maintain(event):
                        return await execute_user(
                            queue, event, runner, msg, options, on_event, delivery_meta
                        )
                if asyncio.get_running_loop().time() >= renew_at:
                    queue.reserve(receipt.event_id)
                    renew_at = asyncio.get_running_loop().time() + 15
            await asyncio.sleep(0.05)
    finally:
        scheduler.wake()


async def execute_user(
    queue: CompanionInbox,
    event: QueuedEvent,
    runner: PartnerRunner,
    msg: InboundMessage,
    options: PartnerTurnOptions,
    on_event: EventCallback | None = None,
    delivery_meta: dict[str, Any] | None = None,
) -> str:
    saved = event.turn_done
    try:
        scope = runner._prepare_turn(msg, options).companion
        if (
            not scope
            or scope.owner_id != event.user_id
            or scope.partner_id != event.companion_id
            or scope.session_key != event.session_key
            or scope.workspace_id != event.payload["workspace_id"]
        ):
            raise PermissionError("The companion workspace changed.")
        store = session_store_for(event.companion_id, msg.actor)
        if saved:
            final, records = event.turn_content or "", event.projection
        else:
            consumed: list[QueuedEvent] = []
            used_tool = False
            inbox = TurnInbox()

            def begin_tool(name: str) -> bool:
                nonlocal used_tool
                used_tool = True
                return queue.begin_tool(event, name)

            def can_retry() -> bool:
                return not used_tool and not consumed and queue.is_current(event)

            def drain():
                for item in queue.read_inputs(event):
                    inbox.put(item.event_id, item.prompt)
                    consumed.append(item)
                return inbox.drain()

            trace: list[dict[str, Any]]
            attachments: list[dict[str, Any]]
            if event.payload.get("skip_once"):
                from deeptutor.services.prompt.manager import get_prompt_manager

                decision = get_scheduler().agreements.skip_today(event.event_id, event.token)
                prompts = get_prompt_manager().load_prompts(
                    "partner", "personal_agent", runner._language()
                )
                final, trace, attachments = prompts["skip_today"][decision], [], []
            else:
                final, trace, attachments = await runner._run_turn(
                    msg,
                    store=store,
                    options=replace(
                        options,
                        drain_user_inputs=drain,
                        can_retry=can_retry,
                        companion=replace(scope, begin_tool=begin_tool),
                    ),
                    on_event=on_event,
                    delivery_meta=delivery_meta,
                )
            records = runner.history_records(msg, final, trace, attachments)
            records[1:1] = [
                {
                    "role": "user",
                    "content": item.prompt,
                    "channel": item.channel,
                    "sender_id": item.payload.get("sender_id", ""),
                    "chat_id": item.payload.get("chat_id", ""),
                    "metadata": {
                        "activity_id": item.payload.get("metadata", {}).get("_web_activity_id", "")
                    },
                }
                for item in consumed
            ]
            if not queue.record_turn(event, final, [], projection=records):
                raise RuntimeError("The companion turn lost its lease.")
            saved = True
        if not queue.is_current(event):
            raise RuntimeError("The companion turn lost its lease.")
        store.project_turn(event.session_key, event.event_id, records)
        if not queue.finish(event, "delivered"):
            raise RuntimeError("The companion turn lost its lease.")
        return final
    except (asyncio.CancelledError, Exception) as exc:
        if saved and event.attempts < 3:
            queue.defer(event, 0, detail="projection_pending")
        else:
            queue.finish(event, "failed", detail=type(exc).__name__)
        raise


def _runner_for(user_id: str, companion_id: str):
    """后台进程按持久身份重建作用域，保持渠道监听器的原有生命周期。"""
    from deeptutor.multi_user.paths import user_context
    from deeptutor.partners.bus.queue import MessageBus
    from deeptutor.services.companion.identities import get_companion
    from deeptutor.services.partners.interaction import actor_for_account
    from deeptutor.services.partners.runtime import PartnerRunner

    actor = actor_for_account(user_id)
    if actor is None:
        raise PermissionError("Companion owner is unavailable.")
    with user_context(actor):
        identity = get_companion(actor)
        if identity is None or identity.partner_id != companion_id:
            raise PermissionError("Companion ownership changed.")
    return actor, PartnerRunner(companion_id, identity.config, MessageBus())


async def generate_candidate(trigger: Trigger, is_current: Callable[[], bool]) -> PartnerCandidate:
    from deeptutor.multi_user.paths import user_context

    actor, runner = _runner_for(trigger.user_id, trigger.companion_id)
    with user_context(actor):
        return await runner.run_proactive(trigger, is_current=is_current)


async def recover_user(queue: CompanionInbox, event: QueuedEvent) -> None:
    """失联的前台请求按原渠道复核身份。恢复可见记录，外部通道由投递层对账。"""
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    actor, runner = _runner_for(event.user_id, event.companion_id)
    payload = event.payload
    msg = InboundMessage(
        channel=event.channel,
        sender_id=payload["sender_id"],
        chat_id=payload["chat_id"],
        content=event.prompt,
        media=payload.get("media", []),
        metadata=payload.get("metadata", {}),
        session_key_override=event.session_key,
        actor=actor,
    )
    with user_context(actor):
        await execute_user(
            queue,
            event,
            runner,
            msg,
            PartnerTurnOptions(extra_context=str(payload.get("extra_context") or "")),
        )
