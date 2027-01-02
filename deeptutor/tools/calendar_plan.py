"""Offer a batch of calendar events in the conversation's confirmation card."""

from __future__ import annotations

import asyncio
import sqlite3

from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from deeptutor.services.calendar.models import MAX_REMINDER, CalendarEvent, EventInput
from deeptutor.services.calendar.plan import MAX_BLOCKS, CalendarPlan, PlanBlock
from deeptutor.services.calendar.recurrence import parse_instant, zone
from deeptutor.services.calendar.store import get_calendar_store
from deeptutor.tools.ask_user import AskUserOption, AskUserPayload, AskUserQuestion

_QUESTION_ID = "calendar_plan"


def plan_scope(context) -> str:
    """Threads about the same note can confirm the same plan."""
    note = context.metadata.get("note_document_id")
    if note:
        return f"note:{note}"
    return f"chat:{context.session_id}" if context.session_id else ""


def _preview_row(event: EventInput | CalendarEvent) -> str:
    tz = zone(event.tzid)
    start = parse_instant(event.start).astimezone(tz)
    end = parse_instant(event.end).astimezone(tz)
    precision = "seconds" if start.second or end.second else "minutes"
    end_label = end.isoformat(sep=" ", timespec=precision)
    if start.date() == end.date():
        end_label = end_label.partition(" ")[2]
    if start.utcoffset() == end.utcoffset():
        start = start.replace(tzinfo=None)
    span = f"{start.isoformat(sep=' ', timespec=precision)} – {end_label}"
    return " · ".join(part for part in (span, event.title, event.notes) if part)


class ProposeCalendarPlanTool(BaseTool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="propose_calendar_plan",
            description=(
                "Offer to add a dated study or work plan from this conversation or note to "
                "the learner's DeepTutor calendar. Call this when presenting scheduled time "
                "blocks. Use the plan's time zone; ask if it is unknown. The user can review "
                "the preview. Reuse plan_id and block_id when changing a plan. "
                "Existing blocks are skipped unless update_existing is true. "
                "Only explicitly cancelled IDs in remove_block_ids are removed. "
                "This tool only proposes events; never report them as added before confirmation."
            ),
            parameters=[
                ToolParameter("plan_id", "string", "Stable name for this plan; reuse on retries."),
                ToolParameter("tzid", "string", "The plan's IANA time zone, e.g. Asia/Shanghai."),
                ToolParameter(
                    "blocks",
                    "array",
                    "Each dated block in the plan.",
                    items=PlanBlock.model_json_schema(),
                    min_items=0,
                    max_items=MAX_BLOCKS,
                ),
                ToolParameter(
                    "update_existing",
                    "boolean",
                    "Update the listed blocks. Omitted notes and reminders are preserved.",
                    required=False,
                ),
                ToolParameter(
                    "remove_block_ids",
                    "array",
                    "Explicit cancellations in this plan. Pass blocks=[] for cancellations only.",
                    items={"type": "string"},
                    max_items=MAX_BLOCKS,
                    required=False,
                ),
                ToolParameter(
                    "reminder_minutes",
                    "integer",
                    "Minutes before each event (default 10).",
                    required=False,
                    minimum=0,
                    maximum=MAX_REMINDER,
                ),
            ],
        )

    async def execute(
        self, *, _plan_scope="", _language="en", event_sink=None, **kwargs
    ) -> ToolResult:
        if not _plan_scope:
            return ToolResult(
                content="Open the plan in a conversation or note first.", success=False
            )
        try:
            plan = CalendarPlan.model_validate(kwargs)
            return await asyncio.to_thread(self._preview, plan, _plan_scope, _language)
        except (ValueError, OverflowError, sqlite3.Error) as exc:
            return ToolResult(content=f"Could not preview the calendar plan: {exc}", success=False)

    @staticmethod
    def _preview(plan: CalendarPlan, scope: str, language: str) -> ToolResult:
        if plan.update_existing or plan.remove_block_ids:
            return _preview_changes(plan, scope, language.startswith("zh"))
        events = plan.events(scope)
        missing = get_calendar_store().import_plan_events(events)
        count = len(missing)
        existing = len(events) - count
        if not count:
            return ToolResult(content=f"All {existing} plan blocks are already on the calendar.")
        chinese = language.startswith("zh")
        confirm = "加入日历" if chinese else "Add to calendar"
        prompt = (
            f"将在日历中新建 {count} 个事件，已有 {existing} 个。时区为 {plan.tzid}，"
            f"提前 {plan.reminder_minutes} 分钟提醒。"
            if chinese
            else f"Add {count} new calendar {'event' if count == 1 else 'events'}? "
            f"{existing} already on the calendar. Times are in {plan.tzid}, "
            f"with a reminder {plan.reminder_minutes} minutes before each event."
        )
        return _confirmation(
            prompt,
            confirm,
            chinese,
            [_preview_row(event) for event in missing.values()],
            {
                "scope": scope,
                "events": {
                    key: event.model_dump(exclude_defaults=True) for key, event in missing.items()
                },
            },
        )


def _preview_changes(plan: CalendarPlan, scope: str, chinese: bool) -> ToolResult:
    changes = get_calendar_store().revise_plan(plan, scope)
    if not changes.count:
        return ToolResult(content="No changes to the calendar.")
    add, edit, remove = ("新增", "修改", "删除") if chinese else ("Add", "Change", "Remove")
    confirm = "确认修改日历" if chinese else "Apply calendar changes"
    counts = f"{add} {len(changes.added)} · {edit} {len(changes.updated)} · {remove} {len(changes.removed)}"
    prompt = f"{counts} ({plan.tzid})"

    def describe(event: CalendarEvent | EventInput) -> str:
        minutes = ", ".join(map(str, event.reminders)) or "—"
        unit = "分钟前提醒" if chinese else "min before"
        return f"{_preview_row(event)} · {event.tzid} · {minutes} {unit}"

    rows = [f"{add} · {describe(event)}" for event in changes.added.values()]
    rows.extend(
        f"{edit} · {describe(old)} → {describe(old.model_copy(update=values))}"
        for old, values in changes.updated
    )
    rows.extend(f"{remove} · {describe(old)}" for old in changes.removed)
    return _confirmation(
        prompt,
        confirm,
        chinese,
        rows,
        {"scope": scope, "revision": changes.revision, "plan": plan.model_dump(exclude_unset=True)},
    )


def _confirmation(
    prompt: str, confirm: str, chinese: bool, rows: list[str], request: dict
) -> ToolResult:
    card = AskUserPayload(
        questions=(
            AskUserQuestion(
                id=_QUESTION_ID,
                prompt=prompt,
                options=(
                    AskUserOption(confirm),
                    AskUserOption("取消" if chinese else "Cancel"),
                ),
                allow_free_text=False,
            ),
        )
    ).to_dict()
    card["calendar_preview"] = rows
    return ToolResult(
        content=prompt,
        metadata={"ask_user": card, "calendar_plan": {**request, "confirm": confirm}},
        pause_for_user=card,
    )


def resolve_calendar_plan(scope, metadata, reply_text, answers) -> str:
    """Apply just the displayed changes when the user approves this specific card."""
    request = metadata.get("calendar_plan")
    if not isinstance(request, dict) or not scope or request.get("scope") != scope:
        return "The calendar proposal is unavailable. Request another preview."
    if answers:
        choices = [a["text"] for a in answers if a["questionId"] == _QUESTION_ID]
    else:
        choices = [reply_text.strip()]
    if choices != [request["confirm"]]:
        return "Calendar import cancelled. No events added."
    try:
        if "plan" in request:
            plan = CalendarPlan.model_validate(request["plan"])
            revision = request.get("revision")
            if type(revision) is not int:
                raise ValueError("Request a fresh calendar preview.")
            changes = get_calendar_store().revise_plan(plan, scope, expected_revision=revision)
            return f"Added {len(changes.added)}, changed {len(changes.updated)}, removed {len(changes.removed)} calendar events."
        events = {key: EventInput.model_validate(data) for key, data in request["events"].items()}
        added = get_calendar_store().import_plan_events(events, confirm=True)
    except (ValueError, sqlite3.Error) as exc:
        return f"Could not import the calendar plan: {exc}"
    return f"Added {len(added)} calendar events. {len(events) - len(added)} were already present."
