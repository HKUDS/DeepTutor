"""Account-local calendar persistence. Every mutation is one SQLite transaction."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from itertools import islice
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from .models import (
    CalendarEntry,
    CalendarEvent,
    CreateCalendar,
    EventInput,
    EventPatchRequest,
    Occurrence,
    UpdateCalendar,
)
from .plan import CalendarPlan, PlanChanges
from .recurrence import (
    Timing,
    continuation,
    expand,
    format_instant,
    normalize_rule,
    parse_date,
    parse_instant,
    shift_weekdays,
    truncate_before,
    zone,
)


def now() -> str:
    return format_instant(datetime.now(timezone.utc))


def timing(event: CalendarEvent) -> Timing:
    return Timing.from_api(**event.model_dump(include={"all_day", "start", "end", "tzid", "rrule"}))


TASK_FIELDS = ("task_id", "task_workspace_id", "task_autostart")


class TaskLinked(Exception):
    """The instance already has a task card."""


def own_link(row: CalendarEvent, master: CalendarEvent) -> bool:
    """An override linked to a card of its own rather than the series' card."""
    return bool(row.series_id and row.task_id) and (row.task_id, row.task_workspace_id) != (
        master.task_id,
        master.task_workspace_id,
    )


def without_task(changes: dict) -> dict:
    return {k: v for k, v in changes.items() if k not in TASK_FIELDS}


class CalendarStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL);
                INSERT OR IGNORE INTO state VALUES(1,0);
                CREATE TABLE IF NOT EXISTS calendars(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, calendar_id TEXT NOT NULL REFERENCES calendars(id), series_id TEXT, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_calendar ON events(calendar_id);
                CREATE INDEX IF NOT EXISTS events_series ON events(series_id);
                CREATE TABLE IF NOT EXISTS undo(token TEXT PRIMARY KEY, created_at TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM calendars LIMIT 1").fetchone():
                stamp = now()
                entry = CalendarEntry(
                    id="default",
                    name="",
                    color="#2f6fde",
                    visible=True,
                    position=0,
                    is_default=True,
                    created_at=stamp,
                    updated_at=stamp,
                )
                db.execute("INSERT INTO calendars VALUES(?,?)", (entry.id, entry.model_dump_json()))

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=15)
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _revision(db):
        return db.execute("SELECT revision FROM state WHERE id=1").fetchone()[0]

    @staticmethod
    def _changed(db):
        db.execute("UPDATE state SET revision=revision+1 WHERE id=1")
        return CalendarStore._revision(db)

    def revision(self):
        with self.connect() as db:
            return self._revision(db)

    def calendars(self):
        with self.connect() as db:
            db.execute("BEGIN")
            return {
                "calendars": [
                    CalendarEntry.model_validate_json(r[0])
                    for r in db.execute("SELECT payload FROM calendars")
                ],
                "revision": self._revision(db),
            }

    def export(
        self, calendar_id: str | None = None
    ) -> tuple[list[CalendarEntry], list[CalendarEvent]]:
        """Return calendar rows and events for an iCalendar export.

        Args:
            calendar_id: Restrict the dump to this calendar. Omit to include
                every visible calendar. Unknown ids raise ``KeyError``.

        Returns:
            The selected calendars and their stored events, including series
            overrides. Overlay layers are not persisted here.
        """
        with self.connect() as db:
            db.execute("BEGIN")
            calendars = [
                CalendarEntry.model_validate_json(row[0])
                for row in db.execute("SELECT payload FROM calendars")
            ]
            events = [
                CalendarEvent.model_validate_json(row[0])
                for row in db.execute("SELECT payload FROM events")
            ]
        if calendar_id is not None:
            if not any(entry.id == calendar_id for entry in calendars):
                raise KeyError(calendar_id)
            calendars = [entry for entry in calendars if entry.id == calendar_id]
        else:
            calendars = [entry for entry in calendars if entry.visible]
        wanted = {entry.id for entry in calendars}
        events = [event for event in events if event.calendar_id in wanted]
        calendars.sort(key=lambda entry: (entry.position, entry.id))
        events.sort(key=lambda event: (event.start, event.id))
        return calendars, events

    def create_calendar(self, payload: CreateCalendar):
        stamp = now()
        entry = CalendarEntry(
            **payload.model_dump(),
            id=uuid4().hex,
            visible=True,
            position=0,
            is_default=False,
            created_at=stamp,
            updated_at=stamp,
        )
        with self.connect(write=True) as db:
            entry.position = db.execute("SELECT COUNT(*) FROM calendars").fetchone()[0]
            db.execute("INSERT INTO calendars VALUES(?,?)", (entry.id, entry.model_dump_json()))
            return {"calendar": entry, "revision": self._changed(db)}

    def update_calendar(self, id: str, payload: UpdateCalendar):
        with self.connect(write=True) as db:
            row = db.execute("SELECT payload FROM calendars WHERE id=?", (id,)).fetchone()
            if row is None:
                raise KeyError(id)
            entry = CalendarEntry.model_validate_json(row[0]).model_copy(
                update={**payload.model_dump(exclude_unset=True), "updated_at": now()}
            )
            db.execute("UPDATE calendars SET payload=? WHERE id=?", (entry.model_dump_json(), id))
            return {"calendar": entry, "revision": self._changed(db)}

    def delete_calendar(self, id: str):
        with self.connect(write=True) as db:
            row = db.execute("SELECT payload FROM calendars WHERE id=?", (id,)).fetchone()
            if row is None:
                raise KeyError(id)
            if CalendarEntry.model_validate_json(row[0]).is_default:
                raise ValueError("The default calendar cannot be deleted.")
            db.execute("DELETE FROM events WHERE calendar_id=?", (id,))
            db.execute("DELETE FROM calendars WHERE id=?", (id,))
            return {"revision": self._changed(db)}

    @staticmethod
    def _get(db, id):
        row = db.execute("SELECT payload FROM events WHERE id=?", (id,)).fetchone()
        if row is None:
            raise KeyError(id)
        return CalendarEvent.model_validate_json(row[0])

    @staticmethod
    def _put(db, event):
        db.execute(
            "INSERT INTO events VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET calendar_id=excluded.calendar_id,series_id=excluded.series_id,payload=excluded.payload",
            (event.id, event.calendar_id, event.series_id, event.model_dump_json()),
        )

    @staticmethod
    def _validated(db, data):
        payload = EventInput.model_validate(data)
        payload.calendar_id = payload.calendar_id or "default"
        if not db.execute("SELECT 1 FROM calendars WHERE id=?", (payload.calendar_id,)).fetchone():
            raise ValueError("Calendar not found.")
        if payload.rrule:
            payload.rrule = normalize_rule(
                payload.rrule,
                Timing.from_api(
                    **payload.model_dump(include={"all_day", "start", "end", "tzid", "rrule"})
                ),
            )
        return payload.model_dump()

    def _new(self, db, data, **extra):
        event = CalendarEvent(
            **self._validated(db, data),
            id=uuid4().hex,
            exdates=[],
            series_id=None,
            recurrence_id=None,
            created_at=now(),
            updated_at=now(),
        )
        event = event.model_copy(update=extra)
        self._put(db, event)
        return event

    def create(self, payload: EventInput):
        with self.connect(write=True) as db:
            event = self._new(db, payload.model_dump())
            return {"event": event, "revision": self._changed(db)}

    def import_plan_events(
        self, events: dict[str, EventInput], *, confirm: bool = False
    ) -> dict[str, EventInput]:
        """Preview or atomically create only the missing plan blocks."""
        with self.connect(write=confirm) as db:
            existing = {
                row[0]
                for row in db.execute(
                    "SELECT id FROM events WHERE id IN (SELECT value FROM json_each(?))",
                    (json.dumps(list(events)),),
                )
            }
            missing = {key: event for key, event in events.items() if key not in existing}
            if confirm and missing:
                for key, event in missing.items():
                    self._new(db, event.model_dump(), id=key, source="dito")
                self._changed(db)
            return missing

    def revise_plan(
        self, plan: CalendarPlan, scope: str, *, expected_revision: int | None = None
    ) -> PlanChanges:
        """Preview or commit an explicit revision. Omitting a block never deletes it."""
        events = plan.events(scope)
        remove = [plan.event_id(scope, key) for key in plan.remove_block_ids]
        with self.connect(write=expected_revision is not None) as db:
            if expected_revision is None:
                db.execute("BEGIN")
            revision = self._revision(db)
            if expected_revision is not None and revision != expected_revision:
                raise ValueError("Calendar changed. Request a fresh preview.")
            existing = {
                key: CalendarEvent.model_validate_json(payload)
                for key, payload in db.execute(
                    "SELECT id,payload FROM events WHERE id IN (SELECT value FROM json_each(?))",
                    (json.dumps([*events, *remove]),),
                )
            }
            added = {key: event for key, event in events.items() if key not in existing}
            removed = [existing[key] for key in remove if key in existing]
            updated = []
            if plan.update_existing:
                for block in plan.blocks:
                    key = plan.event_id(scope, block.block_id)
                    event = events[key]
                    old = existing.get(key)
                    if old is None:
                        continue
                    fields = {"title", "start", "end", "tzid"}
                    if "notes" in block.model_fields_set:
                        fields.add("notes")
                    if "reminder_minutes" in plan.model_fields_set:
                        fields.add("reminders")
                    values = event.model_dump(include=fields)
                    if values != old.model_dump(include=fields):
                        updated.append((old, values))
            for old in [*removed, *(row for row, _ in updated)]:
                if old.source != "dito" or old.rrule or old.series_id or old.all_day:
                    raise ValueError("This event must be edited directly in Calendar.")
            changes = PlanChanges(revision, added, updated, removed)
            if expected_revision is not None and changes.count:
                for key, event in added.items():
                    self._new(db, event.model_dump(), id=key, source="dito")
                for old, values in updated:
                    self._patch(db, old, values)
                db.executemany("DELETE FROM events WHERE id=?", [(row.id,) for row in removed])
                self._changed(db)
            return changes

    @staticmethod
    def _fields(event):
        return event.model_dump(include=set(EventInput.model_fields))

    def _patch(self, db, event, changes):
        updated = event.model_copy(
            update={**self._validated(db, {**self._fields(event), **changes}), "updated_at": now()}
        )
        self._put(db, updated)
        return updated

    def update(self, id: str, request: EventPatchRequest):
        with self.connect(write=True) as db:
            event = self._get(db, id)
            master = self._get(db, event.series_id) if event.series_id else event
            changes = request.changes.model_dump(exclude_unset=True)
            if "task_id" in changes:
                # The opt-in belongs to the card it was turned on for.
                changes["task_autostart"] = False
            key = request.occurrence or event.recurrence_id
            scope = request.scope
            rule = timing(master)
            if not master.rrule:
                self._patch(db, event, changes)
            else:
                if not key and scope != "all":
                    raise ValueError("An occurrence is required.")
                if key and not rule.is_instance(key):
                    raise ValueError("Occurrence does not belong to this series.")
                if scope == "following" and key == rule.first_key():
                    scope = "all"
                if scope == "this":
                    instance = rule.instance(rule.at_key(key), zone(master.tzid))
                    override = db.execute(
                        "SELECT id FROM events WHERE series_id=? AND json_extract(payload,'$.recurrence_id')=?",
                        (master.id, key),
                    ).fetchone()
                    if override:
                        self._patch(db, self._get(db, override[0]), {**changes, "rrule": None})
                    else:
                        self._new(
                            db,
                            {
                                **self._fields(master),
                                "start": instance.start,
                                "end": instance.end,
                                **changes,
                                "rrule": None,
                            },
                            series_id=master.id,
                            recurrence_id=key,
                        )
                elif scope == "following":
                    instance = rule.instance(rule.at_key(key), zone(master.tzid))
                    if (
                        "start" in changes
                        and "rrule" not in changes
                        and changes.get("all_day", master.all_day) == master.all_day
                    ):
                        origin = (
                            parse_date(instance.start)
                            if master.all_day
                            else parse_instant(instance.start).astimezone(zone(master.tzid)).date()
                        )
                        target = (
                            parse_date(changes["start"])
                            if master.all_day
                            else parse_instant(changes["start"])
                            .astimezone(zone(master.tzid))
                            .date()
                        )
                        changes["rrule"] = shift_weekdays(
                            continuation(rule, key), (target - origin).days
                        )
                    new = self._new(
                        db,
                        {
                            **self._fields(master),
                            "start": instance.start,
                            "end": instance.end,
                            "rrule": continuation(rule, key),
                            **changes,
                        },
                    )
                    # Existing exceptions stay attached to their original instances when
                    # only descriptive fields change. A reschedule intentionally resets them.
                    reset = any(k in changes for k in ("start", "all_day", "tzid", "rrule"))
                    later = [
                        r
                        for r in self._series(db, master.id)
                        if r.series_id and r.recurrence_id >= key
                    ]
                    # The absolute end belongs to the split occurrence alone.
                    fields = {k: v for k, v in changes.items() if k != "end"}
                    for row in later:
                        if reset:
                            db.execute("DELETE FROM events WHERE id=?", (row.id,))
                        else:
                            self._patch(
                                db,
                                row.model_copy(
                                    update={"series_id": new.id, "calendar_id": new.calendar_id}
                                ),
                                without_task(fields) if own_link(row, master) else fields,
                            )
                    new.exdates = [] if reset else [x for x in master.exdates if x >= key]
                    self._put(db, new)
                    if reset:
                        self._relink(db, rule, new, [r for r in later if own_link(r, master)], key)
                    master.exdates = [x for x in master.exdates if x < key]
                    self._patch(db, master, {"rrule": truncate_before(rule, key)})
                else:
                    # Dragging an occurrence shifts the series in its own wall clock.
                    if key and ("start" in changes or "end" in changes):
                        instance = rule.instance(rule.at_key(key), zone(master.tzid))
                        changes.setdefault("start", instance.start)
                        changes.setdefault("end", instance.end)
                    if (
                        key
                        and "start" in changes
                        and changes.get("all_day", master.all_day) == master.all_day
                    ):
                        if master.all_day:
                            delta = parse_date(changes["start"]) - parse_date(key)
                            day_delta = delta.days
                            duration = parse_date(changes.get("end", master.end)) - parse_date(
                                changes["start"]
                            )
                            start = parse_date(master.start) + delta
                            changes.update(
                                start=start.isoformat(), end=(start + duration).isoformat()
                            )
                        else:
                            tz = zone(master.tzid)
                            target = parse_instant(changes["start"]).astimezone(tz)
                            origin = parse_instant(key).astimezone(tz)
                            delta = target.replace(tzinfo=None) - origin.replace(tzinfo=None)
                            # timedelta.days floors negative sub-day shifts to -1.
                            day_delta = (target.date() - origin.date()).days
                            duration = parse_instant(
                                changes.get("end", master.end)
                            ) - parse_instant(changes["start"])
                            start = parse_instant(master.start).astimezone(tz) + delta
                            changes.update(
                                start=format_instant(start),
                                end=format_instant(start.astimezone(timezone.utc) + duration),
                            )
                        if "rrule" not in changes:
                            changes["rrule"] = shift_weekdays(master.rrule, day_delta)
                    reset = any(k in changes for k in ("start", "all_day", "tzid", "rrule"))
                    linked = [r for r in self._series(db, master.id) if own_link(r, master)]
                    if reset:
                        db.execute("DELETE FROM events WHERE series_id=?", (master.id,))
                        master.exdates = []
                    updated = self._patch(db, master, changes)
                    if reset:
                        self._relink(db, rule, updated, linked)
                    else:
                        # A series-wide link change leaves occurrences' own cards alone.
                        kept = {r.id for r in linked}
                        for row in self._series(db, master.id):
                            if row.series_id:
                                self._patch(
                                    db, row, without_task(changes) if row.id in kept else changes
                                )
            return {"revision": self._changed(db)}

    @staticmethod
    def _series(db, id):
        return [
            CalendarEvent.model_validate_json(r[0])
            for r in db.execute("SELECT payload FROM events WHERE id=? OR series_id=?", (id, id))
        ]

    def _relink(self, db, old, master, rows, base=None):
        """A reschedule resets overrides but not their own task cards: the old
        series' n-th instance (counted from ``base``) passes its link to the n-th
        instance of ``master``."""
        if not master.rrule:
            return
        new = timing(master)
        offset = old.count_before(base) if base else 0
        for row in rows:
            index = old.count_before(row.recurrence_id) - offset
            start = next(islice(new.starts(), index, None), None)
            if start is None:
                continue
            instance = new.instance(start, zone(master.tzid))
            link = {k: getattr(row, k) for k in TASK_FIELDS}
            self._new(
                db,
                {
                    **self._fields(master),
                    "start": instance.start,
                    "end": instance.end,
                    "rrule": None,
                    **link,
                },
                series_id=master.id,
                recurrence_id=instance.key,
            )

    def _task_target(self, db, id, key):
        """The stored row holding one instance's task link, or, for a series
        instance without an override yet, its unsaved override and the master."""
        event = self._get(db, id)
        if event.series_id or not event.rrule:
            return event, None
        rule = timing(event)
        if not key or not rule.is_instance(key) or key in event.exdates:
            raise ValueError("A valid occurrence is required.")
        override = db.execute(
            "SELECT id FROM events WHERE series_id=? AND json_extract(payload,'$.recurrence_id')=?",
            (event.id, key),
        ).fetchone()
        if override:
            return self._get(db, override[0]), None
        instance = rule.instance(rule.at_key(key), zone(event.tzid))
        unsaved = event.model_copy(
            update={
                "start": instance.start,
                "end": instance.end,
                "rrule": None,
                "series_id": event.id,
                "recurrence_id": key,
            }
        )
        return unsaved, event

    def _link_rows(self, db, row, master):
        """The stored rows sharing one instance's card: the instance alone when
        the card is its own, otherwise every row of the series with that card."""
        master = master or (self._get(db, row.series_id) if row.series_id else None)
        if master is None or own_link(row, master):
            return [row]
        link = (master.task_id, master.task_workspace_id)
        return [
            item
            for item in self._series(db, master.id)
            if (item.task_id, item.task_workspace_id) == link
        ]

    def task_instance(self, id: str, occurrence: str | None = None) -> CalendarEvent:
        """One instance's fields as shown, including its times and task link."""
        with self.connect() as db:
            db.execute("BEGIN")
            return self._task_target(db, id, occurrence)[0]

    def link_task(self, id: str, occurrence: str | None, task_id: str, workspace_id: str):
        """Link only this instance to a card; a series instance gets its own override."""
        link = {"task_id": task_id, "task_workspace_id": workspace_id}
        with self.connect(write=True) as db:
            row, master = self._task_target(db, id, occurrence)
            if row.task_id:
                raise TaskLinked(id)
            if master is None:
                self._patch(db, row, link)
            else:
                self._new(
                    db,
                    {**self._fields(row), **link},
                    series_id=master.id,
                    recurrence_id=row.recurrence_id,
                )
            return {"revision": self._changed(db)}

    def unlink_task(self, id: str, occurrence: str | None = None):
        """Unlink an instance's own card, or the whole series when the card is
        the series'. Cards are never touched."""
        clear = {"task_id": None, "task_workspace_id": None, "task_autostart": False}
        with self.connect(write=True) as db:
            row, master = self._task_target(db, id, occurrence)
            if not row.task_id:
                return {"revision": self._revision(db)}
            for item in self._link_rows(db, row, master):
                self._patch(db, item, clear)
            return {"revision": self._changed(db)}

    def set_task_autostart(self, id: str, occurrence: str | None, enabled: bool):
        """Turn "move to In progress at start" on or off for the instance's card,
        on the same rows an unlink would clear."""
        with self.connect(write=True) as db:
            row, master = self._task_target(db, id, occurrence)
            if not row.task_id:
                raise ValueError("Link this event to a task first.")
            if enabled and row.all_day:
                raise ValueError("All-day events stay in To do until you start them.")
            for item in self._link_rows(db, row, master):
                self._patch(db, item, {"task_autostart": enabled})
            return {"revision": self._changed(db)}

    def delete(self, id: str, scope="all", occurrence=None):
        with self.connect(write=True) as db:
            event = self._get(db, id)
            master = self._get(db, event.series_id) if event.series_id else event
            key = occurrence or event.recurrence_id
            before = self._series(db, master.id)
            rule = timing(master)
            if master.rrule and scope != "all":
                if not key or not rule.is_instance(key):
                    raise ValueError("A valid occurrence is required.")
                if scope == "following" and key == rule.first_key():
                    scope = "all"
            if not master.rrule or scope == "all":
                db.execute("DELETE FROM events WHERE id=? OR series_id=?", (master.id, master.id))
            elif scope == "this":
                master.exdates = sorted(set([*master.exdates, key]))
                self._put(db, master)
                for row in before:
                    if row.series_id and row.recurrence_id == key:
                        db.execute("DELETE FROM events WHERE id=?", (row.id,))
            else:
                self._patch(db, master, {"rrule": truncate_before(rule, key)})
                for row in before:
                    if row.series_id and row.recurrence_id >= key:
                        db.execute("DELETE FROM events WHERE id=?", (row.id,))
            token = uuid4().hex
            after = self._series(db, master.id)

            def dump(rows):
                return json.dumps([r.model_dump() for r in rows], sort_keys=True)

            db.execute(
                "DELETE FROM undo WHERE created_at<?",
                (format_instant(datetime.now(timezone.utc) - timedelta(minutes=15)),),
            )
            db.execute(
                "INSERT INTO undo VALUES(?,?,?,?)", (token, now(), dump(before), dump(after))
            )
            return {"revision": self._changed(db), "undo_token": token}

    def restore(self, token):
        with self.connect(write=True) as db:
            row = db.execute(
                "SELECT before_json,after_json,created_at FROM undo WHERE token=?", (token,)
            ).fetchone()
            if not row or parse_instant(row[2]) < datetime.now(timezone.utc) - timedelta(
                minutes=15
            ):
                raise KeyError(token)
            before, after = json.loads(row[0]), json.loads(row[1])
            master_id = next(r["id"] for r in before if not r["series_id"])
            current = [r.model_dump() for r in self._series(db, master_id)]
            if sorted(current, key=lambda r: r["id"]) != sorted(after, key=lambda r: r["id"]):
                raise ValueError(
                    "This series changed since deletion; undo would overwrite newer edits."
                )
            if not all(
                db.execute("SELECT 1 FROM calendars WHERE id=?", (r["calendar_id"],)).fetchone()
                for r in before
            ):
                raise ValueError("The calendar has been deleted.")
            db.execute("DELETE FROM events WHERE id=? OR series_id=?", (master_id, master_id))
            for data in before:
                self._put(db, CalendarEvent.model_validate(data))
            db.execute("DELETE FROM undo WHERE token=?", (token,))
            return {"revision": self._changed(db)}

    def occurrences(self, start, end, tzid):
        with self.connect() as db:
            db.execute("BEGIN")
            rows = [
                CalendarEvent.model_validate_json(r[0])
                for r in db.execute("SELECT payload FROM events")
            ]
            revision = self._revision(db)
        masters = {row.id: row for row in rows if not row.series_id}
        excluded = {id: set(row.exdates) for id, row in masters.items()}
        for row in rows:
            if row.series_id in excluded:
                excluded[row.series_id].add(row.recurrence_id)
        result = []
        for row in rows:
            master = masters.get(row.series_id) if row.series_id else row
            if master is None or (row.series_id and row.recurrence_id in master.exdates):
                continue
            for item in expand(
                timing(row), start, end, zone(tzid), exclude=excluded.get(row.id, set())
            ):
                result.append(
                    Occurrence(
                        **{
                            **self._fields(row),
                            "rrule": master.rrule,
                            "start": item.start,
                            "end": item.end,
                        },
                        id=f"{row.id}:{row.recurrence_id or item.key}",
                        event_id=row.id,
                        series_id=master.id if master.rrule else None,
                        occurrence=row.recurrence_id or item.key,
                        recurring=bool(master.rrule),
                        source=row.source,
                        reminder_times=[
                            format_instant(
                                (
                                    datetime.combine(parse_date(item.start), time(), zone(row.tzid))
                                    if row.all_day
                                    else parse_instant(item.start)
                                )
                                - timedelta(minutes=minutes)
                            )
                            for minutes in row.reminders
                        ],
                    )
                )
        result.sort(key=lambda r: (r.start, r.id))
        return {"occurrences": result, "revision": revision}

    def task_blocks(self, workspace_id):
        with self.connect() as db:
            rows = [
                CalendarEvent.model_validate_json(r[0])
                for r in db.execute("SELECT payload FROM events")
            ]
        masters = {row.id: row for row in rows if not row.series_id}
        counts = {}
        for event in rows:
            # A series is one block; an occurrence counts only with a card of its own.
            if event.series_id and not (
                event.series_id in masters and own_link(event, masters[event.series_id])
            ):
                continue
            if event.task_id and event.task_workspace_id == workspace_id:
                counts[event.task_id] = counts.get(event.task_id, 0) + 1
        return counts

    def search(self, query, limit=50):
        with self.connect() as db:
            rows = [
                CalendarEvent.model_validate_json(r[0])
                for r in db.execute("SELECT payload FROM events")
            ]
        excluded = {row.id: set(row.exdates) for row in rows if not row.series_id}
        for row in rows:
            if row.series_id in excluded:
                excluded[row.series_id].add(row.recurrence_id)
        hits = []
        moment = datetime.now(timezone.utc)
        for event in rows:
            if (
                query.casefold()
                not in "\n".join((event.title, event.notes, event.location)).casefold()
            ):
                continue
            future = expand(
                timing(event),
                moment,
                moment + timedelta(days=3660),
                zone(event.tzid),
                exclude=excluded.get(event.id, set()),
                limit=1,
            )
            hits.append(
                {
                    **event.model_dump(),
                    "next_start": future[0].start
                    if future
                    else (None if event.rrule else event.start),
                }
            )

        def order(hit):
            value = hit["next_start"] or hit["start"]
            timestamp = (
                datetime.combine(parse_date(value), time(), zone(hit["tzid"])).timestamp()
                if hit["all_day"]
                else parse_instant(value).timestamp()
            )
            return (0, timestamp) if timestamp >= moment.timestamp() else (1, -timestamp)

        return {"events": sorted(hits, key=order)[:limit]}


def get_calendar_store():
    from deeptutor.multi_user.paths import get_account_path_service

    return CalendarStore(
        get_account_path_service().get_runtime_state_dir() / "calendar" / "calendar.sqlite"
    )
