"""Match explicit-request rules loaded from routing configuration."""

from __future__ import annotations

from dataclasses import dataclass
import re

from deeptutor.runtime.capability_routing.config_loader import (
    RoutingConfiguration,
    RoutingRule,
    get_routing_configuration,
)
from deeptutor.runtime.capability_routing.eligibility import CandidateSet

_ZH_NEGATION_PREFIX = re.compile(
    r"(?:不要|别再?|不用|无需|不需要|不想要|不必|先不|禁止|取消|暂停)"
    r"[^，,。！？!?\n；;但]{0,6}$"
)
_ZH_TW_NEGATION_PREFIX = re.compile(
    r"(?:不要|別再?|不用|無需|不需要|不想要|不必|先不|禁止|取消|暫停)"
    r"[^，,。！？!?\n；;但]{0,6}$"
)
_EN_META_PREFIX = re.compile(
    r"\b(?:how do i|how can i|how to|how should i)\s+"
    r"(?:write|create|make|design|build|author|generate)\b",
    re.IGNORECASE,
)
_EXPLICIT_MANIM = re.compile(r"\bmanim\b", re.IGNORECASE)
_EXPLICIT_DIAGRAM = re.compile(
    r"\b(?:diagram|flowchart|chart|graph|mind\s*map|interactive page)\b|流程图|图表|思维导图|示意图|交互页|流程圖|圖表|心智圖|示意圖",
    re.IGNORECASE,
)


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
    if any(pattern.lower() in lowered for pattern in rule.exclude_patterns if pattern):
        return True
    if rule.language == "en" and _EN_META_PREFIX.search(message):
        return True
    return False


def _groups_match(rule: RoutingRule, message: str) -> bool:
    if not rule.require_groups:
        return False
    lowered = message.lower()
    return all(any(token.lower() in lowered for token in group) for group in rule.require_groups)


def _negated_in_zh(rule: RoutingRule, message: str, match_start: int) -> bool:
    if rule.language == "zh":
        prefix = message[max(0, match_start - 10) : match_start]
        return bool(_ZH_NEGATION_PREFIX.search(prefix))
    if rule.language == "zh-tw":
        prefix = message[max(0, match_start - 10) : match_start]
        return bool(_ZH_TW_NEGATION_PREFIX.search(prefix))
    return False


def _rule_hits(rule: RoutingRule, message: str) -> bool:
    if _excluded(rule, message):
        return False
    if rule.compiled_regex is not None:
        matched = False
        for match in rule.compiled_regex.finditer(message):
            if _negated_in_zh(rule, message, match.start()):
                continue
            matched = True
            break
        return matched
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
    if (
        capabilities == {"math_animator", "visualize"}
        and _EXPLICIT_MANIM.search(message)
        and not _EXPLICIT_DIAGRAM.search(message)
    ):
        hits = [rule for rule in hits if rule.capability == "math_animator"]
        capabilities = {"math_animator"}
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
