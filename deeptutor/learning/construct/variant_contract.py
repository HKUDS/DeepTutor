"""Single-measurement-point variant contract and natural-language writeback overrides."""

from __future__ import annotations

from .schemas import TargetedVariantSpec


class VariantContractError(ValueError):
    """Raised when a targeted variant omits its attribution or measurement contract."""


def validate_targeted_variant(spec: TargetedVariantSpec) -> TargetedVariantSpec:
    """Ensure every targeted variant isolates one measurement step and explains why."""
    if not spec.target_kp_id.strip():
        raise VariantContractError("target_kp_id is required.")
    if not spec.target_gap_id.strip() and len(spec.discriminating_pair) < 2:
        raise VariantContractError(
            "Targeted variant must name either target_gap_id or a discriminating_pair of >=2 hypotheses."
        )
    if not spec.measured_step.strip():
        raise VariantContractError("measured_step must state the exact single step being tested.")
    if not spec.why_this_question.strip() or len(spec.why_this_question.strip()) < 8:
        raise VariantContractError(
            "why_this_question attribution contract is mandatory so personalization is auditable."
        )
    if spec.variant_question.strip() == spec.original_problem.strip():
        raise VariantContractError(
            "Variant question must be a fresh item, not a verbatim copy of the original problem."
        )
    return spec


def detect_natural_language_override(utterance: str) -> str:
    """Detect single-turn user writeback overrides from Chinese or English instructions."""
    text = (utterance or "").strip().lower()
    if not text:
        return "none"
    if any(
        kw in text
        for kw in (
            "do not store",
            "don't store",
            "answer only",
            "别记",
            "不要记录",
            "只解答",
            "不入档",
        )
    ):
        return "do_not_store"
    if any(
        kw in text for kw in ("undo the last", "revert last", "撤销上次", "撤销刚才", "回滚上次")
    ):
        return "undo_last"
    if any(kw in text for kw in ("preview first", "先预览", "先给我看diff", "先看改动")):
        return "preview_first"
    if any(kw in text for kw in ("no review", "不要复习", "不安排复测", "不用复测")):
        return "no_review"
    if any(kw in text for kw in ("record only", "只记录", "仅记录")):
        return "record_only"
    return "none"
