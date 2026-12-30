"""每日一题的选题顺序、主题过滤、去重和写入记录。"""

from __future__ import annotations

from datetime import datetime, timezone
import sqlite3
import time

import pytest

from deeptutor.multi_user import identity, paths
from deeptutor.services.companion.contracts import Trigger
from deeptutor.services.companion.daily_question import is_daily_question, select_daily_question
from deeptutor.services.learning_journal import get_learning_journal_store
from deeptutor.services.partners.interaction import actor_for_account
from deeptutor.services.practice.storage import initialize_practice
from deeptutor.services.session import get_sqlite_session_store


@pytest.fixture
def learner(partners_root):
    identity.save_user("root", "dummy", "admin")
    actor = actor_for_account(identity.save_user("alice", "dummy", "user")["id"])
    with paths.user_context(actor):
        yield actor


def _insert_entry(**fields) -> int:
    now = time.time()
    values = {
        "origin_ref": "daily",
        "question_id": fields.pop("question_id", "q1"),
        "question": "矩阵的秩是多少？",
        "correct_answer": "2",
        "section_title": "矩阵",
        "knowledge_point_id": "kp-rank",
        "is_correct": 0,
        "resolved": 0,
        "result": "incorrect",
        "created_at": now,
        "updated_at": now,
        **fields,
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


def _trigger(prompt: str, trigger_type: str = "agreement_due") -> Trigger:
    now = datetime.now(timezone.utc)
    return Trigger(
        event_id="agreement:test:1",
        trigger_type=trigger_type,
        companion_id="companion-test",
        user_id="user-test",
        agreement_id="test" if trigger_type == "agreement_due" else None,
        prompt=prompt,
        scheduled_at=now,
        fired_at=now,
    )


def test_daily_question_prompt_is_recognized():
    assert is_daily_question(_trigger("按我的错题出一道线性代数题"))
    assert is_daily_question(_trigger("每天晚上出每日一题"))
    assert is_daily_question(_trigger("每天晚上给我出题"))
    assert not is_daily_question(_trigger("提醒我复习线性代数"))
    assert not is_daily_question(_trigger("提醒我出题给同学"))
    assert not is_daily_question(_trigger("今晚不用出题了"))


@pytest.mark.parametrize("trigger_type", ["follow_up_due", "custom"])
def test_daily_question_requires_agreement_due(trigger_type: str):
    assert not is_daily_question(_trigger("按我的错题出一道线性代数题", trigger_type))


def test_mistake_is_preferred_over_a_due_review(learner):
    mistake_id = _insert_entry(question_id="wrong", updated_at=time.time())
    review_id = _insert_entry(
        question_id="due",
        question="特征值怎么求？",
        is_correct=1,
        result="correct",
        updated_at=time.time() - 10,
    )
    db_path = get_sqlite_session_store().db_path
    with sqlite3.connect(db_path) as conn:
        initialize_practice(conn)
        conn.execute(
            "INSERT INTO practice_review_state (entry_id, is_mistake, first_wrong_at, due_at)"
            " VALUES (?, 0, ?, ?)",
            (review_id, time.time() - 100, time.time() - 10),
        )
        conn.commit()

    pick = select_daily_question()

    assert pick.source == "mistake"
    assert pick.notebook_entry_id == mistake_id
    assert pick.question_id == f"notebook:{mistake_id}"
    assert pick.topic == "矩阵"
    assert pick.has_standard_answer is True
    event = pick.as_event()
    assert event["kind"] == "daily_question"
    assert "question" not in event
    assert "correct_answer" not in event
    assert "矩阵的秩" not in str(event)


def test_due_review_is_used_when_there_is_no_open_mistake(learner):
    review_id = _insert_entry(
        question_id="due",
        question="特征值怎么求？",
        is_correct=1,
        result="correct",
    )
    db_path = get_sqlite_session_store().db_path
    with sqlite3.connect(db_path) as conn:
        initialize_practice(conn)
        conn.execute(
            "INSERT INTO practice_review_state (entry_id, is_mistake, first_wrong_at, due_at)"
            " VALUES (?, 0, ?, ?)",
            (review_id, time.time() - 100, time.time() - 10),
        )
        conn.commit()

    pick = select_daily_question()

    assert pick.source == "review"
    assert pick.notebook_entry_id == review_id
    assert pick.reason == "这道题到了复习时间。"


def test_recent_learning_is_used_when_nothing_is_due(learner):
    saved = get_learning_journal_store().add_record(title="向量空间", insight="基的定义还不熟")
    assert saved.accepted

    pick = select_daily_question()

    assert pick.source == "recent"
    assert pick.topic == "向量空间"
    assert pick.question_id.startswith("journal:")
    assert pick.has_standard_answer is False


def test_no_learning_data_does_not_invent_a_question(learner):
    pick = select_daily_question()

    assert pick.source == "none"
    assert pick.question_id == ""
    assert pick.question == ""
    assert "不编题" in pick.reason


@pytest.mark.parametrize("where", ["section", "material", "question"])
def test_agreement_topic_matches_section_material_or_question(learner, where):
    _insert_entry(
        question_id="prob",
        question="从袋中取球的概率是多少？",
        correct_answer="1/2",
        section_title="概率论",
        updated_at=time.time(),
    )
    target = {
        "section": {
            "section_title": "线性代数",
            "material_title": "",
            "question": "求矩阵的秩。",
        },
        "material": {
            "section_title": "矩阵",
            "material_title": "线性代数",
            "question": "求矩阵的秩。",
        },
        "question": {
            "section_title": "矩阵",
            "material_title": "",
            "question": "线性代数中，矩阵的秩是多少？",
        },
    }[where]
    target_id = _insert_entry(
        question_id="linear",
        correct_answer="2",
        updated_at=time.time() - 100,
        **target,
    )

    pick = select_daily_question("按我的错题出一道线性代数题")

    assert pick.source == "mistake"
    assert pick.question_id == f"notebook:{target_id}"


def test_topic_mismatch_falls_back_to_unfiltered(learner):
    entry_id = _insert_entry(
        question_id="prob",
        question="从袋中取球的概率是多少？",
        section_title="概率论",
    )

    pick = select_daily_question("按我的错题出一道量子力学题")

    assert pick.source == "mistake"
    assert pick.question_id == f"notebook:{entry_id}"
    assert pick.topic == "概率论"


def test_recent_seven_delivered_questions_are_skipped(learner):
    entries = [
        _insert_entry(
            question_id=f"q{index}",
            question=f"线性代数第{index}题",
            section_title="线性代数",
            updated_at=time.time() - index,
        )
        for index in range(8)
    ]
    # updated_at 递减：entries[0] 最新，entries[7] 最旧。
    recent = [f"notebook:{entry_id}" for entry_id in entries[:7]]

    pick = select_daily_question("每日一题", recent_question_ids=recent)

    assert pick.question_id == f"notebook:{entries[7]}"


def test_all_candidates_used_repeats_the_oldest(learner):
    entries = [
        _insert_entry(
            question_id=f"q{index}",
            question=f"线性代数第{index}题",
            section_title="线性代数",
            updated_at=time.time() - index,
        )
        for index in range(7)
    ]
    # recent_question_ids 按新到旧传入：entries[0] 最新，entries[6] 最旧。
    recent = [f"notebook:{entry_id}" for entry_id in entries]

    pick = select_daily_question("每日一题", recent_question_ids=recent)

    assert pick.question_id == f"notebook:{entries[6]}"
