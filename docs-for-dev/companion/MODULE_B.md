# 学伴 Module B — agreements and scheduling

Module B decides **when** the companion speaks. It owns agreements (F3 create,
F4 fulfil, F7 manage), the event queue, the gate and the single-flight drain.
Code: `deeptutor/services/companion/`. The interface decisions are in
《接口对齐决议 v0.2》 (D1–D9).

## Chain

```
agreement due / legacy cron firing
  → event (SQLite, idempotent event_id)
  → gate: inactive → paused → quiet hours (defer) → daily cap (read-only)
  → A.run_turn(companion_id, Trigger)        # TurnResult stored by event_id
  → C.deliver(..., message_id="cmp-" + event_id)
```

- One turn at a time per companion; companions run in parallel.
- Missed firings within 2 h are sent late (`Trigger.is_late`); periodic
  agreements only catch up their latest firing.
- A delivery outage retries 3 times (1 min, 5 min) and keeps the turn, so the
  LLM is not called again. `rate_limited` from C ends as `skipped/skip_cap`.
- A restart resumes `running` events; no firing is lost or sent twice.
- The loop runs only on the background leader (`partners.json` services).

## For module A

Register the brain once at startup:

```python
from deeptutor.services.companion.providers import register_brain
register_brain(MyBrain())  # implements contracts.CompanionBrain.run_turn
```

Until then `TemplateBrain` sends a plain template text. Read
`get_learning_snapshot(user_id)` from `deeptutor.services.companion`
(`LearningSnapshot.to_prompt()` gives a prompt-ready block). Agreements created
in chat go through `get_scheduler().agreements.create(user_id, spec, "chat")`;
`exists` means the same content at the same time is already there.

## For module C

B calls `deliver_proactive_message(..., actor=user_id, already_persisted=False)`
in `services/partners/companion_delivery.py`. Please add
`get_proactive_count_today(companion_id, *, user_id, timezone_name) -> int`
so B can skip the LLM call when the cap is already used up; until then B
relies on the `rate_limited` result.

## Legacy cron

- Cron jobs with `owner.kind == "companion"` are not run by the cron executor:
  each firing becomes a B event (`cron:{job_id}:{run_ms}`).
- `python -m deeptutor.services.companion.cron_bridge` lists chat/partner cron
  reminders of users who have a companion; `--apply` turns fixed daily/weekly
  times and one-shots into agreements (`source="migrated"`) and cancels the
  job. Other schedules are reported for manual review. Safe to re-run.

## API (`/api/companion`, scoped to the signed-in user)

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `` | companion, settings, active agreements |
| GET/POST | `/agreements` | list (`include_done`) / create (`status` created or exists) |
| PATCH/DELETE | `/agreements/{id}` | edit content/kind/schedule, `status` active/paused / delete |
| GET/PUT | `/settings` | pause all, quiet hours (`HH:MM`), timezone |
| GET | `/events` | recent firings with skip/fail reason |

## Tests

`python -m pytest tests/services/companion` (runs against mocks;
`test_with_module_c.py` also runs against C's real module when it is present).
