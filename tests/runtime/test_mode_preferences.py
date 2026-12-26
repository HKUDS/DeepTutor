"""Unit tests for per-mode Auto routing preferences and router enforcement."""

from __future__ import annotations

from deeptutor.runtime.capability_routing.mode_preferences import (
    CONFIGURABLE_ROUTING_MODES,
    DEFAULT_ROUTING_MODE_PREFERENCES,
    default_mode_preferences,
    mode_enabled,
    mode_requires_confirm,
    normalize_mode_preferences,
)
from deeptutor.runtime.capability_routing.router import CapabilityRouter
from deeptutor.runtime.capability_routing.signals import collect_routing_signals


def _decide(content: str, *, mode_preferences=None, capability: str = "chat"):
    signals = collect_routing_signals(
        {"content": content, "capability": capability, "auto_route": True},
        mode_preferences=mode_preferences,
    )
    return CapabilityRouter().decide(signals)


def test_default_mode_preferences_match_current_behavior() -> None:
    defaults = default_mode_preferences()
    assert tuple(defaults.keys()) == CONFIGURABLE_ROUTING_MODES
    for cap in ("deep_solve", "ask_questions", "deep_question", "visualize"):
        assert defaults[cap] == {"enabled": True, "require_confirm": False}
    for cap in ("deep_research", "video_lesson", "math_animator", "audio_overview"):
        assert defaults[cap] == {"enabled": True, "require_confirm": True}


def test_normalize_merges_overrides_and_ignores_non_configurable_keys() -> None:
    normalized = normalize_mode_preferences(
        {
            "deep_question": {"enabled": False, "require_confirm": True},
            "deep_research": {"enabled": True, "require_confirm": False},
            "chat": {"enabled": False, "require_confirm": True},
            "mastery_path": {"enabled": True, "require_confirm": False},
            "immersive_reading": {"enabled": True, "require_confirm": False},
            "nonexistent_mode": {"enabled": False, "require_confirm": True},
        }
    )
    assert normalized["deep_question"] == {"enabled": False, "require_confirm": True}
    assert normalized["deep_research"] == {"enabled": True, "require_confirm": False}
    assert normalized["deep_solve"] == DEFAULT_ROUTING_MODE_PREFERENCES["deep_solve"]
    assert "chat" not in normalized
    assert "mastery_path" not in normalized
    assert "immersive_reading" not in normalized
    assert "nonexistent_mode" not in normalized
    assert mode_enabled("deep_question", normalized) is False
    assert mode_requires_confirm("deep_question", normalized) is True
    assert mode_requires_confirm("deep_research", normalized) is False


def test_disabling_mode_keeps_turn_in_chat_without_blocking_manual_selection() -> None:
    prefs = normalize_mode_preferences({"deep_question": {"enabled": False}})
    auto_decision = _decide("请出几道测验题", mode_preferences=prefs)
    assert auto_decision.outcome == "abstain"
    assert auto_decision.capability == "chat"
    assert auto_decision.auto_routed is False

    manual_decision = _decide(
        "请出几道测验题", mode_preferences=prefs, capability="deep_question"
    )
    assert manual_decision.strategy == "guard"
    assert manual_decision.outcome == "abstain"
    assert manual_decision.requested_capability == "deep_question"
    assert manual_decision.auto_routed is False


def test_enabling_confirm_on_direct_mode_parks_for_confirmation() -> None:
    prefs = normalize_mode_preferences(
        {"deep_solve": {"enabled": True, "require_confirm": True}}
    )
    decision = _decide("请给出这道题的完整解题步骤", mode_preferences=prefs)
    assert decision.outcome == "confirm"
    assert decision.capability == "chat"
    assert decision.suggested_capability == "deep_solve"
    assert decision.requires_confirm is True
    assert decision.auto_routed is False


def test_disabling_confirm_on_research_routes_immediately() -> None:
    prefs = normalize_mode_preferences(
        {"deep_research": {"enabled": True, "require_confirm": False}}
    )
    decision = _decide("写一份深度研究报告", mode_preferences=prefs)
    assert decision.outcome == "route"
    assert decision.capability == "deep_research"
    assert decision.requires_confirm is False
    assert decision.auto_routed is True
