"""The built-in ``cron`` tool: schema contract, owner injection, actions."""

from __future__ import annotations

import time

import pytest

from deeptutor.services.cron.service import CronService
from deeptutor.tools.cron_tool import run_cron_action


@pytest.fixture
def cron_service(tmp_path, monkeypatch):
    import deeptutor.services.cron.service as service_mod
    import deeptutor.tools.cron_tool as tool_mod

    service = CronService(store_path=tmp_path / "jobs.json")
    monkeypatch.setattr(service_mod, "_service", service)
    monkeypatch.setattr(tool_mod, "get_cron_service", lambda: service)
    return service


CHAT_OWNER = {"kind": "chat", "user_id": "local-admin", "session_id": "s1"}
PARTNER_OWNER = {
    "kind": "partner",
    "partner_id": "ada",
    "channel": "telegram",
    "chat_id": "42",
    "session_key": "telegram:42",
    "channel_meta": {"thread_ts": "111.222"},
}


class TestCronTool:
    def test_requires_injected_owner(self, cron_service):
        outcome = run_cron_action({"action": "schedule", "message": "x", "every_seconds": 60})
        assert outcome.ok is False
        assert "not available" in outcome.text

    def test_schedule_every_and_list_and_cancel(self, cron_service):
        outcome = run_cron_action(
            {
                "action": "schedule",
                "message": "summarize my day",
                "name": "daily recap",
                "every_seconds": 3600,
                "_cron_owner": CHAT_OWNER,
            }
        )
        assert outcome.ok, outcome.text
        job_id = outcome.meta["job_id"]

        listed = run_cron_action({"action": "list", "_cron_owner": CHAT_OWNER})
        assert job_id in listed.text and "daily recap" in listed.text

        # Another owner can't see or cancel it.
        other = run_cron_action({"action": "list", "_cron_owner": PARTNER_OWNER})
        assert "No scheduled tasks" in other.text
        steal = run_cron_action(
            {"action": "cancel", "job_id": job_id, "_cron_owner": PARTNER_OWNER}
        )
        assert steal.ok is False

        cancelled = run_cron_action(
            {"action": "cancel", "job_id": job_id, "_cron_owner": CHAT_OWNER}
        )
        assert cancelled.ok, cancelled.text

    def test_nanobot_action_aliases(self, cron_service):
        outcome = run_cron_action(
            {
                "action": "add",
                "message": "summarize my day",
                "every_seconds": 3600,
                "_cron_owner": CHAT_OWNER,
            }
        )
        assert outcome.ok, outcome.text
        job_id = outcome.meta["job_id"]

        cancelled = run_cron_action(
            {"action": "remove", "job_id": job_id, "_cron_owner": CHAT_OWNER}
        )
        assert cancelled.ok, cancelled.text

    def test_schedule_at_parses_iso(self, cron_service):
        from datetime import datetime, timedelta

        at = (datetime.now().astimezone() + timedelta(hours=1)).isoformat()
        outcome = run_cron_action(
            {"action": "schedule", "message": "remind me", "at": at, "_cron_owner": CHAT_OWNER}
        )
        assert outcome.ok, outcome.text
        job = cron_service.get_job(outcome.meta["job_id"])
        assert job is not None and job.schedule.kind == "at"
        assert job.delete_after_run is True

    def test_schedule_requires_exactly_one_kind(self, cron_service):
        outcome = run_cron_action(
            {
                "action": "schedule",
                "message": "x",
                "every_seconds": 60,
                "cron_expr": "0 9 * * *",
                "_cron_owner": CHAT_OWNER,
            }
        )
        assert outcome.ok is False
        assert "exactly one" in outcome.text

    def test_schedule_rejected_inside_cron_context(self, cron_service):
        outcome = run_cron_action(
            {
                "action": "schedule",
                "message": "x",
                "every_seconds": 60,
                "_cron_owner": CHAT_OWNER,
                "_cron_in_context": True,
            }
        )
        assert outcome.ok is False
        assert "inside a running scheduled task" in outcome.text

    def test_schedule_rejects_past_at(self, cron_service):
        outcome = run_cron_action(
            {
                "action": "schedule",
                "message": "x",
                "at": "2020-01-01T00:00:00",
                "_cron_owner": CHAT_OWNER,
            }
        )
        assert outcome.ok is False
        assert "past" in outcome.text

    def test_partner_owner_round_trip(self, cron_service):
        outcome = run_cron_action(
            {
                "action": "schedule",
                "message": "morning briefing",
                "cron_expr": "0 8 * * *",
                "tz": "Asia/Hong_Kong",
                "_cron_owner": PARTNER_OWNER,
            }
        )
        assert outcome.ok, outcome.text
        job = cron_service.get_job(outcome.meta["job_id"])
        assert job.owner.key == "partner:ada"
        assert job.owner.session_key == "telegram:42"
        assert job.owner.channel_meta == {"thread_ts": "111.222"}
        assert job.schedule.tz == "Asia/Hong_Kong"


class TestRegistryIntegration:
    def test_cron_tool_is_builtin_and_automounted(self):
        from deeptutor.agents._shared.tool_composition import AUTO_MOUNTED_TOOLS
        from deeptutor.tools.builtin import BUILTIN_TOOL_NAMES

        assert "cron" in BUILTIN_TOOL_NAMES
        assert "cron" in AUTO_MOUNTED_TOOLS

    def test_schema_has_action_enum(self):
        from deeptutor.tools.builtin import CronTool

        schema = CronTool().get_definition().to_openai_schema()
        action = schema["function"]["parameters"]["properties"]["action"]
        assert set(action["enum"]) == {"schedule", "list", "cancel"}


class TestExecutorRouting:
    @pytest.mark.asyncio
    async def test_partner_job_runs_and_publishes_outbound(self, monkeypatch):
        from deeptutor.services.cron import executor
        from deeptutor.services.cron.service import CronJob, CronOwner, CronSchedule

        processed = []
        published = []

        class FakeBus:
            async def publish_outbound(self, msg):
                published.append(msg)

        class FakeRunner:
            bus = FakeBus()

            async def process_message(self, msg, *, delivery_meta=None):
                processed.append(msg)
                if delivery_meta is not None:
                    delivery_meta["delivered_via"] = "test"
                return "Reminder: stretch"

        class FakeInstance:
            running = True
            runner = FakeRunner()

        class FakeMgr:
            def get_partner(self, partner_id):
                return FakeInstance() if partner_id == "ada" else None

        import deeptutor.services.partners as partners_mod

        monkeypatch.setattr(partners_mod, "get_partner_manager", lambda: FakeMgr())
        monkeypatch.setattr(executor, "_maybe_send_desktop_notification", _noop_notify)

        job = CronJob(
            id="j1",
            name="briefing",
            message="what's new today?",
            schedule=CronSchedule(kind="every", every_seconds=3600),
            owner=CronOwner(
                kind="partner",
                partner_id="ada",
                channel="telegram",
                chat_id="42",
                session_key="telegram:42",
                channel_meta={"thread_ts": "111.222"},
            ),
        )
        status, error = await executor.execute_job(job)
        assert (status, error) == ("ok", None)
        assert len(processed) == 1
        inbound = processed[0]
        assert inbound.channel == "telegram" and inbound.chat_id == "42"
        assert inbound.session_key == "telegram:42"
        assert "what's new today?" in inbound.content
        assert inbound.metadata["_cron_job_id"] == "j1"
        assert inbound.metadata["thread_ts"] == "111.222"

        assert len(published) == 1
        outbound = published[0]
        assert outbound.channel == "telegram" and outbound.chat_id == "42"
        assert outbound.content == "Reminder: stretch"
        assert outbound.metadata["_cron_job_id"] == "j1"
        assert outbound.metadata["thread_ts"] == "111.222"
        assert outbound.metadata["delivered_via"] == "test"

    @pytest.mark.asyncio
    async def test_partner_job_skipped_when_not_running(self, monkeypatch):
        from deeptutor.services.cron import executor
        from deeptutor.services.cron.service import CronJob, CronOwner, CronSchedule

        class FakeMgr:
            def get_partner(self, partner_id):
                return None

        import deeptutor.services.partners as partners_mod

        monkeypatch.setattr(partners_mod, "get_partner_manager", lambda: FakeMgr())
        monkeypatch.setattr(executor, "_maybe_send_desktop_notification", _noop_notify)

        job = CronJob(
            id="j2",
            name="x",
            message="y",
            schedule=CronSchedule(kind="every", every_seconds=3600),
            owner=CronOwner(kind="partner", partner_id="ghost"),
        )
        status, error = await executor.execute_job(job)
        assert status == "skipped"
        assert "not running" in (error or "")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("crash", [False, True])
    async def test_chat_job_without_an_answer_reached_nobody(self, monkeypatch, crash):
        from deeptutor.core.stream import StreamEvent, StreamEventType
        import deeptutor.runtime.turn_engine as engine_mod
        from deeptutor.services.cron import executor
        from deeptutor.services.cron.service import CronJob, CronOwner, CronSchedule
        import deeptutor.services.session as session_mod

        stored = []

        class FakeStore:
            async def get_session(self, _session_id):
                return {"id": "s1"}

            async def get_messages(self, _session_id):
                return []

            async def add_message(self, **message):
                stored.append(message)

        class FakeEngine:
            async def execute(self, _context):
                if crash:
                    raise RuntimeError("model unavailable")
                yield StreamEvent(type=StreamEventType.ERROR, content="model unavailable")

        monkeypatch.setattr(session_mod, "get_sqlite_session_store", lambda: FakeStore())
        monkeypatch.setattr(engine_mod, "get_turn_engine", lambda: FakeEngine())
        job = CronJob(
            id="j3",
            name="Call",
            message="Call the dentist",
            schedule=CronSchedule(kind="at", at_ms=1),
            owner=CronOwner(kind="chat", session_id="s1"),
        )
        status, error = await executor._run_chat_turn(job, "prompt")
        assert status == "undelivered"
        assert "model unavailable" in (error or "")
        assert stored == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("failure", "runs_at_s"),
        [
            ("transport", [0, 60, 360, 1260]),
            # What a tool did is done: a second run would do it again.
            ("tool_call", [0]),
            ("tool_result", [0]),
            # The provider may still be working on it.
            ("paused_event", [0]),
            ("paused_exception", [0]),
        ],
    )
    async def test_a_failed_chat_reminder_is_only_run_again_when_that_is_safe(
        self, tmp_path, monkeypatch, caplog, failure, runs_at_s
    ):
        from deeptutor.core.stream import StreamEvent, StreamEventType
        import deeptutor.runtime.turn_engine as engine_mod
        from deeptutor.services.cron import executor
        from deeptutor.services.cron import service as service_mod
        from deeptutor.services.cron.service import CronOwner, CronSchedule
        from deeptutor.services.llm.exceptions import LLMOperationPaused
        import deeptutor.services.session as session_mod

        due = 1_000_000
        clock = [due - 1_000]
        runs, stored = [], []

        class FakeStore:
            async def get_session(self, _session_id):
                return {"id": "s1"}

            async def get_messages(self, _session_id):
                return []

            async def add_message(self, **message):
                stored.append(message)

        class FakeEngine:
            async def execute(self, _context):
                runs.append((clock[0] - due) // 1000)
                if failure == "paused_exception":
                    raise LLMOperationPaused("model unavailable")
                if failure in ("tool_call", "tool_result"):
                    yield StreamEvent(type=StreamEventType(failure), content="write_file")
                yield StreamEvent(
                    type=StreamEventType.ERROR,
                    content="model unavailable",
                    metadata={"retryable": failure != "paused_event"},
                )

        monkeypatch.setattr(session_mod, "get_sqlite_session_store", lambda: FakeStore())
        monkeypatch.setattr(engine_mod, "get_turn_engine", lambda: FakeEngine())
        monkeypatch.setattr(service_mod, "_now_ms", lambda: clock[0])

        async def on_job(job):
            return await executor._run_chat_turn(job, "prompt")

        service = CronService(store_path=tmp_path / "jobs.sqlite3", on_job=on_job)
        job = service.add_job(
            name="Call",
            message="Call the dentist",
            schedule=CronSchedule(kind="at", at_ms=due),
            owner=CronOwner(kind="chat", session_id="s1"),
        )
        clock[0] = due
        for _ in range(10):
            await service._tick()
            waiting = service.get_job(job.id)
            if waiting is None:
                break
            clock[0] = waiting.state.next_run_at_ms

        assert runs == runs_at_s
        assert service.get_job(job.id) is None
        assert stored == []
        dropped = [r.getMessage() for r in caplog.records if "Dropping one-shot" in r.getMessage()]
        assert len(dropped) == 1 and "model unavailable" in dropped[0]


@pytest.mark.parametrize(
    ("kind", "late_by_s", "late"),
    [("at", 0, False), ("at", 4 * 60, False), ("at", 3 * 3600, True), ("every", 3 * 3600, False)],
)
def test_a_late_one_shot_reminder_says_when_it_was_due(monkeypatch, kind, late_by_s, late):
    from datetime import datetime

    from deeptutor.services.cron import executor
    from deeptutor.services.cron.service import CronJob, CronOwner, CronSchedule

    due = datetime(2026, 3, 1, 9, 30).timestamp()
    monkeypatch.setattr("time.time", lambda: due + late_by_s)
    job = CronJob(
        id="j4",
        name="Call",
        message="Call the dentist",
        schedule=CronSchedule(kind=kind, at_ms=int(due * 1000), every_seconds=60),
        owner=CronOwner(kind="chat", session_id="s1"),
    )
    prompt = executor._reminder_prompt(job)
    assert ("it was due at 2026-03-01 09:30 (UTC" in prompt) is late


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["at", "every", "cron"])
async def test_busy_chat_reminder_keeps_its_occurrence_and_cadence(monkeypatch, tmp_path, kind):
    from unittest.mock import AsyncMock

    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.services.cron import executor
    from deeptutor.services.cron.service import CronOwner, CronSchedule
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    due = 1_020_000
    clock = [due - 60_000]
    monkeypatch.setattr("deeptutor.services.cron.service._now_ms", lambda: clock[0])
    store = SQLiteSessionStore(tmp_path / "chat.sqlite3")
    await store.create_session(session_id="schedule-test")
    root = await store.add_message("schedule-test", "user", "Original question")
    active = await store.begin_turn("schedule-test", "chat")
    notify = AsyncMock()
    attempts = []

    class Engine:
        async def execute(self, context):
            attempts.append(context.conversation_history)
            yield StreamEvent(
                type=StreamEventType.RESULT, source="chat", metadata={"response": "Test notice"}
            )

    monkeypatch.setattr("deeptutor.runtime.turn_engine.get_turn_engine", Engine)
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: store)
    monkeypatch.setattr("deeptutor.services.cron.executor._maybe_send_desktop_notification", notify)
    job_path = tmp_path / "jobs.sqlite3"
    service = CronService(job_path, on_job=executor.execute_job)
    schedule = {
        "at": CronSchedule(kind="at", at_ms=due),
        "every": CronSchedule(kind="every", every_seconds=60),
        "cron": CronSchedule(kind="cron", expr="* * * * *", tz="UTC"),
    }[kind]
    job = service.add_job(
        name="Test",
        message="Fixture only",
        schedule=schedule,
        owner=CronOwner(kind="chat", session_id="schedule-test"),
    )
    clock[0] = due
    await service._tick()
    deferred = service.get_job(job.id)
    assert deferred.state.last_status == "undelivered"
    assert deferred.state.pending_occurrence_at_ms == due
    assert deferred.state.next_run_at_ms == due + 30_000
    await service._tick()
    assert len(attempts) == 1 and notify.await_count == 0

    answer = await store.add_message(
        "schedule-test", "assistant", "Ordinary answer", parent_message_id=root
    )
    assert await store.transition_turn(active["id"], "completed")
    # Simulate a late wake, after the next regular occurrence, with a new scheduler.
    clock[0] = due + 95_000
    service = CronService(job_path, on_job=executor.execute_job)
    monkeypatch.setattr(service, "_loop", _noop_notify)
    await service.start()
    await service.stop()
    await service._tick()
    assert attempts[-1][-1]["content"] == "Ordinary answer"
    rows = await store.get_messages("schedule-test")
    assert rows[-2]["parent_message_id"] == answer
    assert rows[-1]["parent_message_id"] == rows[-2]["id"]
    assert rows[-1]["metadata"]["cron_due_at_ms"] == due
    assert notify.await_count == 1
    # A stale dispatch with the old retry timestamp still has the same identity.
    await service._run_job(deferred)
    assert notify.await_count == 1 and len(attempts) == 2

    if kind == "at":
        assert service.get_job(job.id) is None
    else:
        assert service.get_job(job.id).state.next_run_at_ms == due + 60_000
        await service._tick()
        assert notify.await_count == 2
        rows = await store.get_messages("schedule-test")
        assert rows[-1]["metadata"]["cron_due_at_ms"] == due + 60_000
        assert service.get_job(job.id).state.next_run_at_ms == due + 120_000
    await service._tick()
    assert notify.await_count == (1 if kind == "at" else 2)


async def _noop_notify(*_args, **_kwargs):
    return None
