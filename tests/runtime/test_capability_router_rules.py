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
        ("创建测验测试我对该知识的了解情况", "deep_question"),
        ("请出题", "deep_question"),
        ("生成 3 道选择题", "deep_question"),
        ("通过主动提问帮我查缺补漏", "ask_questions"),
        ("Please give a complete step-by-step solution for x^2 = 4", "deep_solve"),
        ("请给出这道题的完整解题步骤", "deep_solve"),
        ("请详细解答这道题", "deep_solve"),
        ("Please draw a diagram of the water cycle", "visualize"),
        ("请把这个过程做成动画", "visualize"),
        ("可视化该概念", "visualize"),
        ("画个图解释一下", "visualize"),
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
            {
                "content": "Please generate 3 quiz questions",
                "capability": "chat",
                "auto_route": False,
            }
        )
    )
    missed = _decide("Quiz me")
    assert locked.strategy == "guard"
    assert locked.outcome == "abstain"
    assert missed.strategy == "fallback"
    assert missed.outcome == "abstain"
    assert locked.reason != missed.reason


@pytest.mark.parametrize(
    ("content", "suggested_capability"),
    [
        ("写一份深度研究报告", "deep_research"),
        ("Write a deep research report on attention mechanisms", "deep_research"),
        ("做成视频讲解吧", "video_lesson"),
        ("做成动画讲解视频", "video_lesson"),
        ("Turn this into a video lesson", "video_lesson"),
        ("用 Manim 做一个数学动画", "math_animator"),
        ("生成数学动画", "math_animator"),
        ("Create a math animation with Manim", "math_animator"),
        ("把知识库做成双人播客概览", "audio_overview"),
        ("生成这个主题的音频概览", "audio_overview"),
        ("Create an audio overview from my knowledge base", "audio_overview"),
    ],
)
def test_confirm_gated_capabilities_require_confirmation(
    content: str, suggested_capability: str
) -> None:
    decision = _decide(content)
    assert decision.strategy == "rule"
    assert decision.outcome == "confirm"
    assert decision.capability == "chat"
    assert decision.suggested_capability == suggested_capability
    assert decision.requires_confirm is True
    assert decision.auto_routed is False
    assert decision.matched_rule_ids


@pytest.mark.parametrize(
    "content",
    [
        "什么是视频讲解",
        "什么是数学动画",
        "什么是音频概览",
        "What is Manim?",
        "What is a video lesson?",
        "What is an audio overview?",
    ],
)
def test_confirm_gated_definition_questions_stay_in_chat(content: str) -> None:
    decision = _decide(content)
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


def test_conflicting_math_animation_and_diagram_request_abstains() -> None:
    decision = _decide("帮我生成数学动画并画个流程图")
    assert decision.strategy == "rule"
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False
    assert len(decision.matched_rule_ids) >= 2


@pytest.mark.parametrize(
    "content",
    [
        "不要出题，直接给我讲概念",
        "不用生成视频，给我文字大纲就行",
        "How do I write a quiz question manually?",
        "How to create a quiz in Python?",
    ],
)
def test_negated_and_meta_requests_abstain(content: str) -> None:
    decision = _decide(content)
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


def test_manim_animation_prefers_math_animator_over_visualize() -> None:
    decision = _decide("Create a Manim animation of matrix transformation")
    assert decision.strategy == "rule"
    assert decision.outcome == "confirm"
    assert decision.suggested_capability == "math_animator"
    assert decision.requires_confirm is True


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("Quiz me on linear algebra with 3 questions", "deep_question"),
        ("给我 3 道关于矩阵的练习题并带解析", "deep_question"),
        ("用苏格拉底式提问引导我理解递归", "ask_questions"),
        ("一步步求解方程 x^2 - 5x + 6 = 0", "deep_solve"),
        ("Hazme un cuestionario sobre álgebra lineal", "deep_question"),
    ],
)
def test_expanded_multilingual_rules_route_directly(content: str, expected: str) -> None:
    decision = _decide(content)
    assert decision.strategy == "rule"
    assert decision.outcome == "route"
    assert decision.capability == expected


def test_expanded_zh_deep_research_requires_confirmation() -> None:
    decision = _decide("深入研究一下注意力机制的演进并写一份报告")
    assert decision.strategy == "rule"
    assert decision.outcome == "confirm"
    assert decision.suggested_capability == "deep_research"
