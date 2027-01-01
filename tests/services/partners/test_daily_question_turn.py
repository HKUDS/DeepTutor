"""每日一题主动回合：选题工具写入 learning_events、去重和埋点。"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
import sqlite3
import time
import uuid

import pytest

from deeptutor.capabilities.partner.daily_question import SelectDailyQuestionTool
from deeptutor.capabilities.partner.scope import ProactiveCheck
from deeptutor.services.companion.contracts import (
    LearningSnapshot,
    Trigger,
    delivery_message_id,
)
from deeptutor.services.companion.module_service import get_scheduler
from deeptutor.services.session import get_sqlite_session_store
from tests.services.partners.conftest import tool_round


def _seed_mistake(**overrides) -> int:
    now = time.time()
    values = {
        "origin_ref": "daily",
        "question_id": overrides.pop("question_id", "q-rank"),
        "question": overrides.pop("question", "把矩阵的非零行数当成秩"),
        "correct_answer": overrides.pop("correct_answer", "2"),
        "section_title": overrides.pop("section_title", "矩阵"),
        "material_title": overrides.pop("material_title", ""),
        "knowledge_point_id": overrides.pop("knowledge_point_id", "kp-rank"),
        "is_correct": 0,
        "resolved": 0,
        "result": "incorrect",
        "created_at": now,
        "updated_at": now,
        **overrides,
    }
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    db_path = get_sqlite_session_store().db_path
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            f"INSERT INTO notebook_entries ({columns}) VALUES ({marks})",
            tuple(values.values()),
        )
        conn.commit()
        return int(cursor.lastrowid)


def _seed_history(owner_id: str, companion_id: str, question_ids: list[str], *, delivered: bool):
    base = 1_000_000
    with get_scheduler().store.tx() as conn:
        for offset, question_id in enumerate(question_ids):
            event_id = f"agreement:seed{uuid.uuid4().hex[:12]}:{base + offset}"
            message_id = delivery_message_id(event_id)
            learning = json.dumps(
                [{"kind": "daily_question", "question_id": question_id}], ensure_ascii=False
            )
            conn.execute(
                "INSERT INTO events (event_id,user_id,companion_id,topic,kind,trigger_type,priority,"
                "prompt,scheduled_at_ms,not_before_ms,created_at_ms,status,learning_events_json,"
                "message_id,delivery_status,finished_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    owner_id,
                    companion_id,
                    "companion:main",
                    "timer",
                    "agreement_due",
                    10,
                    "每日一题",
                    base + offset,
                    base + offset,
                    base + offset,
                    "delivered" if delivered else "turn_done",
                    learning,
                    message_id if delivered else "",
                    "web_only" if delivered else "",
                    base + offset,
                ),
            )
            conn.execute(
                "INSERT INTO outbox (message_id,event_id,user_id,companion_id,web_at_ms,channel,"
                "im_status) VALUES (?,?,?,?,?,?,?)",
                (
                    message_id,
                    event_id,
                    owner_id,
                    companion_id,
                    base + offset if delivered else None,
                    "",
                    "none",
                ),
            )


def _selected_events(partner_id: str) -> list[dict]:
    from deeptutor.partners.config.paths import get_partner_dir

    path = get_partner_dir(partner_id) / "telemetry" / "companion_events.jsonl"
    if not path.exists():
        return []
    return [
        event
        for event in (
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
        if event.get("type") == "companion.daily_question.selected"
    ]


def _trigger(trigger_type: str, prompt: str = "按我的错题出一道线性代数题") -> Trigger:
    now = datetime.now(timezone.utc)
    return Trigger(
        event_id=f"{trigger_type}:test",
        trigger_type=trigger_type,
        companion_id="companion-test",
        user_id="user-test",
        agreement_id=None,
        prompt=prompt,
        scheduled_at=now,
        fired_at=now,
    )


@pytest.mark.asyncio
async def test_daily_question_turn_records_the_selected_mistake(owner, runner, daily, model):
    entry_id = _seed_mistake()
    question = "矩阵的三行分别是 (1,2)、(2,4)、(0,1)，它的秩是多少？你上次把非零行数当成了秩。"
    client = model(
        tool_round("select_daily_question"),
        [{"content": question, "finish_reason": "stop"}],
    )

    result = await runner.run_proactive(daily, is_current=lambda: True)

    assert (result.outcome, result.content) == ("reply", question)
    assert result.learning_events == [
        {
            "kind": "daily_question",
            "question_id": f"notebook:{entry_id}",
            "source": "mistake",
            "topic": "矩阵",
            "knowledge_point_id": "kp-rank",
            "has_standard_answer": True,
            "notebook_entry_id": entry_id,
        }
    ]
    prompt = "\n".join(str(message["content"]) for message in client.calls[0]["messages"])
    assert "select_daily_question" in prompt
    assert "不要追问" in prompt
    tool_reply = str(client.calls[1]["messages"][-1]["content"])
    assert "把矩阵的非零行数当成秩" in tool_reply


@pytest.mark.asyncio
async def test_daily_question_without_data_tells_the_model_not_to_invent(
    owner, runner, daily, model
):
    client = model(
        tool_round("select_daily_question"),
        [
            {
                "content": "我这边还没有你的错题。你想先学一点，还是指定一个主题？",
                "finish_reason": "stop",
            }
        ],
    )

    result = await runner.run_proactive(daily, is_current=lambda: True)

    assert result.outcome == "reply"
    assert result.learning_events[0]["source"] == "none"
    assert result.learning_events[0]["question_id"] == ""
    tool_reply = str(client.calls[1]["messages"][-1]["content"])
    assert "不要编题" in tool_reply


@pytest.mark.asyncio
async def test_a_reminder_agreement_does_not_offer_the_question_tool(
    owner, runner, model, monkeypatch
):
    from deeptutor.services.companion import module_service
    from deeptutor.services.companion.management import AgreementRequest, manage_agreement
    from tests.services.companion.conftest import Clock, local_ms

    clock = Clock(local_ms(2026, 12, 7, 19, 59))
    scheduler = module_service.create_scheduler(now_ms=clock)
    monkeypatch.setattr(module_service, "_scheduler", scheduler)
    item = manage_agreement(
        AgreementRequest(
            action="create",
            content="提醒我复习线性代数",
            frequency="daily",
            timezone="Asia/Shanghai",
            at="20:00",
        )
    )
    clock.advance(minutes=1)
    assert scheduler.timers.fire_due() == 1
    event = scheduler.queue.claim_next(runner.partner_id)
    assert event is not None
    scheduled = datetime.fromtimestamp(event.scheduled_at_ms / 1000, timezone.utc)
    trigger = Trigger(
        event.event_id,
        "agreement_due",
        runner.partner_id,
        owner.id,
        item["agreement_id"],
        event.payload["content"],
        scheduled,
        scheduled,
    )
    client = model([{"content": "该复习线性代数了。", "finish_reason": "stop"}])

    result = await runner.run_proactive(trigger, is_current=lambda: True)

    assert result.outcome == "reply"
    assert result.learning_events == []
    assert {item["function"]["name"] for item in client.calls[0]["tools"]} == {
        "partner_read",
        "partner_search",
    }


@pytest.mark.asyncio
async def test_daily_question_turn_prefers_the_agreement_topic(owner, runner, daily, model):
    _seed_mistake(
        question_id="prob",
        question="从袋中取球的概率是多少？",
        section_title="概率论",
        updated_at=time.time(),
    )
    linear_id = _seed_mistake(
        question_id="linear",
        question="线性代数中，矩阵的秩是多少？",
        section_title="线性代数",
        updated_at=time.time() - 100,
    )
    model(
        tool_round("select_daily_question"),
        [{"content": "线性代数题。", "finish_reason": "stop"}],
    )

    result = await runner.run_proactive(daily, is_current=lambda: True)

    assert result.learning_events[0]["question_id"] == f"notebook:{linear_id}"
    assert result.learning_events[0]["topic"] == "线性代数"


@pytest.mark.asyncio
async def test_daily_question_turn_skips_recent_delivered_questions(owner, runner, daily, model):
    entries = [
        _seed_mistake(
            question_id=f"q{index}",
            question=f"线性代数第{index}题",
            section_title="线性代数",
            updated_at=time.time() - index,
        )
        for index in range(8)
    ]
    _seed_history(
        owner.id,
        runner.partner_id,
        [f"notebook:{entry_id}" for entry_id in entries[:7]],
        delivered=True,
    )
    # 未投递的记录不参与排除。
    _seed_history(
        owner.id,
        runner.partner_id,
        [f"notebook:{entries[7]}"],
        delivered=False,
    )
    model(
        tool_round("select_daily_question"),
        [{"content": "题目。", "finish_reason": "stop"}],
    )

    result = await runner.run_proactive(daily, is_current=lambda: True)

    assert result.learning_events[0]["question_id"] == f"notebook:{entries[7]}"


def test_recent_learning_events_only_returns_delivered_for_the_owner(owner, runner, daily):
    queue = get_scheduler().queue
    ids = [f"notebook:{uuid.uuid4().hex}" for _ in range(3)]
    _seed_history(owner.id, runner.partner_id, ids[:2], delivered=True)
    _seed_history(owner.id, runner.partner_id, ids[2:], delivered=False)

    events = queue.recent_learning_events(owner.id, "daily_question", 7)

    assert [event["question_id"] for event in events] == [ids[1], ids[0]]
    assert queue.recent_learning_events("someone-else", "daily_question", 7) == []


@pytest.mark.asyncio
async def test_selecting_twice_in_one_turn_keeps_one_record(owner, runner, daily, model):
    entry_id = _seed_mistake()
    client = model(
        tool_round("select_daily_question"),
        tool_round("select_daily_question"),
        [{"content": "题目。", "finish_reason": "stop"}],
    )

    result = await runner.run_proactive(daily, is_current=lambda: True)

    assert len(result.learning_events) == 1
    assert result.learning_events[0]["question_id"] == f"notebook:{entry_id}"
    first = str(client.calls[1]["messages"][-1]["content"])
    second = str(client.calls[2]["messages"][-1]["content"])
    assert "把矩阵的非零行数当成秩" in second
    assert second == first
    assert len(_selected_events(runner.partner_id)) == 1


@pytest.mark.asyncio
async def test_daily_question_telemetry_has_only_ids_and_enums(owner, runner, daily, model):
    entry_id = _seed_mistake(
        question="把矩阵的非零行数当成秩",
        correct_answer="答案-42",
    )
    model(
        tool_round("select_daily_question"),
        [{"content": "题目。", "finish_reason": "stop"}],
    )

    result = await runner.run_proactive(daily, is_current=lambda: True)
    assert result.outcome == "reply"
    events = _selected_events(runner.partner_id)
    assert len(events) == 1
    event = events[0]
    assert event["event_id"] == daily.event_id
    assert event["message_id"] == delivery_message_id(daily.event_id)
    assert event["source"] == "mistake"
    assert event["question_id"] == f"notebook:{entry_id}"
    assert event["knowledge_point_id"] == "kp-rank"
    assert "topic" not in event
    line = json.dumps(event, ensure_ascii=False)
    assert "把矩阵的非零行数当成秩" not in line
    assert "答案-42" not in line


@pytest.mark.parametrize("trigger_type", ["follow_up_due", "custom"])
@pytest.mark.asyncio
async def test_non_agreement_trigger_rejects_the_question_tool(trigger_type):
    check = ProactiveCheck(
        _trigger(trigger_type),
        LearningSnapshot("user-test", datetime.now(timezone.utc)),
        is_current=lambda: True,
    )

    result = await SelectDailyQuestionTool().execute(_partner_check=check)

    assert result.success is False
    assert check.learning_events == []


@pytest.mark.asyncio
async def test_custom_trigger_with_question_text_does_not_offer_the_question_tool(
    owner, runner, daily, model
):
    trigger = replace(
        daily,
        event_id="custom:daily",
        trigger_type="custom",
        agreement_id=None,
        prompt="按我的错题出一道线性代数题",
    )
    client = model([{"content": "好的。", "finish_reason": "stop"}])

    result = await runner.run_proactive(trigger, is_current=lambda: True)

    assert result.outcome == "reply"
    assert {item["function"]["name"] for item in client.calls[0]["tools"]} == {
        "partner_read",
        "partner_search",
        "stay_quiet",
    }
    prompt = "\n".join(str(message["content"]) for message in client.calls[0]["messages"])
    assert "先调用 select_daily_question" not in prompt
