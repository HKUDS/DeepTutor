"""Homework: the parent assigns practice from one lesson, she does just that.

A lesson is a question-bank tag (``Q12复杂逻辑推理``, ``聊天整理``). When the
parent assigns one, the questions are picked right away and stored, so
"3 / 10 done" always refers to the same ten questions. A question counts as
done once she has answered it after the homework was given, and as right
when that first answer was right.

Homework lives in the learner's own CoCo database (``homework`` table).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
import time
from typing import Literal
import uuid
from zoneinfo import ZoneInfo

from deeptutor.coco.progress import PracticeEntry

Mode = Literal["new", "wrong", "all"]
MODES: dict[str, str] = {"new": "没做过的", "wrong": "做错过的", "all": "全部"}
MAX_LIMIT = 100
TAG_CHARS = 100

_SCHEMA = """
CREATE TABLE IF NOT EXISTS homework(
    homework_id TEXT PRIMARY KEY,
    tag TEXT NOT NULL,
    mode TEXT NOT NULL,
    due TEXT NOT NULL,
    entry_ids TEXT NOT NULL,
    created_at REAL NOT NULL,
    removed INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass(frozen=True)
class Homework:
    homework_id: str
    tag: str
    mode: str
    due: date
    entry_ids: tuple[int, ...]
    created_at: float


@dataclass(frozen=True)
class Progress:
    total: int
    done: int
    right: int
    #: Not yet answered since the homework was given, in lesson order.
    remaining: tuple[int, ...]
    finished_at: float | None


@dataclass(frozen=True)
class Lesson:
    tag: str
    total: int
    unanswered: int
    wrong: int


# -- choosing questions ---------------------------------------------------------
def _ever_wrong(entry: PracticeEntry) -> bool:
    return any(not review.correct for review in entry.reviews)


def lessons(entries: Iterable[PracticeEntry]) -> list[Lesson]:
    """Every tag in her bank with how many questions are new or were missed."""
    by_tag: dict[str, list[PracticeEntry]] = {}
    for entry in entries:
        for tag in entry.tags:
            by_tag.setdefault(tag, []).append(entry)
    return [
        Lesson(
            tag,
            len(items),
            sum(1 for e in items if not e.reviews),
            sum(1 for e in items if _ever_wrong(e)),
        )
        for tag, items in sorted(by_tag.items())
    ]


def pick(entries: Iterable[PracticeEntry], tag: str, mode: str, limit: int) -> tuple[int, ...]:
    """Question ids of ``tag`` matching ``mode``, in bank order, at most ``limit`` (0 = all)."""
    if mode not in MODES:
        raise ValueError("范围只能是：没做过的、做错过的、全部")
    if not 0 <= limit <= MAX_LIMIT:
        raise ValueError(f"题量要在 1 到 {MAX_LIMIT} 之间，或者全部")
    chosen = [
        entry.entry_id
        for entry in sorted(entries, key=lambda e: e.entry_id)
        if tag in entry.tags
        and (
            mode == "all"
            or (mode == "new" and not entry.reviews)
            or (mode == "wrong" and _ever_wrong(entry))
        )
    ]
    return tuple(chosen[:limit] if limit else chosen)


# -- progress -----------------------------------------------------------------
def progress(homework: Homework, entries: Iterable[PracticeEntry]) -> Progress:
    by_id = {entry.entry_id: entry for entry in entries}
    done = right = 0
    remaining: list[int] = []
    last = 0.0
    for entry_id in homework.entry_ids:
        entry = by_id.get(entry_id)
        if entry is None:  # deleted from the bank: nothing left to do
            continue
        since = [r for r in entry.reviews if r.at >= homework.created_at]
        if not since:
            remaining.append(entry_id)
            continue
        done += 1
        right += int(since[0].correct)
        last = max(last, since[0].at)
    total = done + len(remaining)
    return Progress(total, done, right, tuple(remaining), last if total and not remaining else None)


def _day(moment: float, zone: ZoneInfo) -> date:
    return datetime.fromtimestamp(moment, zone).date()


def homework_json(homework: Homework, entries: Iterable[PracticeEntry], today: date) -> dict:
    status = progress(homework, entries)
    return {
        "homework_id": homework.homework_id,
        "tag": homework.tag,
        "mode": homework.mode,
        "mode_label": MODES.get(homework.mode, homework.mode),
        "due": homework.due.isoformat(),
        "overdue": status.finished_at is None and homework.due < today,
        "created_at": homework.created_at,
        "total": status.total,
        "done": status.done,
        "right": status.right,
        "remaining": list(status.remaining),
        "finished_at": status.finished_at,
    }


def for_learner(
    store: HomeworkStore, entries: tuple[PracticeEntry, ...], zone: ZoneInfo, now: float
) -> list[dict]:
    """What she sees: everything unfinished, plus what she finished today."""
    today = _day(now, zone)
    shown = []
    for homework in store.active():
        item = homework_json(homework, entries, today)
        finished = item["finished_at"]
        if item["total"] and (finished is None or _day(finished, zone) == today):
            shown.append(item)
    return shown


def day_line(
    store: HomeworkStore, entries: tuple[PracticeEntry, ...], day: date, zone: ZoneInfo
) -> str:
    """The evening summary's 作业 value: homework that was open on ``day``."""
    parts = []
    for homework in store.active():
        if _day(homework.created_at, zone) > day:
            continue
        status = progress(homework, entries)
        if not status.total:
            continue
        if status.finished_at is not None and _day(status.finished_at, zone) < day:
            continue
        if status.finished_at is None and homework.due < day:
            parts.append(f"{homework.tag} 过期未完成（{status.done}/{status.total}）")
        elif status.finished_at is not None:
            parts.append(f"{homework.tag} 完成 {status.total} 题，对 {status.right} 题")
        else:
            parts.append(f"{homework.tag} 做了 {status.done}/{status.total}")
    return "；".join(parts)


# -- storage ------------------------------------------------------------------
class HomeworkStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(_SCHEMA)
            with conn:
                yield conn

    def create(
        self, tag: str, mode: str, due: date, entry_ids: tuple[int, ...], now: float | None = None
    ) -> Homework:
        tag = tag.strip()
        if not tag or len(tag) > TAG_CHARS:
            raise ValueError("请选一讲")
        if not entry_ids:
            raise ValueError(f"「{tag}」里没有{MODES.get(mode, '')}题")
        homework = Homework(
            f"hw_{uuid.uuid4().hex[:12]}",
            tag,
            mode,
            due,
            entry_ids,
            time.time() if now is None else now,
        )
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO homework VALUES(?, ?, ?, ?, ?, ?, 0)",
                (
                    homework.homework_id,
                    tag,
                    mode,
                    due.isoformat(),
                    json.dumps(list(entry_ids)),
                    homework.created_at,
                ),
            )
        return homework

    def active(self) -> list[Homework]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM homework WHERE removed = 0 ORDER BY created_at"
            ).fetchall()
        return [
            Homework(
                row["homework_id"],
                row["tag"],
                row["mode"],
                date.fromisoformat(row["due"]),
                tuple(int(i) for i in json.loads(row["entry_ids"])),
                float(row["created_at"]),
            )
            for row in rows
        ]

    def remove(self, homework_id: str) -> None:
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE homework SET removed = 1 WHERE homework_id = ? AND removed = 0",
                (homework_id,),
            ).rowcount
        if not changed:
            raise LookupError("作业不存在")
