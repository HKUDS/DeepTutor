"""学伴页面、普通 Chat 与私人学伴共用的约定入口。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
import hashlib
import re
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator

from deeptutor.modules.catalog import module_enabled
from deeptutor.multi_user.context import get_current_user
from deeptutor.services.companion.agreements import AgreementNotFound, normalize_content
from deeptutor.services.companion.channels import Channels
from deeptutor.services.companion.companions import server_timezone
from deeptutor.services.companion.contracts import (
    COMPANION_SESSION_KEY,
    Agreement,
    AgreementSchedule,
    AgreementSource,
    AgreementSpec,
    ScheduleKind,
)
from deeptutor.services.companion.identities import get_companion, get_or_create_companion
from deeptutor.services.companion.module_service import get_scheduler
from deeptutor.services.companion.queue import QueuedEvent
from deeptutor.services.companion.schedule import (
    parse_hhmm,
    validate_schedule,
    zone,
)


class AgreementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["create", "list", "update", "pause", "resume", "cancel", "skip_once"]
    agreement_id: str = Field(default="", max_length=64)
    scheduled_at: str | None = Field(
        default=None, description="For skip_once, copy the scheduled_at value returned by list."
    )
    revision: int | None = Field(default=None, ge=0)
    content: str | None = Field(
        default=None,
        min_length=1,
        max_length=500,
        description="The agreed action and conditions, in the learner's own words.",
    )
    delivery: Literal["required", "conditional"] | None = Field(
        default=None,
        description="Use conditional when the user wants a check that can end quietly. Default is required delivery.",
    )
    frequency: ScheduleKind | None = None
    timezone: str | None = Field(default=None, description="IANA time zone, e.g. Asia/Shanghai.")
    at: str | None = Field(
        default=None,
        description="Once: local YYYY-MM-DDTHH:MM or a delay such as +3m or +2h. Daily or weekly: HH:MM.",
    )
    weekdays: list[int] | None = Field(
        default=None, max_length=7, description="Weekly. Monday is 0 and Sunday is 6."
    )

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_client(cls, data):
        # 旧页面和历史工具调用可能仍会带上原先的类型字段。
        if (
            isinstance(data, dict)
            and "kind" in data
            and data["kind"] in ("reminder", "daily_question", "summary", None)
        ):
            return {key: value for key, value in data.items() if key != "kind"}
        return data

    def spec(
        self, default_zone: str, previous: AgreementSpec | None = None, *, now_ms: int
    ) -> AgreementSpec:
        old = previous.schedule if previous else None
        content = self.content or (previous.content if previous else "")
        frequency = self.frequency or (old.kind if old else None)
        local_zone = old.tz if old else default_zone
        delay = re.fullmatch(r"\+([1-9][0-9]{0,6})([mh])", self.at or "")
        if delay and frequency == "once":
            tz = local_zone or self.timezone or server_timezone()
        else:
            tz = self.timezone or local_zone
        if not content.strip() or not frequency or not tz:
            raise ValueError("Confirm the task, frequency, local time and timezone.")
        location = zone(tz)
        if frequency == "once":
            if delay:
                at_ms = now_ms + int(delay[1]) * (60_000 if delay[2] == "m" else 3_600_000)
            elif self.at:
                if "T" not in self.at and " " not in self.at:
                    raise ValueError("Include both date and time.")
                value = datetime.fromisoformat(self.at)
                if value.tzinfo is None:
                    value = value.replace(tzinfo=location)
                if datetime.fromtimestamp(value.timestamp(), location).replace(
                    tzinfo=None
                ) != value.replace(tzinfo=None):
                    raise ValueError("Confirm a valid local time in this timezone.")
                at_ms = int(value.timestamp() * 1000)
            else:
                at_ms = old.at_ms if old else None
            schedule = AgreementSchedule("once", tz, at_ms=at_ms)
        else:
            hour, minute = parse_hhmm(self.at or (old.local_time if old else None))
            days = self.weekdays if self.weekdays is not None else old.weekdays if old else ()
            schedule = AgreementSchedule(
                frequency,
                tz,
                local_time=f"{hour:02d}:{minute:02d}",
                weekdays=tuple(sorted(set(days))) if frequency == "weekly" else (),
            )
        validate_schedule(schedule)
        return AgreementSpec(
            content, schedule, self.delivery or (previous.delivery if previous else "required")
        )


def receipt(agreement: Agreement) -> dict:
    schedule = agreement.spec.schedule

    def local(ms):
        return datetime.fromtimestamp(ms / 1000, zone(schedule.tz)).isoformat() if ms else None

    return dict(
        agreement_id=agreement.agreement_id,
        topic=agreement.topic,
        revision=agreement.revision,
        content=agreement.spec.content,
        delivery=agreement.spec.delivery,
        frequency=schedule.kind,
        timezone=schedule.tz,
        at=local(schedule.at_ms) or schedule.local_time,
        weekdays=list(schedule.weekdays),
        source=agreement.source,
        status=agreement.status,
        next_run=local(agreement.next_run_at_ms) if agreement.status == "active" else None,
    )


def _today(agreement: Agreement, received_ms: int) -> datetime | None:
    """以收件时在约定时区的日期为准，包括已入队的一次性约定。"""
    if agreement.status not in ("active", "done") or agreement.created_at_ms > received_ms:
        return None
    tz = zone(agreement.spec.schedule.tz)
    day = datetime.fromtimestamp(received_ms / 1000, tz).date()
    for ms in (agreement.next_run_at_ms, agreement.last_fired_at_ms):
        if ms is not None:
            due = datetime.fromtimestamp(ms / 1000, tz)
            if due.date() == day:
                return due
    return None


def _legacy_conflict(user_id: str, pid: str, spec: AgreementSpec, topic: str) -> str | None:
    """旧任务沿用原调度器。仅对可确定归属和时间的重复安排提示切换。"""
    if not module_enabled("calendar"):
        return None
    from deeptutor.services.cron.service import get_cron_service

    cron = get_cron_service()
    schedule = spec.schedule
    for key in (f"chat:{user_id}", f"partner:{pid}"):
        for job in cron.list_jobs(owner_key=key):
            owner = job.owner
            if (
                not job.enabled
                or owner.key != key
                or normalize_content(job.message) != normalize_content(spec.content)
            ):
                continue
            if owner.kind == "chat":
                if owner.user_id != user_id or not owner.session_id:
                    continue
            elif owner.kind != "partner" or owner.partner_id != pid or not owner.session_key:
                continue
            if owner.kind == "chat" and topic != COMPANION_SESSION_KEY:
                continue
            if (
                owner.kind == "partner"
                and owner.session_key != topic
                and (owner.session_key.startswith("companion:") or topic != COMPANION_SESSION_KEY)
            ):
                continue
            old = job.schedule
            if old.kind == "at" and schedule.kind == "once" and old.at_ms == schedule.at_ms:
                return job.id
            if (
                old.kind != "cron"
                or schedule.kind == "once"
                or (old.tz or server_timezone()) != schedule.tz
            ):
                continue
            try:
                from croniter import croniter

                fields, nth_weekday = croniter.expand(old.expr or "")
            except ImportError:
                raise ValueError("Checking existing cron schedules requires 'croniter'") from None
            except (ValueError, KeyError):
                continue
            hour, minute = parse_hhmm(schedule.local_time)
            if len(fields) != 5 or nth_weekday or fields[:4] != [[minute], [hour], ["*"], ["*"]]:
                continue
            days = fields[4]
            if days == ["*"]:
                weekdays = set(range(7))
            else:
                numeric_days = [day for day in days if isinstance(day, int)]
                if len(numeric_days) != len(days):
                    continue
                weekdays = {(day - 1) % 7 for day in numeric_days}
            expected = set(range(7)) if schedule.kind == "daily" else set(schedule.weekdays)
            if weekdays == expected:
                return job.id
    return None


def manage_agreement(
    request: AgreementRequest,
    *,
    source: AgreementSource = "list",
    session: str = "",
    turn_id: str = "",
    partner_id: str = "",
    topic: str = COMPANION_SESSION_KEY,
    user_inputs: Sequence[QueuedEvent] = (),
) -> dict:
    actor = get_current_user()
    identity = get_companion(actor)
    scheduler = get_scheduler()
    service = scheduler.agreements
    if partner_id and (not identity or identity.partner_id != partner_id):
        raise PermissionError("Companion owner mismatch.")
    if topic != COMPANION_SESSION_KEY:
        if not identity:
            raise PermissionError("Companion unavailable")
        Channels(scheduler.store, actor.id, identity.partner_id).require(topic)
    received_ms = user_inputs[-1].scheduled_at_ms if user_inputs else scheduler.now_ms()
    if request.action == "list":
        items = []
        for item in service.list_for_user(actor.id, include_done=True):
            if not identity or item.companion_id != identity.partner_id or item.topic != topic:
                continue
            due = _today(item, received_ms)
            if due or item.status != "done":
                items.append({**receipt(item), "scheduled_at": due.isoformat() if due else None})
        return {"agreements": items}
    if request.action == "create":
        default_zone = (
            scheduler.queue.get_settings(identity.partner_id).timezone if identity else ""
        )
        spec = request.spec(default_zone, now_ms=scheduler.now_ms())
        identity = identity or get_or_create_companion(actor)
    else:
        if not identity:
            raise AgreementNotFound(request.agreement_id)
        item = service.get(actor.id, request.agreement_id)
        if item.companion_id != identity.partner_id or item.topic != topic:
            raise AgreementNotFound(request.agreement_id)
        if request.action == "skip_once":
            due = _today(item, received_ms)
            if (
                not due
                or request.scheduled_at != due.isoformat()
                or request.revision != item.revision
            ):
                raise ValueError("List the current occurrences and confirm the one to skip.")
            with scheduler.store.tx() as conn:
                if user_inputs and (
                    user_inputs[0].user_id != actor.id
                    or user_inputs[0].companion_id != identity.partner_id
                    or user_inputs[0].topic != topic
                    or not scheduler.queue.owns_current(conn, user_inputs[0])
                ):
                    raise PermissionError("The companion turn lost its lease.")
                status = service.skip_once(conn, item, round(due.timestamp() * 1000))
            return {**receipt(item), "scheduled_at": request.scheduled_at, "outcome": status}
        if request.action == "cancel":
            if not service.delete(actor.id, item.agreement_id):
                raise AgreementNotFound(item.agreement_id)
            return {"status": "deleted", "agreement_id": item.agreement_id}
        if request.action == "pause":
            return receipt(service.pause(actor.id, item.agreement_id))
        spec = (
            item.spec
            if request.action == "resume"
            else request.spec("", item.spec, now_ms=scheduler.now_ms())
        )
    duplicate = _legacy_conflict(actor.id, identity.partner_id, spec, topic)
    if duplicate:
        return {
            "status": "legacy_conflict",
            "job_id": duplicate,
            "message": "An existing task is active. Remove it from its original schedule before switching.",
        }
    if request.action == "resume":
        return receipt(service.resume(actor.id, request.agreement_id))
    if request.action == "update":
        return receipt(service.update(actor.id, request.agreement_id, spec))
    key = hashlib.sha256(request.model_dump_json().encode()).hexdigest()[:24]
    origin = f"{source}:{session}:{turn_id or uuid.uuid4().hex}:{key}"
    result = service.create(
        actor.id, spec, source, companion_id=identity.partner_id, origin_ref=origin, topic=topic
    )
    if not result.agreement:
        raise ValueError(result.error)
    return {"outcome": result.status, **receipt(result.agreement)}
