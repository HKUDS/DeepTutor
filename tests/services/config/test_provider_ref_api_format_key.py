"""Regression: ``resolve_profile_provider`` must always keep ``api_format``."""

from __future__ import annotations

import pytest

from deeptutor.services.config.provider_links import resolve_profile_provider
from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config


def _linked_catalog(*, source: dict, profile: dict) -> tuple[dict, dict, dict]:
    src = {
        "id": "prof-legacy",
        "name": "Legacy Source",
        "binding": "openai",
        "api_key": "sk-legacy",
        "base_url": "https://api.openai.com/v1",
        "models": [{"id": "m-leg", "model": "gpt-4o"}],
        **source,
    }
    prof = {
        "id": "prof-user",
        "name": "User model",
        "binding": "openai",
        "models": [
            {
                "id": "mod-user",
                "model": "gpt-4o",
                "provider_ref": {"service": "llm", "profile_id": "prof-legacy"},
            }
        ],
        **profile,
    }
    catalog = {
        "version": 1,
        "services": {
            "llm": {
                "active_profile_id": "prof-user",
                "active_model_id": "mod-user",
                "profiles": [src, prof],
            }
        },
    }
    return catalog, src, prof


@pytest.mark.parametrize(
    ("source", "profile", "expected_format"),
    [
        # Unset on both sides (the case that raised KeyError on dev).
        ({}, {}, "auto"),
        # Normalized referring profile pointing to a legacy wire_api-only source.
        ({"wire_api": "responses"}, {"api_format": "auto", "wire_api": "auto"}, "openai_responses"),
        ({"wire_api": "chat_completions"}, {}, "openai_chat"),
        # Legacy wire_api directly on a referring profile linked at profile level.
        ({}, {"wire_api": "responses"}, "openai_responses"),
        # Source with an explicit api_format is inherited as-is.
        ({"api_format": "openai_chat", "wire_api": "chat_completions"}, {}, "openai_chat"),
    ],
)
def test_resolve_profile_provider_always_sets_api_format(
    source: dict, profile: dict, expected_format: str
) -> None:
    catalog, src, prof = _linked_catalog(source=source, profile=profile)
    if profile.get("wire_api") not in (None, "auto"):
        # Link the whole profile rather than one model so the profile's own
        # protocol applies (uses_profile_provider=True).
        prof["provider_ref"] = {"service": "llm", "profile_id": "prof-legacy"}
        del prof["models"][0]["provider_ref"]
    resolved = resolve_profile_provider(catalog, "llm", prof, prof["models"][0])

    assert resolved["api_format"] == expected_format
    runtime = resolve_llm_runtime_config(catalog)
    assert runtime.api_format == expected_format


def test_model_level_ref_to_other_source_ignores_profile_wire_api_key() -> None:
    """A model selecting a different provider uses that source's protocol (#2759)."""
    catalog, src, prof = _linked_catalog(source={}, profile={"wire_api": "responses"})
    resolved = resolve_profile_provider(catalog, "llm", prof, prof["models"][0])

    assert resolved["api_format"] == "auto"
    assert resolved["wire_api"] == "auto"
    runtime = resolve_llm_runtime_config(catalog)
    assert runtime.api_format == "auto"


@pytest.mark.parametrize(
    ("wire_api", "expected_format"),
    [("responses", "openai_responses"), ("chat_completions", "openai_chat")],
)
def test_legacy_fixed_format_provider_matches_direct_selection(
    wire_api: str, expected_format: str
) -> None:
    catalog, src, prof = _linked_catalog(
        source={"binding": "azure_openai", "wire_api": wire_api},
        profile={"api_format": "auto", "wire_api": "auto"},
    )
    resolved = resolve_profile_provider(catalog, "llm", prof, prof["models"][0])
    assert "api_format" in resolved

    direct = resolve_llm_runtime_config(
        catalog, llm_selection={"profile_id": src["id"], "model_id": src["models"][0]["id"]}
    )
    linked = resolve_llm_runtime_config(catalog)
    assert direct.provider_name == linked.provider_name == "azure_openai"
    assert (direct.api_format, direct.wire_api) == (expected_format, "auto")
    assert (linked.api_format, linked.wire_api) == (direct.api_format, direct.wire_api)
