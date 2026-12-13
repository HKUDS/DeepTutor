"""CapabilityManifest optional self-description fields + registry plumbing.

The two fields (``cognitive_class`` / ``effort_hint``) are purely informational
metadata: defaults keep every existing manifest semantically unchanged, valid
values are passed through untouched, and invalid values are rejected at
construction time so a bad plugin manifest fails fast instead of silently
routing a turn to the wrong tier.
"""

from __future__ import annotations

import pytest

from deeptutor.core.capability_protocol import (
    COGNITIVE_CLASSES,
    EFFORT_HINTS,
    CapabilityManifest,
    TurnCapability,
)


def test_defaults_keep_existing_manifests_unchanged() -> None:
    manifest = CapabilityManifest(name="chat", description="x")

    assert manifest.cognitive_class == "primary"
    assert manifest.effort_hint == "medium"


def test_accepts_valid_values() -> None:
    manifest = CapabilityManifest(
        name="deep_solve",
        description="x",
        cognitive_class="deep",
        effort_hint="high",
    )

    assert manifest.cognitive_class == "deep"
    assert manifest.effort_hint == "high"


@pytest.mark.parametrize("value", sorted(COGNITIVE_CLASSES))
def test_each_valid_cognitive_class_is_accepted(value: str) -> None:
    manifest = CapabilityManifest(name="x", description="", cognitive_class=value)

    assert manifest.cognitive_class == value


@pytest.mark.parametrize("value", sorted(EFFORT_HINTS))
def test_each_valid_effort_hint_is_accepted(value: str) -> None:
    manifest = CapabilityManifest(name="x", description="", effort_hint=value)

    assert manifest.effort_hint == value


@pytest.mark.parametrize("value", ["", "PRIMARY", "slow", "fast ", "fast\t", None])
def test_invalid_cognitive_class_is_rejected(value: object) -> None:
    with pytest.raises(ValueError, match="cognitive_class"):
        CapabilityManifest(name="x", description="", cognitive_class=value)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["", "HIGH", "extreme", "low ", None])
def test_invalid_effort_hint_is_rejected(value: object) -> None:
    with pytest.raises(ValueError, match="effort_hint"):
        CapabilityManifest(name="x", description="", effort_hint=value)  # type: ignore[arg-type]


class _FakeCapability(TurnCapability):
    def __init__(self, manifest: CapabilityManifest) -> None:
        self.manifest = manifest

    async def run(self, context, stream) -> None:  # pragma: no cover - not executed
        return None


def test_registry_manifests_expose_the_fields_for_builtins() -> None:
    from deeptutor.runtime.registry.capability_registry import get_capability_registry

    rows = get_capability_registry().get_manifests()

    assert rows
    for row in rows:
        assert row["cognitive_class"] in COGNITIVE_CLASSES
        assert row["effort_hint"] in EFFORT_HINTS


def test_registry_propagates_declared_values() -> None:
    from deeptutor.runtime.registry.capability_registry import CapabilityRegistry

    registry = CapabilityRegistry()
    registry.register(
        _FakeCapability(
            CapabilityManifest(
                name="chat",
                description="x",
                cognitive_class="deep",
                effort_hint="high",
            )
        )
    )

    rows = {row["name"]: row for row in registry.get_manifests()}

    assert rows["chat"]["cognitive_class"] == "deep"
    assert rows["chat"]["effort_hint"] == "high"