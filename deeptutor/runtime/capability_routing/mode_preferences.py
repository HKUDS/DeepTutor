"""Defaults, normalization, and metadata for per-mode Auto routing preferences."""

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
    cap
    for cap, pref in DEFAULT_ROUTING_MODE_PREFERENCES.items()
    if pref["require_confirm"]
)

_PREREQUISITE_HINTS: dict[str, str] = {
    "math_animator": "Requires the optional Manim renderer module.",
    "audio_overview": "Attach a knowledge base or note at run time.",
}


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
    return {
        cap: dict(pref) for cap, pref in DEFAULT_ROUTING_MODE_PREFERENCES.items()
    }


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


def mode_enabled(
    capability: str,
    preferences: Mapping[str, Mapping[str, bool]] | None = None,
) -> bool:
    """Return whether Auto may route into ``capability``."""
    if capability not in DEFAULT_ROUTING_MODE_PREFERENCES:
        return True
    if preferences is None:
        return DEFAULT_ROUTING_MODE_PREFERENCES[capability]["enabled"]
    entry = preferences.get(capability)
    if not isinstance(entry, Mapping):
        return DEFAULT_ROUTING_MODE_PREFERENCES[capability]["enabled"]
    return bool(entry.get("enabled", DEFAULT_ROUTING_MODE_PREFERENCES[capability]["enabled"]))


def mode_requires_confirm(
    capability: str,
    preferences: Mapping[str, Mapping[str, bool]] | None = None,
) -> bool:
    """Return whether Auto must pause for confirmation before entering ``capability``."""
    if capability not in DEFAULT_ROUTING_MODE_PREFERENCES:
        return False
    if preferences is None:
        return DEFAULT_ROUTING_MODE_PREFERENCES[capability]["require_confirm"]
    entry = preferences.get(capability)
    if not isinstance(entry, Mapping):
        return DEFAULT_ROUTING_MODE_PREFERENCES[capability]["require_confirm"]
    return bool(
        entry.get(
            "require_confirm",
            DEFAULT_ROUTING_MODE_PREFERENCES[capability]["require_confirm"],
        )
    )


def load_runtime_mode_preferences() -> dict[str, dict[str, bool]]:
    """Load and normalize per-mode preferences from current runtime system settings."""
    try:
        from deeptutor.services.config.runtime_settings import load_system_settings

        return normalize_mode_preferences(
            load_system_settings().get("capability_routing_modes")
        )
    except Exception:
        return default_mode_preferences()


def _capability_available_for_settings(capability: str) -> bool:
    available = True
    try:
        from deeptutor.modules.catalog import contribution_enabled

        available = bool(contribution_enabled("capabilities", capability))
    except Exception:
        available = True
    if not available:
        return False
    try:
        from deeptutor.multi_user.learning_access import current_learning_policy

        policy = current_learning_policy()
        if policy:
            allowed = set(policy.get("allowed_capabilities") or [])
            if capability not in allowed:
                return False
    except Exception:
        pass
    return True


def build_routing_modes_metadata() -> list[dict[str, Any]]:
    """Return authoritative per-mode metadata for Settings → Chat."""
    try:
        from deeptutor.services.session.background_tasks import BACKGROUND_CAPABILITIES

        background_caps = BACKGROUND_CAPABILITIES
    except Exception:
        background_caps = frozenset(
            {
                "deep_question",
                "deep_research",
                "visualize",
                "video_lesson",
                "math_animator",
                "audio_overview",
            }
        )
    items: list[dict[str, Any]] = []
    for cap in CONFIGURABLE_ROUTING_MODES:
        defaults = DEFAULT_ROUTING_MODE_PREFERENCES[cap]
        items.append(
            {
                "capability": cap,
                "available": _capability_available_for_settings(cap),
                "supports_background": cap in background_caps,
                "default_enabled": defaults["enabled"],
                "default_require_confirm": defaults["require_confirm"],
                "prerequisite_hint": _PREREQUISITE_HINTS.get(cap),
            }
        )
    return items
