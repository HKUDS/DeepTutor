"""私人学伴的频道、约定清单、历史检索和主动联系设置。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from deeptutor.multi_user.context import get_current_user
from deeptutor.services.companion.agreements import AgreementNotFound
from deeptutor.services.companion.channels import Channels
from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY
from deeptutor.services.companion.events import Target
from deeptutor.services.companion.identities import (
    CompanionError,
    CompanionIdentity,
    get_companion,
    get_or_create_companion,
)
from deeptutor.services.companion.management import AgreementRequest, manage_agreement, receipt
from deeptutor.services.companion.module_service import get_scheduler
from deeptutor.services.companion.schedule import parse_hhmm, zone
from deeptutor.services.partners.companion_delivery import get_companion_delivery_service
from deeptutor.services.partners.manager import get_partner_manager


class OpenRequest(BaseModel):
    timezone: str = Field(default="", max_length=80)


class ReadRequest(BaseModel):
    message_id: str = Field(min_length=1, max_length=180)


class SettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: bool | None = None
    history_search: bool | None = None
    timezone: str | None = Field(default=None, max_length=80)
    quiet_start: str | None = Field(default=None, pattern=r"^\d\d:\d\d$")
    quiet_end: str | None = Field(default=None, pattern=r"^\d\d:\d\d$")
    daily_cap: int | None = Field(default=None, ge=1, le=50)


def _lookup(create: bool = False) -> CompanionIdentity | None:
    try:
        return (get_or_create_companion if create else get_companion)(get_current_user())
    except CompanionError:
        raise HTTPException(403, "Personal account unavailable.") from None


def _existing() -> CompanionIdentity:
    identity = _lookup()
    if not identity:
        raise HTTPException(404, "Companion unavailable.")
    return identity


Personal = Annotated[CompanionIdentity, Depends(_existing)]


class ChannelName(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=60)


def _channels(identity: CompanionIdentity) -> Channels:
    return Channels(get_scheduler().store, get_current_user().id, identity.partner_id)


def create_channel(identity: Personal, body: ChannelName) -> dict:
    return {"topic": _channels(identity).create(body.name)}


class ChannelChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=60)
    notes: str | None = Field(default=None, max_length=4000)
    archived: bool | None = None


def _tasks(pid: str, topics: set[str]) -> list[dict]:
    from deeptutor.modules.catalog import module_enabled

    if not module_enabled("calendar"):
        return []
    from deeptutor.services.cron.service import get_cron_service

    return [
        {"id": job.id, "name": job.name, "topic": job.owner.session_key, "enabled": job.enabled}
        for job in get_cron_service().list_jobs(owner_key=f"partner:{pid}")
        if job.owner.kind == "partner"
        and job.owner.partner_id == pid
        and job.owner.session_key in topics
    ]


def edit_channel(identity: Personal, topic: str, body: ChannelChange) -> dict:
    try:
        if body.archived and any(task["enabled"] for task in _tasks(identity.partner_id, {topic})):
            raise ValueError("Pause active tasks first")
        _channels(identity).update(topic, **body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except LookupError:
        raise HTTPException(404, "Channel unavailable.") from None
    return {"topic": topic}


def _state(identity: CompanionIdentity) -> dict:
    actor = get_current_user()
    pid = identity.partner_id
    scheduler = get_scheduler()
    delivery = get_companion_delivery_service()
    settings = scheduler.queue.get_settings(pid)
    latest = scheduler.store.query(
        "SELECT message_id,web_at_ms,im_status,im_attempts,channel FROM outbox WHERE companion_id=? AND user_id=? AND web_at_ms IS NOT NULL ORDER BY rowid DESC LIMIT 1",
        (pid, actor.id),
    )
    channels = _channels(identity).list()
    unread = delivery.unread_messages(pid, actor=actor)
    available = scheduler.follow_ups.available(actor.id, pid)
    by_topic = {item["topic"]: item for item in channels}
    for item in channels:
        item.update(unread_count=0, latest_unread=None)
    for message in unread:
        if item := by_topic.get(message["topic"]):
            item["unread_count"] += 1
            item["latest_unread"] = item["latest_unread"] or message["message_id"]
    return {
        "companion_id": pid,
        "name": identity.config.name,
        "main_session_key": COMPANION_SESSION_KEY,
        "channels": channels,
        "tasks": _tasks(pid, set(by_topic)),
        "unread_count": len(unread),
        "latest_unread": unread[0]["message_id"] if unread else None,
        "settings": {
            "paused": settings.paused,
            "history_search": settings.history_search,
            "timezone": settings.timezone,
            "quiet_start": settings.quiet_start,
            "quiet_end": settings.quiet_end,
            "daily_cap": identity.config.disturbance_cap,
        },
        "follow_ups": scheduler.follow_ups.pending(actor.id, pid),
        "attention": scheduler.attention.list_for_user(actor.id, pid),
        "agreements": [
            dict(receipt(a), can_authorize_once=a.agreement_id in available)
            for a in scheduler.agreements.list_for_user(actor.id)
            if a.companion_id == pid
        ],
        "last_delivery": dict(latest[0]) if latest else None,
    }


def state() -> dict:
    identity = _lookup()
    if identity is None:
        return {"companion_id": None, "unread_count": 0, "agreements": []}
    return _state(identity)


def open_companion(body: OpenRequest) -> dict:
    if body.timezone:
        try:
            zone(body.timezone)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    identity = _lookup(create=True)
    queue = get_scheduler().queue
    settings = queue.get_settings(identity.partner_id)
    if body.timezone and not settings.timezone:
        queue.patch_settings(identity.partner_id, timezone=body.timezone)
    return _state(identity)


def mark_read(identity: Personal, body: ReadRequest) -> dict:
    service = get_companion_delivery_service()
    service.mark_companion_read(identity.partner_id, through=body.message_id)
    unread = service.get_unread_state(identity.partner_id)
    return {
        "unread_count": unread["unread_count"],
        "latest_unread": next(reversed(unread["unread_message_ids"]), None),
    }


class PermissionTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    topic: str = Field(min_length=1, max_length=100)


class AttentionGrant(PermissionTarget):
    content: str = Field(min_length=1, max_length=500)
    at: str = Field(pattern=r"^\d\d:\d\d$")
    timezone: str = Field(min_length=1, max_length=80)
    until: str = Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d$")


class AttentionChange(PermissionTarget):
    id: str = Field(max_length=80)
    revision: int = Field(ge=0)
    action: Literal["pause", "resume", "revoke"]


def grant_attention(identity: Personal, body: AttentionGrant) -> dict:
    target = Target(get_current_user().id, identity.partner_id, body.topic)
    try:
        return get_scheduler().attention.grant(
            target, body.content, body.at, body.timezone, body.until
        )
    except PermissionError:
        raise HTTPException(403, "Channel unavailable.") from None
    except (ValueError, OverflowError, OSError):
        raise HTTPException(422, "Confirm the check time, timezone and expiry.") from None


def change_attention(identity: Personal, body: AttentionChange) -> dict:
    target = Target(get_current_user().id, identity.partner_id, body.topic)
    try:
        return get_scheduler().attention.change(target, body.id, body.revision, body.action)
    except (LookupError, PermissionError):
        raise HTTPException(409, "Permission unavailable. Refresh this channel.") from None


class OncePermission(PermissionTarget):
    agreement_id: str = Field(min_length=1, max_length=64)
    next_run: str = Field(max_length=64)
    revision: int = Field(ge=0)


def allow_once(identity: Personal, body: OncePermission) -> dict:
    runtime = get_scheduler()
    user = get_current_user().id
    try:
        agreement = runtime.agreements.get(user, body.agreement_id)
        if (
            agreement.companion_id != identity.partner_id
            or agreement.topic != body.topic
            or agreement.revision != body.revision
            or receipt(agreement)["next_run"] != body.next_run
        ):
            raise LookupError
        source = runtime.follow_ups.authorize_once(user, agreement)
        return dict(
            source=source, topic=body.topic, content=agreement.spec.content, check_at_ms=None
        )
    except LookupError:
        raise HTTPException(409, "Occurrence unavailable.") from None


class RevokeOnce(PermissionTarget):
    source: str = Field(min_length=1, max_length=180)


def revoke_once(identity: Personal, body: RevokeOnce) -> dict:
    user = get_current_user().id
    service = get_scheduler().follow_ups
    if not any(
        item["source"] == body.source and item["topic"] == body.topic
        for item in service.pending(user, identity.partner_id)
    ):
        raise HTTPException(409, "Follow-up unavailable.")
    return {"revoked": service.revoke(user, body.source)}


class WebAgreement(AgreementRequest):
    topic: str = Field(default=COMPANION_SESSION_KEY, min_length=1, max_length=100)


def change_agreement(body: WebAgreement) -> dict:
    try:
        response = manage_agreement(
            body, topic=body.topic if isinstance(body, WebAgreement) else COMPANION_SESSION_KEY
        )
    except AgreementNotFound:
        raise HTTPException(404, "Agreement unavailable.") from None
    except (PermissionError, CompanionError):
        raise HTTPException(403, "Personal account unavailable.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if response.get("status") == "legacy_conflict":
        raise HTTPException(409, response)
    return response


def update_settings(identity: Personal, body: SettingsRequest) -> dict:
    pid = identity.partner_id
    queue = get_scheduler().queue
    changes = body.model_dump(exclude_none=True, exclude={"daily_cap"})
    try:
        for value in (body.quiet_start, body.quiet_end):
            if value is not None:
                parse_hhmm(value)
        if body.timezone is not None:
            zone(body.timezone)
        if changes:
            queue.patch_settings(pid, **changes)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if body.daily_cap is not None and identity.config.disturbance_cap != body.daily_cap:
        manager = get_partner_manager()
        identity.config.disturbance_cap = body.daily_cap
        manager.save_config(pid, identity.config)
        instance = manager.get_partner(pid)
        if instance:
            instance.config.disturbance_cap = body.daily_cap
    return _state(identity)


def register_companion_routes(router: APIRouter) -> None:
    router.add_api_route("/companion/channels", create_channel, methods=["POST"])
    router.add_api_route("/companion/channels/{topic}", edit_channel, methods=["PATCH"])
    router.add_api_route("/companion/state", state, methods=["GET"])
    router.add_api_route("/companion/open", open_companion, methods=["POST"])
    router.add_api_route("/companion/read", mark_read, methods=["POST"])
    router.add_api_route("/companion/agreements", change_agreement, methods=["POST"])
    router.add_api_route("/companion/attention", grant_attention, methods=["POST"])
    router.add_api_route("/companion/attention", change_attention, methods=["PATCH"])
    router.add_api_route("/companion/follow-ups", allow_once, methods=["POST"])
    router.add_api_route("/companion/follow-ups/revoke", revoke_once, methods=["POST"])
    router.add_api_route("/companion/settings", update_settings, methods=["PATCH"])
