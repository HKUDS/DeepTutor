"""Bucketing of block generator failures."""

from __future__ import annotations

from deeptutor.book.blocks.base import _classify_failure


def test_stalled_stream_is_a_timeout() -> None:
    assert _classify_failure("stream stalled for more than 90 seconds") == "timeout"


def test_not_installed_is_not_a_timeout() -> None:
    assert _classify_failure("claude-agent-sdk is not installed.") != "timeout"
