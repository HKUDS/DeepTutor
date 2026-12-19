"""后台任务通过调度器、任务工具所用接口和受控时钟验收。"""

import sqlite3

import pytest

from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY as MAIN


def user(runtime, key="source", uid="u1", pid="c1", topic=MAIN):
    receipt = runtime.queue.enqueue_user(
        user_id=uid,
        companion_id=pid,
        session_key=topic,
        topic=topic,
        channel="web",
        submission_id=key,
        content="整理一份清单",
        payload={"workspace_id": "w"},
    )
    item = runtime.queue.claim_next(event_id=receipt.event_id)
    assert item
    return item


def test_delegate_returns_once_and_only_after_atomic_admission(harness):
    r = harness.scheduler
    source = user(r)
    # 让第二次写入失败，模拟存储拒绝收件。
    with r.store.tx() as db:
        db.execute("""CREATE TRIGGER reject_event BEFORE INSERT ON events
                       BEGIN SELECT RAISE(ABORT, 'disk'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        r.tasks.delegate(source, "call-1", "核对列表")
    assert r.tasks.list(source) == []
    with r.store.tx() as db:
        db.execute("DROP TRIGGER reject_event")
    first = r.tasks.delegate(source, "call-1", "核对列表")
    assert first["status"] == "queued"
    assert r.tasks.delegate(source, "call-1", "核对列表") == first
    assert r.tasks.list(source) == [first]
    with pytest.raises(ValueError):
        r.tasks.delegate(source, "call-1", "不同的委托")
    assert len(r.queue.list_for_user("u1")) == 2
    r.queue.finish(source, "delivered")
    with pytest.raises(PermissionError):
        r.tasks.delegate(source, "late", "迟到的操作")
    start = r.queue.claim_next()
    assert start.trigger_type == "task_start"
    assert start.payload["task_id"] == first["task_id"]
    assert start.topic == MAIN


def test_concurrent_claims_leave_space_for_chat_and_skip_saturated_accounts(harness):
    from concurrent.futures import ThreadPoolExecutor

    from deeptutor.services.companion.companion_inbox import CompanionInbox
    from deeptutor.services.companion.store import CompanionStore

    r = harness.scheduler
    for number in range(4):
        source = user(r, uid=f"u{number}", pid=f"p{number}")
        for j in range(3):
            r.tasks.delegate(source, str(j), f"文件 {j}")
        r.queue.finish(source, "delivered")

    def claim(_):
        inbox = CompanionInbox(CompanionStore(r.store.path), now_ms=harness.clock)
        return inbox.claim_next()

    with ThreadPoolExecutor(8) as pool:
        running = [e for e in pool.map(claim, range(10)) if e]
    assert len(running) == 6
    assert len({e.lane_key for e in running}) == 6
    assert sorted(e.user_id for e in running) == ["u0", "u0", "u1", "u1", "u2", "u2"]
    assert all(e.topic == MAIN and e.lane_key == "task:" + e.payload["task_id"] for e in running)
    assert r.queue.claim_next() is None
    chat = user(r, "new", uid="u0", pid="p0")
    assert chat.lane_key == "channel:" + MAIN
    assert user(r, "next", uid="u1", pid="p1")
    assert r.queue.claim_next() is None
    r.queue.finish(running[0], "completed")
    assert r.queue.claim_next().attempts == 1


def test_updates_order_scope_replay_and_queued_cancel(harness):
    r = harness.scheduler
    source = user(r)
    job = r.tasks.delegate(source, "a", "原要求")
    task = job["task_id"]
    other = user(r, uid="other", pid="p2")
    assert r.tasks.list(other, task) == []
    with pytest.raises(PermissionError):
        r.tasks.update(other, task, "不能写")
    with pytest.raises(PermissionError):
        r.tasks.cancel(other, task)
    assert r.tasks.update(source, task, "第一条")["revision"] == 2
    assert r.tasks.update(source, task, "第一条")["revision"] == 2
    assert r.tasks.update(source, task, "第二条")["revision"] == 3
    assert r.tasks.list(source, task)[0]["applied_revision"] == 0
    assert r.tasks.cancel(source, task)["status"] == "cancelled"
    assert r.tasks.cancel(source, task)["status"] == "cancelled"
    assert not r.queue.claim_next()
    assert not r.store.query("SELECT * FROM events WHERE status='input'")


@pytest.mark.asyncio
async def test_commit_rolls_back_and_late_worker_cannot_publish(harness):
    from deeptutor.services.companion.tasks import TaskResult

    r = harness.scheduler
    source = user(r)
    job = r.tasks.delegate(source, "start", "交付")
    start = r.queue.claim_next()
    assert r.tasks.open(start)
    old = TaskResult(start.event_id, "completed", text="过期")
    with r.store.tx() as db:
        db.execute("""CREATE TRIGGER fail_completion BEFORE INSERT ON events
            WHEN NEW.trigger_type='task_completed' BEGIN SELECT RAISE(ABORT,'fail'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        r._commit(start, old)
    assert r.tasks.list(source, job["task_id"])[0]["status"] == "running"
    assert r.queue.get(start.event_id)["status"] == "running"
    with r.store.tx() as db:
        db.execute("DROP TRIGGER fail_completion")
    r.queue.finish(source, "delivered")
    harness.clock.advance(minutes=2)
    next_worker = r.queue.claim_next()
    assert next_worker.token != start.token
    assert r._commit(start, old).status == "lost_lease"
    assert r.tasks.open(next_worker).brief.get("previous_result") is None
    result = TaskResult(next_worker.event_id, "completed", text="可用成果")
    assert r._commit(next_worker, result).status == "completed"
    assert r._commit(next_worker, result).status == "lost_lease"
    live = user(r, "still-chatting")
    assert r.queue.claim_next() is None
    r.queue.finish(live, "delivered")
    report = r.queue.claim_next()
    assert r.tasks.open(report).brief["result"] == "可用成果"
    assert r.queue.claim_next() is None


@pytest.mark.parametrize("checkpoint,stop", [(True, False), (False, False), (False, True)])
def test_reclaim_after_a_tool_checkpoint_or_uncertain_effect(harness, checkpoint, stop):
    r = harness.scheduler
    source = user(r)
    task = r.tasks.delegate(source, "start", "执行")["task_id"]
    r.tasks.update(source, task, "先做甲")
    r.tasks.update(source, task, "再做乙")
    event = r.queue.claim_next()
    job = r.tasks.open(event)
    assert job.brief["updates"] == ["先做甲", "再做乙"]
    job.tools.add("work")
    assert job.begin_tool("work")
    r.tasks.update(source, task, "再做丙")
    if checkpoint:
        assert [i["content"] for i in job.drain()] == ["再做丙"]
        job.checkpoint([{"tool": "work", "output": "回执"}])
    if stop:
        r.tasks.cancel(source, task)
    r.queue.finish(source, "delivered")
    harness.clock.advance(minutes=2)
    next_event = r.queue.claim_next()
    if stop:
        assert next_event is None
        assert r.tasks.list(user(r, "stop"))[0]["status"] == "cancelled"
    elif checkpoint:
        assert next_event.event_id == event.event_id
        assert r.tasks.open(next_event).brief["steps"][0]["output"] == "回执"
        with pytest.raises(PermissionError):
            job.checkpoint([{"output": "迟到"}])
    else:
        assert next_event and next_event.trigger_type == "task_completed"
        assert r.tasks.open(next_event).brief["result"] == "effects_unknown"
        assert r.tasks.list(user(r, "check", uid="unrelated", pid="p2")) == []
    assert not r.store.query("SELECT 1 FROM events WHERE status='input'")


def test_upgrade_uses_the_real_channel_lane_for_older_messages(harness):
    from deeptutor.services.companion.companion_inbox import CompanionInbox
    from deeptutor.services.companion.store import CompanionStore

    r = harness.scheduler
    first = user(r)
    with r.store.tx() as db:
        db.execute("DROP INDEX events_lane")
        db.execute("ALTER TABLE events DROP COLUMN lane_key")
    queue = CompanionInbox(CompanionStore(r.store.path), now_ms=harness.clock)
    next_msg = queue.enqueue_user(
        user_id="u1",
        companion_id="c1",
        session_key=MAIN,
        topic=MAIN,
        channel="web",
        submission_id="new",
        content="下一句",
        payload={"workspace_id": "w"},
    )
    assert queue.get(first.event_id)["lane_key"] == "channel:" + MAIN
    assert not queue.claim_next(event_id=next_msg.event_id)
    queue.finish(first, "delivered")
    assert queue.claim_next().event_id == next_msg.event_id


@pytest.mark.asyncio
async def test_real_worker_keeps_chat_moving_with_two_tasks_running(harness):
    import asyncio

    r = harness.scheduler
    source = user(r)
    ids = [r.tasks.delegate(source, str(i), f"清单{i}")["task_id"] for i in range(3)]
    r.queue.finish(source, "delivered")
    entered = asyncio.Queue()
    resume = asyncio.Event()

    async def work(job):
        if not job.report:
            await entered.put(job.event.payload["task_id"])
            await resume.wait()
        return "结果"

    r._task_runner = work
    worker = asyncio.create_task(r.run_worker(interval_s=0.05))
    try:
        assert {await asyncio.wait_for(entered.get(), 3) for _ in range(2)} == set(ids[:2])
        chat = user(r, "chat")
        states = {j["task_id"]: j["status"] for j in r.tasks.list(chat)}
        assert [states[i] for i in ids] == ["running", "running", "queued"]
        r.queue.finish(chat, "delivered")
        resume.set()
        assert await asyncio.wait_for(entered.get(), 3) == ids[2]
    finally:
        r.stop()
        resume.set()
        await asyncio.wait_for(worker, 5)
