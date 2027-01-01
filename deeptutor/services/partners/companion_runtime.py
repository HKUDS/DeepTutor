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
from deeptutor.services.companion.companion_inbox import CompanionInbox
from deeptutor.services.companion.contracts import PartnerCandidate, Trigger
from deeptutor.services.companion.module_service import get_scheduler
from deeptutor.services.companion.queue import QueuedEvent, Receipt
from deeptutor.services.companion.scheduler import Outcome
from deeptutor.services.partners.interaction import session_store_for
from deeptutor.services.session.turns.inbox import TurnInbox

if TYPE_CHECKING:
    from deeptutor.services.companion.tasks import TaskRun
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
                "parent_id",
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
                "_quoted_message_id",
            )
            if k in meta
            and (k != "_quoted_message_id" or (isinstance(meta[k], str) and meta[k].strip()))
        },
    }
    if isinstance(slack, dict):
        payload["metadata"]["slack"] = {"channel_type": slack.get("channel_type")}
    if extra_text := str(extra_context or "").strip():
        payload["extra_context"] = extra_text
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
        topic=scope.topic,
        channel=msg.channel,
        submission_id=str(key),
        content=msg.content,
        payload=payload,
        reserved=True,
    )
    if receipt.created and scope.session_key.startswith("companion:"):
        from deeptutor.services.partners.companion_delivery import on_user_reply

        try:
            on_user_reply(scope.partner_id, msg.actor, source=msg.channel, topic=scope.topic)
        except Exception:
            logging.getLogger(__name__).exception("Failed to sync companion reply")
    scheduler.wake_worker()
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

    async def respond(event: QueuedEvent) -> Outcome:
        return await execute_user(queue, event, runner, msg, options, on_event, delivery_meta)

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
                    result = await scheduler.execute(event, respond)
                    if result.status == "lost_lease":
                        raise RuntimeError("The companion turn lost its lease.")
                    continue
                if asyncio.get_running_loop().time() >= renew_at:
                    queue.reserve(receipt.event_id)
                    renew_at = asyncio.get_running_loop().time() + 15
            await asyncio.sleep(0.05)
    finally:
        scheduler.wake_worker()


async def execute_user(
    queue: CompanionInbox,
    event: QueuedEvent,
    runner: PartnerRunner,
    msg: InboundMessage,
    options: PartnerTurnOptions,
    on_event: EventCallback | None = None,
    delivery_meta: dict[str, Any] | None = None,
) -> Outcome:
    scope = runner._prepare_turn(msg, options).companion
    if (
        not scope
        or scope.owner_id != event.user_id
        or scope.partner_id != event.companion_id
        or scope.session_key != event.session_key
        or scope.topic != event.topic
        or scope.workspace_id != event.payload["workspace_id"]
    ):
        raise PermissionError("The companion workspace changed.")
    store = session_store_for(event.companion_id, msg.actor)
    if event.turn_done:
        final, records = event.turn_content or "", event.projection
    else:
        inputs = [event]
        used_tool = False
        inbox = TurnInbox()

        def begin_tool(name: str) -> bool:
            nonlocal used_tool
            used_tool = True
            return queue.begin_tool(event, name)

        def can_retry() -> bool:
            return not used_tool and len(inputs) == 1 and queue.is_current(event)

        def drain():
            for item in queue.read_inputs(event):
                inbox.put(item.event_id, item.prompt)
                inputs.append(item)
            return inbox.drain()

        if msg.channel == "feishu" and (quoted := msg.metadata.get("_quoted_message_id")):
            history = store.conversation_history(scope.session_key, from_message_id=quoted)
            if not history:
                raise PermissionError("Quoted message unavailable")
            options = replace(options, conversation_history=history)
        final, trace, attachments = await runner._run_turn(
            msg,
            store=store,
            options=replace(
                options,
                drain_user_inputs=drain,
                can_retry=can_retry,
                companion=replace(scope, begin_tool=begin_tool, user_inputs=inputs),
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
            for item in inputs[1:]
        ]
        if not queue.record_turn(event, final, [], projection=records):
            raise RuntimeError("The companion turn lost its lease.")
    if not queue.is_current(event):
        raise RuntimeError("The companion turn lost its lease.")
    store.project_turn(event.session_key, event.event_id, records)
    return Outcome(event.event_id, "delivered")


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


async def recover_user(queue: CompanionInbox, event: QueuedEvent) -> Outcome:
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
        return await execute_user(
            queue,
            event,
            runner,
            msg,
            PartnerTurnOptions(extra_context=str(payload.get("extra_context") or "")),
        )


async def run_task(job: TaskRun) -> str:
    """任务执行与原频道汇报共用私有 Turn。只有授权的交接材料会进入上下文。"""
    import json

    from deeptutor.multi_user.paths import user_context
    from deeptutor.runtime.turn_engine import get_turn_engine
    from deeptutor.services.model_selection.runtime import (
        activate_llm_selection,
        reset_llm_selection,
    )
    from deeptutor.services.partners.proactive import collect_candidate
    from deeptutor.services.partners.runtime import PartnerTurnOptions
    from deeptutor.services.partners.workspace_binding import partner_content_context

    event = job.event
    actor, runner = _runner_for(event.user_id, event.companion_id)
    with user_context(actor), partner_content_context(runner.partner_id, runner.config):
        scope = runner._verified_scope(actor, event.topic)
        if scope.workspace_id != job.workspace_id:
            raise PermissionError("The task workspace changed")
        store = session_store_for(runner.partner_id, actor)
        message = InboundMessage(
            "internal",
            "",
            "",
            json.dumps(job.brief, ensure_ascii=False),
            session_key_override=event.topic,
            actor=actor,
        )
        options = PartnerTurnOptions(
            companion=replace(scope, task=job, begin_tool=job.begin_tool),
            conversation_history=[],
            persist=False,
            capture_events=False,
            allow_commands=False,
            drain_user_inputs=None if job.report else job.drain,
        )
        context = runner._build_context(message, store=store, options=options)
        with runner._turn_context(actor, store, scope):
            _, token = activate_llm_selection(runner.config.llm_selection or None)
            try:
                result = await collect_candidate(get_turn_engine().execute(context))
                return result.content or ""
            finally:
                reset_llm_selection(token)
