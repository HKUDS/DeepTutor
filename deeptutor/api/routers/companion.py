"""F7: the current user's companion agreements and scheduling settings.

Everything is scoped to the signed-in user's companion (module B,
``deeptutor/services/companion``). Writes wake the scheduler so a new or
edited agreement is picked up without waiting for the next tick.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from deeptutor.multi_user.context import get_current_user
from deeptutor.services.companion.agreements import AgreementNotFound
from deeptutor.services.companion.companions import CompanionInfo
from deeptutor.services.companion.contracts import (
    Agreement,
    AgreementSchedule,
    AgreementSpec,
    CompanionSettings,
    trigger_type_for,
)

router = APIRouter()


def _scheduler():
    from deeptutor.services.companion.module_service import get_scheduler

    return get_scheduler()


class ScheduleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["once", "daily", "weekly"]
    tz: str | None = Field(default=None, description="IANA zone; defaults to the companion's")
    at_ms: int | None = None
    local_time: str | None = None
    weekdays: list[int] = Field(default_factory=list, description="0=Monday … 6=Sunday")


class AgreementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str
    kind: Literal["reminder", "daily_question", "summary"] = "reminder"
    schedule: ScheduleIn


class AgreementPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str | None = None
    kind: Literal["reminder", "daily_question", "summary"] | None = None
    schedule: ScheduleIn | None = None
    status: Literal["active", "paused"] | None = None


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paused: bool | None = None
    quiet_start: str | None = None
    quiet_end: str | None = None
    timezone: str | None = None


# ── helpers ─────────────────────────────────────────────────────────


def _companion(scheduler) -> CompanionInfo | None:
    user = get_current_user()
    info = scheduler.directory.for_user(user.id)
    if info is None and user.is_admin:
        info = scheduler.directory.for_user("")  # single-user installs leave owner_id empty
    return info


def _require_companion(scheduler) -> CompanionInfo:
    info = _companion(scheduler)
    if info is None:
        raise HTTPException(status_code=409, detail="You have no companion yet.")
    return info


def _schedule(data: ScheduleIn, default_tz: str) -> AgreementSchedule:
    return AgreementSchedule(
        kind=data.kind,
        tz=data.tz or default_tz,
        at_ms=data.at_ms,
        local_time=data.local_time,
        weekdays=tuple(data.weekdays),
    )


def _agreement_dict(agreement: Agreement) -> dict[str, Any]:
    schedule = agreement.spec.schedule
    return {
        "id": agreement.agreement_id,
        "companion_id": agreement.companion_id,
        "content": agreement.spec.content,
        "kind": agreement.spec.kind,
        "trigger_type": trigger_type_for(agreement.spec.kind),
        "schedule": {
            "kind": schedule.kind,
            "tz": schedule.tz,
            "at_ms": schedule.at_ms,
            "local_time": schedule.local_time,
            "weekdays": list(schedule.weekdays),
        },
        "status": agreement.status,
        "source": agreement.source,
        "next_run_at_ms": agreement.next_run_at_ms,
        "last_fired_at_ms": agreement.last_fired_at_ms,
        "created_at_ms": agreement.created_at_ms,
    }


def _settings_dict(scheduler, settings: CompanionSettings, info: CompanionInfo) -> dict[str, Any]:
    return {
        "paused": settings.paused,
        "quiet_start": settings.quiet_start,
        "quiet_end": settings.quiet_end,
        "timezone": settings.timezone,
        "effective_timezone": scheduler.timezone_for(settings),
        "daily_cap": info.daily_cap,
    }


_EVENT_FIELDS = (
    "event_id",
    "agreement_id",
    "trigger_type",
    "status",
    "detail",
    "is_late",
    "attempts",
    "delivery_status",
    "scheduled_at_ms",
    "finished_at_ms",
)


# ── routes ──────────────────────────────────────────────────────────


@router.get("")
def overview() -> dict[str, Any]:
    scheduler = _scheduler()
    info = _companion(scheduler)
    if info is None:
        return {"companion": None, "settings": None, "agreements": []}
    settings = scheduler.queue.get_settings(info.companion_id)
    agreements = scheduler.agreements.list_for_user(info.user_id)
    return {
        "companion": {"id": info.companion_id, "daily_cap": info.daily_cap},
        "settings": _settings_dict(scheduler, settings, info),
        "agreements": [_agreement_dict(item) for item in agreements],
    }


@router.get("/agreements")
def list_agreements(include_done: bool = False) -> dict[str, Any]:
    scheduler = _scheduler()
    info = _companion(scheduler)
    if info is None:
        return {"agreements": []}
    items = scheduler.agreements.list_for_user(info.user_id, include_done=include_done)
    return {"agreements": [_agreement_dict(item) for item in items]}


@router.post("/agreements")
def create_agreement(body: AgreementIn) -> dict[str, Any]:
    scheduler = _scheduler()
    info = _require_companion(scheduler)
    default_tz = scheduler.timezone_for(scheduler.queue.get_settings(info.companion_id))
    spec = AgreementSpec(
        content=body.content, schedule=_schedule(body.schedule, default_tz), kind=body.kind
    )
    result = scheduler.agreements.create(info.user_id, spec, "list", companion_id=info.companion_id)
    if result.status == "rejected":
        raise HTTPException(status_code=422, detail=result.error)
    scheduler.wake()
    return {"status": result.status, "agreement": _agreement_dict(result.agreement)}


@router.patch("/agreements/{agreement_id}")
def update_agreement(agreement_id: str, body: AgreementPatch) -> dict[str, Any]:
    scheduler = _scheduler()
    info = _require_companion(scheduler)
    service = scheduler.agreements
    try:
        current = service.get(info.user_id, agreement_id)
        if body.content is not None or body.kind is not None or body.schedule is not None:
            default_tz = current.spec.schedule.tz
            spec = AgreementSpec(
                content=body.content if body.content is not None else current.spec.content,
                schedule=(
                    _schedule(body.schedule, default_tz)
                    if body.schedule is not None
                    else current.spec.schedule
                ),
                kind=body.kind or current.spec.kind,
            )
            current = service.update(info.user_id, agreement_id, spec)
        if body.status == "paused":
            current = service.pause(info.user_id, agreement_id)
        elif body.status == "active":
            current = service.resume(info.user_id, agreement_id)
    except AgreementNotFound:
        raise HTTPException(status_code=404, detail="Agreement not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    scheduler.wake()
    return {"agreement": _agreement_dict(current)}


@router.delete("/agreements/{agreement_id}")
def delete_agreement(agreement_id: str) -> dict[str, Any]:
    scheduler = _scheduler()
    info = _require_companion(scheduler)
    if not scheduler.agreements.delete(info.user_id, agreement_id):
        raise HTTPException(status_code=404, detail="Agreement not found.")
    return {"deleted": True}


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    scheduler = _scheduler()
    info = _require_companion(scheduler)
    settings = scheduler.queue.get_settings(info.companion_id)
    return _settings_dict(scheduler, settings, info)


@router.put("/settings")
def update_settings(body: SettingsPatch) -> dict[str, Any]:
    scheduler = _scheduler()
    info = _require_companion(scheduler)
    current = scheduler.queue.get_settings(info.companion_id)
    changes = body.model_dump(exclude_none=True)
    try:
        saved = scheduler.queue.save_settings(replace(current, **changes))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    scheduler.wake()
    return _settings_dict(scheduler, saved, info)


@router.get("/events")
def recent_events(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    """Recent firings and why each was sent, skipped or failed."""
    scheduler = _scheduler()
    info = _companion(scheduler)
    if info is None:
        return {"events": []}
    rows = scheduler.queue.list_for_user(info.user_id, limit=limit)
    return {
        "events": [
            {key: row.get(key) for key in _EVENT_FIELDS}
            for row in rows
            if row.get("companion_id") == info.companion_id
        ]
    }
