"""Dated plan blocks and their stable, source-scoped calendar identities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from typing import Annotated
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

from .models import MAX_REMINDER, CalendarEvent, EventInput, EventNotes, EventTitle, TimeZoneId
from .recurrence import format_instant, from_wall, zone

PlanKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
MAX_BLOCKS = 512


def _instant(value: str, tzid: str) -> str:
    if "T" not in value:
        raise ValueError("A plan block needs a full date and time.")
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is not None:
        return format_instant(moment)
    instant = from_wall(value, tzid)
    if instant.astimezone(zone(tzid)).replace(tzinfo=None) != moment:
        raise ValueError(f"{value} does not exist in {tzid}.")
    if from_wall(value, tzid, fold=1) != instant:
        raise ValueError(f"{value} occurs twice in {tzid}. Include its UTC offset.")
    return format_instant(instant)


class PlanBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    block_id: PlanKey = Field(description="Stable ID within this plan; reuse it across proposals.")
    title: EventTitle = Field(min_length=1)
    start: str = Field(max_length=40, description="ISO date and time in tzid, or with an offset.")
    end: str = Field(max_length=40, description="Exclusive end, in the same format as start.")
    notes: EventNotes = Field(default="", description="Deliverable or completion criteria.")


class CalendarPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: PlanKey
    tzid: TimeZoneId
    blocks: list[PlanBlock] = Field(max_length=MAX_BLOCKS)
    update_existing: StrictBool = False
    remove_block_ids: list[PlanKey] = Field(default_factory=list, max_length=MAX_BLOCKS)
    reminder_minutes: int = Field(default=10, ge=0, le=MAX_REMINDER)

    @model_validator(mode="after")
    def unique_blocks(self) -> CalendarPlan:
        if not 1 <= len(self.blocks) + len(self.remove_block_ids) <= MAX_BLOCKS:
            raise ValueError(f"A plan needs between 1 and {MAX_BLOCKS} changes.")
        keys = [b.block_id for b in self.blocks] + self.remove_block_ids
        if len(set(keys)) != len(keys):
            raise ValueError("Each block in a plan needs a unique block_id.")
        return self

    def event_id(self, scope: str, block_id: str) -> str:
        identity = json.dumps(["deeptutor.calendar.plan", scope, self.plan_id, block_id])
        return uuid5(NAMESPACE_URL, identity).hex

    def events(self, scope: str) -> dict[str, EventInput]:
        events = {}
        for block in self.blocks:
            events[self.event_id(scope, block.block_id)] = EventInput(
                title=block.title,
                notes=block.notes,
                start=_instant(block.start, self.tzid),
                end=_instant(block.end, self.tzid),
                tzid=self.tzid,
                reminders=[self.reminder_minutes],
            )
        return events


@dataclass(frozen=True)
class PlanChanges:
    revision: int
    added: dict[str, EventInput]
    updated: list[tuple[CalendarEvent, dict]]
    removed: list[CalendarEvent]

    @property
    def count(self) -> int:
        return len(self.added) + len(self.updated) + len(self.removed)
