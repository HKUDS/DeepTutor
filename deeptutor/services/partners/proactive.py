"""仅供服务端在授权后生成学伴候选消息。由调用方决定是否提交。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime
from typing import Any

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.companion.agreements import AgreementNotFound
from deeptutor.services.companion.contracts import (
    PartnerCandidate as PartnerCandidate,
)
from deeptutor.services.companion.contracts import (
    Trigger,
    agreement_event_id,
    delivery_message_id,
)
from deeptutor.services.companion.module_service import get_scheduler
from deeptutor.services.companion.prompts import brief_for_trigger
from deeptutor.services.companion.schedule import zone
from deeptutor.services.prompt.manager import get_prompt_manager


class CandidateError(RuntimeError):
    """保留公共执行引擎给出的失败原因和重试建议。"""

    def __init__(self, message: str, terminal: dict[str, Any]) -> None:
        super().__init__(message)
        self.error_code = terminal.get("error_code")
        self.retryable = terminal.get("retryable")
        self.partial_response = terminal.get("partial_response")


def verified_brief(trigger: Trigger, language: str) -> tuple[str, datetime]:
    """用已领取的事件核实本次触发，用当前约定核实授权和用户时区。"""
    if trigger.agreement_id is None and trigger.trigger_type == "custom":
        return brief_for_trigger(trigger, "UTC", language=language), trigger.fired_at.astimezone(
            zone("UTC")
        )
    if not trigger.agreement_id:
        raise PermissionError("This check requires a learning agreement.")
    scheduler = get_scheduler()
    try:
        agreement = scheduler.agreements.get(trigger.user_id, trigger.agreement_id)
    except AgreementNotFound as exc:
        raise PermissionError("A matching learning agreement is required.") from exc
    scheduled_ms = round(trigger.scheduled_at.timestamp() * 1000)
    if (
        agreement.companion_id != trigger.companion_id
        or agreement.topic != trigger.topic
        or trigger.conditional != (agreement.spec.delivery == "conditional")
        or agreement.status not in {"active", "done"}
        or trigger.event_id != agreement_event_id(agreement.agreement_id, scheduled_ms)
        or trigger.prompt != agreement.spec.content
        or not scheduler.queue.matches_agreement(trigger, agreement.revision)
    ):
        raise PermissionError("This event no longer matches the learning agreement.")
    tz = agreement.spec.schedule.tz
    return brief_for_trigger(trigger, tz, language=language), trigger.fired_at.astimezone(zone(tz))


def verified_attention(trigger: Trigger, language: str) -> tuple[str, int, datetime]:
    scheduler = get_scheduler()
    source = scheduler.attention.source(trigger.event_id, trigger.lease_token)
    if (
        not source
        or trigger.agreement_id is not None
        or source["user_id"] != trigger.user_id
        or source["companion_id"] != trigger.companion_id
        or source["topic"] != trigger.topic
        or source["scheduled_at_ms"] != round(trigger.scheduled_at.timestamp() * 1000)
        or source["reason"] != trigger.prompt
    ):
        raise PermissionError("A current attention permission is required.")

    tz = zone(source["timezone"])
    prompts = get_prompt_manager().load_prompts("partner", "personal_agent", language)

    def stamp(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000, tz).isoformat(timespec="minutes")

    lines = [
        brief_for_trigger(
            replace(trigger, prompt=source["purpose"]), source["timezone"], language=language
        )
    ]
    if source["timer_id"] != source["grant_id"]:
        lines.append(
            prompts["revisit_reason"].format(
                reason=source["reason"], planned=stamp(source["planned_ms"])
            )
        )
    else:
        lines.append(prompts["periodic_check"])
    local_now = trigger.fired_at.astimezone(tz)
    lines.append(
        prompts["observation_time"].format(
            now=local_now.isoformat(timespec="minutes"),
            granted=stamp(source["granted_ms"]),
            until=stamp(source["until_ms"]),
        )
    )
    plans = [
        item
        for item in scheduler.agreements.list_for_user(trigger.user_id)
        if item.companion_id == trigger.companion_id
        and item.topic == trigger.topic
        and item.status == "active"
        and item.next_run_at_ms
    ]
    if plans:
        lines.append(prompts["existing_plans"])
        lines.extend(f"- {stamp(item.next_run_at_ms)} · {item.spec.content}" for item in plans[:5])
    return "\n".join(lines), scheduler.attention.revisit_limit(source), local_now


def verified_follow_up(trigger: Trigger, language: str) -> tuple[str, str, datetime]:
    source = get_scheduler().follow_ups.source(trigger.event_id)
    if (
        not source
        or trigger.agreement_id is not None
        or source["user_id"] != trigger.user_id
        or source["companion_id"] != trigger.companion_id
        or source["topic"] != trigger.topic
        or source["scheduled_at_ms"] != round(trigger.scheduled_at.timestamp() * 1000)
        or source["reason"] != trigger.prompt
        or source["is_late"] != trigger.is_late
    ):
        raise PermissionError("A matching follow-up is required.")
    brief = brief_for_trigger(trigger, source["timezone"], language=language)
    return (
        brief,
        delivery_message_id(source["origin_ref"]),
        trigger.fired_at.astimezone(zone(source["timezone"])),
    )


async def collect_candidate(events: AsyncIterator[StreamEvent]) -> PartnerCandidate:
    """只接收学伴的终态，过程文字、工具输出和附件全部留在本轮。"""
    result = None
    error = ""
    terminal: dict[str, Any] = {}
    async for event in events:
        if event.type == StreamEventType.RESULT and event.source == "partner":
            result = event.metadata
        elif event.type == StreamEventType.ERROR:
            error = event.content
        elif event.type == StreamEventType.DONE:
            terminal = event.metadata
    if terminal.get("status") != "completed" or not result or not result.get("completed"):
        raise CandidateError(error or "The companion turn did not complete.", terminal)
    text = str(result.get("response") or "").strip()
    cost = (result.get("metadata") or {}).get("cost_summary")
    if result.get("partner_outcome") == "silent" and not text:
        return PartnerCandidate("silent", cost_summary=cost)
    if result.get("partner_outcome") == "superseded" and not text:
        return PartnerCandidate("superseded", cost_summary=cost)
    if result.get("partner_outcome") == "reply" and text:
        return PartnerCandidate("reply", text, cost_summary=cost)
    raise CandidateError("The companion produced no usable reply.", terminal)
