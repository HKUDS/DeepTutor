"""手动运行 pytest -s tests/services/companion/benchmark_delivery.py，比较等量错峰与同时到达的请求。

使用测试账户、真实 SQLite、Worker、频道历史和 Outbox。模型耗时固定，飞书在 SDK 边界返回测试回执。
"""

import asyncio
import json
import math
from pathlib import Path
import statistics
import time

import pytest

from deeptutor.services.companion import module_service
from deeptutor.services.companion.channels import Channels
from deeptutor.services.companion.contracts import (
    AgreementSchedule,
    AgreementSpec,
    PartnerCandidate,
)
from deeptutor.services.companion.scheduler import Outcome
from deeptutor.services.partners.interaction import session_sessions_dir
from tests.services.partners.conftest import owner as owner
from tests.services.partners.conftest import partners_root as partners_root

from .test_with_module_c import bind_feishu
from .test_with_module_c import companion as companion


def _summary(values):
    values = sorted(values)
    return dict(
        median=statistics.median(values),
        p95=values[math.ceil(0.95 * len(values)) - 1],
        max=values[-1],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("simultaneous", [False, True], ids=["staggered", "simultaneous"])
async def test_delivery_baseline(companion, monkeypatch, simultaneous):
    pid, uid = companion.pid, companion.owner.id
    config = companion.manager.load_config(pid)
    config.disturbance_cap = 50
    companion.manager.save_config(pid, config, auto_start=False)
    start = time.monotonic_ns()
    replies = {}
    returned = {}

    def now():
        return companion.clock() + (time.monotonic_ns() - start) // 1_000_000

    class Receipts:
        def pop(self, _):
            key = f"om_{len(replies)}"
            replies[key] = now()
            return key

    async def generate(trigger, is_current):
        await asyncio.sleep(0.04)
        returned[trigger.event_id] = now()
        return PartnerCandidate("reply", trigger.prompt)

    async def work(job):
        await asyncio.sleep(0.04)
        return "交付结果" if job.report else "任务结果"

    async def delegate(event):
        runtime.tasks.delegate(event, "delegate", "整理材料")
        return Outcome(event.event_id, "completed")

    runtime = module_service.create_scheduler(now_ms=now, candidate=generate, task_runner=work)
    monkeypatch.setattr(module_service, "_scheduler", runtime)
    # Run delegated tasks in the same daytime window as the scheduled exercises.
    runtime.queue.patch_settings(pid, timezone="Asia/Shanghai")
    bind_feishu(companion, monkeypatch, Receipts())
    channels = Channels(runtime.store, uid, pid)
    topics = [channels.create(f"频道 {i}") for i in range(4)]
    sessions = session_sessions_dir(pid, companion.owner)
    database = runtime.store.path
    wal = Path(str(database) + "-wal")

    def sizes():
        try:
            wal_bytes = wal.stat().st_size
        except FileNotFoundError:
            wal_bytes = 0
        return [
            database.stat().st_size,
            wal_bytes,
            sum(f.stat().st_size for f in sessions.glob("*.jsonl")),
        ]

    initial = sizes()
    samples = [initial]
    # 六轮各有一条委托和四项到期事件。错峰时每隔 150 ms 来一项。
    rounds = [now() + 1000 * n for n in range(1, 7)]
    for n, at in enumerate(rounds):
        for index, topic in enumerate(topics, 1):
            due = at if simultaneous else at + 150 * index
            spec = AgreementSpec(f"练习 {n}", AgreementSchedule("once", "Asia/Shanghai", at_ms=due))
            created = runtime.agreements.create(uid, spec, companion_id=pid, topic=topic)
            assert created.status == "created"

    async def wait_until(at):
        while (ms := at - now()) > 0:
            samples.append(sizes())
            await asyncio.sleep(min(ms / 1000, 0.02))

    worker = asyncio.create_task(runtime.run_forever(interval_s=0.02))
    try:
        for n, at in enumerate(rounds):
            await wait_until(at)
            source = runtime.queue.enqueue_user(
                user_id=uid,
                companion_id=pid,
                topic=topics[0],
                channel="web",
                session_key=topics[0],
                submission_id=str(n),
                content="整理材料",
                payload={"workspace_id": config.workspace_id},
                reserved=True,
            )
            async with asyncio.timeout(5):
                while not (event := runtime.queue.claim_next(event_id=source.event_id)):
                    await asyncio.sleep(0.01)
            assert (await runtime.execute(event, delegate)).status == "completed"
        await wait_until(rounds[-1] + 1000)
        async with asyncio.timeout(10):
            while len(replies) < 30:
                samples.append(sizes())
                await asyncio.sleep(0.02)
    finally:
        runtime.stop()
        await worker

    rows = runtime.store.query(
        """SELECT e.*,o.web_at_ms,p.im_receipt,o.im_attempts FROM events e
        LEFT JOIN outbox o USING(event_id)
        LEFT JOIN outbox_parts p ON p.message_id=o.message_id"""
    )
    assert len(rows) == 42 and all(r["status"] in ("completed", "delivered") for r in rows)
    events = [r for r in rows if r["trigger_type"] == "agreement_due"]
    assert len(events) == len(returned) == 24
    published = [r for r in rows if r["web_at_ms"]]
    assert sum(r["im_attempts"] or 0 for r in rows) == len(published) == len(replies) == 30
    assert {r["im_receipt"] for r in published} == set(replies)
    samples.append(sizes())
    print(
        json.dumps(
            dict(
                simultaneous=simultaneous,
                retries=sum(r["attempts"] - 1 for r in rows),
                scan_ms=_summary(r["created_at_ms"] - r["scheduled_at_ms"] for r in events),
                queue_ms=_summary(
                    r["started_at_ms"] - max(r["created_at_ms"], r["not_before_ms"]) for r in events
                ),
                turn_ms=_summary(returned[r["event_id"]] - r["started_at_ms"] for r in events),
                publish_ms=_summary(r["web_at_ms"] - returned[r["event_id"]] for r in events),
                web_ms=_summary(r["web_at_ms"] - r["scheduled_at_ms"] for r in events),
                notice_ms=_summary(replies[r["im_receipt"]] - r["web_at_ms"] for r in events),
                initial_bytes=initial,
                peak_bytes=list(map(max, zip(*samples))),
                final_bytes=samples[-1],
            )
        )
    )
