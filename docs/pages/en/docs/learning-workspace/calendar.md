---
title: Calendar & Task Board
description: Coordinate account-wide calendar schedules with per-workspace kanban task cards, deadlines, scheduled automations, and due reviews.
quadrant: how-to
---

Open **Schedule** (the fourth fixed place in the Focus sidebar), which groups **Calendar** (`/calendar`) and **Task Board** (`/kanban`) as two top tabs to split time planning cleanly between **when you study** and **what to do next**:

- **Calendar is account-scoped**: Your personal and class calendars stay visible across every workspace, while overlay layers dynamically show the active workspace's task deadlines, due reviews, scheduled chat instructions, and study footprints.
- **Task Board is workspace-scoped**: Each subject workspace keeps its own kanban board (`To do`, `In progress`, `Completed`) for concrete next actions like “Attempt five integration problems” or “Summarize chapter 4.”

![Calendar view with workspace layers](/screenshots/dev/calendar.png)

## 1. Manage study events & workspace layers in Calendar

1. Click any date or time slot in **Calendar** to create an event (title, start/end or all-day, calendar color, location, notes, repeat rules, and reminders).
2. Switch among month, time-grid, and agenda views to plan at different scales.
3. Toggle the four **workspace overlay layers** to inspect or declutter what is due in the active workspace:

| Layer | What it shows |
| --- | --- |
| **Tasks** | Due dates and linked study time blocks from the active workspace's Task Board |
| **Reviews** | Mastery Path waypoints and Question Bank practice items due on that date |
| **Automations** | Scheduled `cron` chat instructions and their expected run times |
| **Footprints** | Completed conversations, practice sessions, and recorded mastery evidence |

In the same chat or note, ask to reschedule specific blocks or cancel individual events in a plan you previously added. Check the old and new times, reminders and removals, then choose **Apply calendar changes**. Unlisted events stay in place. If the calendar changed while the preview was open, request a fresh preview. Edit recurring and all-day events directly in Calendar.

Scheduled instructions only run while DeepTutor is running. A one-time instruction that came due while it was closed runs shortly after the next start. If that is more than five minutes late, the assistant is told to say so and when it was due. If DeepTutor stopped while one was already running, it does not run again by itself: ask in its conversation for the list of scheduled tasks to find it marked `interrupted`.

## 2. Track concrete actions on the Task Board

![Workspace Task Board](/screenshots/dev/task-board.png)

1. Open **Schedule → Task Board** (`/kanban`), enter an action title, and add the card.
2. Open a card to add notes or a due date (overdue unfinished cards are highlighted automatically).
3. Drag cards—or use card action buttons—across **Pending**, **In progress**, and **Completed**.
4. Filter by **Today** or **This week**, and archive finished cards after an exam or milestone (archived cards can be restored anytime).

## 3. Link calendar blocks and task cards

A **deadline** (when work is due) is distinct from a **reserved study block** (when you sit down to do it):

- Open any calendar event and choose **Add to Task Board** to create a linked card in the active workspace (inheriting the event's title, notes, location, and start day as due date).
- For repeating events, adding a single occurrence links only that occurrence unless the entire series was reserved for one task.
- Choosing **Unlink** removes the calendar association without deleting the task card; rescheduling an event preserves its link.

A linked event with a start time also offers **Move to In progress at start**. When it is on and DeepTutor is open at the start time, or later while the event is still running, the card moves from To do to In progress. The browser checks only cards still in To do. With local storage and browser locks available, tabs in the same browser profile share a record of each start. Other devices and profiles act independently. Closing DeepTutor stops these checks. All-day events never move their card: it stays in To do until you start the work. For a series reserved for one task, the option applies to every occurrence of that task, and it turns off when you unlink the event or link it to another card.

See also [Questions & Practice](/docs/learning-workspace/questions/) and [Workspaces](/docs/learning-workspace/workspaces/).
