"""Authenticated account calendar and workspace-local learning overlays."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import ValidationError

from deeptutor.api.utils.http_headers import content_disposition
from deeptutor.services.calendar import models as m
from deeptutor.services.calendar.ics import ics_filename, parse_calendar, render_calendar
from deeptutor.services.calendar.layers import owner_key, read_layers
from deeptutor.services.calendar.recurrence import parse_instant, zone
from deeptutor.services.calendar.store import TaskLinked, get_calendar_store
from deeptutor.services.calendar.subscription import (
    fetch_subscription_ics,
    normalize_subscription_url,
)
from deeptutor.services.task_board import CreateCard, UpdateCard, get_task_board_store
from deeptutor.services.workspace.context import workspace_context

from .task_board import board_workspace

router = APIRouter()


@contextmanager
def errors():
    try:
        yield
    except KeyError as exc:
        raise HTTPException(404, "Calendar item not found.") from exc
    except TaskLinked as exc:
        raise HTTPException(409, "This event is already linked to a task.") from exc
    except ValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def bounds(start, end, tz):
    with errors():
        first, last = parse_instant(start), parse_instant(end)
        zone(tz)
        if not first < last or last - first > timedelta(days=400):
            raise ValueError("Choose a range between one second and 400 days.")
        return first, last


def validate_task(payload, request):
    from deeptutor.services.task_board import get_task_board_store, workspace_board

    if (
        "task_workspace_id" in payload.model_fields_set
        and "task_id" not in payload.model_fields_set
    ):
        raise HTTPException(400, "Change the task and its workspace together.")
    if not payload.task_id:
        return
    workspace_id = board_workspace(request)
    if payload.task_workspace_id not in (None, workspace_id):
        raise HTTPException(404, "Task not found in this workspace.")
    if not any(
        c.id == payload.task_id and not c.archived
        for c in workspace_board(get_task_board_store().read(), workspace_id).cards
    ):
        raise HTTPException(404, "Task not found in this workspace.")
    payload.task_workspace_id = workspace_id


@router.get(
    "/export.ics",
    response_class=Response,
    responses={200: {"content": {"text/calendar": {"schema": {"type": "string"}}}}},
)
def export_ics(calendar_id: str | None = Query(default=None)):
    """Download stored events as an iCalendar attachment.

    Args:
        calendar_id: Limit the file to one calendar. Omit to include every
            visible calendar. Unknown ids return 404. Workspace overlay
            layers are not included.
    """
    store = get_calendar_store()
    with errors():
        calendars, events = store.export(calendar_id)
    if calendar_id is None:
        name = "DeepTutor"
        filename = "deeptutor.ics"
    else:
        name = calendars[0].name.strip() or "calendar"
        filename = ics_filename(name)
    with errors():
        body = render_calendar(calendars, events, calendar_name=name)
    return Response(
        content=body.encode("utf-8"),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": content_disposition(filename, disposition="attachment")},
    )


@router.get("/calendars", response_model=m.CalendarList)
def calendars():
    return get_calendar_store().calendars()


@router.post("/calendars", response_model=m.CalendarResponse, status_code=201)
def create_calendar(payload: m.CreateCalendar):
    return get_calendar_store().create_calendar(payload)


@router.patch("/calendars/{id}", response_model=m.CalendarResponse)
def update_calendar(id: str, payload: m.UpdateCalendar):
    with errors():
        return get_calendar_store().update_calendar(id, payload)


@router.delete("/calendars/{id}", response_model=m.CalendarRevision)
def delete_calendar(id: str):
    with errors():
        return get_calendar_store().delete_calendar(id)


@router.post("/import", response_model=m.ImportCalendarResponse)
def import_ics(payload: m.ImportCalendarRequest):
    """Import an RFC 5545 ``.ics`` document into an editable calendar."""
    store = get_calendar_store()
    with errors():
        parsed = parse_calendar(payload.content, default_tzid=payload.tzid)
        return store.import_ics(
            parsed,
            calendar_id=payload.calendar_id,
            calendar_name=payload.calendar_name,
            color=payload.color,
        )


@router.post("/subscriptions", response_model=m.SyncCalendarResponse, status_code=201)
async def create_subscription(payload: m.CreateSubscription):
    """Subscribe to an external ``.ics`` or ``webcal://`` feed as a read-only calendar."""
    store = await asyncio.to_thread(get_calendar_store)
    with errors():
        normalised_url = normalize_subscription_url(payload.url)
        fetched = await fetch_subscription_ics(normalised_url)
        parsed = await asyncio.to_thread(parse_calendar, fetched.content, default_tzid=payload.tzid)
        return await asyncio.to_thread(
            store.create_subscription,
            url=normalised_url,
            tzid=payload.tzid,
            parsed=parsed,
            name=payload.name,
            color=payload.color,
            etag=fetched.etag,
            last_modified=fetched.last_modified,
        )


@router.post("/calendars/{id}/sync", response_model=m.SyncCalendarResponse)
async def sync_subscription(id: str):
    """Refresh an existing subscribed calendar from its upstream ``.ics`` feed."""
    store = await asyncio.to_thread(get_calendar_store)
    with errors():
        meta = await asyncio.to_thread(store.get_subscription_meta, id)
    try:
        fetched = await fetch_subscription_ics(
            meta["url"],
            etag=meta["etag"],
            last_modified=meta["last_modified"],
        )
        parsed = (
            None
            if fetched.not_modified
            else await asyncio.to_thread(parse_calendar, fetched.content, default_tzid=meta["tzid"])
        )
    except ValueError as exc:
        await asyncio.to_thread(store.record_subscription_error, id, str(exc))
        raise HTTPException(400, str(exc)) from exc

    with errors():
        return await asyncio.to_thread(
            store.apply_subscription_sync,
            id,
            parsed=parsed,
            not_modified=fetched.not_modified,
            etag=fetched.etag,
            last_modified=fetched.last_modified,
        )


@router.get("/events", response_model=m.OccurrenceList)
def events(start: str, end: str, tz: str = "UTC"):
    first, last = bounds(start, end, tz)
    with errors():
        return get_calendar_store().occurrences(first, last, tz)


@router.post("/events", response_model=m.CalendarEventResponse, status_code=201)
def create_event(payload: m.EventInput, request: Request):
    validate_task(payload, request)
    with errors():
        return get_calendar_store().create(payload)


@router.patch("/events/{id}", response_model=m.CalendarRevision)
def update_event(id: str, payload: m.EventPatchRequest, request: Request):
    validate_task(payload.changes, request)
    with errors():
        return get_calendar_store().update(id, payload)


@router.delete("/events/{id}")
def delete_event(id: str, scope: m.Scope = "all", occurrence: str | None = None):
    with errors():
        return get_calendar_store().delete(id, scope, occurrence)


def task_card(event: m.CalendarEvent, untitled: str) -> CreateCard:
    """A To do card for one event instance, due on its local start day."""
    due = (
        event.start
        if event.all_day
        else parse_instant(event.start).astimezone(zone(event.tzid)).date().isoformat()
    )
    note = "\n\n".join(part for part in (event.notes.strip(), event.location) if part)
    return CreateCard(title=event.title[:160] or untitled, note=note[:2000], due_date=due)


@router.post("/events/{id}/task", response_model=m.EventTaskResponse, status_code=201)
def add_event_task(id: str, payload: m.EventTaskRequest, request: Request):
    """Create a To do card in the current workspace and link the event to it.

    Args:
        id: The event row. For a series master, ``occurrence`` names the clicked
            instance; only that instance is linked, through its own override.
            Already linked instances return 409.
    """
    workspace_id = board_workspace(request)
    store = get_calendar_store()
    with errors():
        event = store.task_instance(id, payload.occurrence)
        if event.task_id:
            raise TaskLinked(id)
    tasks = get_task_board_store()
    card_id = uuid4().hex
    tasks.create(task_card(event, payload.untitled), workspace_id, card_id=card_id)
    try:
        with errors():
            linked = store.link_task(id, payload.occurrence, card_id, workspace_id)
    except Exception:
        # No orphan card when the event changed meanwhile.
        tasks.update(card_id, UpdateCard(archived=True), workspace_id=workspace_id)
        raise
    return {"task_id": card_id, "task_workspace_id": workspace_id, **linked}


@router.delete("/events/{id}/task", response_model=m.CalendarRevision)
def remove_event_task(id: str, occurrence: str | None = None):
    """Unlink an event from its task card and keep the card.

    Args:
        id: The event row. An instance linked to a card of its own is unlinked
            alone; a card linked to the whole series is unlinked from every
            instance that shares it.
        occurrence: The clicked instance's key when ``id`` is a series master.
    """
    with errors():
        return get_calendar_store().unlink_task(id, occurrence)


@router.post("/undo/{token}", response_model=m.CalendarRevision)
def undo(token: str):
    with errors():
        return get_calendar_store().restore(token)


@router.get("/search", response_model=m.CalendarSearchResponse)
def search(
    q: str = Query(min_length=1, max_length=200), limit: int = Query(default=50, ge=1, le=100)
):
    with errors():
        return get_calendar_store().search(q, limit)


@router.get("/layers", response_model=m.CalendarLayers)
def layers(request: Request, start: str, end: str, tz: str = "UTC"):
    first, last = bounds(start, end, tz)
    workspace_id = board_workspace(request)
    with workspace_context(workspace_id):
        return read_layers(workspace_id, first, last, tz)


@router.delete("/automations/{job_id}", response_model=m.CalendarOk)
def cancel_automation(job_id: str, request: Request):
    from deeptutor.services.cron.service import get_cron_service

    service = get_cron_service()
    job = service.get_job(job_id)
    if (
        not job
        or job.owner.key != owner_key()
        or job.owner.kind != "chat"
        or job.owner.workspace_id != board_workspace(request)
    ):
        raise HTTPException(404, "Automation not found.")
    return {"ok": service.cancel_job(job_id, owner_key=owner_key())}


@router.get("/stream")
async def stream(request: Request):
    store = await asyncio.to_thread(get_calendar_store)

    async def changes():
        revision = -1
        tick = 0
        while not await request.is_disconnected():
            current = await asyncio.to_thread(store.revision)
            if current != revision:
                revision = current
                yield f'id: {revision}\ndata: {{"revision":{revision}}}\n\n'
            elif tick % 30 == 0:
                yield ": heartbeat\n\n"
            tick += 1
            await asyncio.sleep(0.5)

    return StreamingResponse(
        changes(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Content-Encoding": "identity",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/task-blocks", response_model=dict[str, int])
def task_blocks(request: Request):
    return get_calendar_store().task_blocks(board_workspace(request))
