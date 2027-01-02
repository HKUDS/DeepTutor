from __future__ import annotations

import asyncio
import sqlite3

import pytest

from deeptutor.services.session.sqlite_store import SQLiteSessionStore


def run(coro):
    return asyncio.run(coro)


def test_searches_full_visible_transcript_and_returns_latest_match(tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "history.db")
    session = run(store.create_session(title="Probability notes", session_id="native"))
    first_id = run(store.add_message(session["id"], "user", "Explain Bayes theorem slowly"))
    latest_id = run(store.add_message(session["id"], "assistant", "A later BAYES theorem recap"))
    run(store.add_message(session["id"], "system", "Bayes provider metadata"))

    result = run(store.search_sessions("bayes", limit=10, offset=0))

    assert result["total"] == 1
    [match] = result["sessions"]
    assert match["session_id"] == "native"
    assert match["match_message_id"] == latest_id
    assert match["match_message_id"] != first_id
    assert match["match_role"] == "assistant"
    assert "BAYES theorem" in match["match_excerpt"]
    assert len(match["match_excerpt"]) <= 320


def test_excerpt_keeps_the_complete_match_at_the_end_of_a_long_message(tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "history.db")
    session = run(store.create_session(title="Notes", session_id="long"))
    phrase = "Gaussian elimination " * 8 + "with partial pivoting"
    run(store.add_message(session["id"], "assistant", "context " * 60 + phrase))

    result = run(store.search_sessions(phrase.lower()))

    [match] = result["sessions"]
    excerpt = match["match_excerpt"]
    assert len(excerpt) <= 320
    assert excerpt.startswith("…")
    assert excerpt.endswith(phrase)


def test_search_is_literal_paginated_and_preserves_history_visibility(tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "history.db")
    first = run(store.create_session(title="100%_literal", session_id="first"))
    second = run(store.create_session(title="Second", session_id="second"))
    archived = run(store.create_session(title="Archived", session_id="archived"))
    imported = run(store.create_session(title="Imported", session_id="imported_codex_hidden"))
    run(store.add_message(second["id"], "user", "also 100%_literal here"))
    run(store.add_message(archived["id"], "assistant", "100%_literal archived match"))
    run(store.update_session_preferences(archived["id"], {"archived": True}))
    run(store.add_message(imported["id"], "user", "100%_literal imported match"))

    with sqlite3.connect(store.db_path) as conn:
        conn.executemany(
            "UPDATE sessions SET updated_at = ? WHERE id = ?",
            [(40, first["id"]), (30, second["id"]), (20, archived["id"])],
        )

    first_page = run(store.search_sessions("%_", limit=2, offset=0))
    second_page = run(store.search_sessions("%_", limit=2, offset=2))

    assert first_page["total"] == 3
    assert [row["session_id"] for row in first_page["sessions"]] == ["first", "second"]
    assert first_page["sessions"][0]["match_message_id"] is None
    assert first_page["sessions"][0]["match_excerpt"] == "100%_literal"
    assert [row["session_id"] for row in second_page["sessions"]] == ["archived"]
    assert second_page["sessions"][0]["preferences"]["archived"] is True


@pytest.mark.parametrize(
    ("query", "expected_session", "expected_excerpt"),
    [
        ("теорема", "ru", "Теорема Байеса"),  # title
        ("ПРИВЕТ", "ru", "Привет"),  # message text
        ("übungen", "de", "Übungen zur Analysis"),  # title
        ("ändere", "de", "Ändere die Reihenfolge"),  # message text
    ],
)
def test_search_matches_non_ascii_text_regardless_of_case(
    tmp_path, query: str, expected_session: str, expected_excerpt: str
) -> None:
    """SQLite folds ASCII case only; "теорема" must still find "Теорема"."""
    store = SQLiteSessionStore(tmp_path / "history.db")
    russian = run(store.create_session(title="Теорема Байеса", session_id="ru"))
    run(store.add_message(russian["id"], "user", "Привет! Объясни подробно"))
    german = run(store.create_session(title="Übungen zur Analysis", session_id="de"))
    run(store.add_message(german["id"], "assistant", "Ändere die Reihenfolge der Integration"))
    run(store.create_session(title="Unrelated", session_id="other"))

    result = run(store.search_sessions(query, limit=10, offset=0))

    assert result["total"] == 1
    [match] = result["sessions"]
    assert match["session_id"] == expected_session
    assert expected_excerpt in match["match_excerpt"]


@pytest.mark.parametrize(("query", "text"), [("STRASSE", "Straße"), ("Straße", "STRASSE")])
def test_search_casefolds_titles_and_messages_symmetrically(tmp_path, query, text):
    store = SQLiteSessionStore(tmp_path / "history.db")
    run(store.create_session(title=text, session_id="title"))
    run(store.create_session(title="Note", session_id="message"))
    run(store.add_message("message", "user", text))

    result = run(store.search_sessions(query, limit=10, offset=0))

    assert result["total"] == 2
    assert {item["session_id"] for item in result["sessions"]} == {"title", "message"}
    assert all(text in item["match_excerpt"] for item in result["sessions"])


@pytest.mark.parametrize(("query_word", "word"), [("STRASSE", "Straße"), ("Straße", "STRASSE")])
def test_excerpt_keeps_long_match_when_casefold_changes_the_word(tmp_path, query_word, word):
    store = SQLiteSessionStore(tmp_path / "history.db")
    run(store.create_session(title="Notes", session_id="directions"))
    suffix = " zum Bahnhof" * 15
    phrase = word + suffix
    run(store.add_message("directions", "user", "Kontext " * 80 + phrase + " weiter" * 80))

    [match] = run(store.search_sessions(query_word + suffix))["sessions"]

    assert phrase in match["match_excerpt"]
    assert len(match["match_excerpt"]) <= 320


def test_search_excerpt_finds_a_match_after_text_that_changes_length_when_folded(
    tmp_path,
) -> None:
    """Folding "ß" to "ss" shifts positions, so the folded match is mapped back."""
    store = SQLiteSessionStore(tmp_path / "history.db")
    session = run(store.create_session(title="Notizen", session_id="de"))
    run(store.add_message(session["id"], "user", "Straße " * 200 + "ÜBUNGEN " + "tail " * 210))

    result = run(store.search_sessions("übungen", limit=10, offset=0))

    assert result["total"] == 1
    assert "ÜBUNGEN" in result["sessions"][0]["match_excerpt"]


def test_search_ignores_system_only_matches_and_empty_queries(tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "history.db")
    session = run(store.create_session(title="Unrelated", session_id="system-only"))
    run(store.add_message(session["id"], "system", "private needle"))

    assert run(store.search_sessions("needle")) == {"sessions": [], "total": 0}
    assert run(store.search_sessions("   ")) == {"sessions": [], "total": 0}


def test_search_skips_sessions_in_the_recycle_bin(tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "history.db")
    kept = run(store.create_session(title="Bayes notes", session_id="kept"))
    recycled = run(store.create_session(title="Bayes draft", session_id="recycled"))
    run(store.add_message(recycled["id"], "user", "Explain Bayes theorem"))
    run(store.soft_delete_session(recycled["id"]))

    result = run(store.search_sessions("bayes"))

    assert result["total"] == 1
    assert [row["session_id"] for row in result["sessions"]] == [kept["id"]]

    run(store.restore_session(recycled["id"]))
    assert run(store.search_sessions("bayes"))["total"] == 2
