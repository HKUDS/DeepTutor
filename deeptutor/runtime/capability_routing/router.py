"""Capability router: Guard → Rule → optional Semantic → Abstain → Policy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from deeptutor.runtime.capability_routing.abstain import evaluate_semantic_verdict
from deeptutor.runtime.capability_routing.config_loader import (
    RoutingConfiguration,
    get_routing_configuration,
)
from deeptutor.runtime.capability_routing.eligibility import CandidateSet, build_candidate_set
from deeptutor.runtime.capability_routing.guard import evaluate_guard
from deeptutor.runtime.capability_routing.mode_preferences import (
    load_runtime_mode_preferences,
    mode_requires_confirm,
)
from deeptutor.runtime.capability_routing.policy import (
    RULE_CONFIDENCE,
    RULE_MARGIN,
    policy_outcome,
)
from deeptutor.runtime.capability_routing.rules import RuleMatchResult, match_rules
from deeptutor.runtime.capability_routing.semantic import score_candidates
from deeptutor.runtime.capability_routing.signals import RoutingSignals, collect_routing_signals


@dataclass(frozen=True)
class RouteDecision:
    requested_capability: str
    capability: str
    default_capability: str
    workspace_mode: str
    strategy: str
    outcome: str
    confidence: float
    margin: float
    reason: str
    candidates: tuple[dict[str, Any], ...] = ()
    matched_rule_ids: tuple[str, ...] = ()
    requires_confirm: bool = False
    execution_hint: str | None = None
    suggested_capability: str | None = None
    auto_routed: bool = False

    def as_metadata(self) -> dict[str, Any]:
        return {
            "requested_capability": self.requested_capability,
            "capability": self.capability,
            "default_capability": self.default_capability,
            "workspace_mode": self.workspace_mode,
            "strategy": self.strategy,
            "outcome": self.outcome,
            "confidence": self.confidence,
            "margin": self.margin,
            "reason": self.reason,
            "candidates": [dict(item) for item in self.candidates],
            "matched_rule_ids": list(self.matched_rule_ids),
            "requires_confirm": self.requires_confirm,
            "execution_hint": self.execution_hint,
            "suggested_capability": self.suggested_capability,
            "auto_routed": self.auto_routed,
        }


# Compatibility alias used by existing quiz-routing callers and tests.
CapabilityRoute = RouteDecision


def _decision(
    *,
    signals: RoutingSignals,
    candidates: CandidateSet,
    strategy: str,
    outcome: str,
    capability: str,
    reason: str,
    confidence: float = 0.0,
    margin: float = 0.0,
    matched_rule_ids: tuple[str, ...] = (),
    requires_confirm: bool = False,
    suggested_capability: str | None = None,
    auto_routed: bool = False,
    scored: tuple[dict[str, Any], ...] = (),
) -> RouteDecision:
    return RouteDecision(
        requested_capability=signals.requested_capability,
        capability=capability,
        default_capability=candidates.default_capability,
        workspace_mode=signals.workspace_mode,
        strategy=strategy,
        outcome=outcome,
        confidence=confidence,
        margin=margin,
        reason=reason,
        candidates=scored,
        matched_rule_ids=matched_rule_ids,
        requires_confirm=requires_confirm,
        execution_hint=None,
        suggested_capability=suggested_capability,
        auto_routed=auto_routed,
    )


class CapabilityRouter:
    def __init__(self, configuration: RoutingConfiguration | None = None) -> None:
        self.configuration = configuration

    def _config(self) -> RoutingConfiguration:
        return self.configuration or get_routing_configuration()

    def decide(
        self,
        signals: RoutingSignals,
        candidates: CandidateSet | None = None,
    ) -> RouteDecision:
        config = self._config()
        resolved = candidates or build_candidate_set(signals, config)
        if not config.usable:
            return _decision(
                signals=signals,
                candidates=resolved,
                strategy="fallback",
                outcome="abstain",
                capability=resolved.default_capability,
                reason=config.load_error or "Routing configuration is unusable.",
            )

        guard = evaluate_guard(signals, resolved)
        if guard.blocked:
            return _decision(
                signals=signals,
                candidates=resolved,
                strategy="guard",
                outcome="abstain",
                capability=resolved.default_capability,
                reason=guard.reason,
            )

        rule_result = match_rules(signals.content, resolved, config)
        if rule_result.status == "conflict":
            return _decision(
                signals=signals,
                candidates=resolved,
                strategy="rule",
                outcome="abstain",
                capability=resolved.default_capability,
                reason=rule_result.reason,
                matched_rule_ids=rule_result.rule_ids,
            )
        if rule_result.status == "hit":
            policy = policy_outcome(
                signals=signals,
                candidates=resolved,
                guard=guard,
                rule_result=rule_result,
            )
            return _decision(
                signals=signals,
                candidates=resolved,
                strategy="rule",
                outcome=str(policy["outcome"]),
                capability=str(policy["capability"]),
                reason=rule_result.reason,
                confidence=RULE_CONFIDENCE,
                margin=RULE_MARGIN,
                matched_rule_ids=rule_result.rule_ids,
                requires_confirm=bool(policy["requires_confirm"]),
                suggested_capability=policy["suggested_capability"]
                if isinstance(policy["suggested_capability"], str)
                else None,
                auto_routed=bool(policy["auto_routed"]),
            )

        if not signals.semantic_enabled:
            return _decision(
                signals=signals,
                candidates=resolved,
                strategy="fallback",
                outcome="abstain",
                capability=resolved.default_capability,
                reason=rule_result.reason or "No explicit routing rule matched.",
            )

        semantic_result = score_candidates(signals, resolved, config)
        if semantic_result.status != "scored":
            return _decision(
                signals=signals,
                candidates=resolved,
                strategy="fallback",
                outcome="abstain",
                capability=resolved.default_capability,
                reason=semantic_result.reason,
            )
        risk_by_capability = {
            rule.capability: rule.risk for rule in config.rules if rule.capability
        }
        verdict = evaluate_semantic_verdict(
            semantic_result,
            thresholds=dict(config.thresholds),
            risk_by_capability=risk_by_capability,
            default_capability=resolved.default_capability,
        )
        scored = tuple(
            {"capability": capability, "score": score}
            for capability, score in semantic_result.scores
        )
        if verdict.outcome == "abstain" or not verdict.capability:
            return _decision(
                signals=signals,
                candidates=resolved,
                strategy="semantic",
                outcome="abstain",
                capability=resolved.default_capability,
                reason=verdict.reason,
                confidence=verdict.confidence,
                margin=verdict.margin,
                scored=scored,
            )
        semantic_rule = RuleMatchResult(
            status="hit",
            capability=verdict.capability,
            rule_ids=(),
            reason=verdict.reason,
        )
        if verdict.outcome == "suggest":
            if not signals.interactive:
                return _decision(
                    signals=signals,
                    candidates=resolved,
                    strategy="semantic",
                    outcome="abstain",
                    capability=resolved.default_capability,
                    reason="Non-interactive turns ignore paraphrase suggestions.",
                    confidence=verdict.confidence,
                    margin=verdict.margin,
                    scored=scored,
                )
            return _decision(
                signals=signals,
                candidates=resolved,
                strategy="semantic",
                outcome="suggest",
                capability=resolved.default_capability,
                reason=verdict.reason,
                confidence=verdict.confidence,
                margin=verdict.margin,
                suggested_capability=verdict.capability,
                requires_confirm=mode_requires_confirm(
                    verdict.capability, signals.mode_preferences
                ),
                scored=scored,
            )
        policy = policy_outcome(
            signals=signals,
            candidates=resolved,
            guard=guard,
            rule_result=semantic_rule,
        )
        return _decision(
            signals=signals,
            candidates=resolved,
            strategy="semantic",
            outcome=str(policy["outcome"]),
            capability=str(policy["capability"]),
            reason=verdict.reason,
            confidence=verdict.confidence,
            margin=verdict.margin,
            requires_confirm=bool(policy["requires_confirm"]),
            suggested_capability=policy["suggested_capability"]
            if isinstance(policy["suggested_capability"], str)
            else None,
            auto_routed=bool(policy["auto_routed"]),
            scored=scored,
        )


def decide_from_payload(
    payload: dict[str, Any],
    *,
    session_preferences: dict[str, Any] | None = None,
    global_auto_route: Any = False,
    configuration: RoutingConfiguration | None = None,
    granted_capabilities: tuple[str, ...] | None = None,
) -> RouteDecision:
    semantic_enabled = False
    mode_preferences = load_runtime_mode_preferences()
    try:
        from deeptutor.services.config.runtime_settings import load_system_settings

        system_settings = load_system_settings()
        semantic_enabled = bool(system_settings.get("capability_routing_semantic_enabled"))
    except Exception:
        semantic_enabled = False
    signals = collect_routing_signals(
        payload,
        session_preferences=session_preferences,
        global_auto_route=global_auto_route,
        semantic_enabled=semantic_enabled,
        mode_preferences=mode_preferences,
        granted_capabilities=granted_capabilities,
    )
    router = CapabilityRouter(configuration)
    return router.decide(signals)


def route_explicit_quiz_request(
    content: Any,
    requested_capability: Any,
    *,
    enabled: bool,
    workspace_mode: Any = "",
) -> RouteDecision | None:
    """Compatibility wrapper around CapabilityRouter for existing quiz tests."""
    requested = str(requested_capability or "chat")
    if not enabled or requested != "chat":
        return None
    signals = collect_routing_signals(
        {
            "content": content,
            "capability": requested,
            "auto_route": True,
            "workspace_mode": workspace_mode,
        },
        global_auto_route=True,
        interactive=True,
        entry_kind="web",
    )
    decision = CapabilityRouter().decide(signals)
    if decision.auto_routed:
        return decision
    return None
