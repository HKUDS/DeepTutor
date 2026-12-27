"""Pure defaults and normalization helpers for per-mode Auto routing preferences."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

CONFIGURABLE_ROUTING_MODES: tuple[str, ...] = (
    "deep_solve",
    "ask_questions",
    "deep_question",
    "visualize",
    "deep_research",
    "video_lesson",
    "math_animator",
    "audio_overview",
)

DEFAULT_ROUTING_MODE_PREFERENCES: dict[str, dict[str, bool]] = {
    "deep_solve": {"enabled": True, "require_confirm": False},
    "ask_questions": {"enabled": True, "require_confirm": False},
    "deep_question": {"enabled": True, "require_confirm": False},
    "visualize": {"enabled": True, "require_confirm": False},
    "deep_research": {"enabled": True, "require_confirm": True},
    "video_lesson": {"enabled": True, "require_confirm": True},
    "math_animator": {"enabled": True, "require_confirm": True},
    "audio_overview": {"enabled": True, "require_confirm": True},
}

DEFAULT_CONFIRM_REQUIRED_CAPABILITIES: frozenset[str] = frozenset(
    cap for cap, pref in DEFAULT_ROUTING_MODE_PREFERENCES.items() if pref["require_confirm"]
)


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    return default


def default_mode_preferences() -> dict[str, dict[str, bool]]:
    """Return a fresh copy of the default per-mode Auto routing matrix."""
    return {cap: dict(pref) for cap, pref in DEFAULT_ROUTING_MODE_PREFERENCES.items()}


def normalize_mode_preferences(raw: Any) -> dict[str, dict[str, bool]]:
    """Merge learner overrides onto defaults, ignoring unknown/non-configurable keys.

    Implements ``data-model.md`` ``PerModeRoutingPreference.{capability, enabled, require_confirm}``.
    ``chat``, ``mastery_path``, ``immersive_reading``, and unknown keys are ignored.
    """
    normalized = default_mode_preferences()
    if not isinstance(raw, Mapping):
        return normalized
    for cap in CONFIGURABLE_ROUTING_MODES:
        entry = raw.get(cap)
        if not isinstance(entry, Mapping):
            continue
        defaults = DEFAULT_ROUTING_MODE_PREFERENCES[cap]
        normalized[cap] = {
            "enabled": _coerce_bool(entry.get("enabled"), defaults["enabled"]),
            "require_confirm": _coerce_bool(
                entry.get("require_confirm"), defaults["require_confirm"]
            ),
        }
    return normalized
