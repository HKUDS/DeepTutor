"""Runtime settings for post-turn mathematical formula verification.

Reads ``math_verify`` from ``data/user/settings/main.yaml`` via
:class:`deeptutor.utils.config_manager.ConfigManager` and merges in code
defaults without persisting untouched defaults back to disk.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from deeptutor.utils.config_manager import ConfigManager

DEFAULT_ENABLED = False
DEFAULT_CAPABILITIES: tuple[str, ...] = (
    "chat",
    "deep_solve",
    "mastery_path",
    "ask_questions",
)
DEFAULT_SHOW_UNDECIDABLE = False
DEFAULT_MAX_FORMULAS_PER_MESSAGE = 50
DEFAULT_PER_FORMULA_TIMEOUT_S = 2.0

ALLOWED_MATH_VERIFY_CAPABILITIES: frozenset[str] = frozenset(
    {
        "chat",
        "deep_solve",
        "mastery_path",
        "ask_questions",
        "deep_research",
        "immersive_reading",
    }
)


@dataclass(frozen=True)
class MathVerifySettings:
    """Resolved runtime configuration for one verification check."""

    enabled: bool = DEFAULT_ENABLED
    capabilities: tuple[str, ...] = DEFAULT_CAPABILITIES
    show_undecidable: bool = DEFAULT_SHOW_UNDECIDABLE
    max_formulas_per_message: int = DEFAULT_MAX_FORMULAS_PER_MESSAGE
    per_formula_timeout_s: float = DEFAULT_PER_FORMULA_TIMEOUT_S

    def allows_capability(self, capability: str) -> bool:
        name = str(capability or "chat").strip() or "chat"
        return name in self.capabilities

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "capabilities": list(self.capabilities),
            "show_undecidable": self.show_undecidable,
            "max_formulas_per_message": self.max_formulas_per_message,
            "per_formula_timeout_s": self.per_formula_timeout_s,
        }


def _coerce_bool(raw: Any, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in {"true", "1", "yes", "on"}:
            return True
        if low in {"false", "0", "no", "off"}:
            return False
    return default


def _coerce_int(raw: Any, default: int, *, lo: int, hi: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


def _coerce_float(raw: Any, default: float, *, lo: float, hi: float) -> float:
    if isinstance(raw, bool):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


def _coerce_capabilities(raw: Any, default: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(raw, list | tuple):
        return default
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        name = str(item or "").strip()
        if name and name in ALLOWED_MATH_VERIFY_CAPABILITIES and name not in seen:
            seen.add(name)
            cleaned.append(name)
    return tuple(cleaned)


def parse_math_verify_settings(raw_block: dict[str, Any] | None) -> MathVerifySettings:
    """Resolve a raw ``math_verify`` config mapping into clamped settings."""

    cfg = raw_block if isinstance(raw_block, dict) else {}
    return MathVerifySettings(
        enabled=_coerce_bool(cfg.get("enabled"), DEFAULT_ENABLED),
        capabilities=(
            _coerce_capabilities(cfg.get("capabilities"), DEFAULT_CAPABILITIES)
            if "capabilities" in cfg
            else DEFAULT_CAPABILITIES
        ),
        show_undecidable=_coerce_bool(cfg.get("show_undecidable"), DEFAULT_SHOW_UNDECIDABLE),
        max_formulas_per_message=_coerce_int(
            cfg.get("max_formulas_per_message"),
            DEFAULT_MAX_FORMULAS_PER_MESSAGE,
            lo=1,
            hi=200,
        ),
        per_formula_timeout_s=_coerce_float(
            cfg.get("per_formula_timeout_s"),
            DEFAULT_PER_FORMULA_TIMEOUT_S,
            lo=0.5,
            hi=10.0,
        ),
    )


def load_math_verify_settings() -> MathVerifySettings:
    """Load current settings from ``main.yaml`` merged with code defaults."""

    try:
        main_cfg = ConfigManager().load_config()
    except Exception:
        main_cfg = {}
    raw_block = main_cfg.get("math_verify") if isinstance(main_cfg, dict) else None
    return parse_math_verify_settings(raw_block if isinstance(raw_block, dict) else None)
