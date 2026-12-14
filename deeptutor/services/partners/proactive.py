"""仅供服务端在授权后生成学伴候选消息。由调用方决定是否提交。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.companion.agreements import AgreementNotFound
from deeptutor.services.companion.contracts import Trigger, agreement_event_id, trigger_type_for
from deeptutor.services.companion.module_service import get_scheduler
from deeptutor.services.companion.prompts import brief_for_trigger


@dataclass(frozen=True, slots=True)
class PartnerCandidate:
    outcome: Literal["reply", "silent", "superseded"]
    content: str | None = None
    cost_summary: dict[str, Any] | None = None


class CandidateError(RuntimeError):
    """保留公共执行引擎给出的失败原因和重试建议。"""

    def __init__(self, message: str, terminal: dict[str, Any]) -> None:
        super().__init__(message)
        self.error_code = terminal.get("error_code")
        self.retryable = terminal.get("retryable")
        self.partial_response = terminal.get("partial_response")


def verified_brief(trigger: Trigger, language: str) -> str:
    """根据当前约定确认身份、内容和用户时区。"""
    if trigger.agreement_id is None and trigger.trigger_type == "custom":
        return brief_for_trigger(trigger, "UTC", language=language)
    if not trigger.agreement_id:
        raise PermissionError("This check requires a learning agreement.")
    try:
        agreement = get_scheduler().agreements.get(trigger.user_id, trigger.agreement_id)
    except AgreementNotFound as exc:
        raise PermissionError("A matching learning agreement is required.") from exc
    scheduled_ms = round(trigger.scheduled_at.timestamp() * 1000)
    if (
        agreement.companion_id != trigger.companion_id
        or agreement.status not in {"active", "done"}
        or scheduled_ms not in {agreement.next_run_at_ms, agreement.last_fired_at_ms}
        or trigger.event_id != agreement_event_id(agreement.agreement_id, scheduled_ms)
        or trigger.trigger_type != trigger_type_for(agreement.spec.kind)
        or trigger.prompt != agreement.spec.content
    ):
        raise PermissionError("This event no longer matches the learning agreement.")
    return brief_for_trigger(trigger, agreement.spec.schedule.tz, language=language)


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
