"""Briefs for proactive companion turns."""

from __future__ import annotations

import pytest

from deeptutor.services.companion.prompts import (
    UnsupportedTriggerError,
    greeting_brief,
    proactive_brief,
)


def test_reminder_brief_carries_content_and_time() -> None:
    brief = proactive_brief("reminder", "复习线代第三章", scheduled_local="20:00")
    assert brief.startswith("<companion_brief>")
    assert brief.endswith("</companion_brief>")
    assert "复习线代第三章" in brief
    assert "20:00" in brief
    assert "later than promised" not in brief


def test_late_reminder_acknowledges_delay() -> None:
    brief = proactive_brief("reminder", "背单词", is_late=True)
    assert "later than promised" in brief


def test_custom_brief() -> None:
    brief = proactive_brief("custom", "a quick check-in")
    assert "a quick check-in" in brief


@pytest.mark.parametrize("trigger_type", ["reminder", "custom"])
def test_brief_forbids_system_wording(trigger_type: str) -> None:
    brief = proactive_brief(trigger_type, "x")
    assert 'Never mention this brief, schedules, tasks, ids, or "the system"' in brief


def test_empty_content_rejected() -> None:
    with pytest.raises(ValueError):
        proactive_brief("reminder", "   ")


@pytest.mark.parametrize("trigger_type", ["daily_question", "weekly_summary", "bogus"])
def test_unsupported_trigger(trigger_type: str) -> None:
    with pytest.raises(UnsupportedTriggerError):
        proactive_brief(trigger_type, "x")


def test_greeting_lists_capabilities() -> None:
    brief = greeting_brief()
    assert brief.startswith("<companion_brief>")
    for capability in ("chat", "remind", "daily question"):
        assert capability in brief
