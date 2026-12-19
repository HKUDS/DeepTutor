from __future__ import annotations

import pytest

from deeptutor.services.companion.agreements import AgreementNotFound
from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec

from .conftest import TZ, Harness, local_ms


def _daily(content: str = "复习线代", at: str = "20:00") -> AgreementSpec:
    return AgreementSpec(
        content=content, schedule=AgreementSchedule(kind="daily", tz=TZ, local_time=at)
    )


def test_create_dedupes_and_resolves_the_companion(harness: Harness) -> None:
    service = harness.scheduler.agreements
    created = service.create("u1", _daily())
    assert created.status == "created"
    assert created.agreement.companion_id == "c1"
    assert created.agreement.next_run_at_ms == local_ms(2026, 12, 7, 20)
    again = service.create("u1", _daily(" 复习 线代。"))
    assert again.status == "exists"
    assert again.agreement.agreement_id == created.agreement.agreement_id
    assert service.create("u1", _daily(at="21:00")).status == "created"


@pytest.mark.parametrize(
    ("user", "spec", "error"),
    [
        ("nobody", _daily(), "user has no companion"),
        ("u1", _daily(content="  "), "content is required"),
        ("u1", _daily(content="x" * 501), "content is too long"),
        (
            "u1",
            AgreementSpec(content="x", schedule=AgreementSchedule(kind="once", tz=TZ, at_ms=1_000)),
            "the time has already passed",
        ),
    ],
)
def test_create_rejects(harness: Harness, user: str, spec: AgreementSpec, error: str) -> None:
    result = harness.scheduler.agreements.create(user, spec)
    assert result.status == "rejected"
    assert result.error == error


def test_manage_lifecycle_is_scoped_to_the_owner(harness: Harness) -> None:
    service = harness.scheduler.agreements
    agreement = service.create("u1", _daily()).agreement
    with pytest.raises(AgreementNotFound):
        service.pause("someone-else", agreement.agreement_id)
    assert service.pause("u1", agreement.agreement_id).status == "paused"
    assert service.resume("u1", agreement.agreement_id).status == "active"
    updated = service.update("u1", agreement.agreement_id, _daily("复习概率", "07:30"))
    assert updated.spec.content == "复习概率"
    assert updated.next_run_at_ms == local_ms(2026, 12, 8, 7, 30)
    assert service.delete("u1", agreement.agreement_id)
    assert service.list_for_user("u1") == []
    assert not service.delete("u1", agreement.agreement_id)


def test_fire_due_enqueues_once_per_firing(harness: Harness) -> None:
    service = harness.scheduler.agreements
    agreement = service.create("u1", _daily()).agreement
    assert service.fire_due() == 0
    harness.clock.now = local_ms(2026, 12, 7, 20)
    assert service.fire_due() == 1
    assert service.fire_due() == 0
    event = harness.scheduler.queue.get(
        f"agreement:{agreement.agreement_id}:{local_ms(2026, 12, 7, 20)}"
    )
    assert event["status"] == "pending"
    assert event["trigger_type"] == "agreement_due"
    assert service.get("u1", agreement.agreement_id).next_run_at_ms == local_ms(2026, 12, 8, 20)


def test_weekly_schedule_preserves_the_entire_task(harness: Harness) -> None:
    service = harness.scheduler.agreements
    spec = AgreementSpec(
        content="总结本周学习进度，结合错题给我两道练习",
        schedule=AgreementSchedule(kind="weekly", tz=TZ, local_time="20:00", weekdays=(6,)),
    )
    agreement = service.create("u1", spec).agreement
    harness.clock.now = agreement.next_run_at_ms
    service.fire_due()
    rows = harness.scheduler.queue.list_for_user("u1")
    assert [(row["trigger_type"], row["prompt"]) for row in rows] == [
        ("agreement_due", spec.content)
    ]


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("legacy_kind", [False, True])
def test_old_pending_agreement_survives_restart_without_reclassification(
    tmp_path, clock, legacy_kind, saved
):
    """从两种历史库启动，确认旧的待办能继续领取，日程和来源回执都保留。"""
    import sqlite3

    from deeptutor.services.companion.companions import CompanionInfo, StaticCompanionDirectory
    from deeptutor.services.companion.mocks import MockCandidate
    from deeptutor.services.companion.runtime import CompanionScheduler
    from deeptutor.services.companion.store import CompanionStore

    path = tmp_path / "legacy.sqlite3"
    spec = _daily("出一道线性代数题，等我作答")
    clock.now = due = local_ms(2026, 12, 7, 20)
    next_due = local_ms(2026, 12, 8, 20)
    event_id = f"agreement:old:{due}"
    # 旧库的定时安排、一次事件和主键按升级前的格式落盘。
    conn = sqlite3.connect(path)
    try:
        conn.executescript("""
            CREATE TABLE agreements (
                agreement_id TEXT PRIMARY KEY, user_id TEXT, companion_id TEXT, content TEXT,
                schedule_json TEXT, status TEXT, source TEXT, origin_ref TEXT, next_run_at_ms INTEGER,
                last_fired_at_ms INTEGER, created_at_ms INTEGER, updated_at_ms INTEGER
            );
            CREATE TABLE events (
                event_id TEXT PRIMARY KEY, user_id TEXT, companion_id TEXT, kind TEXT,
                trigger_type TEXT, priority INTEGER, prompt TEXT, agreement_id TEXT,
                scheduled_at_ms INTEGER, not_before_ms INTEGER, is_late INTEGER DEFAULT 0,
                status TEXT, attempts INTEGER DEFAULT 0, detail TEXT DEFAULT '', turn_content TEXT,
                learning_events_json TEXT DEFAULT '[]', message_id TEXT DEFAULT '',
                delivery_status TEXT DEFAULT '', created_at_ms INTEGER, started_at_ms INTEGER,
                finished_at_ms INTEGER
            );
        """)
        conn.execute(
            "INSERT INTO agreements VALUES ('old','u1','c1',?,?,'active','chat','chat:r1',?,?,?,?)",
            (
                spec.content,
                '{"kind":"daily","tz":"Asia/Shanghai","local_time":"20:00"}',
                next_due,
                due,
                due - 1,
                due,
            ),
        )
        conn.execute(
            "INSERT INTO events(event_id,user_id,companion_id,kind,trigger_type,priority,prompt,"
            "agreement_id,scheduled_at_ms,not_before_ms,status,created_at_ms)"
            " VALUES (?,'u1','c1','agreement',?,10,?,'old',?,?,'pending',?)",
            (event_id, "reminder" if legacy_kind else "agreement_due", spec.content, due, due, due),
        )
        if saved:
            conn.execute("UPDATE events SET status='turn_done',turn_content='先前的消息'")
        if legacy_kind:
            conn.execute("ALTER TABLE agreements ADD COLUMN kind TEXT NOT NULL DEFAULT 'reminder'")
        else:
            conn.execute("ALTER TABLE agreements ADD COLUMN revision INTEGER NOT NULL DEFAULT 7")
            conn.execute(
                "ALTER TABLE events ADD COLUMN agreement_version INTEGER NOT NULL DEFAULT 7"
            )
        conn.commit()
    finally:
        conn.close()

    directory = StaticCompanionDirectory([CompanionInfo("c1", "u1")])
    for _ in range(2):
        restarted = CompanionScheduler(
            CompanionStore(path), directory, candidate=MockCandidate(), now_ms=clock
        )
        item = restarted.agreements.find_by_origin("u1", "chat:r1")
        assert item.agreement_id == "old" and item.next_run_at_ms == next_due
        assert item.revision == (0 if legacy_kind else 7)
        assert item.spec.delivery == "required"
        assert restarted.agreements.create("u1", spec).status == "exists"
        assert restarted.timers.fire_due() == 0
    assert restarted.agreements.create("u1", _daily("检查复习计划")).status == "created"
    claimed = restarted.queue.claim_next("c1")
    if saved:
        from deeptutor.services.companion.contracts import delivery_message_id

        assert claimed.turn_done and claimed.turn_content == "先前的消息"
        [row] = restarted.store.query("SELECT * FROM outbox")
        assert row["message_id"] == delivery_message_id(event_id)
    assert claimed.event_id == event_id and restarted.queue.is_current(claimed)
    assert claimed.trigger_type == "agreement_due" and claimed.payload["content"] == spec.content


def test_downtime_catch_up_policy(harness: Harness) -> None:
    service = harness.scheduler.agreements
    once_recent = service.create(
        "u1",
        AgreementSpec(
            content="交作业",
            schedule=AgreementSchedule(kind="once", tz=TZ, at_ms=local_ms(2026, 12, 7, 11)),
        ),
    ).agreement
    once_old = service.create(
        "u1",
        AgreementSpec(
            content="开会",
            schedule=AgreementSchedule(kind="once", tz=TZ, at_ms=local_ms(2026, 12, 7, 10, 30)),
        ),
    ).agreement
    daily = service.create("u1", _daily("背单词", "11:00")).agreement

    # The server was down from 10:00 to 12:40, then three days pass for the daily one.
    harness.clock.now = local_ms(2026, 12, 7, 12, 40)
    service.fire_due()
    rows = {row["agreement_id"]: row for row in harness.scheduler.queue.list_for_user("u1")}
    assert rows[once_recent.agreement_id]["status"] == "pending"
    assert rows[once_recent.agreement_id]["is_late"] == 1
    assert rows[once_old.agreement_id]["status"] == "skipped"
    assert rows[once_old.agreement_id]["detail"] == "missed"
    assert service.get("u1", once_old.agreement_id).status == "done"

    harness.clock.now = local_ms(2026, 12, 10, 11, 30)
    service.fire_due()
    daily_rows = [
        row
        for row in harness.scheduler.queue.list_for_user("u1")
        if row["agreement_id"] == daily.agreement_id
    ]
    # 12-07 fired on time; only the latest missed firing (12-10) is caught up.
    assert sorted(row["scheduled_at_ms"] for row in daily_rows) == [
        local_ms(2026, 12, 7, 11),
        local_ms(2026, 12, 10, 11),
    ]
    assert service.get("u1", daily.agreement_id).next_run_at_ms == local_ms(2026, 12, 11, 11)


def test_replay_keeps_a_cancelled_agreement_closed_and_other_zones_distinct(
    harness: Harness,
) -> None:
    service = harness.scheduler.agreements
    first = service.create("u1", _daily(), source="chat", origin_ref="chat:linear:turn-1")
    assert first.agreement.origin_ref == "chat:linear:turn-1"
    other_spec = AgreementSpec(
        "复习线代", AgreementSchedule("daily", "America/Chicago", local_time="20:00")
    )
    other = service.create("u1", other_spec)
    assert other.status == "created"
    with pytest.raises(ValueError, match="already exists"):
        service.update("u1", other.agreement.agreement_id, _daily())
    assert service.delete("u1", first.agreement.agreement_id)
    replay = service.create("u1", _daily(), source="chat", origin_ref="chat:linear:turn-1")
    assert replay.status == "exists" and replay.agreement.status == "deleted"
    assert service.list_for_user("u1") == [other.agreement]
