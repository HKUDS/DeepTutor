"""Companion personality presets: lookup, Soul rendering, soul_origin round-trip."""

from __future__ import annotations

import pytest

from deeptutor.services.companion.personas import (
    COMPANION_PERSONAS,
    DEFAULT_PERSONA_ID,
    SOUL_ORIGIN_TYPE,
    UnknownPersonaError,
    get_persona,
    persona_id_from_origin,
    render_soul,
    soul_origin_for,
)


def test_three_presets_with_unique_ids() -> None:
    ids = [persona.id for persona in COMPANION_PERSONAS]
    assert len(ids) == 3
    assert len(set(ids)) == 3


def test_default_is_classmate() -> None:
    assert DEFAULT_PERSONA_ID == "classmate"


def test_unknown_persona_rejected() -> None:
    with pytest.raises(UnknownPersonaError):
        get_persona("nope")
    with pytest.raises(UnknownPersonaError):
        render_soul("nope")
    with pytest.raises(UnknownPersonaError):
        soul_origin_for("nope")


@pytest.mark.parametrize("persona", COMPANION_PERSONAS, ids=lambda p: p.id)
def test_soul_has_own_voice_and_shared_rules(persona) -> None:
    soul = render_soul(persona.id)
    assert soul.startswith("# Soul")
    assert persona.voice.strip() in soul
    assert "## How I talk with you" in soul


def test_souls_differ_between_presets() -> None:
    souls = {render_soul(persona.id) for persona in COMPANION_PERSONAS}
    assert len(souls) == len(COMPANION_PERSONAS)


@pytest.mark.parametrize("persona", COMPANION_PERSONAS, ids=lambda p: p.id)
def test_soul_origin_round_trip(persona) -> None:
    origin = soul_origin_for(persona.id)
    assert origin == {"type": SOUL_ORIGIN_TYPE, "id": persona.id}
    assert persona_id_from_origin(origin) == persona.id


@pytest.mark.parametrize(
    "origin",
    [
        None,
        {},
        {"type": "library", "id": "senior"},
        {"type": SOUL_ORIGIN_TYPE, "id": "retired-preset"},
    ],
)
def test_foreign_or_stale_origin_falls_back_to_default(origin) -> None:
    assert persona_id_from_origin(origin) == DEFAULT_PERSONA_ID
