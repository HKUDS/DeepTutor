"""Abstain when Auto cannot make a unique, eligible choice."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from deeptutor.runtime.capability_routing.rules import RuleMatchResult
from deeptutor.runtime.capability_routing.semantic import SemanticScoreResult


@dataclass(frozen=True)
class AbstainResult:
    abstain: bool
    reason: str


@dataclass(frozen=True)
class SemanticVerdict:
    outcome: str
    capability: str | None
    confidence: float
    margin: float
    reason: str


def evaluate_abstain(
    rule_result: RuleMatchResult,
    semantic_result: SemanticScoreResult,
) -> AbstainResult:
    if rule_result.status == "hit":
        return AbstainResult(False, rule_result.reason)
    if rule_result.status == "conflict":
        return AbstainResult(True, rule_result.reason)
    if semantic_result.status == "hit":
        return AbstainResult(False, semantic_result.reason)
    return AbstainResult(True, rule_result.reason or semantic_result.reason)


def _threshold_profile(thresholds: dict[str, Any], risk: str) -> dict[str, float]:
    default = thresholds.get("default") if isinstance(thresholds.get("default"), dict) else {}
    profile = default.get(risk) if isinstance(default, dict) else None
    if not isinstance(profile, dict):
        profile = default.get("medium") if isinstance(default, dict) else {}
    if not isinstance(profile, dict):
        profile = {}
    return {
        "threshold": float(profile.get("threshold", 0.82)),
        "margin_min": float(profile.get("margin_min", 0.08)),
        "suggest_threshold": float(profile.get("suggest_threshold", 0.72)),
    }


def evaluate_semantic_verdict(
    semantic_result: SemanticScoreResult,
    *,
    thresholds: dict[str, Any],
    risk_by_capability: dict[str, str],
    default_capability: str,
) -> SemanticVerdict:
    if semantic_result.scores and semantic_result.scores[0][0] == default_capability:
        return SemanticVerdict(
            "abstain",
            None,
            semantic_result.scores[0][1],
            0.0,
            "The default mode is the top paraphrase match.",
        )
    ranked = [
        (capability, score)
        for capability, score in semantic_result.scores
        if capability != default_capability
    ]
    if not ranked:
        return SemanticVerdict("abstain", None, 0.0, 0.0, "No specialized paraphrase score.")
    top_capability, top_score = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    margin = top_score - second
    risk = risk_by_capability.get(top_capability, "medium")
    profile = _threshold_profile(thresholds, risk)
    if top_score < profile["suggest_threshold"]:
        return SemanticVerdict(
            "abstain",
            None,
            top_score,
            margin,
            "Paraphrase confidence is below the suggestion threshold.",
        )
    unique = margin >= profile["margin_min"]
    if (
        semantic_result.calibrated
        and unique
        and top_score >= profile["threshold"]
    ):
        return SemanticVerdict(
            "route",
            top_capability,
            top_score,
            margin,
            "Paraphrase uniquely matched a specialized mode.",
        )
    return SemanticVerdict(
        "suggest",
        top_capability,
        top_score,
        margin,
        "Paraphrase is suggestive but not safe to switch automatically.",
    )
