from __future__ import annotations

import asyncio
from contextlib import closing
import errno
import json
from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace

import pytest

from deeptutor.services.path_service import PathService
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


def test_sqlite_store_defaults_to_data_user_chat_history_db(tmp_path: Path) -> None:
    service = PathService.get_instance()
    original_root = service._project_root
    original_user_dir = service._user_data_dir

    try:
        service._project_root = tmp_path
        service._user_data_dir = tmp_path / "data" / "user"

        store = SQLiteSessionStore()

        assert store.db_path == tmp_path / "data" / "user" / "chat_history.db"
        assert store.db_path.exists()
    finally:
        service._project_root = original_root
        service._user_data_dir = original_user_dir


@pytest.mark.asyncio
async def test_submission_reservation_and_admission_are_atomic_across_workers(tmp_path):
    """#1793: duplicate transport retries cannot allocate separate chats or turns."""
    stores = [SQLiteSessionStore(tmp_path / "shared.db") for _ in range(2)]
    sessions = await asyncio.gather(
        *(store.reserve_submission("same-submission", "digest") for store in stores)
    )
    assert sessions[0] == sessions[1]
    turns = await asyncio.gather(
        *(store.begin_turn(sessions[0], submission_id="same-submission") for store in stores)
    )
    assert turns[0]["id"] == turns[1]["id"]
    assert sum(bool(turn.get("_submission_replay")) for turn in turns) == 1
    assert len(await stores[0].list_sessions()) == 1


@pytest.mark.asyncio
async def test_submission_identity_does_not_cross_accounts_or_workspaces(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from deeptutor.services.workspace import context

    scope = {"id": "one"}
    monkeypatch.setattr(
        context, "get_workspace_scope", lambda: SimpleNamespace(workspace_id=scope["id"])
    )
    first = SQLiteSessionStore(tmp_path / "account-one.db")
    second = SQLiteSessionStore(tmp_path / "account-two.db")
    one = await first.reserve_submission("same-key", "same-digest")
    two = await second.reserve_submission("same-key", "same-digest")
    assert one != two
    scope["id"] = "two"
    with pytest.raises(RuntimeError, match="different request or workspace"):
        await first.reserve_submission("same-key", "same-digest")
    assert len(await first.list_sessions()) == 1


@pytest.mark.asyncio
async def test_resend_does_not_recreate_a_recycled_conversation(tmp_path):
    store = SQLiteSessionStore(tmp_path / "deleted.db")
    session_id = await store.reserve_submission("original", "digest")
    await store.soft_delete_session(session_id)
    with pytest.raises(RuntimeError, match="Restore the original conversation"):
        await store.reserve_submission("original", "digest")
    assert len(await store.list_deleted_sessions()) == 1


def test_sqlite_store_migrates_legacy_chat_history_db(tmp_path: Path) -> None:
    service = PathService.get_instance()
    original_root = service._project_root
    original_user_dir = service._user_data_dir

    try:
        service._project_root = tmp_path
        service._user_data_dir = tmp_path / "data" / "user"
        legacy_db = tmp_path / "data" / "chat_history.db"
        legacy_db.parent.mkdir(parents=True, exist_ok=True)
        # A transaction context alone leaves the database open and blocks a move on Windows.
        with closing(sqlite3.connect(legacy_db)) as conn:
            conn.execute("CREATE TABLE legacy (id INTEGER PRIMARY KEY)")
            conn.execute("INSERT INTO legacy VALUES (42)")
            conn.commit()

        store = SQLiteSessionStore()

        assert store.db_path.exists()
        assert not legacy_db.exists()
        with closing(sqlite3.connect(store.db_path)) as migrated:
            assert migrated.execute("SELECT id FROM legacy").fetchall() == [(42,)]
    finally:
        service._project_root = original_root
        service._user_data_dir = original_user_dir


def test_store_migrates_legacy_notebook_review_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy-notebook.db"
    now = time.time()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                compressed_summary TEXT DEFAULT '',
                summary_up_to_msg_id INTEGER DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE notebook_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                turn_id TEXT NOT NULL DEFAULT '',
                question_id TEXT NOT NULL,
                question TEXT NOT NULL,
                question_type TEXT DEFAULT '',
                options_json TEXT DEFAULT '{}',
                correct_answer TEXT DEFAULT '',
                explanation TEXT DEFAULT '',
                difficulty TEXT DEFAULT '',
                user_answer TEXT DEFAULT '',
                user_answer_images_json TEXT DEFAULT '[]',
                is_correct INTEGER DEFAULT 0,
                bookmarked INTEGER DEFAULT 0,
                followup_session_id TEXT DEFAULT '',
                ai_judgment TEXT DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                UNIQUE(session_id, turn_id, question_id)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO notebook_entries (
                session_id,
                turn_id,
                question_id,
                question,
                is_correct,
                created_at,
                updated_at
            ) VALUES ('session-1', '', 'q1', 'Legacy?', 0, ?, ?)
            """,
            (now, now),
        )
        conn.commit()

    store = SQLiteSessionStore(db_path=db_path)
    listing = asyncio.run(store.list_notebook_entries())

    assert listing["total"] == 1
    entry = listing["items"][0]
    assert entry["source"] == "deep_question"
    assert entry["origin_type"] == "conversation"
    assert entry["origin_ref"] == "session-1"
    assert entry["score_trend"] == "new"
    assert entry["resolved"] is False
    assert all(not entry[key] for key in ("material_id", "section_id"))
    with sqlite3.connect(db_path) as conn:
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(notebook_entries)")}
    assert "idx_notebook_entries_review" in indexes


def test_store_migrates_legacy_workspace_ownership_without_reordering(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "legacy-workspaces.db"
    rows = [
        (
            "mastery",
            50.0,
            {"capability": "mastery_path", "mastery_path_id": "topic-1"},
        ),
        (
            "reading",
            40.0,
            {
                "capability": "immersive_reading",
                "session_kind": "immersive_reading",
                "reading_workspace_id": "reading-1",
            },
        ),
        (
            "stale-chat",
            30.0,
            {"capability": "chat", "mastery_path_id": "topic-stale"},
        ),
        (
            "left-workspace",
            20.0,
            {
                "capability": "mastery_path",
                "mastery_path_id": "topic-old",
                "workspace_mode": "",
            },
        ),
    ]
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT 'New conversation',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                compressed_summary TEXT DEFAULT '',
                summary_up_to_msg_id INTEGER DEFAULT 0,
                preferences_json TEXT DEFAULT '{}'
            )
            """
        )
        conn.executemany(
            """
            INSERT INTO sessions (id, title, created_at, updated_at, preferences_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (session_id, session_id, updated_at, updated_at, json.dumps(preferences))
                for session_id, updated_at, preferences in rows
            ],
        )

    store = SQLiteSessionStore(db_path=db_path)
    listed = asyncio.run(store.list_sessions())
    by_id = {row["id"]: row for row in listed}

    assert [row["id"] for row in listed] == [row[0] for row in rows]
    assert by_id["mastery"]["preferences"]["workspace_mode"] == "mastery_path"
    assert by_id["reading"]["preferences"]["workspace_mode"] == "immersive_reading"
    assert "workspace_mode" not in by_id["stale-chat"]["preferences"]
    assert by_id["left-workspace"]["preferences"]["workspace_mode"] == ""
    with sqlite3.connect(db_path) as conn:
        timestamps = dict(conn.execute("SELECT id, updated_at FROM sessions").fetchall())
    assert timestamps == {session_id: updated_at for session_id, updated_at, _ in rows}


@pytest.mark.asyncio
async def test_explicit_workspace_migration_is_idempotent(tmp_path: Path) -> None:
    store = SQLiteSessionStore(db_path=tmp_path / "startup-migration.db")
    with sqlite3.connect(store.db_path) as conn:
        conn.execute(
            """
            INSERT INTO sessions (id, title, created_at, updated_at, preferences_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "late-legacy",
                "late-legacy",
                10.0,
                20.0,
                json.dumps({"capability": "mastery_path", "mastery_path_id": "topic-late"}),
            ),
        )

    assert await store.migrate_workspace_preferences() == 1
    assert await store.migrate_workspace_preferences() == 0
    session = await store.get_session("late-legacy")

    assert session is not None
    assert session["preferences"]["workspace_mode"] == "mastery_path"
    assert session["updated_at"] == 20.0


@pytest.fixture
def store(tmp_path: Path) -> SQLiteSessionStore:
    return SQLiteSessionStore(db_path=tmp_path / "test.db")


def _make_items(*specs):
    """Build notebook entry dicts from (qid, question, is_correct) tuples."""
    items = []
    for qid, question, is_correct in specs:
        items.append(
            {
                "question_id": qid,
                "question": question,
                "question_type": "choice",
                "options": {"A": "opt_a", "B": "opt_b"},
                "user_answer": "A",
                "correct_answer": "B",
                "explanation": "expl",
                "difficulty": "medium",
                "is_correct": is_correct,
            }
        )
    return items


def test_get_session_summaries_batches_counts_and_latest_visible_message(
    store: SQLiteSessionStore,
) -> None:
    first = asyncio.run(store.create_session(title="First", session_id="session-1"))
    second = asyncio.run(store.create_session(title="Second", session_id="session-2"))
    asyncio.run(store.add_message(first["id"], "system", "private setup"))
    asyncio.run(store.add_message(first["id"], "user", "First question"))
    asyncio.run(store.add_message(first["id"], "assistant", "Latest answer"))
    asyncio.run(store.add_message(second["id"], "system", "system only"))

    summaries = asyncio.run(store.get_session_summaries([first["id"], second["id"], first["id"]]))
    by_id = {summary["session_id"]: summary for summary in summaries}

    assert by_id[first["id"]]["message_count"] == 2
    assert by_id[first["id"]]["last_message"] == "Latest answer"
    assert by_id[second["id"]]["message_count"] == 0
    assert by_id[second["id"]]["last_message"] == ""


def test_generic_history_lists_immersive_reading_sessions_with_their_collection(
    store: SQLiteSessionStore,
) -> None:
    """Reading conversations are listed, carrying where they belong.

    They used to be filtered out of history entirely, which left a learner no
    route back to one except by reopening its collection. They are listed now,
    and the sidebar files them under their collection — which only works if
    both routing signals survive the summary, so assert on those rather than
    merely on the row being present.
    """
    chat = asyncio.run(store.create_session(title="Regular chat"))
    reading = asyncio.run(store.create_session(title="Reading conversation"))
    asyncio.run(
        store.update_session_preferences(
            reading["id"],
            {
                "session_kind": "immersive_reading",
                "reading_workspace_id": "rw_private",
            },
        )
    )

    listed = asyncio.run(store.list_sessions())

    assert {row["id"] for row in listed} == {chat["id"], reading["id"]}
    row = next(row for row in listed if row["id"] == reading["id"])
    assert row["preferences"]["session_kind"] == "immersive_reading"
    assert row["preferences"]["reading_workspace_id"] == "rw_private"
    assert row["preferences"]["workspace_mode"] == "immersive_reading"


# ── Notebook entries ──────────────────────────────────────────────


def test_upsert_notebook_entries_persists_all(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session(title="Test"))
    items = _make_items(("q1", "2+2?", False), ("q2", "3+3?", True), ("q3", "5+5?", False))
    upserted = asyncio.run(store.upsert_notebook_entries(session["id"], items))
    assert upserted == 3
    result = asyncio.run(store.list_notebook_entries())
    assert result["total"] == 3
    assert all(e["session_title"] == "Test" for e in result["items"])


def test_notebook_navigation_names_each_entrys_session(store: SQLiteSessionStore) -> None:
    """Navigation can collapse one practice session's questions into a row.

    Each identity row carries the session its entry was recorded in — the
    durable grouping id — while an entry without a session keeps ``None`` so
    it stays an individual row. No answers travel with them.
    """
    session = asyncio.run(store.create_session(title="Physics set", session_id="set-1"))
    asyncio.run(
        store.upsert_notebook_entries(
            session["id"],
            _make_items(("q1", "Q1?", False), ("q2", "Q2?", True)),
        )
    )
    asyncio.run(
        store.upsert_notebook_entries(
            None,
            [
                {
                    "origin_type": "external_import",
                    "origin_ref": "import-a",
                    "question_id": "i1",
                    "question": "Imported?",
                    "question_type": "choice",
                    "user_answer": "A",
                    "correct_answer": "B",
                    "is_correct": False,
                }
            ],
        )
    )

    rows = {row["id"]: row for row in asyncio.run(store.list_notebook_navigation())}
    set_rows = [row for row in rows.values() if row["session_id"] == "set-1"]
    assert sorted(row["question"] for row in set_rows) == ["Q1?", "Q2?"]
    assert all(row["session_title"] == "Physics set" for row in set_rows)
    loose = next(row for row in rows.values() if row["question"] == "Imported?")
    assert loose["session_id"] is None
    assert loose["session_title"] == ""
    assert not any("correct_answer" in row or "user_answer" in row for row in rows.values())


def test_list_notebook_entries_intersects_session_filters(
    store: SQLiteSessionStore,
) -> None:
    session_a = asyncio.run(store.create_session(session_id="session-a"))
    session_b = asyncio.run(store.create_session(session_id="session-b"))
    asyncio.run(
        store.upsert_notebook_entries(
            session_a["id"],
            _make_items(("a1", "A question?", False)),
        )
    )
    asyncio.run(
        store.upsert_notebook_entries(
            session_b["id"],
            _make_items(("b1", "B question?", True)),
        )
    )

    overlap = asyncio.run(
        store.list_notebook_entries(
            session_id=session_a["id"],
            session_ids=[session_a["id"], session_b["id"]],
        )
    )
    disjoint = asyncio.run(
        store.list_notebook_entries(
            session_id=session_a["id"],
            session_ids=[session_b["id"]],
        )
    )
    empty = asyncio.run(store.list_notebook_entries(session_ids=[]))

    assert overlap["total"] == 1
    assert [item["question_id"] for item in overlap["items"]] == ["a1"]
    assert disjoint == {"items": [], "total": 0}
    assert empty == {"items": [], "total": 0}


def test_upsert_notebook_entries_updates_on_conflict(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    sid = session["id"]
    asyncio.run(store.upsert_notebook_entries(sid, _make_items(("q1", "Q?", False))))
    result = asyncio.run(store.list_notebook_entries())
    assert result["items"][0]["is_correct"] is False

    asyncio.run(
        store.upsert_notebook_entries(
            sid,
            [
                {
                    "question_id": "q1",
                    "question": "Q?",
                    "user_answer": "B",
                    "correct_answer": "B",
                    "is_correct": True,
                }
            ],
        )
    )
    result = asyncio.run(store.list_notebook_entries())
    assert result["total"] == 1
    assert result["items"][0]["is_correct"] is True
    assert result["items"][0]["user_answer"] == "B"


def test_upsert_notebook_entries_with_answer_images(store: SQLiteSessionStore) -> None:
    """#1245 — INSERT with user_answer_images must include every schema column.

    The ``notebook_entries`` schema has more columns than the INSERT listed
    historically (notably ``ai_judgment``, added by migration on legacy
    databases). Skipping one produced ``OperationalError: 22 values for 23
    columns`` at the call site. Cover both INSERT branches: a fresh entry
    carrying images, and a re-upsert that only changes ``is_correct`` while
    keeping the stored images.
    """
    session = asyncio.run(store.create_session())
    sid = session["id"]
    images = [
        {
            "id": "img-1",
            "url": "/files/attachments/img-1/answer.png",
            "filename": "answer.png",
            "mime_type": "image/png",
        }
    ]

    asyncio.run(
        store.upsert_notebook_entries(
            sid,
            [
                {
                    "question_id": "q1",
                    "question": "Identify the diagram.",
                    "user_answer": "B",
                    "is_correct": False,
                    "user_answer_images": images,
                }
            ],
        )
    )
    stored = asyncio.run(store.list_notebook_entries())
    assert stored["total"] == 1
    assert stored["items"][0]["user_answer_images"] == images

    # Re-upsert the same key without sending images — stored images must
    # survive (no-images branch must not clobber user_answer_images_json).
    asyncio.run(
        store.upsert_notebook_entries(
            sid,
            [
                {
                    "question_id": "q1",
                    "question": "Identify the diagram.",
                    "user_answer": "A",
                    "is_correct": True,
                }
            ],
        )
    )
    after = asyncio.run(store.list_notebook_entries())["items"][0]
    assert after["is_correct"] is True
    assert after["user_answer"] == "A"
    assert after["user_answer_images"] == images
    # The new column defaults are exposed by _serialize_notebook_entry.
    assert after["bookmarked"] is False
    assert after["followup_session_id"] == ""


def test_upsert_skips_blank_questions(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    items = [
        {"question_id": "q1", "question": "", "is_correct": False},
        {"question_id": "", "question": "Valid?", "is_correct": False},
        {"question_id": "q3", "question": "OK?", "is_correct": False},
    ]
    upserted = asyncio.run(store.upsert_notebook_entries(session["id"], items))
    assert upserted == 1


def test_upsert_unknown_session_raises(store: SQLiteSessionStore) -> None:
    with pytest.raises(ValueError, match="Session not found"):
        asyncio.run(store.upsert_notebook_entries("nope", _make_items(("q1", "Q?", False))))


def test_non_conversation_origin_upserts_without_a_session(
    store: SQLiteSessionStore,
) -> None:
    item = {
        "origin_type": "document_analysis",
        "origin_ref": "book:algebra:page-12",
        "question_id": "q1",
        "question": "What is the slope?",
        "source": "book",
        "material_id": "algebra",
        "is_correct": False,
    }

    assert asyncio.run(store.upsert_notebook_entries(None, [item])) == 1
    item["user_answer"] = "3"
    assert asyncio.run(store.upsert_notebook_entries(None, [item])) == 1

    listing = asyncio.run(store.list_notebook_entries())
    assert listing["total"] == 1
    entry = listing["items"][0]
    assert entry["session_id"] == ""
    assert entry["origin_type"] == "document_analysis"
    assert entry["origin_ref"] == "book:algebra:page-12"
    assert entry["user_answer"] == "3"
    assert asyncio.run(store.list_notebook_entries(session_ids=[]))["total"] == 0


def test_non_conversation_origin_requires_a_stable_reference(
    store: SQLiteSessionStore,
) -> None:
    with pytest.raises(ValueError, match="require origin_ref"):
        asyncio.run(
            store.upsert_notebook_entries(
                None,
                [
                    {
                        "origin_type": "external_import",
                        "question_id": "q1",
                        "question": "Imported?",
                    }
                ],
            )
        )


def test_list_entries_filters_bookmarked(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(
        store.upsert_notebook_entries(
            session["id"],
            _make_items(
                ("q1", "Q1?", False),
                ("q2", "Q2?", True),
            ),
        )
    )
    entries = asyncio.run(store.list_notebook_entries())["items"]
    asyncio.run(store.update_notebook_entry(entries[0]["id"], {"bookmarked": True}))
    bm = asyncio.run(store.list_notebook_entries(bookmarked=True))
    assert bm["total"] == 1
    assert bm["items"][0]["bookmarked"] is True


def test_list_entries_filters_is_correct(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(
        store.upsert_notebook_entries(
            session["id"],
            _make_items(
                ("q1", "Q1?", False),
                ("q2", "Q2?", True),
            ),
        )
    )
    wrong = asyncio.run(store.list_notebook_entries(is_correct=False))
    assert wrong["total"] == 1
    assert wrong["items"][0]["question_id"] == "q1"


def test_ungraded_rows_are_not_listed_as_wrong(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(
        store.upsert_notebook_entries(
            session["id"],
            [
                {
                    "question_id": "wrong",
                    "question": "Wrong?",
                    "is_correct": False,
                    "result": "incorrect",
                },
                {
                    "question_id": "pending",
                    "question": "Pending?",
                    "is_correct": False,
                    "result": "ungraded",
                },
            ],
        )
    )
    wrong = asyncio.run(store.list_notebook_entries(is_correct=False))
    assert [item["question_id"] for item in wrong["items"]] == ["wrong"]
    stats = asyncio.run(store.question_bank_stats())
    assert stats["wrong"] == 1
    assert stats["unresolved"] == 1


def test_notebook_review_metadata_filters_and_transitions(
    store: SQLiteSessionStore,
) -> None:
    session = asyncio.run(store.create_session(title="Sources"))
    asyncio.run(
        store.upsert_notebook_entries(
            session["id"],
            [
                {
                    "question_id": "q1",
                    "question": "Mastery?",
                    "is_correct": False,
                    "source": "mastery_path",
                    "material_id": "path-1",
                    "material_title": "Algebra",
                    "section_id": "kp-1",
                    "section_title": "Equations",
                },
                {
                    "question_id": "q2",
                    "question": "Reading?",
                    "is_correct": True,
                    "source": "immersive_reading",
                    "material_id": "book-1",
                    "material_title": "EPUB",
                    "section_id": "page-1",
                    "section_title": "Page 1",
                },
            ],
        )
    )

    mastery = asyncio.run(
        store.list_notebook_entries(source="mastery_path", material_id="path-1", section_id="kp-1")
    )
    assert mastery["total"] == 1
    entry = mastery["items"][0]
    assert entry["score_trend"] == "new"
    assert entry["resolved"] is False
    assert asyncio.run(store.question_bank_stats())["unresolved"] == 1
    assert asyncio.run(store.list_question_bank_materials()) == [
        {
            "source": "mastery_path",
            "material_id": "path-1",
            "material_title": "Algebra",
            "entry_count": 1,
            "unresolved_count": 1,
        },
        {
            "source": "immersive_reading",
            "material_id": "book-1",
            "material_title": "EPUB",
            "entry_count": 1,
            "unresolved_count": 0,
        },
    ]

    eid = entry["id"]
    assert asyncio.run(store.update_notebook_entry(eid, {"resolved": True}))
    resolved = asyncio.run(store.list_notebook_entries(resolved=True))
    assert {item["id"] for item in resolved["items"]} == {eid, entry["id"] + 1}

    retry = {
        "question_id": "q1",
        "question": "Mastery?",
        "is_correct": True,
        "source": "mastery_path",
        "material_id": "path-1",
        "section_id": "kp-1",
    }
    asyncio.run(store.upsert_notebook_entries(session["id"], [retry]))
    improved = asyncio.run(store.list_notebook_entries(score_trend="improved"))["items"][0]
    assert improved["resolved"] is True

    retry["is_correct"] = False
    asyncio.run(store.upsert_notebook_entries(session["id"], [retry]))
    declined = asyncio.run(store.list_notebook_entries(score_trend="declined"))["items"][0]
    assert declined["resolved"] is False

    asyncio.run(store.upsert_notebook_entries(session["id"], [retry]))
    unchanged = asyncio.run(store.list_notebook_entries(score_trend="unchanged"))["items"][0]
    assert unchanged["resolved"] is False


def test_question_bank_materials_respect_session_scope(store: SQLiteSessionStore) -> None:
    first = asyncio.run(store.create_session(title="Course A"))
    second = asyncio.run(store.create_session(title="Course B"))
    asyncio.run(
        store.upsert_notebook_entries(
            first["id"],
            [
                {
                    "question_id": "q-a",
                    "question": "A?",
                    "is_correct": False,
                    "source": "book",
                    "material_id": "book-a",
                    "material_title": "Book A",
                }
            ],
        )
    )
    asyncio.run(
        store.upsert_notebook_entries(
            second["id"],
            [
                {
                    "question_id": "q-b",
                    "question": "B?",
                    "is_correct": True,
                    "source": "book",
                    "material_id": "book-b",
                    "material_title": "Book B",
                }
            ],
        )
    )

    assert asyncio.run(store.list_question_bank_materials([first["id"]])) == [
        {
            "source": "book",
            "material_id": "book-a",
            "material_title": "Book A",
            "entry_count": 1,
            "unresolved_count": 1,
        }
    ]


def test_update_notebook_entry_bookmark_roundtrip(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(store.upsert_notebook_entries(session["id"], _make_items(("q1", "Q?", False))))
    eid = asyncio.run(store.list_notebook_entries())["items"][0]["id"]
    assert asyncio.run(store.update_notebook_entry(eid, {"bookmarked": True})) is True
    assert asyncio.run(store.get_notebook_entry(eid))["bookmarked"] is True
    assert asyncio.run(store.update_notebook_entry(eid, {"bookmarked": False})) is True
    assert asyncio.run(store.get_notebook_entry(eid))["bookmarked"] is False
    assert asyncio.run(store.update_notebook_entry(99999, {"bookmarked": True})) is False


def test_update_followup_session_id(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(store.upsert_notebook_entries(session["id"], _make_items(("q1", "Q?", False))))
    eid = asyncio.run(store.list_notebook_entries())["items"][0]["id"]
    asyncio.run(store.update_notebook_entry(eid, {"followup_session_id": "sess_fu"}))
    entry = asyncio.run(store.get_notebook_entry(eid))
    assert entry["followup_session_id"] == "sess_fu"


def test_find_notebook_entry(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(store.upsert_notebook_entries(session["id"], _make_items(("q1", "Q?", False))))
    found = asyncio.run(store.find_notebook_entry(session["id"], "q1"))
    assert found is not None
    assert found["question_id"] == "q1"
    assert asyncio.run(store.find_notebook_entry(session["id"], "nope")) is None


def test_delete_notebook_entry(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(
        store.upsert_notebook_entries(
            session["id"],
            _make_items(
                ("q1", "Q1?", False),
                ("q2", "Q2?", False),
            ),
        )
    )
    eid = asyncio.run(store.list_notebook_entries())["items"][0]["id"]
    assert asyncio.run(store.delete_notebook_entry(eid)) is True
    assert asyncio.run(store.list_notebook_entries())["total"] == 1
    assert asyncio.run(store.delete_notebook_entry(99999)) is False


def test_entries_follow_a_session_into_and_out_of_the_recycle_bin(
    store: SQLiteSessionStore,
) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(store.upsert_notebook_entries(session["id"], _make_items(("q1", "Q?", False))))
    assert asyncio.run(store.list_notebook_entries())["total"] == 1

    # A recycled session takes its entries out of view without destroying
    # them, which is what makes the restore below whole.
    asyncio.run(store.soft_delete_session(session["id"]))
    assert asyncio.run(store.list_notebook_entries())["total"] == 0
    assert asyncio.run(store.restore_session(session["id"]))
    assert asyncio.run(store.list_notebook_entries())["total"] == 1

    asyncio.run(store.soft_delete_session(session["id"]))
    assert asyncio.run(store.hard_delete_session(session["id"]))
    detached = asyncio.run(store.list_notebook_entries())
    assert detached["total"] == 1
    assert detached["items"][0]["session_id"] == ""
    assert detached["items"][0]["origin_ref"] == session["id"]


def test_bank_counts_skip_entries_of_recycled_sessions(store: SQLiteSessionStore) -> None:
    """The rail's counts, material chips and category badges match the list."""
    kept = asyncio.run(store.create_session())
    recycled = asyncio.run(store.create_session())
    category = asyncio.run(store.create_category("Algebra"))
    for session, material in ((kept, "book-a"), (recycled, "book-b")):
        item = _make_items(("q1", "Q?", False))[0]
        item.update(material_id=material, material_title=material)
        asyncio.run(store.upsert_notebook_entries(session["id"], [item]))
        entry = asyncio.run(store.find_notebook_entry(session["id"], "q1"))
        asyncio.run(store.update_notebook_entry(entry["id"], {"bookmarked": True}))
        asyncio.run(store.add_entry_to_category(entry["id"], category["id"]))

    asyncio.run(store.soft_delete_session(recycled["id"]))

    assert asyncio.run(store.list_notebook_entries())["total"] == 1
    assert asyncio.run(store.question_bank_stats()) == {
        "total": 1,
        "wrong": 1,
        "unresolved": 1,
        "bookmarked": 1,
        "uncategorized": 0,
    }
    materials = asyncio.run(store.list_question_bank_materials())
    assert [m["material_id"] for m in materials] == ["book-a"]
    assert asyncio.run(store.list_categories())[0]["entry_count"] == 1
    # Scoped counts (a course's sessions) follow the same rule.
    scope = [kept["id"], recycled["id"]]
    assert asyncio.run(store.question_bank_stats(scope))["total"] == 1
    assert asyncio.run(store.list_categories(scope))[0]["entry_count"] == 1

    assert asyncio.run(store.restore_session(recycled["id"]))
    assert asyncio.run(store.question_bank_stats())["total"] == 2
    assert len(asyncio.run(store.list_question_bank_materials())) == 2
    assert asyncio.run(store.list_categories())[0]["entry_count"] == 2


def test_entries_keep_provenance_when_a_session_is_deleted_outright(
    store: SQLiteSessionStore,
) -> None:
    """Deleting a chat removes navigation without deleting learning evidence."""
    session = asyncio.run(store.create_session())
    asyncio.run(store.upsert_notebook_entries(session["id"], _make_items(("q1", "Q?", False))))
    assert asyncio.run(store.list_notebook_entries())["total"] == 1

    assert asyncio.run(store.delete_session(session["id"]))

    listing = asyncio.run(store.list_notebook_entries())
    assert listing["total"] == 1
    assert listing["items"][0]["session_id"] == ""
    assert listing["items"][0]["origin_type"] == "conversation"
    assert listing["items"][0]["origin_ref"] == session["id"]
    assert asyncio.run(store.list_deleted_sessions()) == []
    assert asyncio.run(store.restore_session(session["id"])) is False


# ── Categories ────────────────────────────────────────────────────


def test_category_crud(store: SQLiteSessionStore) -> None:
    cat = asyncio.run(store.create_category("Math"))
    assert cat["name"] == "Math"
    cats = asyncio.run(store.list_categories())
    assert len(cats) == 1
    assert cats[0]["entry_count"] == 0

    asyncio.run(store.rename_category(cat["id"], "Algebra"))
    cats = asyncio.run(store.list_categories())
    assert cats[0]["name"] == "Algebra"

    asyncio.run(store.delete_category(cat["id"]))
    assert asyncio.run(store.list_categories()) == []


def test_entry_category_association(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(store.upsert_notebook_entries(session["id"], _make_items(("q1", "Q?", False))))
    eid = asyncio.run(store.list_notebook_entries())["items"][0]["id"]
    cat = asyncio.run(store.create_category("Physics"))

    assert asyncio.run(store.add_entry_to_category(eid, cat["id"])) is True
    entry = asyncio.run(store.get_notebook_entry(eid))
    assert len(entry["categories"]) == 1
    assert entry["categories"][0]["name"] == "Physics"

    by_cat = asyncio.run(store.list_notebook_entries(category_id=cat["id"]))
    assert by_cat["total"] == 1

    asyncio.run(store.remove_entry_from_category(eid, cat["id"]))
    assert asyncio.run(store.get_entry_categories(eid)) == []


def test_category_cascade_on_entry_delete(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(store.upsert_notebook_entries(session["id"], _make_items(("q1", "Q?", False))))
    eid = asyncio.run(store.list_notebook_entries())["items"][0]["id"]
    cat = asyncio.run(store.create_category("History"))
    asyncio.run(store.add_entry_to_category(eid, cat["id"]))
    asyncio.run(store.delete_notebook_entry(eid))
    cats = asyncio.run(store.list_categories())
    assert cats[0]["entry_count"] == 0


# ── Turn deletion / parent-pointer splicing ───────────────────────


def _seed_chat(store: SQLiteSessionStore, turns: int) -> tuple[str, list[int]]:
    """Seed a linear multi-turn chat; returns (session_id, message_ids) where
    message_ids alternate user/assistant per turn."""
    session = asyncio.run(store.create_session())
    sid = session["id"]
    ids: list[int] = []
    parent: int | None = None
    for i in range(turns):
        uid = asyncio.run(store.add_message(sid, "user", f"q{i + 1}", parent_message_id=parent))
        ids.append(uid)
        aid = asyncio.run(store.add_message(sid, "assistant", f"a{i + 1}", parent_message_id=uid))
        ids.append(aid)
        parent = aid
    return sid, ids


def test_delete_first_turn_reparents_descendants(store: SQLiteSessionStore) -> None:
    sid, ids = _seed_chat(store, turns=2)
    u1, _a1, u2, a2 = ids

    result = asyncio.run(store.delete_turn_by_message(sid, u1))
    assert result["deleted"] is True

    remaining = asyncio.run(store.get_messages(sid))
    assert [m["content"] for m in remaining] == ["q2", "a2"]
    assert remaining[0]["parent_message_id"] is None
    assert remaining[1]["parent_message_id"] == u2
    # The surviving chain is fully connected root → leaf.
    path = asyncio.run(store.get_message_path(sid, a2))
    assert [m["content"] for m in path] == ["q2", "a2"]


def test_delete_middle_turn_keeps_chain_connected(store: SQLiteSessionStore) -> None:
    sid, ids = _seed_chat(store, turns=3)
    u1, a1, u2, _a2, u3, a3 = ids

    result = asyncio.run(store.delete_turn_by_message(sid, u2))
    assert result["deleted"] is True

    remaining = asyncio.run(store.get_messages(sid))
    assert [m["content"] for m in remaining] == ["q1", "a1", "q3", "a3"]
    by_content = {m["content"]: m for m in remaining}
    assert by_content["q3"]["parent_message_id"] == a1

    path = asyncio.run(store.get_message_path(sid, a3))
    assert [m["content"] for m in path] == ["q1", "a1", "q3", "a3"]
    # u1 stays the session root.
    assert by_content["q1"]["parent_message_id"] is None
    assert by_content["q1"]["id"] == u1


def test_delete_last_turn_leaves_prefix_intact(store: SQLiteSessionStore) -> None:
    sid, ids = _seed_chat(store, turns=2)
    _u1, a1, u2, _a2 = ids

    result = asyncio.run(store.delete_turn_by_message(sid, u2))
    assert result["deleted"] is True

    remaining = asyncio.run(store.get_messages(sid))
    assert [m["content"] for m in remaining] == ["q1", "a1"]
    assert remaining[0]["parent_message_id"] is None
    assert remaining[1]["parent_message_id"] == remaining[0]["id"]
    assert remaining[1]["id"] == a1


def _seed_turns_with_parked_second(
    store: SQLiteSessionStore, *, stamp: bool = True
) -> dict[str, object]:
    """Seed the real lifecycle order: turn row first, then its user row.

    Turn 1 is completed; turn 2 is parked on ``waiting_input`` with no
    assistant row. ``stamp=False`` simulates legacy rows persisted before
    ``metadata.turn_id`` existed; production writes it (executor.py).
    """
    sid = asyncio.run(store.create_session())["id"]
    t1 = asyncio.run(store.begin_turn(sid, capability="chat"))
    u1 = asyncio.run(
        store.add_message(sid, "user", "q1", metadata={"turn_id": t1["id"]} if stamp else None)
    )
    a1 = asyncio.run(store.add_message(sid, "assistant", "a1", parent_message_id=u1))
    asyncio.run(store.link_turn_message(t1["id"], a1))
    asyncio.run(store.transition_turn(t1["id"], "completed", expected_status="running"))
    t2 = asyncio.run(store.begin_turn(sid, capability="chat"))
    u2 = asyncio.run(
        store.add_message(sid, "user", "q2", metadata={"turn_id": t2["id"]} if stamp else None)
    )
    asyncio.run(store.transition_turn(t2["id"], "waiting_input", expected_status="running"))
    return {"sid": sid, "t1": t1["id"], "u1": u1, "a1": a1, "t2": t2["id"], "u2": u2}


def test_delete_completed_turn_message_leaves_waiting_turn_intact(
    store: SQLiteSessionStore,
) -> None:
    ids = _seed_turns_with_parked_second(store)

    result = asyncio.run(store.delete_turn_by_message(str(ids["sid"]), int(ids["u1"])))

    assert result["deleted"] is True
    assert result["turn_id"] == ids["t1"]
    assert asyncio.run(store.get_turn(str(ids["t1"]))) is None
    parked = asyncio.run(store.get_turn(str(ids["t2"])))
    assert parked is not None
    assert parked["status"] == "waiting_input"
    remaining = asyncio.run(store.get_messages(str(ids["sid"])))
    assert [m["content"] for m in remaining] == ["q2"]


def test_delete_message_of_active_turn_is_refused(store: SQLiteSessionStore) -> None:
    ids = _seed_turns_with_parked_second(store)

    result = asyncio.run(store.delete_turn_by_message(str(ids["sid"]), int(ids["u2"])))

    assert result["deleted"] is False
    assert result["was_active"] is True
    assert result["turn_id"] == ids["t2"]
    parked = asyncio.run(store.get_turn(str(ids["t2"])))
    assert parked is not None
    assert parked["status"] == "waiting_input"
    remaining = asyncio.run(store.get_messages(str(ids["sid"])))
    assert [m["content"] for m in remaining] == ["q1", "a1", "q2"]


def test_delete_regenerated_assistant_message_resolves_its_own_turn(
    store: SQLiteSessionStore,
) -> None:
    # Regeneration writes a new turn row and assistant row after the original
    # user row; a completed intermediate turn also exists, so ordering alone
    # would attribute the assistant row to the wrong turn. Its own turn link
    # must win.
    sid = asyncio.run(store.create_session())["id"]
    t1 = asyncio.run(store.begin_turn(sid, capability="chat"))
    u1 = asyncio.run(store.add_message(sid, "user", "q1", metadata={"turn_id": t1["id"]}))
    a1 = asyncio.run(store.add_message(sid, "assistant", "a1", parent_message_id=u1))
    asyncio.run(store.link_turn_message(t1["id"], a1))
    asyncio.run(store.transition_turn(t1["id"], "completed", expected_status="running"))
    t2 = asyncio.run(store.begin_turn(sid, capability="chat"))
    u2 = asyncio.run(store.add_message(sid, "user", "q2", metadata={"turn_id": t2["id"]}))
    a2 = asyncio.run(store.add_message(sid, "assistant", "a2", parent_message_id=u2))
    asyncio.run(store.link_turn_message(t2["id"], a2))
    asyncio.run(store.transition_turn(t2["id"], "completed", expected_status="running"))
    t3 = asyncio.run(store.begin_turn(sid, capability="chat"))
    a3 = asyncio.run(store.add_message(sid, "assistant", "a1-regen", parent_message_id=u1))
    asyncio.run(store.link_turn_message(t3["id"], a3))
    asyncio.run(store.transition_turn(t3["id"], "completed", expected_status="running"))

    result = asyncio.run(store.delete_turn_by_message(sid, a3))

    assert result["deleted"] is True
    assert result["turn_id"] == t3["id"]
    assert asyncio.run(store.get_turn(t1["id"])) is not None
    assert asyncio.run(store.get_turn(t2["id"])) is not None
    assert asyncio.run(store.get_turn(t3["id"])) is None
    remaining = asyncio.run(store.get_messages(sid))
    assert [m["content"] for m in remaining] == ["q1", "a1", "q2", "a2"]
    assert remaining[1]["parent_message_id"] == u1
    assert remaining[3]["parent_message_id"] == u2


def test_delete_unanswered_user_does_not_pair_with_another_branch(
    store: SQLiteSessionStore,
) -> None:
    sid = asyncio.run(store.create_session())["id"]
    t1 = asyncio.run(store.begin_turn(sid, capability="chat"))
    u1 = asyncio.run(store.add_message(sid, "user", "unanswered", metadata={"turn_id": t1["id"]}))
    asyncio.run(store.transition_turn(t1["id"], "failed", expected_status="running"))
    u2 = asyncio.run(store.add_message(sid, "user", "other question", parent_message_id=None))
    a2 = asyncio.run(store.add_message(sid, "assistant", "other answer", parent_message_id=u2))

    result = asyncio.run(store.delete_turn_by_message(sid, u1))

    assert result["deleted"] is True
    assert [m["id"] for m in asyncio.run(store.get_messages(sid))] == [u2, a2]


def test_delete_regenerated_answer_leaves_parked_turn_and_shared_question(
    store: SQLiteSessionStore,
) -> None:
    sid = asyncio.run(store.create_session())["id"]
    t1 = asyncio.run(store.begin_turn(sid, capability="chat"))
    u1 = asyncio.run(store.add_message(sid, "user", "q1", metadata={"turn_id": t1["id"]}))
    a1 = asyncio.run(store.add_message(sid, "assistant", "a1", parent_message_id=u1))
    asyncio.run(store.link_turn_message(t1["id"], a1))
    asyncio.run(store.transition_turn(t1["id"], "completed", expected_status="running"))
    regenerated_turn = asyncio.run(store.begin_turn(sid, capability="chat"))
    regenerated = asyncio.run(
        store.add_message(sid, "assistant", "regenerated", parent_message_id=u1)
    )
    asyncio.run(store.link_turn_message(regenerated_turn["id"], regenerated))
    asyncio.run(
        store.transition_turn(regenerated_turn["id"], "completed", expected_status="running")
    )
    waiting = asyncio.run(store.begin_turn(sid, capability="ask_questions"))
    asyncio.run(store.add_message(sid, "user", "q2", metadata={"turn_id": waiting["id"]}))
    asyncio.run(store.transition_turn(waiting["id"], "waiting_input", expected_status="running"))

    result = asyncio.run(store.delete_turn_by_message(sid, regenerated))

    assert result["deleted"] is True
    assert [m["content"] for m in asyncio.run(store.get_messages(sid))] == ["q1", "a1", "q2"]
    assert asyncio.run(store.get_turn(t1["id"])) is not None
    parked = asyncio.run(store.get_turn(waiting["id"]))
    assert parked is not None
    assert parked["status"] == "waiting_input"


def test_delete_legacy_message_uses_ordering_fallback(store: SQLiteSessionStore) -> None:
    ids = _seed_turns_with_parked_second(store, stamp=False)

    result = asyncio.run(store.delete_turn_by_message(str(ids["sid"]), int(ids["u1"])))

    assert result["deleted"] is True
    assert result["turn_id"] == ids["t1"]
    assert asyncio.run(store.get_turn(str(ids["t1"]))) is None
    parked = asyncio.run(store.get_turn(str(ids["t2"])))
    assert parked is not None
    assert parked["status"] == "waiting_input"
    remaining = asyncio.run(store.get_messages(str(ids["sid"])))
    assert [message["id"] for message in remaining] == [ids["u2"]]


@pytest.mark.parametrize("delete_role", ["user", "assistant"])
def test_delete_migrated_legacy_pair_leaves_later_turn_intact(
    store: SQLiteSessionStore,
    delete_role: str,
) -> None:
    sid, ids = _seed_chat(store, turns=2)
    # Recreate the historical schema without branch pointers, then reopen it
    # through the actual migration before exercising message deletion.
    with store._connect() as conn:
        conn.execute("DROP INDEX idx_messages_parent")
        conn.execute("ALTER TABLE messages DROP COLUMN parent_message_id")
    migrated = SQLiteSessionStore(db_path=store.db_path)
    messages = asyncio.run(migrated.get_messages(sid))
    assert messages[1]["parent_message_id"] == ids[0]

    target = ids[0] if delete_role == "user" else ids[1]
    assert asyncio.run(migrated.delete_turn_by_message(sid, target))["deleted"] is True
    remaining = asyncio.run(migrated.get_messages(sid))
    assert [message["id"] for message in remaining] == ids[2:]
    assert remaining[0]["parent_message_id"] is None
    assert remaining[1]["parent_message_id"] == ids[2]


def test_delete_explicit_root_assistant_does_not_guess_a_user(
    store: SQLiteSessionStore,
) -> None:
    sid, ids = _seed_chat(store, turns=1)
    root_answer = asyncio.run(
        store.add_message(sid, "assistant", "root answer", parent_message_id=None)
    )

    assert asyncio.run(store.delete_turn_by_message(sid, root_answer))["deleted"] is True
    assert [message["id"] for message in asyncio.run(store.get_messages(sid))] == ids


# ── Context messages ──────────────────────────────────────────────


_ASK_USER_EVENTS = [
    {"type": "content", "content": "streamed delta", "metadata": {}},
    {
        "type": "tool_result",
        "metadata": {
            "tool_metadata": {"ask_user": {"questions": [{"id": "level", "prompt": "Your level?"}]}}
        },
    },
    {
        "type": "progress",
        "metadata": {
            "ask_user_resolved": True,
            "answers": [{"questionId": "level", "text": "Beginner"}],
        },
    },
]


def _add_ask_user_turn(store: SQLiteSessionStore, session_id: str) -> None:
    asyncio.run(store.add_message(session_id, "user", "Plan my study"))
    asyncio.run(
        store.add_message(session_id, "assistant", "Here is a plan", events=_ASK_USER_EVENTS)
    )


def test_context_messages_carry_ask_user_events(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    _add_ask_user_turn(store, session["id"])

    messages = asyncio.run(store.get_messages_for_context(session["id"]))

    assert [m["role"] for m in messages] == ["user", "assistant"]
    # Streamed deltas are dropped; only the ask_user exchange survives, so a
    # later turn can see which questions the learner already answered.
    assert [e["type"] for e in messages[1]["events"]] == ["tool_result", "progress"]


def test_context_messages_carry_private_metadata(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    state = {"reasoning_content": "private reasoning"}
    asyncio.run(
        store.add_message(
            session["id"],
            "assistant",
            "A direct answer",
            metadata={"provider_response_state": state},
        )
    )

    messages = asyncio.run(store.get_messages_for_context(session["id"]))

    assert messages[0]["metadata"]["provider_response_state"] == state

    public_detail = asyncio.run(store.get_session_with_messages(session["id"]))
    assert public_detail is not None
    assert "provider_response_state" not in public_detail["messages"][0]["metadata"]


def test_branch_context_messages_carry_ask_user_events(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    _add_ask_user_turn(store, session["id"])
    leaf = asyncio.run(store.add_message(session["id"], "user", "Still not right"))

    messages = asyncio.run(store.get_messages_for_context(session["id"], leaf_message_id=leaf))

    assert [e["type"] for e in messages[1]["events"]] == ["tool_result", "progress"]


def test_branch_context_messages_carry_private_metadata(store: SQLiteSessionStore) -> None:
    session = asyncio.run(store.create_session())
    asyncio.run(store.add_message(session["id"], "user", "Question"))
    state = {"reasoning_content": "branch reasoning"}
    leaf = asyncio.run(
        store.add_message(
            session["id"],
            "assistant",
            "A branched answer",
            metadata={"provider_response_state": state},
        )
    )

    messages = asyncio.run(store.get_messages_for_context(session["id"], leaf_message_id=leaf))

    assert messages[-1]["metadata"]["provider_response_state"] == state


def test_schema_setup_takes_the_windows_lock_without_fcntl(tmp_path, monkeypatch) -> None:
    # Workers opening the store together race the WAL switch ("database is
    # locked") and CREATE TRIGGER ("already exists") unless setup is
    # serialized across processes on Windows too.
    import deeptutor.services.session.migration_lock as module

    calls: list[int] = []

    def locking(_fileno: int, mode: int, length: int) -> None:
        assert length == 1
        calls.append(mode)

    monkeypatch.setattr(module, "fcntl", None)
    monkeypatch.setattr(
        module,
        "msvcrt",
        SimpleNamespace(LK_LOCK=1, LK_UNLCK=0, locking=locking),
        raising=False,
    )

    SQLiteSessionStore(tmp_path / "chat_history.db")

    assert calls == [1, 0]


def _msvcrt_failing_first_lock(calls: list[int], error: OSError) -> SimpleNamespace:
    def locking(_fileno: int, mode: int, length: int) -> None:
        calls.append(mode)
        if calls == [1]:
            raise error

    return SimpleNamespace(LK_LOCK=1, LK_UNLCK=0, locking=locking)


def test_windows_schema_lock_keeps_waiting_after_lk_lock_gives_up(tmp_path, monkeypatch) -> None:
    # LK_LOCK raises EDEADLK after about ten seconds, but another worker's
    # one-time upgrade of a large database can hold the lock for longer.
    import deeptutor.services.session.migration_lock as module

    calls: list[int] = []
    timeout = OSError(errno.EDEADLK, "Resource deadlock avoided")
    monkeypatch.setattr(module, "fcntl", None)
    monkeypatch.setattr(module, "msvcrt", _msvcrt_failing_first_lock(calls, timeout), raising=False)

    SQLiteSessionStore(tmp_path / "chat_history.db")

    assert calls == [1, 1, 0]


def test_windows_schema_lock_raises_other_lock_errors(tmp_path, monkeypatch) -> None:
    import deeptutor.services.session.migration_lock as module

    calls: list[int] = []
    denied = OSError(errno.EACCES, "Permission denied")
    monkeypatch.setattr(module, "fcntl", None)
    monkeypatch.setattr(module, "msvcrt", _msvcrt_failing_first_lock(calls, denied), raising=False)

    with pytest.raises(OSError) as exc_info:
        SQLiteSessionStore(tmp_path / "chat_history.db")

    assert exc_info.value.errno == errno.EACCES
    assert calls == [1]


@pytest.mark.asyncio
async def test_source_projection_skips_ui_trace_and_preserves_branch_and_snapshot(
    tmp_path, monkeypatch
):
    from deeptutor.services.session.source_inventory import load_source_user_messages

    store = SQLiteSessionStore(tmp_path / "sources.db")
    sid = (await store.create_session())["id"]
    snapshot = {"historyReferences": ["history"], "data": "café"}
    attachments = [{"mime_type": "text/plain", "extracted_text": "source"}]
    root = await store.add_message(
        sid,
        "user",
        "first",
        attachments=attachments,
        metadata={"request_snapshot": snapshot, "other": "not needed"},
    )
    answer = await store.add_message(sid, "assistant", "answer", parent_message_id=root)
    turn = await store.begin_turn(sid)
    await store.link_turn_message(turn["id"], answer)
    sibling = await store.add_message(sid, "user", "sibling", parent_message_id=answer)
    leaf = await store.add_message(sid, "user", "edit", parent_message_id=answer)
    with store._connect() as conn:
        conn.execute("UPDATE messages SET metadata_json='' WHERE id=?", (leaf,))

    def reject_trace(*args):
        pytest.fail("source preparation must not load UI trace previews")

    monkeypatch.setattr(store, "_canonical_trace_preview_sync", reject_trace)
    branch = await load_source_user_messages(store, sid, leaf)
    assert [row["id"] for row in branch] == [root, leaf]
    assert branch[0]["attachments"] == attachments
    assert branch[0]["metadata"] == {"request_snapshot": snapshot}
    assert not branch[1]["metadata"].get("request_snapshot")
    assert [row["id"] for row in await load_source_user_messages(store, sid, None)] == [
        root,
        sibling,
        leaf,
    ]
