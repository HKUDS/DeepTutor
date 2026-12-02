"""A graded fill-in-the-blank answer drives the practice review, not her own rating."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

from deeptutor.services.practice.storage import PracticeStore
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


@pytest.fixture
def store(tmp_path: Path) -> PracticeStore:
    db = tmp_path / "chat_history.db"
    SQLiteSessionStore(db_path=db)
    practice = PracticeStore(db)
    practice.overview("Asia/Shanghai")
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO notebook_entries(id, session_id, origin_type, origin_ref, question_id, "
            "question, question_type, options_json, correct_answer, created_at, updated_at) "
            "VALUES (1, NULL, 'external_import', 'practice-import', 'q1', '平均速度是多少？', "
            "'fill_blank', '{}', '36', 0, 0)"
        )
    return practice


def test_a_wrong_blank_cannot_be_rated_easy(store: PracticeStore) -> None:
    with pytest.raises(ValueError):
        store.review(1, "r" * 16, 0, "easy", "18")


def test_a_wrong_blank_is_recorded_with_its_working(store: PracticeStore) -> None:
    outcome = store.review(1, "r" * 16, 0, "again", "18", work="90÷(3+2)=18")
    assert outcome["correct"] is False and outcome["work"] == "90÷(3+2)=18"
    with sqlite3.connect(store.db_path) as conn:
        (saved,) = conn.execute("SELECT outcome_json FROM practice_review_events").fetchone()
    assert json.loads(saved)["work"] == "90÷(3+2)=18"


def test_a_right_blank_is_correct(store: PracticeStore) -> None:
    assert store.review(1, "r" * 16, 0, "good", "36千米/时")["correct"] is True
