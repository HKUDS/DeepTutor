"""CoCo learning progress: per-lesson videos, practice and companion questions.

A "lesson" is one reading collection (资料组, e.g. ``Q10相遇问题II``); its
episodes are the collection's videos in tab order. Practice questions belong
to the lesson whose title is one of their tags (build_practice.py tags every
question with the lesson name). Companion questions are the learner's own
messages in the collection's conversations, counted against the episode that
was open when each was asked (recorded in the message's request snapshot;
older messages fall back to the conversation's current episode).

Study days come from the last update of each video's position plus every
question asked and every practice answer, so a video watched over several
days only counts on its latest day.

Everything is read from the learner's own databases, read-only, so a parent
looking at the report never changes what the learner sees.
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from deeptutor.coco.store import db_path, read_video_day_times

DEFAULT_TIMEZONE = "Asia/Shanghai"
# A video counts as watched once she has been through 90% of it: the last
# seconds are usually the outro.
WATCHED_AT = 0.9
RECENT_DAYS = 7
RECENT_QUESTIONS = 20
TEXT_LIMIT = 300
MASTERED_RATINGS = frozenset({"good", "easy"})


@dataclass(frozen=True)
class LearnerDatabases:
    catalog: Path
    mastery: Path
    chat: Path
    coco: Path | None = None  # CoCo's own database (video days, redemptions)

    @classmethod
    def from_path_service(cls, paths: Any) -> LearnerDatabases:
        workspace = paths.get_workspace_dir()
        return cls(
            catalog=workspace / "reading" / "_catalog.sqlite3",
            mastery=workspace / "learning" / "mastery" / "mastery.sqlite3",
            chat=paths.get_chat_history_db(),
            coco=db_path(paths),
        )


@dataclass(frozen=True)
class Episode:
    material_id: str
    title: str


@dataclass(frozen=True)
class Lesson:
    workspace_id: str
    title: str
    episodes: tuple[Episode, ...]


@dataclass(frozen=True)
class Review:
    rating: str
    answer: str
    at: float
    # Graded result when the answer can be checked (choice, true/false and
    # single-number blanks), else None and the learner's own rating stands.
    graded: bool | None = None
    work: str = ""

    @property
    def correct(self) -> bool:
        return self.graded if self.graded is not None else self.rating in MASTERED_RATINGS

    @property
    def wrong(self) -> bool:
        return self.graded is False or (self.graded is None and self.rating == "again")


@dataclass(frozen=True)
class PracticeEntry:
    entry_id: int
    question: str
    correct_answer: str
    tags: frozenset[str]
    reviews: tuple[Review, ...]


@dataclass(frozen=True)
class Message:
    session_id: str
    text: str
    at: float
    material_id: str = ""


def _open_readonly(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _has_tables(conn: sqlite3.Connection, *names: str) -> bool:
    found = {
        row[0]
        for row in conn.execute(
            f"SELECT name FROM sqlite_master WHERE type='table' AND name IN ({','.join('?' * len(names))})",
            names,
        )
    }
    return found == set(names)


def read_lessons(path: Path) -> tuple[tuple[Lesson, ...], dict[str, str]]:
    """Collections newest first, and each conversation's starting episode."""
    conn = _open_readonly(path)
    if conn is None:
        return (), {}
    with closing(conn):
        if not _has_tables(conn, "reading_workspaces", "reading_workspace_materials"):
            return (), {}
        episodes: dict[str, list[Episode]] = defaultdict(list)
        for row in conn.execute(
            "SELECT wm.workspace_id, m.material_id, m.title FROM reading_workspace_materials wm "
            "JOIN reading_materials m ON m.material_id = wm.material_id "
            "ORDER BY wm.workspace_id, wm.tab_order, m.title"
        ):
            episodes[row["workspace_id"]].append(Episode(row["material_id"], row["title"] or ""))
        lessons = tuple(
            Lesson(row["workspace_id"], row["title"] or "", tuple(episodes[row["workspace_id"]]))
            for row in conn.execute(
                "SELECT workspace_id, title FROM reading_workspaces ORDER BY created_at DESC"
            )
        )
        sessions: dict[str, str] = {}
        if _has_tables(conn, "reading_workspace_sessions"):
            sessions = {
                row["session_id"]: row["active_material_id"] or ""
                for row in conn.execute(
                    "SELECT session_id, active_material_id FROM reading_workspace_sessions"
                )
            }
        return lessons, sessions


def read_video_progress(path: Path) -> dict[str, tuple[float, float]]:
    """material_id -> (furthest fraction watched, last update time)."""
    conn = _open_readonly(path)
    if conn is None:
        return {}
    with closing(conn):
        if not _has_tables(conn, "reading_progress"):
            return {}
        return {
            row["material_id"]: (float(row["furthest_percentage"] or 0), float(row["updated_at"]))
            for row in conn.execute(
                "SELECT material_id, furthest_percentage, updated_at FROM reading_progress"
            )
        }


def read_messages(path: Path, session_ids: set[str] | None) -> tuple[Message, ...]:
    """The learner's own messages in the given (not deleted) conversations; None means all."""
    conn = _open_readonly(path)
    if conn is None or (session_ids is not None and not session_ids):
        return ()
    with closing(conn):
        if not _has_tables(conn, "messages", "sessions"):
            return ()
        rows = conn.execute(
            "SELECT m.session_id, m.content, m.created_at, m.metadata_json FROM messages m "
            "JOIN sessions s ON s.id = m.session_id "
            "WHERE m.role = 'user' AND s.deleted_at IS NULL ORDER BY m.created_at"
        )
        return tuple(
            Message(
                row["session_id"],
                str(row["content"] or "").strip(),
                float(row["created_at"]),
                _asked_on(row["metadata_json"]),
            )
            for row in rows
            if (session_ids is None or row["session_id"] in session_ids)
            and str(row["content"] or "").strip()
        )


def _asked_on(metadata_json: str | None) -> str:
    """The reading material that was open when the message was sent, if recorded."""
    try:
        snapshot = json.loads(metadata_json or "{}").get("request_snapshot") or {}
    except (ValueError, AttributeError):
        return ""
    material_id = snapshot.get("readingMaterialId") if isinstance(snapshot, dict) else None
    return material_id if isinstance(material_id, str) else ""


def read_practice(path: Path) -> tuple[PracticeEntry, ...]:
    conn = _open_readonly(path)
    if conn is None:
        return ()
    with closing(conn):
        if not _has_tables(
            conn, "notebook_entries", "notebook_categories", "notebook_entry_categories", "sessions"
        ):
            return ()
        tags: dict[int, set[str]] = defaultdict(set)
        for row in conn.execute(
            "SELECT ec.entry_id, c.name FROM notebook_entry_categories ec "
            "JOIN notebook_categories c ON c.id = ec.category_id"
        ):
            tags[row["entry_id"]].add(row["name"])
        entries = {
            row["id"]: dict(row)
            for row in conn.execute(
                "SELECT n.id, n.question, n.question_type, n.options_json, n.correct_answer "
                "FROM notebook_entries n LEFT JOIN sessions s ON s.id = n.session_id "
                "WHERE n.session_id IS NULL OR s.deleted_at IS NULL ORDER BY n.id"
            )
        }
        reviews: dict[int, list[Review]] = defaultdict(list)
        if _has_tables(conn, "practice_review_events"):
            for row in conn.execute(
                "SELECT entry_id, rating, answer, reviewed_at, outcome_json FROM practice_review_events "
                "ORDER BY reviewed_at"
            ):
                entry = entries.get(row["entry_id"])
                if entry is not None:
                    answer = str(row["answer"] or "")
                    reviews[row["entry_id"]].append(
                        Review(
                            row["rating"],
                            answer,
                            float(row["reviewed_at"]),
                            _grade(entry, answer),
                            _work(row["outcome_json"]),
                        )
                    )
        return tuple(
            PracticeEntry(
                entry_id,
                str(entry["question"] or ""),
                str(entry["correct_answer"] or ""),
                frozenset(tags[entry_id]),
                tuple(reviews[entry_id]),
            )
            for entry_id, entry in entries.items()
        )


def _work(outcome_json: str | None) -> str:
    try:
        work = json.loads(outcome_json or "{}").get("work")
    except (ValueError, AttributeError):
        return ""
    return work if isinstance(work, str) else ""


def _grade(entry: dict[str, Any], answer: str) -> bool | None:
    """Grade what she wrote; a blank answer ("I have mastered this") is ungraded."""
    if not answer.strip():
        return None
    from deeptutor.services.practice.answers import check_answer

    try:
        return check_answer(entry, answer)
    except (ValueError, TypeError):
        return None  # a malformed stored question never breaks the report


def _clip(text: str) -> str:
    return text if len(text) <= TEXT_LIMIT else text[: TEXT_LIMIT - 1] + "…"


def _episode_status(fraction: float) -> str:
    if fraction >= WATCHED_AT:
        return "watched"
    return "started" if fraction > 0 else "not_started"


def episode_progress(databases: LearnerDatabases) -> list[dict[str, Any]]:
    """How far each started material is, for marking a collection's file list."""
    return [
        {
            "material_id": material_id,
            "fraction": round(min(max(fraction, 0.0), 1.0), 3),
            "status": _episode_status(fraction),
        }
        for material_id, (fraction, _at) in read_video_progress(databases.mastery).items()
    ]


def summarize_practice(entries: list[PracticeEntry], *, detail: bool) -> dict[str, Any]:
    attempted = [entry for entry in entries if entry.reviews]
    mastered = [entry for entry in attempted if entry.reviews[-1].correct]
    ever_wrong = [e for e in attempted if any(r.wrong for r in e.reviews)]
    summary: dict[str, Any] = {
        "total": len(entries),
        "attempted": len(attempted),
        "mastered": len(mastered),
        "needs_practice": sum(1 for e in attempted if e.reviews[-1].wrong),
    }
    if detail:
        summary["mistakes"] = [
            {
                "entry_id": entry.entry_id,
                "question": _clip(entry.question),
                "correct_answer": _clip(entry.correct_answer),
                "last_answer": _clip(entry.reviews[-1].answer),
                "last_work": _clip(entry.reviews[-1].work),
                "wrong_times": sum(1 for r in entry.reviews if r.wrong),
                "mastered_now": entry.reviews[-1].correct,
                "last_at": entry.reviews[-1].at,
            }
            for entry in sorted(ever_wrong, key=lambda e: e.reviews[-1].at, reverse=True)
        ]
    return summary


def _lesson_report(
    lesson: Lesson,
    videos: dict[str, tuple[float, float]],
    messages: list[tuple[Message, str]],
    practice: list[PracticeEntry],
    *,
    detail: bool,
) -> dict[str, Any]:
    asked: dict[str, int] = defaultdict(int)
    for _message, material_id in messages:
        asked[material_id] += 1
    episodes = []
    for episode in lesson.episodes:
        fraction = videos.get(episode.material_id, (0.0, 0.0))[0]
        episodes.append(
            {
                "material_id": episode.material_id,
                "title": episode.title,
                "watched_fraction": round(min(max(fraction, 0.0), 1.0), 3),
                "status": _episode_status(fraction),
                "questions_asked": asked.get(episode.material_id, 0),
            }
        )
    times = [videos[e.material_id][1] for e in lesson.episodes if e.material_id in videos]
    times += [message.at for message, _ in messages]
    times += [review.at for entry in practice for review in entry.reviews]
    report: dict[str, Any] = {
        "workspace_id": lesson.workspace_id,
        "title": lesson.title,
        "videos_total": len(episodes),
        "videos_watched": sum(1 for e in episodes if e["status"] == "watched"),
        "episodes": episodes,
        "questions_asked": len(messages),
        "practice": summarize_practice(practice, detail=detail),
        "last_activity_at": max(times, default=None),
    }
    if detail:
        titles = {episode.material_id: episode.title for episode in lesson.episodes}
        report["recent_questions"] = [
            {"text": _clip(message.text), "at": message.at, "episode": titles.get(material_id, "")}
            for message, material_id in sorted(messages, key=lambda item: item[0].at, reverse=True)[
                :RECENT_QUESTIONS
            ]
        ]
    return report


def zone_of(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def study_calendar(times: list[float], now: float, zone: ZoneInfo) -> dict[str, Any]:
    """Streak of consecutive study days (today may still be pending) and the last week."""
    days = study_days(times, zone)
    today = datetime.fromtimestamp(now, zone).date()
    cursor = today if today in days else today - timedelta(days=1)
    streak = 0
    while cursor in days:
        streak += 1
        cursor -= timedelta(days=1)
    week: list[date] = [today - timedelta(days=offset) for offset in range(RECENT_DAYS - 1, -1, -1)]
    return {
        "streak_days": streak,
        "studied_today": today in days,
        "last_studied_at": max(times, default=None),
        "recent_days": [{"date": day.isoformat(), "studied": day in days} for day in week],
    }


def study_times(
    databases: LearnerDatabases,
    videos: dict[str, tuple[float, float]],
    messages: tuple[Message, ...],
    practice: tuple[PracticeEntry, ...],
) -> list[float]:
    """Every moment that shows she studied: videos, questions asked, practice."""
    times = [at for fraction, at in videos.values() if fraction > 0]
    if databases.coco is not None:
        times += read_video_day_times(databases.coco)
    times += [message.at for message in messages]
    times += [review.at for entry in practice for review in entry.reviews]
    return times


def study_days(times: list[float], zone: ZoneInfo) -> set[date]:
    return {datetime.fromtimestamp(t, zone).date() for t in times}


def build_progress(
    databases: LearnerDatabases,
    *,
    detail: bool = False,
    timezone: str | None = None,
    now: float,
) -> dict[str, Any]:
    lessons, session_material = read_lessons(databases.catalog)
    videos = read_video_progress(databases.mastery)
    messages = read_messages(databases.chat, set(session_material))
    practice = read_practice(databases.chat)
    material_lesson = {
        episode.material_id: lesson.workspace_id
        for lesson in lessons
        for episode in lesson.episodes
    }
    by_lesson: dict[str, list[tuple[Message, str]]] = defaultdict(list)
    for message in messages:
        material_id = message.material_id
        if material_id not in material_lesson:
            material_id = session_material.get(message.session_id, "")
        workspace_id = material_lesson.get(material_id)
        if workspace_id:
            by_lesson[workspace_id].append((message, material_id))
    reports = [
        _lesson_report(
            lesson,
            videos,
            by_lesson[lesson.workspace_id],
            [entry for entry in practice if lesson.title in entry.tags],
            detail=detail,
        )
        for lesson in lessons
    ]
    lesson_titles = {lesson.title for lesson in lessons}
    other = [entry for entry in practice if not entry.tags & lesson_titles]
    times = study_times(databases, videos, messages, practice)
    return {
        "generated_at": now,
        "timezone": str(zone_of(timezone)),
        **study_calendar(times, now, zone_of(timezone)),
        "lessons": reports,
        "other_practice": summarize_practice(other, detail=detail),
    }
