"""Promotion gate for ReusableModelCard: >=2 distinct observations or authoritative method."""

from __future__ import annotations

from .schemas import ReusableModelCard


class ModelPromotionError(ValueError):
    """Raised when a draft model card fails promotion requirements."""


def evaluate_model_promotion(card: ReusableModelCard) -> tuple[bool, list[str]]:
    """Return ``(eligible, blocking_reasons)`` for promoting ``card`` to ``active``."""
    reasons: list[str] = []
    distinct_evidence = [e for e in dict.fromkeys(card.promotion_evidence_ids) if e.strip()]
    is_authoritative = card.synthesis_source in {"teacher", "source"}

    if not is_authoritative and len(distinct_evidence) < 2:
        reasons.append(
            "Promotion requires at least 2 distinct observation/review evidence IDs "
            "(or an explicit teacher/authoritative source contribution)."
        )
    if card.conflicts:
        reasons.append(
            f"Unresolved blocking conflicts prevent promotion: {', '.join(card.conflicts)}"
        )
    if not card.recognition_cues:
        reasons.append("Reusable model must include at least one recognition cue.")
    if not card.answer_structure:
        reasons.append("Reusable model must include a shortest reliable answer structure.")
    if not (card.limits_and_non_examples or card.common_traps):
        reasons.append("Reusable model must record limits, non-examples, or common traps.")

    return len(reasons) == 0, reasons


def promote_model_card(card: ReusableModelCard) -> ReusableModelCard:
    """Promote ``card`` from ``draft`` to ``active`` after passing all evidence gates."""
    eligible, reasons = evaluate_model_promotion(card)
    if not eligible:
        raise ModelPromotionError("; ".join(reasons))
    return card.model_copy(update={"status": "active"})
