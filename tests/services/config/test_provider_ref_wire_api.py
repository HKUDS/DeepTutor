"""Regression tests for legacy ``wire_api`` surviving a ``provider_ref`` link."""

from __future__ import annotations

import pytest

from deeptutor.services.config import provider_runtime


def _catalog(*, wire_api: str = "responses") -> dict:
    legacy = {
        "id": "prof-legacy",
        "name": "Legacy Responses",
        "binding": "openai",
        "api_key": "sk-legacy",
        "base_url": "https://api.openai.com/v1",
        "wire_api": wire_api,
        "extra_headers": {"X-Gateway-Auth": "gateway-secret"},
        "models": [{"id": "m-leg", "model": "gpt-4o"}],
    }
    referring = {
        "id": "prof-user",
        "name": "User model",
        "binding": "openai",
        "api_key": "sk-user",
        "models": [
            {
                "id": "mod-user",
                "model": "gpt-4o",
                "provider_ref": {"service": "llm", "profile_id": "prof-legacy"},
            }
        ],
    }
    return {
        "version": 1,
        "services": {
            "llm": {
                "active_profile_id": "prof-user",
                "active_model_id": "mod-user",
                "profiles": [legacy, referring],
            },
            "task": {
                "mode": "profiles",
                "active_profile_id": "prof-user",
                "active_model_id": "mod-user",
                "profiles": [legacy, referring],
            },
        },
    }


@pytest.mark.parametrize(
    ("wire_api", "api_format"),
    [("responses", "openai_responses"), ("chat_completions", "openai_chat")],
)
def test_provider_ref_to_legacy_profile_keeps_wire_api_and_headers(
    wire_api: str, api_format: str
) -> None:
    catalog = _catalog(wire_api=wire_api)
    direct = provider_runtime.resolve_llm_runtime_config(
        catalog, llm_selection={"profile_id": "prof-legacy", "model_id": "m-leg"}
    )
    via_ref = provider_runtime.resolve_llm_runtime_config(catalog)

    assert (direct.api_format, direct.wire_api) == (api_format, wire_api)
    assert (via_ref.api_format, via_ref.wire_api) == (api_format, wire_api)
    assert via_ref.api_key == direct.api_key == "sk-legacy"
    assert via_ref.base_url == direct.base_url == "https://api.openai.com/v1"
    assert via_ref.extra_headers == direct.extra_headers == {"X-Gateway-Auth": "gateway-secret"}


def test_task_service_provider_ref_keeps_wire_api_and_headers() -> None:
    via_ref = provider_runtime.resolve_llm_runtime_config(_catalog(), service_name="task")
    assert (via_ref.api_format, via_ref.wire_api) == ("openai_responses", "responses")
    assert via_ref.extra_headers == {"X-Gateway-Auth": "gateway-secret"}
    assert via_ref.api_key == "sk-legacy"


def test_explicit_source_api_format_wins_over_legacy_wire_api() -> None:
    catalog = _catalog()
    catalog["services"]["llm"]["profiles"][0]["api_format"] = "openai_chat"
    resolved = provider_runtime.resolve_llm_runtime_config(catalog)
    assert (resolved.api_format, resolved.wire_api) == ("openai_chat", "chat_completions")


def test_auto_api_format_and_auto_wire_api_keep_default_resolution() -> None:
    catalog = _catalog(wire_api="auto")
    resolved = provider_runtime.resolve_llm_runtime_config(catalog)
    assert (resolved.api_format, resolved.wire_api) == ("auto", "auto")


def test_normalized_referring_profile_still_inherits_legacy_source_wire_api() -> None:
    catalog = _catalog(wire_api="responses")
    catalog["services"]["llm"]["profiles"][1]["api_format"] = "auto"
    catalog["services"]["llm"]["profiles"][1]["wire_api"] = "auto"
    resolved = provider_runtime.resolve_llm_runtime_config(catalog)
    assert (resolved.api_format, resolved.wire_api) == ("openai_responses", "responses")


def test_switching_back_to_auto_is_not_overridden_by_stale_wire_api_mirror() -> None:
    catalog = _catalog(wire_api="responses")
    catalog["services"]["llm"]["profiles"][0]["api_format"] = "auto"
    via_ref = provider_runtime.resolve_llm_runtime_config(catalog)
    direct = provider_runtime.resolve_llm_runtime_config(
        catalog, llm_selection={"profile_id": "prof-legacy", "model_id": "m-leg"}
    )
    assert (via_ref.api_format, via_ref.wire_api) == ("auto", "auto")
    assert (direct.api_format, direct.wire_api) == ("auto", "auto")
