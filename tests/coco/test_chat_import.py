"""Confirmed chat questions go into the learner's question bank."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import sqlite3

import pytest

from deeptutor.coco.chat_import import (
    TAG,
    ChatQuestion,
    import_questions,
    load_organized,
    material_title,
)
from deeptutor.services.session.sqlite_store import SQLiteSessionStore

DAY = date(2026, 12, 3)


def _bank(tmp_path: Path) -> Path:
    path = tmp_path / "chat_history.db"
    SQLiteSessionStore(db_path=path)
    return path


def _q(question: str, answer: str = "56", **extra: object) -> ChatQuestion:
    fields = {"explanation": "长＋宽＝46。", "kind": "填空", "options": (), "review": False}
    return ChatQuestion(question=question, answer=answer, **{**fields, **extra})


def _entries(db: Path) -> list[sqlite3.Row]:
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT e.question, e.correct_answer, e.question_type, e.material_title, "
            "e.explanation, s.is_mistake, GROUP_CONCAT(c.name) AS tags "
            "FROM notebook_entries e "
            "LEFT JOIN practice_review_state s ON s.entry_id = e.id "
            "LEFT JOIN notebook_entry_categories ec ON ec.entry_id = e.id "
            "LEFT JOIN notebook_categories c ON c.id = ec.category_id "
            "GROUP BY e.id ORDER BY e.id"
        ).fetchall()


def test_material_title_names_the_day() -> None:
    assert material_title(DAY) == "聊天整理-2026-12-03"


def test_imports_into_the_bank_with_tag_and_source(tmp_path: Path) -> None:
    db, record = _bank(tmp_path), tmp_path / "coco" / "chat_practice.json"
    result = import_questions(
        db,
        record,
        [
            _q("长方形周长 92 厘米……长是多少？", source="这题用方程怎么解？"),
            _q("哪个是质数？", "B", kind="单选", options=("9", "7"), review=True),
        ],
        day=DAY,
        sessions=["s1", "s2"],
        now=100.0,
    )
    assert result == {"created": 2, "duplicates": 0, "review": 1}
    first, second = _entries(db)
    assert (first["question_type"], first["material_title"], first["tags"]) == (
        "fill_blank",
        "聊天整理-2026-12-03",
        TAG,
    )
    assert first["explanation"].endswith("（来自 12月3日 的聊天「这题用方程怎么解？」）")
    assert not first["is_mistake"]
    assert second["question_type"] == "single_choice" and second["is_mistake"] == 1
    assert load_organized(record) == {
        "s1": {"at": 100.0, "questions": 2},
        "s2": {"at": 100.0, "questions": 2},
    }


def test_importing_again_skips_duplicates(tmp_path: Path) -> None:
    db, record = _bank(tmp_path), tmp_path / "chat_practice.json"
    import_questions(db, record, [_q("1+1=?", "2")], day=DAY, sessions=["s1"], now=1.0)
    again = import_questions(db, record, [_q("1+1=?", "2")], day=DAY, sessions=["s1"], now=2.0)
    assert again == {"created": 0, "duplicates": 1, "review": 0}
    assert len(_entries(db)) == 1


def test_invalid_question_rejects_the_whole_import(tmp_path: Path) -> None:
    db, record = _bank(tmp_path), tmp_path / "chat_practice.json"
    with pytest.raises(ValueError, match="第2题"):
        import_questions(
            db,
            record,
            [_q("好的题"), _q("坏的单选", "C", kind="单选", options=("1", "2"))],
            day=DAY,
            sessions=["s1"],
        )
    assert _entries(db) == [] and load_organized(record) == {}


def test_nothing_to_import_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        import_questions(_bank(tmp_path), tmp_path / "r.json", [], day=DAY, sessions=["s1"])


def test_damaged_record_reads_as_empty(tmp_path: Path) -> None:
    record = tmp_path / "chat_practice.json"
    record.write_text("{broken", encoding="utf-8")
    assert load_organized(record) == {}


def test_photos_are_shown_with_the_question(tmp_path: Path) -> None:
    from deeptutor.coco.chat_sessions import Photo

    db, record = _bank(tmp_path), tmp_path / "chat_practice.json"
    photo = Photo("unified_1_ab", "9fa2", "题 1.png")
    import_questions(
        db, record, [_q("看图求周长", photos=(photo,))], day=DAY, sessions=["s1"], now=1.0
    )
    (entry,) = _entries(db)
    assert entry["question"] == (
        "看图求周长\n\n![题目照片1](/files/attachments/unified_1_ab/9fa2/%E9%A2%98%201.png)"
    )
