"""Routing configuration load, safety, and fallback coverage."""

from __future__ import annotations

from pathlib import Path

import pytest

from deeptutor.runtime.capability_routing.config_loader import (
    get_routing_configuration,
    load_routing_configuration,
    reset_routing_configuration,
)
from deeptutor.runtime.capability_routing.router import CapabilityRouter
from deeptutor.runtime.capability_routing.signals import collect_routing_signals


def test_startup_snapshot_ignores_later_file_edits(tmp_path: Path) -> None:
    config_path = tmp_path / "routing_config.yaml"
    config_path.write_text(
        Path(__file__)
        .resolve()
        .parents[2]
        .joinpath("deeptutor/runtime/capability_routing/routing_config.yaml")
        .read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    first = load_routing_configuration(config_path)
    reset_routing_configuration(first)
    config_path.write_text("schema_version: 1\nworkspaces: {}\n", encoding="utf-8")
    cached = get_routing_configuration()
    assert cached is first
    assert cached.usable is True
    reset_routing_configuration()


def test_unknown_or_non_routable_capabilities_are_ignored(tmp_path: Path) -> None:
    config_path = tmp_path / "routing_config.yaml"
    config_path.write_text(
        """
schema_version: 1
workspaces:
  home_chat:
    workspace_mode: ""
    default_capability: chat
    auto_route: true
    allowed: [chat, deep_question, invented_mode, mastery_path]
    suggest_once: []
rules:
  - id: quiz.ok
    capability: deep_question
    regex: 'quiz questions?'
    reason: explicit quiz
  - id: invented.rule
    capability: invented_mode
    regex: 'invented'
    reason: should be ignored
paraphrase_examples: {}
thresholds: {}
""",
        encoding="utf-8",
    )
    loaded = load_routing_configuration(config_path)
    assert loaded.usable is True
    home = loaded.workspaces["home_chat"]
    assert "invented_mode" not in home.allowed
    assert "mastery_path" not in home.allowed
    assert all(rule.capability != "invented_mode" for rule in loaded.rules)


def test_config_cannot_disable_mastery_safety_guard(tmp_path: Path) -> None:
    config_path = tmp_path / "routing_config.yaml"
    config_path.write_text(
        """
schema_version: 1
workspaces:
  home_chat:
    workspace_mode: ""
    default_capability: chat
    auto_route: true
    allowed: [chat, deep_question]
    suggest_once: []
  mastery_path:
    workspace_mode: mastery_path
    default_capability: mastery_path
    auto_route: true
    allowed: [mastery_path, deep_question]
    suggest_once: [deep_question]
rules:
  - id: quiz.ok
    capability: deep_question
    regex: '测验题'
    reason: explicit quiz
paraphrase_examples: {}
thresholds: {}
""",
        encoding="utf-8",
    )
    loaded = load_routing_configuration(config_path)
    assert loaded.workspaces["mastery_path"].auto_route is False
    reset_routing_configuration(loaded)
    signals = collect_routing_signals(
        {
            "content": "给我出几道测验题",
            "capability": "mastery_path",
            "auto_route": True,
            "workspace_mode": "mastery_path",
        }
    )
    decision = CapabilityRouter(loaded).decide(signals)
    assert decision.auto_routed is False
    assert decision.capability == "mastery_path"
    reset_routing_configuration()


def test_missing_damaged_or_unrecognized_config_falls_back(tmp_path: Path) -> None:
    missing = load_routing_configuration(tmp_path / "missing.yaml")
    assert missing.load_error
    damaged_path = tmp_path / "damaged.yaml"
    damaged_path.write_text(":\n  -", encoding="utf-8")
    damaged = load_routing_configuration(damaged_path)
    assert damaged.load_error
    unrecognized_path = tmp_path / "unrecognized.yaml"
    unrecognized_path.write_text("schema_version: 99\nworkspaces: {}\n", encoding="utf-8")
    unrecognized = load_routing_configuration(unrecognized_path)
    assert unrecognized.load_error

    reset_routing_configuration(missing)
    signals = collect_routing_signals(
        {
            "content": "Please generate 3 quiz questions",
            "capability": "chat",
            "auto_route": True,
        }
    )
    decision = CapabilityRouter(missing).decide(signals)
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False
    reset_routing_configuration()


@pytest.mark.parametrize(
    ("prompt", "language", "expected_cap", "expected_outcome"),
    [
        ("请深度研究量子计算发展现状并生成报告", "zh", "deep_research", "confirm"),
        ("一步步详细求解 x^2 - 5x + 6 = 0", "zh", "deep_solve", "route"),
        ("Generate a 5-question quiz on HTTP caching", "en", "deep_question", "route"),
        ("Draw a flowchart of OAuth2 authorization", "en", "visualize", "route"),
        ("不要出题，只用两句话解释什么是二分查找", "zh", "chat", "abstain"),
        ("What is deep research?", "en", "chat", "abstain"),
    ],
)
def test_v4_rule_coverage_and_negation_guards(
    prompt: str, language: str, expected_cap: str, expected_outcome: str
) -> None:
    router = CapabilityRouter()
    signals = collect_routing_signals(
        {
            "content": prompt,
            "capability": "chat",
            "auto_route": True,
            "language": language,
        },
        global_auto_route=True,
        interactive=True,
        entry_kind="web",
        semantic_enabled=False,
    )
    decision = router.decide(signals)
    assert decision.outcome == expected_outcome
    if expected_outcome == "confirm":
        assert decision.suggested_capability == expected_cap
    else:
        assert decision.capability == expected_cap
