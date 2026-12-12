"""GitLearnOS knowledge construction, differential diagnosis, and model cards."""

from .diagnosis import (
    DiagnosisGateReport,
    DiagnosisWriteBarrierError,
    apply_contradiction_inquiry,
    apply_external_resolution,
    evaluate_diagnosis_gates,
    falsify_hypothesis,
    promote_mastery_with_delayed_transfer,
)
from .model_promotion import ModelPromotionError, evaluate_model_promotion, promote_model_card
from .schemas import (
    DerivedConclusion,
    FalsificationEntry,
    HypothesisClass,
    HypothesisEntry,
    KnowledgeGapCard,
    KnowledgePointCard,
    ReusableModelCard,
    SourceRegistrationCard,
    TargetedVariantSpec,
    TeacherHandoffCard,
    WritebackReceipt,
)
from .service import KnowledgeConstructService
from .variant_contract import (
    VariantContractError,
    detect_natural_language_override,
    validate_targeted_variant,
)

__all__ = [
    "DerivedConclusion",
    "DiagnosisGateReport",
    "DiagnosisWriteBarrierError",
    "FalsificationEntry",
    "HypothesisClass",
    "HypothesisEntry",
    "KnowledgeConstructService",
    "KnowledgeGapCard",
    "KnowledgePointCard",
    "ModelPromotionError",
    "ReusableModelCard",
    "SourceRegistrationCard",
    "TargetedVariantSpec",
    "TeacherHandoffCard",
    "VariantContractError",
    "WritebackReceipt",
    "apply_contradiction_inquiry",
    "apply_external_resolution",
    "detect_natural_language_override",
    "evaluate_diagnosis_gates",
    "evaluate_model_promotion",
    "falsify_hypothesis",
    "promote_mastery_with_delayed_transfer",
    "promote_model_card",
    "validate_targeted_variant",
]
