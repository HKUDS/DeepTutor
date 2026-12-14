"""Post-turn deterministic mathematical formula verification service."""

from __future__ import annotations

from .extractor import extract_verifiable_formulas, has_verifiable_math_candidates
from .formula_key import compute_formula_key, normalize_tex_for_key
from .models import (
    ExtractedFormula,
    MathVerifyRecord,
    RelationClaim,
    UndecidableReason,
    Verdict,
    VerifyItem,
    VerifyStatus,
    summarize_items,
)
from .pool import MathVerifyWorkerPool
from .service import (
    METADATA_KEY,
    MODULE_NAME,
    STALE_JOB_TIMEOUT_SECONDS,
    MathVerifyCoordinator,
    get_math_verify_coordinator,
    is_math_verify_available,
    normalize_math_verify_record,
    start_math_verify,
    stop_math_verify,
)
from .settings import (
    ALLOWED_MATH_VERIFY_CAPABILITIES,
    DEFAULT_CAPABILITIES,
    DEFAULT_ENABLED,
    DEFAULT_MAX_FORMULAS_PER_MESSAGE,
    DEFAULT_PER_FORMULA_TIMEOUT_S,
    DEFAULT_SHOW_UNDECIDABLE,
    MathVerifySettings,
    load_math_verify_settings,
    parse_math_verify_settings,
)

__all__ = [
    "ALLOWED_MATH_VERIFY_CAPABILITIES",
    "DEFAULT_CAPABILITIES",
    "DEFAULT_ENABLED",
    "DEFAULT_MAX_FORMULAS_PER_MESSAGE",
    "DEFAULT_PER_FORMULA_TIMEOUT_S",
    "DEFAULT_SHOW_UNDECIDABLE",
    "ExtractedFormula",
    "METADATA_KEY",
    "MODULE_NAME",
    "MathVerifyCoordinator",
    "MathVerifyRecord",
    "MathVerifySettings",
    "MathVerifyWorkerPool",
    "RelationClaim",
    "STALE_JOB_TIMEOUT_SECONDS",
    "UndecidableReason",
    "Verdict",
    "VerifyItem",
    "VerifyStatus",
    "compute_formula_key",
    "extract_verifiable_formulas",
    "get_math_verify_coordinator",
    "has_verifiable_math_candidates",
    "is_math_verify_available",
    "load_math_verify_settings",
    "normalize_math_verify_record",
    "normalize_tex_for_key",
    "parse_math_verify_settings",
    "start_math_verify",
    "stop_math_verify",
    "summarize_items",
]
