from __future__ import annotations

import contextlib
from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace

import pytest

from deeptutor.services.companion import snapshot as snapshot_module
from deeptutor.services.companion.snapshot import get_learning_snapshot
from deeptutor.services.learning_journal.store import LearningJournalStore
from deeptutor.services.path_service import PathService


@contextlib.contextmanager
def _always_resolves(user_id: str):  # noqa: ARG001
    yield True


def _practice_db(path: Path) -> Path:
    now = time.time()
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.executescript(
            """
            CREATE TABLE notebook_entries (
                id INTEGER PRIMARY KEY, question TEXT, section_title TEXT DEFAULT '',
                material_title TEXT DEFAULT '', result TEXT DEFAULT '',
                is_correct INTEGER DEFAULT 0, resolved INTEGER DEFAULT 0, updated_at REAL
            );
            CREATE TABLE practice_review_state (
                entry_id INTEGER PRIMARY KEY, is_mistake INTEGER, due_at REAL
            );
            """
        )
        conn.executemany(
            "INSERT INTO notebook_entries (id, question, section_title, is_correct, resolved,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (1, "求特征值", "线性代数", 0, 0, now - 10),
                (2, "已答对", "线性代数", 1, 0, now - 5),
                (3, "已解决", "概率", 0, 1, now - 1),
            ],
        )
        conn.executemany(
            "INSERT INTO practice_review_state VALUES (?, ?, ?)",
            [(1, 1, now - 60), (3, 1, now + 3600)],
        )
        conn.commit()
    return path


@pytest.fixture
def sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LearningJournalStore:
    service = PathService(workspace_root=tmp_path / "data")
    monkeypatch.setattr(
        "deeptutor.services.learning_journal.store.get_path_service", lambda: service
    )
    journal = LearningJournalStore()
    monkeypatch.setattr(
        "deeptutor.services.learning_journal.get_learning_journal_store", lambda: journal
    )
    db = _practice_db(tmp_path / "chat.db")
    monkeypatch.setattr(
        "deeptutor.services.session.get_sqlite_session_store",
        lambda: SimpleNamespace(db_path=db),
    )
    monkeypatch.setattr(snapshot_module, "_as_user", _always_resolves)
    monkeypatch.setattr(snapshot_module, "_memory_summary", lambda: "喜欢先看例题")
    return journal


def test_snapshot_reads_journal_memory_and_practice(sources: LearningJournalStore) -> None:
    sources.set_mission(topic="线性代数", why="期末考试", level="beginner")
    sources.note_session(summary="讲了特征值", next_focus="对角化")
    sources.add_record(title="特征值", insight="容易把特征多项式符号写反")

    snapshot = get_learning_snapshot("u1")

    assert not snapshot.is_empty
    assert snapshot.memory_summary == "喜欢先看例题"
    assert "线性代数" in snapshot.journal_markdown
    assert [item["kind"] for item in snapshot.recent_activity] == ["session", "record"]
    assert [item["question"] for item in snapshot.mistakes] == ["求特征值"]
    assert snapshot.mistakes[0]["topic"] == "线性代数"
    assert snapshot.due_reviews == 1
    assert "Recent mistakes" in snapshot.to_prompt()


def test_a_broken_source_leaves_only_that_section_empty(
    sources: LearningJournalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken():
        raise ValueError("corrupt journal")

    monkeypatch.setattr(snapshot_module, "_journal", broken)
    snapshot = get_learning_snapshot("u1")
    assert snapshot.journal_markdown == "" and snapshot.recent_activity == []
    assert snapshot.memory_summary == "喜欢先看例题"
    assert snapshot.due_reviews == 1


def test_unknown_user_gets_an_empty_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(snapshot_module, "_user_for", lambda user_id: None)
    snapshot = get_learning_snapshot("deleted-user")
    assert snapshot.is_empty
    assert snapshot.user_id == "deleted-user"


def test_snapshot_distinguishes_empty_practice_from_unavailable(sources, monkeypatch):
    monkeypatch.setattr(snapshot_module, "_practice", lambda: ([], 0))
    empty = get_learning_snapshot("u1")

    def unavailable():
        raise OSError("offline")

    monkeypatch.setattr(snapshot_module, "_practice", unavailable)
    missing = get_learning_snapshot("u1")
    assert empty.unavailable == () and missing.unavailable == ("practice",)
    assert "practice" in missing.to_prompt() and "unavailable" in missing.to_prompt()
    assert "Questions due for review: 0" not in missing.to_prompt()
