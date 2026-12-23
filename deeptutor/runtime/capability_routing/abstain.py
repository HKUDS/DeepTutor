"""Abstain when Auto cannot make a unique, eligible choice."""

from __future__ import annotations

from dataclasses import dataclass

from deeptutor.runtime.capability_routing.rules import RuleMatchResult
from deeptutor.runtime.capability_routing.semantic import SemanticScoreResult


@dataclass(frozen=True)
class AbstainResult:
    abstain: bool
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
