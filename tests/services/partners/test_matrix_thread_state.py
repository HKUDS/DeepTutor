"""Joined-thread state, which must work without the Matrix extra installed."""

from __future__ import annotations

import json

import pytest

from deeptutor.partners.matrix_threads import JoinedThreads, thread_session_key


def test_oldest_thread_is_dropped_at_the_limit(tmp_path):
    path = tmp_path / "threads.json"
    threads = JoinedThreads(path, limit=2)
    threads.join("!r", "$1")
    threads.join("!r", "$2")
    threads.join("!r", "$1")
    threads.join("!r", "$3")

    for state in (threads, JoinedThreads(path, limit=2)):
        assert [("!r", root) in state for root in ("$1", "$2", "$3")] == [True, False, True]


@pytest.mark.parametrize("content", ["{", "[]", '{"threads": 1}', '{"threads": [["!r"], 3]}'])
def test_damaged_state_starts_empty_and_can_be_rewritten(tmp_path, content):
    path = tmp_path / "threads.json"
    path.write_text(content, encoding="utf-8")

    JoinedThreads(path).join("!r", "$1")

    assert json.loads(path.read_text(encoding="utf-8")) == {"threads": [["!r", "$1"]]}


def test_unwritable_state_does_not_stop_the_thread(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    threads = JoinedThreads(blocker / "threads.json")

    threads.join("!r", "$1")

    assert ("!r", "$1") in threads


def test_session_keys_do_not_collide_after_file_name_folding():
    assert thread_session_key("!r", "$a/b") != thread_session_key("!r", "$a_b")
