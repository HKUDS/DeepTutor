"""Labeled Auto routing evaluation for SC-001 and SC-002."""

from __future__ import annotations

import json
from pathlib import Path

from deeptutor.runtime.capability_routing.router import CapabilityRouter
from deeptutor.runtime.capability_routing.signals import collect_routing_signals

_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "auto_routing_eval.json"


def _load_dataset() -> dict:
    payload = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    return payload


def _decide(content: str):
    signals = collect_routing_signals(
        {"content": content, "capability": "chat", "auto_route": True}
    )
    return CapabilityRouter().decide(signals)


def test_explicit_requests_meet_sc001_accuracy() -> None:
    dataset = _load_dataset()
    cases = dataset["explicit"]
    assert cases
    hits = 0
    for case in cases:
        decision = _decide(case["content"])
        if (
            decision.outcome == "route"
            and decision.capability == case["capability"]
            and decision.auto_routed is True
        ):
            hits += 1
    assert hits / len(cases) >= 0.95


def test_near_miss_requests_meet_sc002_abstain_rate() -> None:
    dataset = _load_dataset()
    cases = dataset["near_miss"]
    assert cases
    abstained = 0
    for case in cases:
        decision = _decide(case["content"])
        if (
            decision.outcome == "abstain"
            and decision.capability == "chat"
            and decision.auto_routed is False
        ):
            abstained += 1
    assert abstained / len(cases) >= 0.95
