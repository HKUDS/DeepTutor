"""Optional paraphrase recognition stays off, unique, or safely degraded."""

from __future__ import annotations

import math
from typing import Any

import pytest

from deeptutor.runtime.capability_routing.router import CapabilityRouter
from deeptutor.runtime.capability_routing.signals import collect_routing_signals

PARAPHRASE = "能直观展示一下刚才的推导吗"


def _unit(values: list[float]) -> list[float]:
    norm = math.sqrt(sum(item * item for item in values)) or 1.0
    return [item / norm for item in values]


VECTORS = {
    "chat": _unit([1.0, 0.0, 0.0, 0.0]),
    "visualize": _unit([0.0, 1.0, 0.0, 0.0]),
    "deep_solve": _unit([0.0, 0.0, 1.0, 0.0]),
    "deep_question": _unit([0.0, 0.0, 0.0, 1.0]),
    "deep_research": _unit([0.7, 0.0, 0.7, 0.0]),
    PARAPHRASE: _unit([0.05, 0.98, 0.02, 0.0]),
    "close contest": _unit([0.0, 0.71, 0.70, 0.0]),
    "show that derivation more clearly": _unit([0.65, 0.70, 0.1, 0.0]),
}


class FakeEmbedder:
    def __init__(self, *, delay: float = 0.0, fail: bool = False) -> None:
        self.delay = delay
        self.fail = fail
        self.calls = 0

    def embed_sync(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("embeddings unavailable")
        if self.delay:
            import time

            time.sleep(self.delay)
        vectors = []
        for text in texts:
            if text in VECTORS:
                vectors.append(VECTORS[text])
                continue
            lowered = text.lower()
            if "visual" in lowered or "直观" in text or "diagram" in lowered:
                vectors.append(VECTORS["visualize"])
            elif "solve" in lowered or "推导" in text:
                vectors.append(VECTORS["deep_solve"])
            elif "quiz" in lowered or "题" in text:
                vectors.append(VECTORS["deep_question"])
            elif "research" in lowered or "调研" in text:
                vectors.append(VECTORS["deep_research"])
            else:
                vectors.append(VECTORS["chat"])
        return vectors


def _decide(
    content: str,
    *,
    semantic_enabled: bool,
    embedder: FakeEmbedder | None = None,
    calibrated: bool = True,
    monkeypatch: pytest.MonkeyPatch | None = None,
):
    if monkeypatch is not None and embedder is not None:
        monkeypatch.setattr(
            "deeptutor.runtime.capability_routing.semantic.get_embedder",
            lambda: embedder,
        )
        monkeypatch.setattr(
            "deeptutor.runtime.capability_routing.semantic.embedding_is_calibrated",
            lambda: calibrated,
        )
    signals = collect_routing_signals(
        {"content": content, "capability": "chat", "auto_route": True},
        semantic_enabled=semantic_enabled,
    )
    return CapabilityRouter().decide(signals)


def test_paraphrase_stays_in_chat_when_enhancement_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embedder = FakeEmbedder()
    decision = _decide(
        PARAPHRASE,
        semantic_enabled=False,
        embedder=embedder,
        monkeypatch=monkeypatch,
    )
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False
    assert embedder.calls == 0


def test_high_confidence_unique_paraphrase_routes_to_visualize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _decide(
        PARAPHRASE,
        semantic_enabled=True,
        embedder=FakeEmbedder(),
        monkeypatch=monkeypatch,
    )
    assert decision.strategy == "semantic"
    assert decision.outcome == "route"
    assert decision.capability == "visualize"
    assert decision.auto_routed is True


def test_close_contest_does_not_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _decide(
        "close contest",
        semantic_enabled=True,
        embedder=FakeEmbedder(),
        monkeypatch=monkeypatch,
    )
    assert decision.capability == "chat"
    assert decision.auto_routed is False
    assert decision.outcome in {"abstain", "suggest"}


def test_uncalibrated_model_may_suggest_but_not_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _decide(
        PARAPHRASE,
        semantic_enabled=True,
        embedder=FakeEmbedder(),
        calibrated=False,
        monkeypatch=monkeypatch,
    )
    assert decision.capability == "chat"
    assert decision.auto_routed is False
    assert decision.outcome == "suggest"
    assert decision.suggested_capability == "visualize"


def test_embedding_timeout_falls_back_to_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _decide(
        PARAPHRASE,
        semantic_enabled=True,
        embedder=FakeEmbedder(delay=1.0),
        monkeypatch=monkeypatch,
    )
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


def test_embedding_failure_falls_back_to_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _decide(
        PARAPHRASE,
        semantic_enabled=True,
        embedder=FakeEmbedder(fail=True),
        monkeypatch=monkeypatch,
    )
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
    assert decision.auto_routed is False


def test_moderate_confidence_suggests_without_switching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _decide(
        "show that derivation more clearly",
        semantic_enabled=True,
        embedder=FakeEmbedder(),
        monkeypatch=monkeypatch,
    )
    assert decision.capability == "chat"
    assert decision.auto_routed is False
    assert decision.outcome == "suggest"
    assert decision.suggested_capability == "visualize"


def test_default_capability_top_score_abstains() -> None:
    from deeptutor.runtime.capability_routing.abstain import evaluate_semantic_verdict
    from deeptutor.runtime.capability_routing.semantic import SemanticScoreResult

    verdict = evaluate_semantic_verdict(
        SemanticScoreResult(
            "scored",
            (("chat", 0.95), ("visualize", 0.80)),
            "scored",
        ),
        thresholds={
            "default": {
                "medium": {
                    "threshold": 0.82,
                    "margin_min": 0.08,
                    "suggest_threshold": 0.72,
                }
            }
        },
        risk_by_capability={"visualize": "medium"},
        default_capability="chat",
    )
    assert verdict.outcome == "abstain"


def test_noninteractive_semantic_suggest_abstains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "deeptutor.runtime.capability_routing.semantic.get_embedder",
        lambda: FakeEmbedder(),
    )
    monkeypatch.setattr(
        "deeptutor.runtime.capability_routing.semantic.embedding_is_calibrated",
        lambda: False,
    )
    signals = collect_routing_signals(
        {"content": PARAPHRASE, "capability": "chat", "auto_route": True},
        entry_kind="cli",
        semantic_enabled=True,
        interactive=False,
    )
    decision = CapabilityRouter().decide(signals)
    assert decision.outcome == "abstain"
    assert decision.capability == "chat"
