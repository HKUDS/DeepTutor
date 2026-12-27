"""Match explicit-request rules loaded from routing configuration."""

from __future__ import annotations

from dataclasses import dataclass

from deeptutor.runtime.capability_routing.config_loader import (
    RoutingConfiguration,
    RoutingRule,
    get_routing_configuration,
)
from deeptutor.runtime.capability_routing.eligibility import CandidateSet


@dataclass(frozen=True)
class RuleMatchResult:
    status: str
    capability: str | None
    rule_ids: tuple[str, ...]
    reason: str


def _normalize(content: str) -> str:
    return str(content or "").strip()


def _excluded(rule: RoutingRule, message: str) -> bool:
    lowered = message.lower()
    return any(pattern.lower() in lowered for pattern in rule.exclude_patterns if pattern)


def _groups_match(rule: RoutingRule, message: str) -> bool:
    if not rule.require_groups:
        return False
    lowered = message.lower()
    return all(any(token.lower() in lowered for token in group) for group in rule.require_groups)


def _rule_hits(rule: RoutingRule, message: str) -> bool:
    if _excluded(rule, message):
        return False
    if rule.compiled_regex is not None:
        return bool(rule.compiled_regex.search(message))
    return _groups_match(rule, message)


def match_rules(
    content: str,
    candidates: CandidateSet,
    configuration: RoutingConfiguration | None = None,
) -> RuleMatchResult:
    config = configuration or get_routing_configuration()
    if not config.usable:
        return RuleMatchResult(
            "miss", None, (), config.load_error or "Routing configuration is unusable."
        )
    message = _normalize(content)
    if not message:
        return RuleMatchResult("miss", None, (), "No explicit specialized request was found.")

    eligible = set(candidates.allowed) | set(candidates.suggest_once)
    hits: list[RoutingRule] = [
        rule for rule in config.rules if rule.capability in eligible and _rule_hits(rule, message)
    ]
    if not hits:
        return RuleMatchResult("miss", None, (), "No explicit specialized request was found.")

    capabilities = {rule.capability for rule in hits}
    rule_ids = tuple(rule.id for rule in hits)
    if len(capabilities) > 1:
        return RuleMatchResult(
            "conflict",
            None,
            rule_ids,
            "The request matched more than one specialized mode.",
        )
    capability = next(iter(capabilities))
    reason = hits[0].reason
    return RuleMatchResult("hit", capability, rule_ids, reason)
