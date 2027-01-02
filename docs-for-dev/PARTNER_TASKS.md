# Partner scheduled tasks

Use `/api/partners/{partner_id}/scheduled-tasks` with the existing Partner
management permission and the calendar module enabled. Pass the existing web
conversation's `session_key` as a query parameter on every request. The server
derives the owner and delivery channel from the conversation.

| Method | Path relative to the collection | Effect |
| --- | --- | --- |
| GET | Collection | List tasks in this conversation |
| POST | Collection | Create a task and return its ID |
| POST | `/validate` | Validate a new schedule without saving or running it |
| GET | `/{job_id}` | Read a task, or return null if unavailable |
| PUT | `/{job_id}` | Replace the task details and optionally change its enabled state |
| POST | `/{job_id}/trigger` | Bring the next occurrence forward |
| DELETE | `/{job_id}` | Remove the scheduled job from this conversation |

For creation, validation and replacement, send a JSON body like this one.

```json
{
  "name": "Review",
  "message": "Ask one question about today's lesson.",
  "schedule": { "kind": "every", "every_seconds": 3600 },
  "enabled": false
}
```

Omitting `enabled` creates an active task or preserves the current state on
replacement. Set it to `true` to resume a paused task. Triggering a paused task
returns HTTP 409. HTTP 202 means that the scheduler can pick up a due occurrence.
It does not confirm delivery. Repeated requests while that occurrence is due
leave the same due time in place. Triggering a one-shot task consumes its
scheduled occurrence when it runs.

Task board cards are separate. To archive a card in the current workspace,
send `{"archived": true}` to `PATCH /api/task-board/cards/{card_id}`.
