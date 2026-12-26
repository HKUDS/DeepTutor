"""Code-enforced Auto guards. Configuration cannot disable these checks."""

from __future__ import annotations

from dataclasses import dataclass

from deeptutor.runtime.capability_routing.eligibility import CandidateSet
from deeptutor.runtime.capability_routing.signals import RoutingSignals

_SPECIAL_REASONS = {
    "selection_tutor": "Side tutor conversations stay on their current mode.",
    "note_companion": "Note companion conversations stay on their current mode.",
    "creation": "Creation conversations stay on their current mode.",
    "handoff": "Handoff conversations stay on their current mode.",
    "regenerate": "Regenerate turns stay on their current mode.",
    "preserve_session_preferences": "Preserved-preference turns stay on their current mode.",
    "followup_question": "Follow-up questions stay on their current mode.",
    "partner": "Messaging-partner conversations stay on their current mode.",
}


@dataclass(frozen=True)
class GuardResult:
    status: str
    reason: str

    @property
    def blocked(self) -> bool:
        return self.status == "block"

    @property
    def suggest_only(self) -> bool:
        return self.status == "pass_suggest_only"


def evaluate_guard(signals: RoutingSignals, candidates: CandidateSet) -> GuardResult:
    if not signals.effective_auto_route:
        return GuardResult("block", "Auto is off for this turn.")
    requested = str(signals.requested_capability or "").strip() or "chat"
    default_actions = {candidates.default_capability, "chat"}
    if requested not in default_actions:
        return GuardResult("block", "The learner already chose a non-default mode.")
    for flag, reason in _SPECIAL_REASONS.items():
        if signals.special_context.get(flag):
            return GuardResult("block", reason)
    # v1 has no attachment-only routing rules. Empty content always stays in
    # the default mode; attachment_signals is reserved for a later extension.
    if not str(signals.content or "").strip():
        return GuardResult("block", "Empty turns stay in the default mode.")
    if signals.capability_once:
        return GuardResult("block", "One-shot capability turns stay on their chosen mode.")
    if candidates.suggest_once and not candidates.auto_route:
        return GuardResult(
            "pass_suggest_only",
            "This workspace may suggest a specialized mode but must not switch silently.",
        )
    if not candidates.auto_route:
        return GuardResult("block", "This workspace does not allow automatic switching.")
    return GuardResult("pass", "Auto may consider a specialized mode.")
