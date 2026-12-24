"""Guard coverage for protected Auto contexts."""

from __future__ import annotations

import pytest

from deeptutor.runtime.capability_routing.policy import mode_suggestion_for
from deeptutor.runtime.capability_routing.router import CapabilityRouter
from deeptutor.runtime.capability_routing.signals import collect_routing_signals

QUIZ = "Please generate 3 quiz questions"


def _decide(payload: dict, *, session_preferences: dict | None = None):
    signals = collect_routing_signals(
        {"content": QUIZ, "capability": "chat", "auto_route": True, **payload},
        session_preferences=session_preferences,
        global_auto_route=True,
    )
    return CapabilityRouter().decide(signals)


def test_auto_off_blocks_specialized_switch() -> None:
    decision = _decide({"auto_route": False})
    assert decision.strategy == "guard"
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


def test_manual_non_default_capability_is_not_overridden() -> None:
    decision = _decide({"capability": "deep_solve"})
    assert decision.strategy == "guard"
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


@pytest.mark.parametrize(
    ("payload", "preferences"),
    [
        ({"selection_tutor_context": {"selected_text": "quote"}}, None),
        ({"note_document_id": "note-1"}, None),
        ({"create_target": "skill"}, None),
        ({}, {"create_target": "persona"}),
        ({"answer_by": "partner:abc"}, None),
        ({"regenerate": True}, None),
        ({"preserve_session_preferences": True}, None),
        ({"followup_question_context": {"question_id": "q1"}}, None),
        ({"partner_session": True}, None),
    ],
)
def test_special_contexts_block_auto_switching(payload: dict, preferences: dict | None) -> None:
    decision = _decide(payload, session_preferences=preferences)
    assert decision.strategy == "guard"
    assert decision.outcome == "abstain"
    assert decision.auto_routed is False


def test_chat_only_lock_keeps_explicit_quiz_in_chat() -> None:
    decision = _decide({"auto_route": None}, session_preferences={"auto_route": False})
    assert decision.strategy == "guard"
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"


def test_empty_content_blocks_auto_switching() -> None:
    decision = _decide({"content": "   "})
    assert decision.strategy == "guard"
    assert decision.outcome == "abstain"


def test_capability_once_turns_are_not_auto_rerouted() -> None:
    decision = _decide({"capability_once": True})
    assert decision.strategy == "guard"
    assert decision.outcome == "abstain"
    assert decision.auto_routed is False


def test_mastery_workspace_suggests_quiz_without_switching() -> None:
    signals = collect_routing_signals(
        {
            "content": QUIZ,
            "capability": "chat",
            "workspace_mode": "mastery_path",
            "auto_route": True,
        },
        global_auto_route=True,
    )
    decision = CapabilityRouter().decide(signals)
    assert decision.outcome == "suggest"
    assert decision.capability == "mastery_path"
    assert decision.suggested_capability == "deep_question"
    assert decision.auto_routed is False
    suggestion = mode_suggestion_for(decision, QUIZ)
    assert suggestion is not None
    assert suggestion.suggested_capability == "deep_question"
    assert suggestion.original_content == QUIZ
    assert suggestion.capability_once is True
    assert suggestion.requires_confirm is False


def test_reading_workspace_suggests_visualize_without_switching() -> None:
    signals = collect_routing_signals(
        {
            "content": "Please draw a diagram of the water cycle",
            "capability": "immersive_reading",
            "workspace_mode": "immersive_reading",
            "auto_route": True,
        },
        global_auto_route=True,
    )
    decision = CapabilityRouter().decide(signals)
    assert decision.outcome == "suggest"
    assert decision.capability == "immersive_reading"
    assert decision.suggested_capability == "visualize"
    assert decision.auto_routed is False
