"""每日一题的用户作答：对题、批改、写回、去重和埋点。"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid

import pytest

from deeptutor.capabilities.partner.daily_answer import (
    DailyAnswerLedger,
    answer_daily_question,
)
from deeptutor.learning.mastery import compute_mastery
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.services.companion.contracts import delivery_message_id
from deeptutor.services.companion.module_service import get_scheduler
from deeptutor.services.learning_journal import get_learning_journal_store
from deeptutor.services.session import get_sqlite_session_store
from tests.services.partners.conftest import tool_round


@pytest.fixture(autouse=True)
def isolated_answer_scheduler(owner):
    from deeptutor.services.companion.module_service import reset_scheduler

    reset_scheduler()
    yield
    reset_scheduler()


def _seed_entry(
    *,
    question: str = "矩阵的秩是多少？",
    correct_answer: str = "A",
    question_type: str = "multiple_choice",
    options: dict[str, str] | None = None,
    explanation: str = "按定义逐行化简。",
    knowledge_point_id: str = "kp-rank",
    mastery_path_id: str = "",
    question_id: str | None = None,
    section_title: str = "线性代数",
    is_correct: int = 0,
    result: str = "incorrect",
) -> int:
    now = time.time()
    values = {
        "origin_ref": "daily",
        "question_id": question_id or f"q-{uuid.uuid4().hex[:8]}",
        "question": question,
        "question_type": question_type,
        "options_json": json.dumps(
            options if options is not None else {"A": "选项一", "B": "选项二"},
            ensure_ascii=False,
        ),
        "correct_answer": correct_answer,
        "explanation": explanation,
        "section_title": section_title,
        "material_title": "",
        "mastery_path_id": mastery_path_id,
        "knowledge_point_id": knowledge_point_id,
        "is_correct": is_correct,
        "resolved": 0,
        "result": result,
        "created_at": now,
        "updated_at": now,
    }
    db_path = get_sqlite_session_store().db_path
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            f"INSERT INTO notebook_entries ({', '.join(values)})"
            f" VALUES ({', '.join('?' for _ in values)})",
            tuple(values.values()),
        )
        conn.commit()
        return int(cursor.lastrowid)


def _seed_mastery_path(
    *,
    path_id: str = "path-daily",
    knowledge_point_id: str = "kp-rank",
    module_id: str = "module-rank",
    initial_mastery: float = 0.0,
) -> str:
    store = LearningStore()
    progress = LearningProgress(book_id=path_id)
    progress.modules = [
        LearningModule(
            id=module_id,
            name="线性代数",
            order=0,
            knowledge_points=[
                KnowledgePoint(
                    id=knowledge_point_id,
                    name="矩阵的秩",
                    type=KnowledgeType.MEMORY,
                    module_id=module_id,
                )
            ],
        )
    ]
    progress.current_module_id = module_id
    progress.knowledge_types[knowledge_point_id] = KnowledgeType.MEMORY
    progress.mastery_levels[knowledge_point_id] = initial_mastery
    store.save(progress)
    return path_id


def _load_mastery(path_id: str) -> LearningProgress:
    progress = LearningStore().load(path_id)
    assert progress is not None
    return progress


def _question_event(entry_id: int, *, has_answer: bool = True, source: str = "mistake") -> dict:
    return {
        "kind": "daily_question",
        "question_id": f"notebook:{entry_id}",
        "source": source,
        "topic": "线性代数",
        "knowledge_point_id": "kp-rank",
        "has_standard_answer": has_answer,
        "notebook_entry_id": entry_id,
    }


def _journal_event(record_id: str) -> dict:
    return {
        "kind": "daily_question",
        "question_id": f"journal:{record_id}",
        "source": "recent",
        "topic": "向量空间",
        "knowledge_point_id": "",
        "has_standard_answer": False,
    }


def _seed_question(
    owner,
    companion_id: str,
    question_event: dict,
    *,
    owner_id: str | None = None,
    companion: str | None = None,
    delivered: bool = True,
    web_at_ms: bool = True,
    topic: str = "companion:main",
) -> str:
    event_id = f"agreement:seed{uuid.uuid4().hex[:12]}:{int(time.time() * 1000)}"
    message_id = delivery_message_id(event_id)
    now = int(time.time() * 1000)
    user_id = owner_id or owner.id
    partner_id = companion or companion_id
    with get_scheduler().store.tx() as conn:
        conn.execute(
            "INSERT INTO events (event_id,user_id,companion_id,topic,session_key,kind,"
            "trigger_type,priority,prompt,scheduled_at_ms,not_before_ms,created_at_ms,"
            "status,learning_events_json,message_id,delivery_status,finished_at_ms)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                event_id,
                user_id,
                partner_id,
                topic,
                "",
                "timer",
                "agreement_due",
                10,
                "每日一题",
                now,
                now,
                now,
                "delivered" if delivered else "turn_done",
                json.dumps([question_event], ensure_ascii=False),
                message_id if delivered else "",
                "web_only" if delivered else "",
                now,
            ),
        )
        conn.execute(
            "INSERT INTO outbox (message_id,event_id,user_id,companion_id,web_at_ms,channel,"
            "im_status) VALUES (?,?,?,?,?,?,?)",
            (
                message_id,
                event_id,
                user_id,
                partner_id,
                now if delivered and web_at_ms else None,
                "",
                "none",
            ),
        )
    return message_id


def _user_message(
    owner,
    text: str,
    key: str,
    *,
    quoted: str = "",
    session_key_override: str | None = None,
) -> InboundMessage:
    metadata = {"client_submission_id": key}
    if quoted:
        metadata["_quoted_message_id"] = quoted
    return InboundMessage(
        "web",
        "web",
        "main",
        text,
        actor=owner,
        metadata=metadata,
        session_key_override=session_key_override,
    )


def _user_event_id(owner, prompt: str) -> str:
    rows = get_scheduler().queue.list_for_user(owner.id)
    matches = [row for row in rows if row["kind"] == "user_message" and row["prompt"] == prompt]
    assert matches, "user message event was not recorded"
    return str(matches[0]["event_id"])


def _review_rows() -> list[sqlite3.Row]:
    with sqlite3.connect(get_sqlite_session_store().db_path) as conn:
        conn.row_factory = sqlite3.Row
        return list(conn.execute("SELECT * FROM practice_review_events ORDER BY rowid"))


def _review_state(entry_id: int) -> sqlite3.Row | None:
    with sqlite3.connect(get_sqlite_session_store().db_path) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT * FROM practice_review_state WHERE entry_id=?", (entry_id,)
        ).fetchone()


def _answered_events(partner_id: str) -> list[dict]:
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
        if event.get("type") == "companion.daily_question.answered"
    ]


def _ledger_rows(partner_id: str) -> list[sqlite3.Row]:
    ledger = DailyAnswerLedger(partner_id)
    with sqlite3.connect(ledger.path) as conn:
        conn.row_factory = sqlite3.Row
        return list(conn.execute("SELECT * FROM daily_answers ORDER BY rowid"))


def _tool_reply(client, index: int = 1) -> str:
    return str(client.calls[index]["messages"][-1]["content"])


@pytest.mark.asyncio
async def test_quoted_question_answer_grades_the_quoted_one(owner, runner, model):
    quoted_entry = _seed_entry(correct_answer="A")
    other_entry = _seed_entry(
        question="特征值怎么求？",
        correct_answer="B",
        section_title="特征值",
    )
    quoted_mid = _seed_question(
        owner, runner.partner_id, _question_event(quoted_entry), web_at_ms=True
    )
    _seed_question(owner, runner.partner_id, _question_event(other_entry))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了，矩阵的秩按定义数非零行。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "我的答案是 A", "quoted", quoted=quoted_mid))

    answer_id = _user_event_id(owner, "我的答案是 A")
    rows = _review_rows()
    assert len(rows) == 1
    assert rows[0]["request_id"] == answer_id
    assert rows[0]["entry_id"] == quoted_entry
    assert rows[0]["rating"] == "good"
    events = _answered_events(runner.partner_id)
    assert len(events) == 1
    assert events[0]["answer_id"] == answer_id
    assert events[0]["message_id"] == quoted_mid
    assert events[0]["question_id"] == f"notebook:{quoted_entry}"
    assert events[0]["result"] == "correct"
    assert "correct" in _tool_reply(client)
    assert "answer_daily_question" in {
        item["function"]["name"] for item in client.calls[0]["tools"]
    }
    prompt = "\n".join(str(message["content"]) for message in client.calls[0]["messages"])
    assert "批改后要讲解" in prompt


@pytest.mark.asyncio
async def test_answer_without_quote_grades_latest_unanswered_question(owner, runner, model):
    older_entry = _seed_entry(correct_answer="B")
    newer_entry = _seed_entry(question="特征值怎么求？", correct_answer="A")
    _seed_question(owner, runner.partner_id, _question_event(older_entry))
    newer_mid = _seed_question(owner, runner.partner_id, _question_event(newer_entry))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "pending"))

    answer_id = _user_event_id(owner, "答案是 A")
    rows = _review_rows()
    assert len(rows) == 1 and rows[0]["request_id"] == answer_id
    assert rows[0]["entry_id"] == newer_entry
    events = _answered_events(runner.partner_id)
    assert len(events) == 1
    assert events[0]["message_id"] == newer_mid
    assert events[0]["result"] == "correct"
    assert "correct" in _tool_reply(client)


@pytest.mark.asyncio
async def test_chit_chat_is_not_graded(owner, runner, model):
    entry_id = _seed_entry()
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "谢谢"})),
        [{"content": "不客气。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "谢谢，辛苦了", "chat"))

    assert _review_rows() == []
    assert _answered_events(runner.partner_id) == []
    assert _ledger_rows(runner.partner_id) == []
    assert "这不是对每日一题的作答" in _tool_reply(client)


@pytest.mark.asyncio
async def test_follow_up_question_is_not_graded(owner, runner, model):
    entry_id = _seed_entry()
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "为什么"})),
        [{"content": "因为秩等于非零行数。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "为什么矩阵的秩等于非零行数？", "why"))

    assert _review_rows() == []
    assert _answered_events(runner.partner_id) == []
    assert _ledger_rows(runner.partner_id) == []
    assert "这不是对每日一题的作答" in _tool_reply(client)


@pytest.mark.asyncio
@pytest.mark.parametrize("quoted", [False, True])
async def test_undelivered_question_is_not_graded(owner, runner, model, quoted):
    entry_id = _seed_entry()
    message_id = _seed_question(
        owner, runner.partner_id, _question_event(entry_id), delivered=False
    )
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "好的。", "finish_reason": "stop"}],
    )

    await runner.process_message(
        _user_message(
            owner, "答案是 A", f"undelivered-{quoted}", quoted=message_id if quoted else ""
        )
    )

    assert _review_rows() == []
    assert _answered_events(runner.partner_id) == []
    assert _ledger_rows(runner.partner_id) == []
    assert "未确认" in _tool_reply(client)


@pytest.mark.asyncio
async def test_delivered_status_without_web_timestamp_still_counts(owner, runner, model):
    entry_id = _seed_entry(correct_answer="A")
    message_id = _seed_question(
        owner, runner.partner_id, _question_event(entry_id), delivered=True, web_at_ms=False
    )
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "status-delivered"))

    rows = _review_rows()
    assert len(rows) == 1 and rows[0]["entry_id"] == entry_id
    events = _answered_events(runner.partner_id)
    assert len(events) == 1 and events[0]["message_id"] == message_id


@pytest.mark.asyncio
async def test_missing_standard_answer_is_ungraded(owner, runner, model):
    entry_id = _seed_entry(
        correct_answer="",
        question_type="short_answer",
        is_correct=1,
        result="correct",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id, has_answer=False))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "我讲讲思路。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "no-key"))

    assert _review_rows() == []
    assert _review_state(entry_id) is None
    rows = _ledger_rows(runner.partner_id)
    assert len(rows) == 1 and rows[0]["result"] == "ungraded"
    events = _answered_events(runner.partner_id)
    assert len(events) == 1 and events[0]["result"] == "ungraded"
    assert "不记分" in _tool_reply(client)


@pytest.mark.asyncio
async def test_journal_question_is_ungraded_without_writeback(owner, runner, model):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    before = _load_mastery(path_id)
    saved = get_learning_journal_store().add_record(title="向量空间", insight="基的定义还不熟")
    assert saved.accepted and saved.record_id
    message_id = _seed_question(owner, runner.partner_id, _journal_event(saved.record_id))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "先学基的定义"})),
        [{"content": "我讲讲。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "先学基的定义", "journal", quoted=message_id))

    assert _review_rows() == []
    assert _load_mastery(path_id) == before
    rows = _ledger_rows(runner.partner_id)
    assert len(rows) == 1 and rows[0]["result"] == "ungraded"
    assert rows[0]["question_id"] == f"journal:{saved.record_id}"
    events = _answered_events(runner.partner_id)
    assert len(events) == 1 and events[0]["result"] == "ungraded"
    assert "没有标准答案" in _tool_reply(client)


@pytest.mark.asyncio
async def test_same_answer_event_is_only_recorded_once(owner, runner, model):
    entry_id = _seed_entry(correct_answer="A")
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "replay"))
    answer_id = _user_event_id(owner, "答案是 A")
    assert len(_review_rows()) == 1
    assert len(_answered_events(runner.partner_id)) == 1

    # 同一进程重放同一条用户消息：调度器直接复用最终回答，不会再调用模型。
    calls = client.call_count
    await runner.process_message(_user_message(owner, "答案是 A", "replay"))
    assert client.call_count == calls
    assert len(_review_rows()) == 1
    assert len(_answered_events(runner.partner_id)) == 1

    # 模拟重启后同一个 event_id 再次进入作答：从持久 ledger 返回首次结果，不再写。
    outcome = await answer_daily_question(
        owner_id=owner.id,
        partner_id=runner.partner_id,
        session_key="companion:main",
        answer_id=answer_id,
        user_message="答案是 A",
        answer="A",
    )
    assert (outcome.status, outcome.result) == ("answered", "correct")
    assert len(_review_rows()) == 1
    assert len(_answered_events(runner.partner_id)) == 1


@pytest.mark.asyncio
async def test_other_users_message_id_cannot_be_graded(owner, runner, model):
    other_entry = _seed_entry()
    other_mid = _seed_question(
        owner,
        runner.partner_id,
        _question_event(other_entry),
        owner_id="other-user",
        companion="other-companion",
    )
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "好的。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "other-quote", quoted=other_mid))

    assert _review_rows() == []
    assert _answered_events(runner.partner_id) == []
    assert _ledger_rows(runner.partner_id) == []
    assert "未确认" in _tool_reply(client)


@pytest.mark.asyncio
@pytest.mark.parametrize("quoted", [False, True])
async def test_question_from_another_session_is_not_used(owner, runner, model, quoted):
    entry_id = _seed_entry()
    message_id = _seed_question(
        owner, runner.partner_id, _question_event(entry_id), topic="companion:other"
    )
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "好的。", "finish_reason": "stop"}],
    )

    await runner.process_message(
        _user_message(
            owner,
            "答案是 A",
            f"other-session-{quoted}",
            quoted=message_id if quoted else "",
            session_key_override="web:other",
        )
    )

    assert _review_rows() == []
    assert _answered_events(runner.partner_id) == []
    assert _ledger_rows(runner.partner_id) == []
    assert "未确认" in _tool_reply(client)


@pytest.mark.asyncio
async def test_pending_question_skips_answered_delivery(owner, runner, model):
    older_entry = _seed_entry(correct_answer="B")
    newer_entry = _seed_entry(question="特征值怎么求？", correct_answer="A")
    _seed_question(owner, runner.partner_id, _question_event(older_entry))
    _seed_question(owner, runner.partner_id, _question_event(newer_entry))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )
    await runner.process_message(_user_message(owner, "答案是 A", "first"))

    model(
        tool_round("answer_daily_question", json.dumps({"answer": "B"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )
    await runner.process_message(_user_message(owner, "答案是 B", "second"))

    rows = _review_rows()
    assert {row["entry_id"] for row in rows} == {newer_entry, older_entry}


@pytest.mark.asyncio
async def test_proactive_daily_question_turn_does_not_offer_answer_tool(
    owner, runner, daily, model
):
    client = model([{"content": "今天的题。", "finish_reason": "stop"}])

    await runner.run_proactive(daily, is_current=lambda: True)

    names = {item["function"]["name"] for item in client.calls[0]["tools"]}
    assert "answer_daily_question" not in names
    prompt = "\n".join(str(message["content"]) for message in client.calls[0]["messages"])
    assert "answer_daily_question" not in prompt


@pytest.mark.asyncio
async def test_answered_telemetry_has_only_ids_and_result(owner, runner, model):
    entry_id = _seed_entry(
        question="矩阵的秩是多少？",
        correct_answer="A",
        explanation="这是解析-秘密",
    )
    message_id = _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "我的答案是 A", "telemetry"))

    events = _answered_events(runner.partner_id)
    assert len(events) == 1
    event = events[0]
    assert set(event) - {"type", "partner_id", "timestamp"} == {
        "answer_id",
        "message_id",
        "question_id",
        "source",
        "knowledge_point_id",
        "result",
    }
    assert event["message_id"] == message_id
    line = json.dumps(event, ensure_ascii=False)
    assert "矩阵的秩是多少" not in line
    assert "这是解析-秘密" not in line
    assert "我的答案是 A" not in line
    rows = get_scheduler().queue.list_for_user(owner.id)
    user_event = next(
        row for row in rows if row["kind"] == "user_message" and row["prompt"] == "我的答案是 A"
    )
    assert user_event["learning_events_json"] == "[]"


@pytest.mark.asyncio
async def test_mastery_writeback_on_correct_answer(owner, runner, model):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id=path_id,
        knowledge_point_id="kp-rank",
        question_id="q-mastery-correct",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "mastery-correct"))

    rows = _review_rows()
    assert len(rows) == 1 and rows[0]["rating"] == "good"
    after = _load_mastery(path_id)
    assert len(after.quiz_attempts) == 1
    attempt = after.quiz_attempts[0]
    assert attempt.question_id == "q-mastery-correct"
    assert attempt.knowledge_point_id == "kp-rank"
    assert attempt.module_id == "module-rank"
    assert attempt.user_answer == "A"
    assert attempt.is_correct is True
    assert after.mastery_levels["kp-rank"] == pytest.approx(compute_mastery([True]))


@pytest.mark.asyncio
async def test_mastery_writeback_on_incorrect_answer(owner, runner, model):
    path_id = _seed_mastery_path(initial_mastery=0.5)
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id=path_id,
        knowledge_point_id="kp-rank",
        question_id="q-mastery-incorrect",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "B"})),
        [{"content": "再想想。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 B", "mastery-incorrect"))

    rows = _review_rows()
    assert len(rows) == 1 and rows[0]["rating"] == "again"
    after = _load_mastery(path_id)
    assert len(after.quiz_attempts) == 1
    attempt = after.quiz_attempts[0]
    assert attempt.question_id == "q-mastery-incorrect"
    assert attempt.is_correct is False
    assert after.mastery_levels["kp-rank"] == pytest.approx(compute_mastery([False]))
    assert after.mastery_levels["kp-rank"] < 0.5


@pytest.mark.asyncio
async def test_same_event_replay_does_not_change_mastery(owner, runner, model):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id=path_id,
        knowledge_point_id="kp-rank",
        question_id="q-mastery-replay",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "mastery-replay"))
    answer_id = _user_event_id(owner, "答案是 A")
    after_first = _load_mastery(path_id)
    assert len(after_first.quiz_attempts) == 1
    assert len(_review_rows()) == 1

    outcome = await answer_daily_question(
        owner_id=owner.id,
        partner_id=runner.partner_id,
        session_key="companion:main",
        answer_id=answer_id,
        user_message="答案是 A",
        answer="A",
    )

    assert (outcome.status, outcome.result) == ("answered", "correct")
    assert _load_mastery(path_id) == after_first
    assert len(_review_rows()) == 1
    assert len(_answered_events(runner.partner_id)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mastery_path_id", "knowledge_point_id"),
    [("", ""), ("", "kp-rank"), ("path-daily", "")],
)
async def test_no_complete_mastery_linkage_only_writes_practice(
    owner, runner, model, mastery_path_id, knowledge_point_id
):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    before = _load_mastery(path_id)
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id=mastery_path_id,
        knowledge_point_id=knowledge_point_id,
        question_id=f"q-no-link-{bool(mastery_path_id)}-{bool(knowledge_point_id)}",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(
        _user_message(
            owner,
            "答案是 A",
            f"no-link-{bool(mastery_path_id)}-{bool(knowledge_point_id)}",
        )
    )

    assert len(_review_rows()) == 1
    assert _load_mastery(path_id) == before
    assert LearningStore().list_all() == [path_id]


@pytest.mark.asyncio
async def test_unknown_mastery_path_is_not_created(owner, runner, model):
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id="missing-path",
        knowledge_point_id="kp-rank",
        question_id="q-missing-path",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "missing-path"))

    assert len(_review_rows()) == 1
    store = LearningStore()
    assert store.load("missing-path") is None
    assert store.list_all() == []


@pytest.mark.asyncio
async def test_unknown_knowledge_point_is_not_created(owner, runner, model):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    before = _load_mastery(path_id)
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id=path_id,
        knowledge_point_id="missing-kp",
        question_id="q-missing-kp",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "missing-kp"))

    assert len(_review_rows()) == 1
    assert _load_mastery(path_id) == before
    assert [
        knowledge_point.id
        for module in _load_mastery(path_id).modules
        for knowledge_point in module.knowledge_points
    ] == ["kp-rank"]


@pytest.mark.asyncio
async def test_unjudgeable_answer_does_not_write_mastery(owner, runner, model):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    before = _load_mastery(path_id)
    expected = "矩阵的秩是线性无关行向量的最大个数。"
    entry_id = _seed_entry(
        question="请解释矩阵的秩。",
        question_type="short_answer",
        options={},
        correct_answer=expected,
        explanation="讲解。",
        mastery_path_id=path_id,
        knowledge_point_id="kp-rank",
        question_id="q-unjudgeable",
        is_correct=1,
        result="correct",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": expected})),
        [{"content": "我讲讲。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, f"答案是：{expected}", "unjudgeable"))

    assert _review_rows() == []
    assert _load_mastery(path_id) == before
    rows = _ledger_rows(runner.partner_id)
    assert len(rows) == 1 and rows[0]["result"] == "ungraded"


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["今天有点累", "我先休息一下", "今天先到这里吧"])
async def test_non_answer_statements_do_not_write_back(owner, runner, model, text):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    before = _load_mastery(path_id)
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id=path_id,
        knowledge_point_id="kp-rank",
        question_id=f"q-non-answer-{uuid.uuid4().hex[:6]}",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "那你先休息一下。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, text, f"non-answer-{uuid.uuid4().hex[:6]}"))

    assert _review_rows() == []
    assert _ledger_rows(runner.partner_id) == []
    assert _answered_events(runner.partner_id) == []
    assert _load_mastery(path_id) == before
    assert "这不是对每日一题的作答" in _tool_reply(client)


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["A", "答案是 A", "我的答案是 A", "我选 A"])
async def test_explicit_answer_forms_are_graded(owner, runner, model, text):
    entry_id = _seed_entry(correct_answer="A")
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, text, f"explicit-{uuid.uuid4().hex[:6]}"))

    rows = _review_rows()
    assert len(rows) == 1 and rows[0]["rating"] == "good"
    events = _answered_events(runner.partner_id)
    assert len(events) == 1 and events[0]["result"] == "correct"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer_text", "initial_mastery", "expected_rating", "expected_correct", "expected_user"),
    [
        ("选项一", 0.2, "good", True, "A"),
        ("A. 选项一", 0.2, "good", True, "A"),
        ("选项二", 0.5, "again", False, "B"),
    ],
)
async def test_option_answer_is_normalized_for_mastery(
    owner,
    runner,
    model,
    answer_text,
    initial_mastery,
    expected_rating,
    expected_correct,
    expected_user,
):
    path_id = _seed_mastery_path(initial_mastery=initial_mastery)
    entry_id = _seed_entry(
        correct_answer="A",
        options={"A": "选项一", "B": "选项二"},
        mastery_path_id=path_id,
        knowledge_point_id="kp-rank",
        question_id=f"q-option-{uuid.uuid4().hex[:6]}",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": answer_text})),
        [{"content": "批改完。", "finish_reason": "stop"}],
    )

    await runner.process_message(
        _user_message(owner, answer_text, f"option-{uuid.uuid4().hex[:6]}")
    )

    rows = _review_rows()
    assert len(rows) == 1
    assert rows[0]["rating"] == expected_rating
    assert json.loads(rows[0]["outcome_json"])["correct"] is expected_correct
    after = _load_mastery(path_id)
    assert len(after.quiz_attempts) == 1
    attempt = after.quiz_attempts[0]
    assert attempt.is_correct is expected_correct
    assert attempt.user_answer == expected_user
    assert after.mastery_levels["kp-rank"] == pytest.approx(compute_mastery([expected_correct]))


@pytest.mark.asyncio
async def test_mastery_write_failure_blocks_completion_and_retry_fills_it(
    owner, runner, model, monkeypatch
):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    before = _load_mastery(path_id)
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id=path_id,
        knowledge_point_id="kp-rank",
        question_id="q-mastery-retry",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    original = LearningService.grade_and_record
    calls = {"count": 0}

    def flaky_grade(self, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("mastery store unavailable")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(LearningService, "grade_and_record", flaky_grade)
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "这次没记上，稍后再试。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "答案是 A", "mastery-retry"))
    answer_id = _user_event_id(owner, "答案是 A")

    first_rows = _review_rows()
    assert len(first_rows) == 1 and first_rows[0]["request_id"] == answer_id
    assert _ledger_rows(runner.partner_id) == []
    assert _answered_events(runner.partner_id) == []
    assert _load_mastery(path_id) == before
    reply = _tool_reply(client)
    assert "没有记分" in reply
    assert "稍后再试" in reply

    outcome = await answer_daily_question(
        owner_id=owner.id,
        partner_id=runner.partner_id,
        session_key="companion:main",
        answer_id=answer_id,
        user_message="答案是 A",
        answer="A",
    )

    assert (outcome.status, outcome.result) == ("answered", "correct")
    retry_rows = _review_rows()
    assert len(retry_rows) == 1
    assert retry_rows[0]["request_id"] == answer_id
    assert len(_ledger_rows(runner.partner_id)) == 1
    assert len(_answered_events(runner.partner_id)) == 1
    after = _load_mastery(path_id)
    assert len(after.quiz_attempts) == 1
    assert after.quiz_attempts[0].is_correct is True
    assert after.mastery_levels["kp-rank"] == pytest.approx(compute_mastery([True]))
    assert calls["count"] == 2


@pytest.mark.asyncio
async def test_unreadable_mastery_path_still_completes_without_mastery(
    owner, runner, model, monkeypatch
):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    before = _load_mastery(path_id)
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id=path_id,
        knowledge_point_id="kp-rank",
        question_id="q-mastery-unreadable",
    )
    _seed_question(owner, runner.partner_id, _question_event(entry_id))
    original_load = LearningStore.load

    def unreadable(store, book_id):
        if book_id == path_id:
            raise OSError("mastery store unavailable")
        return original_load(store, book_id)

    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )
    with monkeypatch.context() as patch:
        patch.setattr(LearningStore, "load", unreadable)
        await runner.process_message(_user_message(owner, "答案是 A", "mastery-unreadable"))

    assert len(_review_rows()) == 1
    assert _load_mastery(path_id) == before
    assert len(_ledger_rows(runner.partner_id)) == 1
    assert len(_answered_events(runner.partner_id)) == 1


@pytest.mark.asyncio
async def test_quoted_already_answered_question_is_not_graded_again(owner, runner, model):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    entry_id = _seed_entry(
        correct_answer="A",
        mastery_path_id=path_id,
        knowledge_point_id="kp-rank",
        question_id="q-already-answered",
    )
    message_id = _seed_question(owner, runner.partner_id, _question_event(entry_id))
    model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )
    await runner.process_message(_user_message(owner, "答案是 A", "first-answer"))
    after_first = _load_mastery(path_id)
    assert len(_review_rows()) == 1
    assert len(after_first.quiz_attempts) == 1
    assert len(_answered_events(runner.partner_id)) == 1
    assert len(_ledger_rows(runner.partner_id)) == 1

    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "这道题已经答过了。", "finish_reason": "stop"}],
    )
    await runner.process_message(
        _user_message(owner, "答案是 A", "second-quote", quoted=message_id)
    )

    assert len(_review_rows()) == 1
    assert _load_mastery(path_id) == after_first
    assert len(_answered_events(runner.partner_id)) == 1
    assert len(_ledger_rows(runner.partner_id)) == 1
    assert "已经答过" in _tool_reply(client)


@pytest.mark.asyncio
async def test_admit_persists_quoted_message_id_only_when_present(owner, runner):
    from deeptutor.services.partners.companion_runtime import admit
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    scheduler = get_scheduler()
    with_quote = InboundMessage(
        "web",
        "web",
        "main",
        "答案是 A",
        actor=owner,
        metadata={
            "client_submission_id": "admit-with-quote",
            "_quoted_message_id": "cmp-quote-123",
            "_ignored_underscore": "drop",
        },
    )
    receipt = admit(with_quote, runner._prepare_turn(with_quote, PartnerTurnOptions()).companion)
    payload = json.loads(scheduler.queue.get(receipt.event_id)["payload_json"])
    assert payload["metadata"]["_quoted_message_id"] == "cmp-quote-123"
    assert "_ignored_underscore" not in payload["metadata"]

    without_quote = InboundMessage(
        "web",
        "web",
        "main",
        "答案是 A",
        actor=owner,
        metadata={
            "client_submission_id": "admit-without-quote",
            "_quoted_message_id": "",
        },
    )
    receipt = admit(
        without_quote,
        runner._prepare_turn(without_quote, PartnerTurnOptions()).companion,
    )
    payload = json.loads(scheduler.queue.get(receipt.event_id)["payload_json"])
    assert "_quoted_message_id" not in payload["metadata"]


@pytest.mark.asyncio
async def test_recovered_user_quoted_answer_targets_quoted_question(
    owner, runner, model, monkeypatch
):
    from deeptutor.services.companion import module_service
    from deeptutor.services.companion.mocks import MockDelivery
    from deeptutor.services.partners.companion_runtime import admit
    from deeptutor.services.partners.runtime import PartnerTurnOptions
    from tests.services.companion.conftest import Clock

    clock = Clock(int(time.time() * 1000))
    scheduler = module_service.create_scheduler(now_ms=clock, delivery=lambda: MockDelivery())
    monkeypatch.setattr(module_service, "_scheduler", scheduler)

    quoted_entry = _seed_entry(correct_answer="A")
    newer_entry = _seed_entry(question="特征值怎么求？", correct_answer="B")
    quoted_mid = _seed_question(owner, runner.partner_id, _question_event(quoted_entry))
    _seed_question(owner, runner.partner_id, _question_event(newer_entry))

    request = _user_message(owner, "我的答案是 A", "recovered-quote", quoted=quoted_mid)
    receipt = admit(request, runner._prepare_turn(request, PartnerTurnOptions()).companion)
    payload = json.loads(scheduler.queue.get(receipt.event_id)["payload_json"])
    assert payload["metadata"]["_quoted_message_id"] == quoted_mid

    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "A"})),
        [{"content": "答对了。", "finish_reason": "stop"}],
    )
    clock.advance(minutes=2)
    await scheduler.tick()

    assert scheduler.queue.get(receipt.event_id)["status"] == "delivered"
    rows = _review_rows()
    assert len(rows) == 1
    assert rows[0]["entry_id"] == quoted_entry
    assert rows[0]["rating"] == "good"
    events = _answered_events(runner.partner_id)
    assert len(events) == 1
    assert events[0]["message_id"] == quoted_mid
    assert events[0]["question_id"] == f"notebook:{quoted_entry}"
    assert "correct" in _tool_reply(client)


@pytest.mark.asyncio
async def test_journal_question_accepts_explicit_prefix_without_quote(owner, runner, model):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    before = _load_mastery(path_id)
    saved = get_learning_journal_store().add_record(title="向量空间", insight="基的定义还不熟")
    assert saved.accepted and saved.record_id
    _seed_question(owner, runner.partner_id, _journal_event(saved.record_id))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "先学基的定义"})),
        [{"content": "我讲讲。", "finish_reason": "stop"}],
    )

    await runner.process_message(_user_message(owner, "我的答案是先学基的定义", "journal-no-quote"))

    assert _review_rows() == []
    assert _load_mastery(path_id) == before
    rows = _ledger_rows(runner.partner_id)
    assert len(rows) == 1 and rows[0]["result"] == "ungraded"
    assert rows[0]["question_id"] == f"journal:{saved.record_id}"
    events = _answered_events(runner.partner_id)
    assert len(events) == 1 and events[0]["result"] == "ungraded"
    assert "没有标准答案" in _tool_reply(client)


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["先学基的定义", "今天有点累"])
async def test_journal_question_still_rejects_plain_statement_without_prefix(
    owner, runner, model, text
):
    path_id = _seed_mastery_path(initial_mastery=0.2)
    before = _load_mastery(path_id)
    saved = get_learning_journal_store().add_record(title="向量空间", insight="基的定义还不熟")
    assert saved.accepted and saved.record_id
    _seed_question(owner, runner.partner_id, _journal_event(saved.record_id))
    client = model(
        tool_round("answer_daily_question", json.dumps({"answer": "先学基的定义"})),
        [{"content": "普通聊天。", "finish_reason": "stop"}],
    )

    await runner.process_message(
        _user_message(owner, text, f"journal-plain-{uuid.uuid4().hex[:6]}")
    )

    assert _review_rows() == []
    assert _ledger_rows(runner.partner_id) == []
    assert _answered_events(runner.partner_id) == []
    assert _load_mastery(path_id) == before
    assert "这不是对每日一题的作答" in _tool_reply(client)
