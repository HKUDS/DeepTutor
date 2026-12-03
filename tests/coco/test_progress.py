from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from deeptutor.coco.progress import LearnerDatabases, build_progress, study_calendar

TZ = ZoneInfo("Asia/Shanghai")


def at(day: str, hour: int = 19) -> float:
    return datetime.fromisoformat(f"{day}T{hour:02d}:00:00").replace(tzinfo=TZ).timestamp()


NOW = at("2026-12-02", 20)


def seed(root: Path) -> LearnerDatabases:
    databases = LearnerDatabases(root / "catalog.db", root / "mastery.db", root / "chat.db")
    with sqlite3.connect(databases.catalog) as db:
        db.executescript("""
        CREATE TABLE reading_materials(material_id TEXT PRIMARY KEY, title TEXT);
        CREATE TABLE reading_workspaces(workspace_id TEXT PRIMARY KEY, title TEXT, created_at REAL);
        CREATE TABLE reading_workspace_materials(workspace_id TEXT, material_id TEXT, tab_order INTEGER);
        CREATE TABLE reading_workspace_sessions(workspace_id TEXT, session_id TEXT,
          active_material_id TEXT);
        INSERT INTO reading_materials VALUES ('m1','第1集'),('m2','第2集'),('m3','第3集'),('n1','第1集');
        INSERT INTO reading_workspaces VALUES ('rw_q11','Q11平均数II',1),('rw_q10','Q10相遇问题II',2);
        INSERT INTO reading_workspace_materials VALUES
          ('rw_q11','m2',1),('rw_q11','m1',0),('rw_q11','m3',2),('rw_q10','n1',0);
        INSERT INTO reading_workspace_sessions VALUES
          ('rw_q11','s1','m2'),('rw_q11','s_deleted','m2'),('rw_q11','s3','m1');
        """)
    with sqlite3.connect(databases.mastery) as db:
        db.executescript(f"""
        CREATE TABLE reading_progress(material_id TEXT, furthest_percentage REAL, updated_at REAL);
        INSERT INTO reading_progress VALUES
          ('m1', 0.95, {at("2026-11-30")}), ('m2', 0.4, {at("2026-12-01")}), ('m3', 0, {at("2026-11-20")});
        """)
    with sqlite3.connect(databases.chat) as db:
        db.executescript(f"""
        CREATE TABLE sessions(id TEXT, deleted_at REAL);
        CREATE TABLE messages(session_id TEXT, role TEXT, content TEXT, created_at REAL,
          metadata_json TEXT);
        INSERT INTO sessions VALUES ('s1', NULL), ('s_deleted', 5), ('s3', NULL), ('chat', NULL);
        INSERT INTO messages VALUES
          ('s1','user','为什么乘人数？',{at("2026-12-01")},NULL),
          ('s1','assistant','因为……',{at("2026-12-01")},NULL),
          ('s1','user','  ',{at("2026-12-01")},NULL),
          ('s1','user','换到第三集问',{at("2026-12-01", 20)},
           '{{"request_snapshot": {{"readingMaterialId": "m3"}}}}'),
          ('s1','user','快照里的资料不在课里',{at("2026-12-01", 21)},
           '{{"request_snapshot": {{"readingMaterialId": "elsewhere"}}}}'),
          ('s_deleted','user','删掉的对话',{at("2026-12-01")},NULL),
          ('s3','user','第一集的问题',{at("2026-11-30")},'not json'),
          ('chat','user','普通聊天不算',{at("2026-11-25")},NULL);
        CREATE TABLE notebook_entries(id INTEGER PRIMARY KEY, session_id TEXT, question TEXT,
          question_type TEXT, options_json TEXT, correct_answer TEXT);
        CREATE TABLE notebook_categories(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE notebook_entry_categories(entry_id INTEGER, category_id INTEGER);
        CREATE TABLE practice_review_events(request_id TEXT, entry_id INTEGER, rating TEXT,
          answer TEXT, reviewed_at REAL, outcome_json TEXT);
        INSERT INTO notebook_entries VALUES
          (1,NULL,'题一','fill_blank','{{}}','17'),(2,NULL,'题二','fill_blank','{{}}','36'),
          (3,NULL,'题三','fill_blank','{{}}','8'),(4,NULL,'别的题','short_answer','{{}}','1');
        INSERT INTO notebook_categories VALUES (1,'Q11平均数II'),(2,'课后练习'),(3,'自己加的');
        INSERT INTO notebook_entry_categories VALUES (1,1),(1,2),(2,1),(3,1),(4,3);
        INSERT INTO practice_review_events VALUES
          ('r1',1,'again','15',{at("2026-11-30", 20)},'{{}}'),
          ('r2',1,'good','17',{at("2026-12-01", 20)},'{{}}'),
          ('r3',2,'again','30',{at("2026-12-02", 9)},'{{}}'),
          ('r4',3,'easy','9',{at("2026-12-02", 10)},'{{"work": "2+6=9"}}');
        """)
    return databases


def lesson(report: dict, title: str) -> dict:
    return next(row for row in report["lessons"] if row["title"] == title)


def test_lessons_newest_first_with_episodes_in_tab_order(tmp_path: Path) -> None:
    report = build_progress(seed(tmp_path), now=NOW)
    assert [row["title"] for row in report["lessons"]] == ["Q10相遇问题II", "Q11平均数II"]
    q11 = lesson(report, "Q11平均数II")
    assert [e["material_id"] for e in q11["episodes"]] == ["m1", "m2", "m3"]
    assert [e["status"] for e in q11["episodes"]] == ["watched", "started", "not_started"]
    assert (q11["videos_watched"], q11["videos_total"]) == (1, 3)


def test_questions_asked_count_per_episode_open_when_asked(tmp_path: Path) -> None:
    q11 = lesson(build_progress(seed(tmp_path), now=NOW), "Q11平均数II")
    # s1 is on m2; one message was asked on m3; an unknown snapshot falls back to m2.
    assert [e["questions_asked"] for e in q11["episodes"]] == [1, 2, 1]
    assert q11["questions_asked"] == 4  # deleted conversation, blanks and replies left out


def test_practice_is_grouped_by_lesson_tag(tmp_path: Path) -> None:
    report = build_progress(seed(tmp_path), now=NOW)
    assert lesson(report, "Q11平均数II")["practice"] == {
        "total": 3,
        "attempted": 3,
        "mastered": 1,
        "needs_practice": 2,
    }
    assert lesson(report, "Q10相遇问题II")["practice"]["total"] == 0
    assert report["other_practice"]["total"] == 1


def test_learner_view_hides_answers_and_question_text(tmp_path: Path) -> None:
    q11 = lesson(build_progress(seed(tmp_path), now=NOW), "Q11平均数II")
    assert "mistakes" not in q11["practice"]
    assert "recent_questions" not in q11


def test_parent_view_lists_mistakes_and_questions(tmp_path: Path) -> None:
    q11 = lesson(build_progress(seed(tmp_path), detail=True, now=NOW), "Q11平均数II")
    mistakes = q11["practice"]["mistakes"]
    assert [m["entry_id"] for m in mistakes] == [3, 2, 1]  # most recent first
    assert mistakes[2] | {"last_at": 0} == {
        "entry_id": 1,
        "question": "题一",
        "correct_answer": "17",
        "last_answer": "17",
        "last_work": "",
        "wrong_times": 1,
        "mastered_now": True,
        "last_at": 0,
    }
    assert [q["text"] for q in q11["recent_questions"]] == [
        "快照里的资料不在课里",
        "换到第三集问",
        "为什么乘人数？",
        "第一集的问题",
    ]
    assert [q["episode"] for q in q11["recent_questions"][:2]] == ["第2集", "第3集"]


def test_streak_and_recent_days(tmp_path: Path) -> None:
    report = build_progress(seed(tmp_path), now=NOW)
    # 11-30 video + question, 12-01 video + review, 12-02 review; 11-20 video was never played.
    assert report["streak_days"] == 3
    assert report["studied_today"] is True
    assert [d["studied"] for d in report["recent_days"]] == [False] * 4 + [True] * 3
    assert report["recent_days"][-1]["date"] == "2026-12-02"


def test_streak_survives_until_today_ends() -> None:
    calendar = study_calendar([at("2026-11-30"), at("2026-12-01")], NOW, TZ)
    assert (calendar["streak_days"], calendar["studied_today"]) == (2, False)
    assert study_calendar([at("2026-11-29")], NOW, TZ)["streak_days"] == 0


def test_missing_databases_give_an_empty_report(tmp_path: Path) -> None:
    empty = LearnerDatabases(tmp_path / "a", tmp_path / "b", tmp_path / "c")
    report = build_progress(empty, now=NOW)
    assert report["lessons"] == [] and report["streak_days"] == 0
    assert report["last_studied_at"] is None
    assert not any(tmp_path.iterdir())  # reading never creates files


def test_unknown_timezone_falls_back(tmp_path: Path) -> None:
    report = build_progress(seed(tmp_path), timezone="Mars/Base", now=NOW)
    assert report["timezone"] == "Asia/Shanghai"


def test_real_store_schemas_are_readable(tmp_path: Path) -> None:
    from deeptutor.learning.storage import LearningStore
    from deeptutor.reading.catalog_store import ReadingCatalogStore
    from deeptutor.services.practice.storage import PracticeStore
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    catalog = ReadingCatalogStore(root=tmp_path / "reading")
    catalog.list_workspaces()
    learning = LearningStore(root=tmp_path / "learning")
    learning.record_reading_position("m1", locator=3, percentage=0.5)
    chat = tmp_path / "chat_history.db"
    SQLiteSessionStore(db_path=chat)
    PracticeStore(chat).overview("Asia/Shanghai")
    databases = LearnerDatabases(catalog.db_path, learning.db_path, chat)
    report = build_progress(databases, now=NOW)
    assert report["lessons"] == [] and report["last_studied_at"] is not None


def test_graded_answers_override_the_learners_own_rating(tmp_path: Path) -> None:
    q11 = lesson(build_progress(seed(tmp_path), detail=True, now=NOW), "Q11平均数II")
    # Entry 3: she tapped "easy" on 9 when the answer is 8.
    (tapped_easy,) = [m for m in q11["practice"]["mistakes"] if m["entry_id"] == 3]
    assert tapped_easy["wrong_times"] == 1 and tapped_easy["mastered_now"] is False
    assert (tapped_easy["last_answer"], tapped_easy["last_work"]) == ("9", "2+6=9")


def test_episode_progress_marks_each_started_material(tmp_path: Path) -> None:
    from deeptutor.coco.progress import episode_progress

    rows = {row["material_id"]: row for row in episode_progress(seed(tmp_path))}
    assert rows["m1"] == {"material_id": "m1", "fraction": 0.95, "status": "watched"}
    assert rows["m2"]["status"] == "started" and rows["m3"]["status"] == "not_started"
