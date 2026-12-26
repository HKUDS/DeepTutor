"""Foundational Auto router coverage: preferences, candidates, decisions."""

from __future__ import annotations

from deeptutor.runtime.capability_routing.eligibility import build_candidate_set
from deeptutor.runtime.capability_routing.router import CapabilityRouter
from deeptutor.runtime.capability_routing.signals import (
    collect_routing_signals,
    resolve_auto_preference,
)


def test_auto_preference_uses_turn_then_session_then_global() -> None:
    assert (
        resolve_auto_preference(
            turn_auto_route=False,
            session_auto_route=True,
            global_auto_route=True,
        ).effective_auto_route
        is False
    )
    assert (
        resolve_auto_preference(
            turn_auto_route=None,
            session_auto_route=True,
            global_auto_route=False,
        ).effective_auto_route
        is True
    )
    assert (
        resolve_auto_preference(
            turn_auto_route=None,
            session_auto_route=None,
            global_auto_route=True,
        ).effective_auto_route
        is True
    )


def test_candidate_set_filters_non_routable_and_unavailable_modes() -> None:
    signals = collect_routing_signals(
        {"content": "Please generate 3 quiz questions", "capability": "chat", "auto_route": True},
        available_capabilities=("chat", "deep_question"),
        granted_capabilities=("chat", "deep_question"),
    )
    candidates = build_candidate_set(signals)
    assert candidates.default_capability == "chat"
    assert "deep_question" in candidates.allowed
    assert "deep_solve" not in candidates.allowed
    assert "visualize" not in candidates.allowed


def test_every_auto_turn_emits_a_decision_including_abstain() -> None:
    signals = collect_routing_signals(
        {"content": "What is formative assessment?", "capability": "chat", "auto_route": True}
    )
    decision = CapabilityRouter().decide(signals)
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


def test_web_entry_cannot_bypass_confirmation_or_spoof_interactive() -> None:
    from deeptutor.runtime.capability_routing.signals import collect_routing_signals

    signals = collect_routing_signals(
        {
            "content": "write a deep research report",
            "capability": "chat",
            "auto_route": True,
            "entry_kind": "web",
            "allow_auto_route_confirm": True,
        },
        interactive=False,
    )
    assert signals.interactive is True
    assert signals.allow_auto_route_confirm is False
    decision = CapabilityRouter().decide(signals)
    assert decision.outcome == "confirm"
    assert decision.suggested_capability == "deep_research"
    metadata = decision.as_metadata()
    assert metadata["requested_capability"] == "chat"
    assert metadata["strategy"] == "rule"


def test_policy_outcome_allows_target_when_suggest_once_overlaps_allowed() -> None:
    from deeptutor.runtime.capability_routing.eligibility import CandidateSet
    from deeptutor.runtime.capability_routing.guard import GuardResult
    from deeptutor.runtime.capability_routing.policy import policy_outcome
    from deeptutor.runtime.capability_routing.rules import RuleMatchResult
    from deeptutor.runtime.capability_routing.signals import collect_routing_signals

    signals = collect_routing_signals(
        {"content": "please generate 3 quiz questions", "capability": "chat", "auto_route": True}
    )
    candidates = CandidateSet(
        default_capability="chat",
        allowed=("chat", "deep_question"),
        suggest_once=("deep_question",),
        auto_route=True,
    )
    result = policy_outcome(
        signals=signals,
        candidates=candidates,
        guard=GuardResult("pass", "ok"),
        rule_result=RuleMatchResult("hit", "deep_question", ("quiz.en",), "ok"),
    )
    assert result["outcome"] == "route"
    assert result["capability"] == "deep_question"
    assert result["auto_routed"] is True


def test_explicit_quiz_request_still_routes_through_the_new_router() -> None:
    signals = collect_routing_signals(
        {
            "content": "Please generate 3 quiz questions",
            "capability": "chat",
            "auto_route": True,
        }
    )
    decision = CapabilityRouter().decide(signals)
    assert decision.outcome == "route"
    assert decision.capability == "deep_question"
    assert decision.auto_routed is True
    assert decision.strategy == "rule"
