"""The ``DEEPTUTOR_LIMITS__`` env group's defaults, names and validation.

Issue #2604 asked for the source caps to become configurable *without* changing
what an unconfigured deployment does, so today's numbers live in the field
defaults below and this file is what pins them. The env names are the ones the
issue discussion settled on — a group that resolves to
``DEEPTUTOR_TOPIC_GENERATION__MAX_SOURCES`` would be a silently different
contract.
"""

from __future__ import annotations

import os

from pydantic import ValidationError
import pytest

from deeptutor.config.settings import LimitsSettings

#: The values ``deeptutor/learning/topic_generation.py`` hardcoded before #2604.
TODAYS_LIMITS = {
    "max_sources": 16,
    "max_source_excerpt": 4_000,
    "max_source_total": 24_000,
    "max_kb_documents": 60,
}

_ENV_NAMESPACE = "DEEPTUTOR_LIMITS__TOPIC_GENERATION__"


@pytest.fixture(autouse=True)
def _no_limits_in_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every case from an unset namespace, whatever the developer exports."""
    for name in [key for key in os.environ if key.upper().startswith("DEEPTUTOR_LIMITS__")]:
        monkeypatch.delenv(name, raising=False)


def _with_env(monkeypatch: pytest.MonkeyPatch, **overrides: int) -> LimitsSettings:
    for field, value in overrides.items():
        monkeypatch.setenv(f"{_ENV_NAMESPACE}{field.upper()}", str(value))
    return LimitsSettings()


def test_defaults_are_unchanged_when_the_namespace_is_unset() -> None:
    limits = LimitsSettings().topic_generation

    assert limits.model_dump() == TODAYS_LIMITS


def test_the_agreed_env_name_overrides_max_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _with_env(monkeypatch, max_sources=64)

    assert settings.topic_generation.max_sources == 64


def test_the_agreed_env_name_overrides_the_total_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _with_env(monkeypatch, max_source_total=96_000)

    assert settings.topic_generation.max_source_total == 96_000


def test_an_unset_sibling_keeps_its_default_alongside_an_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _with_env(monkeypatch, max_sources=64)
    effective = settings.topic_generation.model_dump()

    assert effective == {**TODAYS_LIMITS, "max_sources": 64}


@pytest.mark.parametrize("field", sorted(TODAYS_LIMITS))
@pytest.mark.parametrize("unusable", ["0", "-1"])
def test_a_limit_below_one_is_rejected_at_parse_time(
    monkeypatch: pytest.MonkeyPatch, field: str, unusable: str
) -> None:
    monkeypatch.setenv(f"{_ENV_NAMESPACE}{field.upper()}", unusable)

    with pytest.raises(ValidationError, match=field):
        LimitsSettings()


def test_the_excerpt_clip_may_not_exceed_the_total_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An excerpt longer than the whole budget makes the loop's arithmetic
    meaningless — it can only ever hold one source, so it is a typo."""
    with pytest.raises(ValidationError, match="max_source_excerpt"):
        _with_env(monkeypatch, max_source_excerpt=30_000, max_source_total=24_000)


def test_the_excerpt_clip_equal_to_the_budget_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _with_env(monkeypatch, max_source_excerpt=24_000, max_source_total=24_000)

    assert settings.topic_generation.max_source_excerpt == 24_000
