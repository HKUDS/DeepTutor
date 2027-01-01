"""Auth-disabled failover state must recover after an operator fixes credentials."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.llm import failover
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import (
    LLMAuthenticationError,
    LLMRateLimitError,
)


def _candidate(
    profile: str = "prof-1",
    model: str = "mod-1",
    *,
    model_name: str = "m",
    api_key: str = "bad-key",
    base_url: str = "https://a/v1",
    **extra: object,
) -> failover.Candidate:
    return failover.Candidate(
        profile,
        model,
        LLMConfig(model=model_name, api_key=api_key, base_url=base_url, **extra),  # type: ignore[arg-type]
    )


def test_edited_api_key_or_model_recovers_the_same_profile_and_model_ids() -> None:
    registry = failover.ProviderHealthRegistry()
    broken = _candidate()
    registry.record_failure("u1", broken, LLMAuthenticationError("401 invalid key"))
    assert registry.state_for("u1", broken) == "disabled"

    fixed_key = _candidate(api_key="new-good-key")
    assert registry.is_available("u1", fixed_key) is True
    assert registry.state_for("u1", fixed_key) == "closed"

    registry.record_failure("u1", fixed_key, LLMAuthenticationError("401 again"))
    assert registry.state_for("u1", fixed_key) == "disabled"

    edited_model = _candidate(model_name="m-fixed", api_key="new-good-key")
    assert registry.is_available("u1", edited_model) is True
    assert registry.state_for("u1", edited_model) == "closed"


def test_unchanged_bad_credentials_stay_disabled() -> None:
    registry = failover.ProviderHealthRegistry()
    broken = _candidate()
    registry.record_failure("alice", broken, LLMAuthenticationError("401"))

    assert registry.is_available("alice", _candidate()) is False
    assert registry.is_available("alice", broken) is False
    assert registry.state_for("alice", broken) == "disabled"


def test_auth_disable_is_isolated_per_owner() -> None:
    registry = failover.ProviderHealthRegistry()
    broken = _candidate()
    registry.record_failure("alice", broken, LLMAuthenticationError("401"))

    # Editing one owner's key does not clear another owner's auth-disable.
    assert registry.is_available("bob", broken) is True


def test_endpoint_and_header_changes_invalidate_auth_disable() -> None:
    registry = failover.ProviderHealthRegistry()
    broken = _candidate()
    registry.record_failure("u1", broken, LLMAuthenticationError("401"))

    new_base_url = _candidate(base_url="https://b/v1")
    new_headers = _candidate(extra_headers={"Authorization": "Bearer fixed"})
    assert registry.state_for("u1", new_base_url) == "closed"
    assert registry.state_for("u1", new_headers) == "closed"
    assert registry.state_for("u1", _candidate()) == "disabled"


def test_success_with_stale_config_does_not_clear_new_config_health() -> None:
    registry = failover.ProviderHealthRegistry()
    broken = _candidate()
    fixed = _candidate(api_key="good-key")
    registry.record_failure("u1", broken, LLMAuthenticationError("401"))
    registry.record_failure("u1", fixed, LLMAuthenticationError("401 good key also bad"))

    registry.record_success("u1", broken)

    assert registry.state_for("u1", fixed) == "disabled"
    assert registry.is_available("u1", fixed) is False


@pytest.mark.asyncio
async def test_call_with_failover_retries_the_repaired_candidate(monkeypatch) -> None:
    registry = failover.ProviderHealthRegistry()
    monkeypatch.setattr(failover, "REGISTRY", registry)
    broken = _candidate()
    fixed = _candidate(api_key="good-key")
    attempts: list[str] = []

    async def call(candidate: failover.Candidate) -> str:
        attempts.append(candidate.config.api_key)  # type: ignore[union-attr]
        return "answer"

    registry.record_failure("u1", broken, LLMAuthenticationError("401 invalid key"))

    # Unchanged bad key is still throttled: no provider call is made.
    with pytest.raises(failover.AllProvidersUnavailable):
        await failover.call_with_failover(call, owner_id="u1", candidates=[broken])
    assert attempts == []

    # Repaired key on the same profile/model IDs is tried immediately.
    assert await failover.call_with_failover(call, owner_id="u1", candidates=[fixed]) == "answer"
    assert attempts == ["good-key"]


def test_catalog_apply_clears_auth_disables_but_keeps_cooldowns(monkeypatch) -> None:
    catalog = {
        "services": {
            "llm": {
                "active_profile_id": "prof-1",
                "active_model_id": "mod-1",
                "profiles": [
                    {
                        "id": "prof-1",
                        "name": "Primary",
                        "binding": "openai",
                        "api_key": "bad-key",
                        "base_url": "https://a/v1",
                        "models": [{"id": "mod-1", "model": "m"}],
                    }
                ],
            }
        }
    }
    service = SimpleNamespace(
        load=lambda: deepcopy(catalog),
        save=lambda value: catalog.update(deepcopy(value)) or deepcopy(catalog),
    )
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)
    monkeypatch.setattr(settings_router, "clear_llm_config_cache", lambda: None)
    monkeypatch.setattr("deeptutor.services.embedding.client.reset_embedding_client", lambda: None)

    registry = failover.ProviderHealthRegistry()
    monkeypatch.setattr(failover, "REGISTRY", registry)

    broken = _candidate()
    rate_limited = _candidate(profile="prof-2")
    registry.record_failure("u1", broken, LLMAuthenticationError("401"))
    registry.record_failure("u1", rate_limited, LLMRateLimitError("429", retry_after=300))

    # A no-op apply leaves every state untouched.
    with settings_router._runtime_catalog_write():
        pass
    assert registry.state_for("u1", broken) == "disabled"
    assert registry.state_for("u1", rate_limited) == "cooling"

    # An actual catalog apply clears only auth disables.
    proposed = deepcopy(catalog)
    proposed["services"]["llm"]["profiles"][0]["api_key"] = "fixed-key"
    with settings_router._runtime_catalog_write():
        service.save(proposed)
    assert registry.state_for("u1", broken) == "closed"
    assert registry.state_for("u1", rate_limited) == "cooling"


def test_chat_and_services_configs_share_identical_fingerprint_and_cooldown() -> None:
    from deeptutor.agents.loop.pipeline import LLMClientConfig

    services_cfg = LLMConfig(
        model="gpt-4o",
        api_key="sk-same",
        base_url="https://api.openai.com/v1",
        effective_url="https://api.openai.com/v1",
        binding="openai",
        provider_name="openai",
        provider_mode="standard",
        extra_headers={},
    )
    chat_cfg = LLMClientConfig(
        binding="openai",
        model="gpt-4o",
        api_key="sk-same",
        base_url="https://api.openai.com/v1",
        api_version=None,
        extra_headers=None,
        reasoning_effort=None,
        wire_api="auto",
        api_format="auto",
    )
    services_cand = failover.Candidate("openai", "gpt-4o", services_cfg)
    chat_cand = failover.Candidate("openai", "gpt-4o", chat_cfg)  # type: ignore[arg-type]

    registry = failover.ProviderHealthRegistry()
    registry.record_failure("u1", chat_cand, LLMAuthenticationError("401"))
    assert registry.is_available("u1", services_cand) is False
    assert registry.state_for("u1", services_cand) == "disabled"

    registry.reset()
    registry.record_failure("u1", chat_cand, LLMRateLimitError("429"))
    assert registry.is_available("u1", services_cand) is False
    assert registry.state_for("u1", services_cand) == "cooling"


def test_oauth_relogin_clears_disabled_failover_entries(monkeypatch) -> None:
    from deeptutor.services import github_copilot_auth
    from deeptutor.services.codebuddy_auth import CodeBuddyAuthService

    registry = failover.ProviderHealthRegistry()
    monkeypatch.setattr(failover, "REGISTRY", registry)

    broken = _candidate(api_key="", base_url="")
    rate_limited = _candidate(profile="prof-2")
    registry.record_failure("u1", broken, LLMAuthenticationError("401 expired oauth"))
    registry.record_failure("u1", rate_limited, LLMRateLimitError("429", retry_after=300))

    github_copilot_auth._evict_owner_providers("owner-1")
    assert registry.state_for("u1", broken) == "closed"
    assert registry.state_for("u1", rate_limited) == "cooling"

    registry.record_failure("u1", broken, LLMAuthenticationError("401 expired codebuddy"))
    svc = CodeBuddyAuthService()
    svc._mark_connected(None)
    assert registry.state_for("u1", broken) == "closed"
    assert registry.state_for("u1", rate_limited) == "cooling"
