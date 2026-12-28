---
title: Calendar
description: Plan account-wide events alongside workspace tasks, due reviews, scheduled instructions and learning activity.
quadrant: how-to
---

Open **Home → Calendar** (`/calendar`) to see dates and study time together. **Calendars and events belong to the account**, even though their entry is under Home. Workspace layers add the selected workspace's tasks, due reviews, scheduled instructions and activity footprints. Switching workspaces changes those layers while keeping your personal events.

![Calendar](/screenshots/dev/calendar.png)

## Add a study event

1. Open a date or time in the calendar and create an event.
2. Enter a title, start and end, and choose whether it is an all-day event.
3. Choose its calendar and optional location, notes, repeat rule and reminder times.
4. Save it, then reopen it to inspect or adjust details. For a repeating event, choose whether a change affects this occurrence, following occurrences or the series where supported.

Use separate calendars and colors to distinguish classes, personal commitments and study blocks. Month, time-grid and agenda views help you work at different scales. A reminder setting records the desired reminder time; delivery depends on the available notification/runtime setup.

## Read the workspace layers

| Layer | Meaning |
| --- | --- |
| Tasks | Due dates from the workspace's Task Board, with linked time blocks where present |
| Reviews | Mastery and Practice reviews due on a date |
| Automations | Scheduled chat instructions and their expected run times |
| Footprints | Past conversations, practice reviews and mastery evidence |

Toggle layers to reduce visual clutter. A scheduled instruction is different from an event: it asks the assistant to run later in its conversation. A due review still needs you to open the relevant learning activity and complete it.

## Turn an event into a task

Open an event and choose **Add to Task Board** to create a To do card in the current workspace. The card takes the event's title and notes (plus its location), and its due date is the event's start day, so you can also add an event you missed. The event then shows the card it belongs to. **Unlink** removes the link but keeps the card; moving or rescheduling the event keeps the link.

For a repeating event, only the occurrence you opened gets a card; the other occurrences stay unlinked until you add them, and edits to all events in the series keep each occurrence's card. If the whole series was reserved as time for one task, the event shows that task instead, and **Unlink** detaches the whole series from it.

## Import or subscribe to external calendars

Choose **Import or subscribe** in the Calendars sidebar to bring external schedules into DeepTutor:

- **Subscribe via URL** connects an external `.ics` or `webcal://` feed (such as Google Calendar's secret iCal address, Apple Calendar, or Outlook) as a read-only calendar. Use **Sync now** in the calendar's menu to refresh on demand, or **Duplicate** on an event to copy it into an editable calendar.
- **Import .ics** uploads an `.ics` file into an existing editable calendar or a new one. Re-importing updates matching events by `UID` instead of creating duplicates.

## Plan one week

Keep your classes in an account calendar. In the `Probability` workspace, add a task due Friday and reserve a study event on Wednesday. Review the due-learning layer before choosing that slot. When you switch to another workspace, Wednesday's event remains visible while the task and study layers change to that project's context.

See [Task Board](/docs/learning-workspace/task-board/), [Practice](/docs/learning-workspace/questions/) and [Workspaces](/docs/learning-workspace/workspaces/).
