"""Optional paraphrase scoring. Disabled unless semantic routing is on."""

from __future__ import annotations

from dataclasses import dataclass

from deeptutor.runtime.capability_routing.eligibility import CandidateSet
from deeptutor.runtime.capability_routing.signals import RoutingSignals


@dataclass(frozen=True)
class SemanticScoreResult:
    status: str
    scores: tuple[tuple[str, float], ...]
    reason: str


def score_candidates(
    signals: RoutingSignals,
    candidates: CandidateSet,
) -> SemanticScoreResult:
    if not signals.semantic_enabled:
        return SemanticScoreResult("skipped", (), "Paraphrase recognition is off.")
    # Phase 2 keeps the scorer as a no-op so rule routing stays the only path.
    _ = candidates
    return SemanticScoreResult("degraded", (), "Paraphrase recognition is not available yet.")
