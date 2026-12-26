from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from deeptutor.coco.homework import HomeworkStore, day_line, for_learner, lessons, pick, progress
from deeptutor.coco.progress import PracticeEntry, Review
from tests.coco.test_progress import TZ, at

Q12 = "Q12复杂逻辑推理"


def entry(entry_id: int, tag: str, *reviews: tuple[float, bool]) -> PracticeEntry:
    return PracticeEntry(
        entry_id,
        f"题{entry_id}",
        "1",
        frozenset({tag}),
        tuple(Review("good", "1", moment, correct) for moment, correct in reviews),
    )


BANK = (
    entry(1, Q12),
    entry(2, Q12, (at("2026-12-01"), False)),
    entry(3, Q12, (at("2026-12-01"), True)),
    entry(4, Q12),
    entry(5, "聊天整理"),
)


@pytest.fixture
def store(tmp_path: Path) -> HomeworkStore:
    return HomeworkStore(tmp_path / "coco.sqlite3")


def test_lessons_count_new_and_missed_questions() -> None:
    assert [(x.tag, x.total, x.unanswered, x.wrong) for x in lessons(BANK)] == [
        (Q12, 4, 2, 1),
        ("聊天整理", 1, 1, 0),
    ]


def test_pick_by_mode_and_limit() -> None:
    assert pick(BANK, Q12, "all", 0) == (1, 2, 3, 4)
    assert pick(BANK, Q12, "new", 0) == (1, 4)
    assert pick(BANK, Q12, "wrong", 0) == (2,)
    assert pick(BANK, Q12, "all", 2) == (1, 2)
    with pytest.raises(ValueError):
        pick(BANK, Q12, "some", 0)
    with pytest.raises(ValueError):
        pick(BANK, Q12, "all", 101)


def test_progress_counts_only_answers_after_assigning(store: HomeworkStore) -> None:
    homework = store.create(Q12, "all", date(2026, 12, 2), (1, 2, 3), now=at("2026-12-02", 8))
    later = (
        entry(1, Q12, (at("2026-12-02", 18), False), (at("2026-12-02", 18), True)),
        entry(2, Q12, (at("2026-12-01"), False)),  # before the homework: still to do
        entry(3, Q12, (at("2026-12-02", 19), True)),
    )
    status = progress(homework, later)
    assert (status.total, status.done, status.right, status.remaining) == (3, 2, 1, (2,))
    assert status.finished_at is None


def test_a_deleted_question_is_dropped(store: HomeworkStore) -> None:
    homework = store.create(Q12, "all", date(2026, 12, 2), (1, 99), now=at("2026-12-02", 8))
    assert progress(homework, BANK).total == 1


def test_she_sees_unfinished_work_and_today_s_finished_work(store: HomeworkStore) -> None:
    store.create(Q12, "new", date(2026, 12, 2), (1,), now=at("2026-12-01", 8))
    store.create("聊天整理", "all", date(2026, 12, 2), (5,), now=at("2026-12-01", 8))
    done = (entry(1, Q12, (at("2026-12-01", 18), True)), entry(5, "聊天整理"))
    # Finished yesterday: gone today; the other is still there, overdue.
    shown = for_learner(store, done, TZ, at("2026-12-03", 10))
    assert [(h["tag"], h["overdue"], h["remaining"]) for h in shown] == [("聊天整理", True, [5])]
    shown_same_day = for_learner(store, done, TZ, at("2026-12-01", 20))
    assert [h["tag"] for h in shown_same_day] == [Q12, "聊天整理"]


def test_removed_homework_disappears(store: HomeworkStore) -> None:
    homework = store.create(Q12, "all", date(2026, 12, 2), (1,), now=at("2026-12-02", 8))
    store.remove(homework.homework_id)
    assert store.active() == []
    with pytest.raises(LookupError):
        store.remove(homework.homework_id)


def test_empty_choice_is_refused(store: HomeworkStore) -> None:
    with pytest.raises(ValueError, match="没有做错过的题"):
        store.create(Q12, "wrong", date(2026, 12, 2), ())


def test_evening_line(store: HomeworkStore) -> None:
    store.create(Q12, "all", date(2026, 12, 2), (1, 4), now=at("2026-12-02", 8))
    store.create("聊天整理", "all", date(2026, 12, 2), (5,), now=at("2026-12-02", 8))
    entries = (
        entry(1, Q12, (at("2026-12-02", 18), True)),
        entry(4, Q12, (at("2026-12-02", 18), False)),
        entry(5, "聊天整理"),
    )
    assert day_line(store, entries, date(2026, 12, 2), TZ) == (
        f"{Q12} 完成 2 题，对 1 题；聊天整理 做了 0/1"
    )
    # The next day: the finished one is not repeated, the other is overdue.
    assert day_line(store, entries, date(2026, 12, 3), TZ) == "聊天整理 过期未完成（0/1）"
    assert day_line(store, entries, date(2026, 12, 1), TZ) == ""
