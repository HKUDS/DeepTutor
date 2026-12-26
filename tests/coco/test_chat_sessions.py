"""Reading a learner's conversations for 聊天整理成练习."""

from __future__ import annotations

from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from deeptutor.coco.chat_sessions import (
    Photo,
    day_counts,
    list_conversations,
    photo_path,
    read_conversation,
)

ZONE = ZoneInfo("Asia/Shanghai")


def _at(day: int, hour: int, minute: int = 0) -> float:
    return datetime(2026, 12, day, hour, minute, tzinfo=ZONE).timestamp()


def _photo(sid: str, aid: str, name: str = "image.png") -> str:
    url = f"/files/attachments/{sid}/{aid}/{name}?dt_workspace="
    return json.dumps([{"type": "image", "url": url, "filename": name, "base64": ""}])


def _db(tmp_path: Path) -> Path:
    path = tmp_path / "user" / "chat_history.db"
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as db:
        db.executescript("""
        CREATE TABLE sessions(id TEXT PRIMARY KEY, title TEXT, created_at REAL,
            updated_at REAL, deleted_at REAL);
        CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT,
            content TEXT, attachments_json TEXT, created_at REAL);
        """)
        db.executemany(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
            [
                ("s1", "这题用方程怎么解？", _at(3, 9), _at(3, 10), None),
                ("s2", "周末去哪玩", _at(3, 20), _at(3, 20), None),
                ("s3", "删掉的", _at(3, 11), _at(3, 11), _at(3, 12)),
                ("s4", "昨天的题", _at(2, 19), _at(2, 19), None),
            ],
        )
        db.executemany(
            "INSERT INTO messages(session_id, role, content, attachments_json, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            [
                ("s1", "user", "这题用方程怎么解？", _photo("s1", "a1"), _at(3, 9)),
                ("s1", "assistant", "先看看长方形的长和宽……", None, _at(3, 9, 1)),
                ("s1", "user", "46", "[]", _at(3, 9, 5)),
                ("s1", "assistant", "对，46 厘米。", None, _at(3, 9, 6)),
                ("s2", "user", "周末去哪玩", None, _at(3, 20)),
                ("s3", "user", "删掉的消息", None, _at(3, 11)),
                ("s4", "user", "1+2+…+10 等于几", None, _at(2, 19)),
                ("s4", "user", "那 1+2+…+20 呢", None, _at(3, 8)),  # continued today
                ("s1", "user", "   ", None, _at(3, 9, 7)),  # blank: ignored
            ],
        )
    return path


def test_lists_the_days_conversations_newest_first(tmp_path: Path) -> None:
    rows = list_conversations(_db(tmp_path), date(2026, 12, 3), ZONE)
    assert [r.session_id for r in rows] == ["s2", "s1", "s4"]
    s1 = rows[1]
    assert (s1.title, s1.asked, s1.photos) == ("这题用方程怎么解？", 2, 1)
    assert s1.first_question == "这题用方程怎么解？"
    assert rows[2].asked == 1  # only her messages sent that day


def test_counts_conversations_per_day(tmp_path: Path) -> None:
    counts = day_counts(_db(tmp_path), ZONE, today=date(2026, 12, 3), days=3)
    assert counts == {date(2026, 12, 1): 0, date(2026, 12, 2): 1, date(2026, 12, 3): 3}


def test_reads_a_whole_conversation_with_photos(tmp_path: Path) -> None:
    turns = read_conversation(_db(tmp_path), "s1")
    assert [(t.role, t.text) for t in turns] == [
        ("user", "这题用方程怎么解？"),
        ("assistant", "先看看长方形的长和宽……"),
        ("user", "46"),
        ("assistant", "对，46 厘米。"),
    ]
    assert turns[0].photos == (Photo("s1", "a1", "image.png"),)


def test_deleted_and_missing_conversations_read_as_empty(tmp_path: Path) -> None:
    db = _db(tmp_path)
    assert read_conversation(db, "s3") == ()
    assert read_conversation(db, "nope") == ()
    assert list_conversations(tmp_path / "none.db", date(2026, 12, 3), ZONE) == []


def test_photo_path_finds_the_file_in_any_workspace(tmp_path: Path) -> None:
    user_dir = tmp_path / "user"
    stored = user_dir / "workspaces" / "ws_1" / "chat" / "attachments" / "s1" / "a1_image.png"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"png")
    assert photo_path(user_dir, Photo("s1", "a1", "image.png")) == stored
    assert photo_path(user_dir, Photo("s1", "zz", "image.png")) is None


def test_photo_path_refuses_escapes(tmp_path: Path) -> None:
    user_dir = tmp_path / "user"
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"x")
    for photo in (
        Photo("..", "a1", "image.png"),
        Photo("s1", "../..", "image.png"),
        Photo("s1", "a1", "../../../secret.png"),
        Photo("s1/..", "a1", "x.png"),
    ):
        assert photo_path(user_dir, photo) is None
