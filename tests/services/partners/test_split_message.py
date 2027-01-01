"""Regression tests for partners.helpers.split_message."""

from __future__ import annotations

from deeptutor.partners.helpers import split_message


def test_split_message_nonpositive_max_len_returns_unsplit() -> None:
    content = "hello world"
    assert split_message(content, max_len=0) == [content]
    assert split_message(content, max_len=-1) == [content]


def test_split_message_normal_path() -> None:
    chunks = split_message("aaa\nbbb\nccc", max_len=5)
    assert chunks
    assert all(len(c) <= 5 for c in chunks)


def test_split_message_keeps_indentation_after_line_break() -> None:
    content = "def add(a, b):\n    total = a + b\n    return total"

    chunks = split_message(content, max_len=35)

    assert chunks == ["def add(a, b):\n    total = a + b", "    return total"]


def test_split_message_never_emits_blank_chunks() -> None:
    # Channels reject whitespace-only messages, so indentation alone must not
    # become a chunk, neither before a long word nor at the end.
    assert split_message("ab\n    " + "x" * 10, max_len=8) == ["ab", "    xxxx", "xxxxxx"]
    assert split_message("aaaa\n\n    ", max_len=6) == ["aaaa\n"]
