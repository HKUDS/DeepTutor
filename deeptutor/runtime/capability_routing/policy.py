"""Turn a matched capability into execute, suggest, confirm, or fallback."""

from __future__ import annotations

from dataclasses import dataclass

from deeptutor.runtime.capability_routing.eligibility import CandidateSet
from deeptutor.runtime.capability_routing.guard import GuardResult
from deeptutor.runtime.capability_routing.rules import RuleMatchResult
from deeptutor.runtime.capability_routing.signals import RoutingSignals

RULE_CONFIDENCE = 0.96
RULE_MARGIN = 1.0


@dataclass(frozen=True)
class ModeSuggestion:
    suggested_capability: str
    original_content: str
    capability_once: bool = True
    requires_confirm: bool = False


def mode_suggestion_for(decision: object, original_content: str) -> ModeSuggestion | None:
    outcome = getattr(decision, "outcome", None)
    suggested = getattr(decision, "suggested_capability", None)
    if outcome != "suggest" or not isinstance(suggested, str) or not suggested:
        return None
    return ModeSuggestion(
        suggested_capability=suggested,
        original_content=original_content,
        capability_once=True,
        requires_confirm=suggested == "deep_research"
        or bool(getattr(decision, "requires_confirm", False)),
    )


def policy_outcome(
    *,
    signals: RoutingSignals,
    candidates: CandidateSet,
    guard: GuardResult,
    rule_result: RuleMatchResult,
) -> dict[str, object]:
    target = rule_result.capability
    if target is None:
        return {
            "outcome": "abstain",
            "capability": candidates.default_capability,
            "suggested_capability": None,
            "requires_confirm": False,
            "auto_routed": False,
        }
    if guard.suggest_only or target in candidates.suggest_once and target not in candidates.allowed:
        if not signals.interactive:
            return {
                "outcome": "abstain",
                "capability": candidates.default_capability,
                "suggested_capability": None,
                "requires_confirm": False,
                "auto_routed": False,
            }
        return {
            "outcome": "suggest",
            "capability": candidates.default_capability,
            "suggested_capability": target,
            "requires_confirm": target == "deep_research",
            "auto_routed": False,
        }
    if target not in candidates.allowed:
        return {
            "outcome": "abstain",
            "capability": candidates.default_capability,
            "suggested_capability": None,
            "requires_confirm": False,
            "auto_routed": False,
        }
    if target == "deep_research":
        if signals.interactive and signals.allow_waiting_input:
            return {
                "outcome": "confirm",
                "capability": candidates.default_capability,
                "suggested_capability": target,
                "requires_confirm": True,
                "auto_routed": False,
            }
        if not signals.allow_auto_route_confirm:
            return {
                "outcome": "abstain",
                "capability": candidates.default_capability,
                "suggested_capability": None,
                "requires_confirm": False,
                "auto_routed": False,
            }
    auto_routed = target != signals.requested_capability
    return {
        "outcome": "route",
        "capability": target,
        "suggested_capability": None,
        "requires_confirm": False,
        "auto_routed": auto_routed,
    }
