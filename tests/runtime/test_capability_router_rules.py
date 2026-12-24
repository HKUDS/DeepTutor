"""Rule-hit coverage for explicit quiz, solve, and visualize requests."""

from __future__ import annotations

import pytest

from deeptutor.runtime.capability_routing.router import CapabilityRouter
from deeptutor.runtime.capability_routing.signals import collect_routing_signals


def _decide(content: str):
    signals = collect_routing_signals(
        {"content": content, "capability": "chat", "auto_route": True}
    )
    return CapabilityRouter().decide(signals)


@pytest.mark.parametrize(
    ("content", "capability"),
    [
        ("Please generate 3 quiz questions", "deep_question"),
        ("给我出几道测验题", "deep_question"),
        ("Please give a complete step-by-step solution for x^2 = 4", "deep_solve"),
        ("请给出这道题的完整解题步骤", "deep_solve"),
        ("Please draw a diagram of the water cycle", "visualize"),
        ("请把这个过程做成动画", "visualize"),
    ],
)
def test_explicit_specialized_requests_hit_matching_rules(content: str, capability: str) -> None:
    decision = _decide(content)
    assert decision.strategy == "rule"
    assert decision.outcome == "route"
    assert decision.capability == capability
    assert decision.auto_routed is True
    assert decision.confidence == 0.96
    assert decision.margin == 1.0
    assert decision.matched_rule_ids


def test_bare_animation_mention_stays_in_chat() -> None:
    from deeptutor.runtime.capability_routing.config_loader import (
        load_routing_configuration,
        reset_routing_configuration,
    )

    reset_routing_configuration(load_routing_configuration())
    decision = _decide("what is an animation?")
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


def test_ordinary_explanation_stays_in_chat_when_auto_is_on() -> None:
    decision = _decide("What is formative assessment?")
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


@pytest.mark.parametrize(
    "content",
    [
        "Quiz me",
        "考考我",
        "what does this mean",
        "look up a paper",
        "what is a quiz",
        "practice a bit",
        "help me look at this problem",
        "search for this",
        "explain this process",
        "describe the image",
    ],
)
def test_near_miss_requests_abstain_to_default_chat(content: str) -> None:
    decision = _decide(content)
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False
    assert decision.strategy in {"fallback", "rule"}


def test_conflicting_solve_and_draw_request_abstains() -> None:
    decision = _decide("帮我解题并画出来")
    assert decision.strategy == "rule"
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False
    assert len(decision.matched_rule_ids) >= 2


def test_empty_content_abstains_even_with_attachments() -> None:
    signals = collect_routing_signals(
        {
            "content": "",
            "capability": "chat",
            "auto_route": True,
            "attachments": [{"type": "image", "filename": "problem.png"}],
        }
    )
    decision = CapabilityRouter().decide(signals)
    assert decision.strategy == "guard"
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


def test_locked_chat_and_rule_miss_are_distinguishable() -> None:
    locked = CapabilityRouter().decide(
        collect_routing_signals(
            {"content": "Please generate 3 quiz questions", "capability": "chat", "auto_route": False}
        )
    )
    missed = _decide("Quiz me")
    assert locked.strategy == "guard"
    assert locked.outcome == "abstain"
    assert missed.strategy == "fallback"
    assert missed.outcome == "abstain"
    assert locked.reason != missed.reason
