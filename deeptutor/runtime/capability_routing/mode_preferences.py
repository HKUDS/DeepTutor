"""Defaults, normalization, and metadata for per-mode Auto routing preferences."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from deeptutor.services.config.capability_routing_prefs import (
    CONFIGURABLE_ROUTING_MODES,
    DEFAULT_CONFIRM_REQUIRED_CAPABILITIES,
    DEFAULT_ROUTING_MODE_PREFERENCES,
    default_mode_preferences,
    normalize_mode_preferences,
)

__all__ = [
    "CONFIGURABLE_ROUTING_MODES",
    "DEFAULT_CONFIRM_REQUIRED_CAPABILITIES",
    "DEFAULT_ROUTING_MODE_PREFERENCES",
    "build_routing_modes_metadata",
    "default_mode_preferences",
    "load_runtime_mode_preferences",
    "mode_enabled",
    "mode_requires_confirm",
    "normalize_mode_preferences",
]

_PREREQUISITE_HINTS: dict[str, str] = {
    "math_animator": "Requires the optional Manim renderer module.",
    "audio_overview": "Attach a knowledge base or note at run time.",
}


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

        return normalize_mode_preferences(load_system_settings().get("capability_routing_modes"))
    except Exception:
        return default_mode_preferences()


def _capability_available_for_settings(
    capability: str,
    granted_capabilities: Collection[str] | None = None,
) -> bool:
    available = True
    try:
        from deeptutor.modules.catalog import contribution_enabled

        available = bool(contribution_enabled("capabilities", capability))
    except Exception:
        available = True
    if not available:
        return False
    if granted_capabilities is not None and capability not in granted_capabilities:
        return False
    return True


def build_routing_modes_metadata(
    *,
    granted_capabilities: Collection[str] | None = None,
) -> list[dict[str, Any]]:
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
                "available": _capability_available_for_settings(cap, granted_capabilities),
                "supports_background": cap in background_caps,
                "default_enabled": defaults["enabled"],
                "default_require_confirm": defaults["require_confirm"],
                "prerequisite_hint": _PREREQUISITE_HINTS.get(cap),
            }
        )
    return items
