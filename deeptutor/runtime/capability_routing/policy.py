"""Turn a matched capability into execute, suggest, confirm, or fallback."""

from __future__ import annotations

from dataclasses import dataclass

from deeptutor.runtime.capability_routing.eligibility import CandidateSet
from deeptutor.runtime.capability_routing.guard import GuardResult
from deeptutor.runtime.capability_routing.mode_preferences import (
    DEFAULT_CONFIRM_REQUIRED_CAPABILITIES,
    mode_requires_confirm,
)
from deeptutor.runtime.capability_routing.rules import RuleMatchResult
from deeptutor.runtime.capability_routing.signals import RoutingSignals

RULE_CONFIDENCE = 0.96
RULE_MARGIN = 1.0

CONFIRM_REQUIRED_CAPABILITIES = DEFAULT_CONFIRM_REQUIRED_CAPABILITIES

_COMMON_SUGGESTION_ACCEPT_PHRASES = frozenset(
    {
        # zh / zh-tw
        "好",
        "好的",
        "好啊",
        "可以",
        "行",
        "切换",
        "切換",
        "切过去",
        "切過去",
        "切吧",
        "用一次",
        "就用这个",
        "就用這個",
        "来一次",
        "來一次",
        "开始",
        "開始",
        # en
        "yes",
        "yep",
        "ok",
        "okay",
        "sure",
        "switch",
        "go ahead",
        "use once",
        "yes please",
        # ja
        "はい",
        "お願いします",
        "お願い",
        "切り替えて",
        # ko
        "네",
        "응",
        "좋아",
        "좋아요",
        "전환해줘",
        # de / fr / it / pt / pl / hu / tr / vi / ru / uk
        "ja",
        "klar",
        "oui",
        "d'accord",
        "sì",
        "si",
        "sim",
        "tak",
        "igen",
        "evet",
        "có",
        "được",
        "да",
        "хорошо",
        "так",
        "добре",
    }
)

_CAPABILITY_SUGGESTION_ACCEPT_PHRASES: dict[str, frozenset[str]] = {
    "deep_question": frozenset(
        {
            "出题",
            "请出题",
            "出题吧",
            "出吧",
            "开始出题",
            "生成测验",
            "出題",
            "請出題",
            "出題吧",
            "問題を出して",
            "퀴즈 내줘",
            "quiz please",
            "generate quiz",
        }
    ),
    "visualize": frozenset(
        {
            "画图",
            "画吧",
            "可视化",
            "画出来",
            "畫圖",
            "視覺化",
            "可視化して",
            "시각화해줘",
            "visualize",
            "draw it",
        }
    ),
    "deep_solve": frozenset(
        {"解题", "解吧", "详细解答", "解題", "詳細解答", "解いて", "풀어줘", "solve it"}
    ),
    "deep_research": frozenset(
        {"研究", "调研", "开始研究", "開始研究", "調査して", "연구해줘", "research"}
    ),
    "ask_questions": frozenset(
        {"提问", "主动提问", "问我吧", "提問", "主動提問", "質問して", "질문해줘", "ask me"}
    ),
    "video_lesson": frozenset({"视频讲解", "做成视频", "生成视频", "視頻講解", "video lesson"}),
    "math_animator": frozenset({"数学动画", "生成动画", "數學動畫", "math animation"}),
    "audio_overview": frozenset({"音频概览", "生成播客", "做成播客", "音頻概覽", "audio overview"}),
}


_ALL_SUGGESTION_ACCEPT_PHRASES = _COMMON_SUGGESTION_ACCEPT_PHRASES.union(
    *_CAPABILITY_SUGGESTION_ACCEPT_PHRASES.values()
)


def is_candidate_suggestion_acceptance_reply(content: object) -> bool:
    """Return True when a short reply could accept some pending mode suggestion."""
    text = str(content or "").strip()
    if not text or len(text) > 18:
        return False
    normalized = text.rstrip("。.!！~～?？").strip().lower()
    return bool(normalized and normalized in _ALL_SUGGESTION_ACCEPT_PHRASES)


def is_suggestion_acceptance_reply(content: object, suggested_capability: str) -> bool:
    """Return True when a short learner reply accepts a pending mode suggestion."""
    text = str(content or "").strip()
    if not text or len(text) > 18:
        return False
    normalized = text.rstrip("。.!！~～?？").strip().lower()
    if not normalized:
        return False
    if normalized in _COMMON_SUGGESTION_ACCEPT_PHRASES:
        return True
    cap_phrases = _CAPABILITY_SUGGESTION_ACCEPT_PHRASES.get(suggested_capability)
    return bool(cap_phrases and normalized in cap_phrases)


@dataclass(frozen=True)
class ModeSuggestion:
    suggested_capability: str
    original_content: str
    capability_once: bool = True
    requires_confirm: bool = False


def mode_suggestion_for(
    decision: object,
    original_content: str,
    *,
    mode_preferences: dict[str, dict[str, bool]] | None = None,
) -> ModeSuggestion | None:
    outcome = getattr(decision, "outcome", None)
    suggested = getattr(decision, "suggested_capability", None)
    if outcome != "suggest" or not isinstance(suggested, str) or not suggested:
        return None
    return ModeSuggestion(
        suggested_capability=suggested,
        original_content=original_content,
        capability_once=True,
        requires_confirm=mode_requires_confirm(suggested, mode_preferences)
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
    if guard.suggest_only or (
        target in candidates.suggest_once and target not in candidates.allowed
    ):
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
            "requires_confirm": mode_requires_confirm(target, signals.mode_preferences),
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
    if mode_requires_confirm(target, signals.mode_preferences):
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
