"""Model-intrinsic request overrides survive a generic binding (issue #938).

Kimi-branded models lock ``temperature`` server-side and answer HTTP 400
``invalid temperature: only 1 is allowed for this model`` to any explicit
value. The ``moonshot`` spec has dropped the parameter for them since before
v1.5.5 — but the override was resolved from the *configured binding*, so it
only fired for someone who had picked ``binding="moonshot"``. #938 picked
``binding="openai"`` and pointed it at Moonshot, which is what most users do
with an OpenAI-compatible endpoint, and kept getting the 400.

The route is not what enforces the limit, so the route is not what should
decide. These tests pin that, and pin the two things that must keep working:
an explicit binding still wins, and the tunable ``moonshot-v1-*`` series
(which carries no "kimi" in its name) keeps the caller's temperature.
"""

from __future__ import annotations

import pytest

from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.provider_registry import find_by_model, find_by_name, model_overrides_for

_MOONSHOT_BASE = "https://api.moonshot.cn/v1"


def _payload(binding: str | None, model: str) -> dict:
    """Build the request exactly as a chat round would."""
    spec = find_by_name(binding)
    provider = OpenAICompatProvider(
        api_key="test-key",
        api_base=_MOONSHOT_BASE,
        default_model=model,
        spec=spec,
        provider_name=binding,
    )
    return provider._build_kwargs(
        messages=[{"role": "user", "content": "hi"}],
        tools=None,
        model=model,
        max_tokens=256,
        temperature=0.7,
        reasoning_effort=None,
        tool_choice=None,
    )


@pytest.mark.parametrize("binding", ["openai", "moonshot", "azure", "no-such-provider"])
def test_kimi_never_carries_an_explicit_temperature(binding: str) -> None:
    """The reporter's scenario, plus every other route to the same model."""
    assert "temperature" not in _payload(binding, "kimi-k3")


@pytest.mark.parametrize("model", ["k3.1-pro", "k3.1-pro-highspeed", "k3.2-flash"])
@pytest.mark.parametrize("binding", ["openai", "moonshot", "custom", "no-such-provider"])
def test_k3_dot_variants_never_carry_an_explicit_temperature(binding: str, model: str) -> None:
    """Kimi's dotted K3 releases lock temperature just like ``k3-256k``."""
    assert "temperature" not in _payload(binding, model)


@pytest.mark.parametrize("model", ["moonshot-v1-32k", "moonshot-v1-8k-vision"])
def test_tunable_moonshot_series_keeps_the_callers_temperature(model: str) -> None:
    """These accept temperature; dropping it would silently change sampling."""
    assert _payload("moonshot", model)["temperature"] == pytest.approx(0.7)


@pytest.mark.parametrize(
    "model", ["gpt-4o", "claude-haiku-4-5-20251001", "claude-3-5-sonnet", "deepseek-chat"]
)
def test_unrelated_models_are_untouched(model: str) -> None:
    assert _payload("openai", model)["temperature"] == pytest.approx(0.7)


@pytest.mark.parametrize(
    "model",
    [
        "claude-opus-4-7",
        "claude-opus-4-8",
        "claude-opus-5",
        "claude-sonnet-5",
        "claude-haiku-5",
        "claude-fable-5",
        "claude-mythos-5",
    ],
)
@pytest.mark.parametrize("binding", ["openai", "openrouter", "anthropic", "no-such-provider"])
def test_claude_effort_families_never_send_temperature(binding: str, model: str) -> None:
    """The direct and gateway routes share the vendor's model restriction."""
    assert "temperature" not in _payload(binding, model)
    assert model_overrides_for(model, find_by_name(binding)) == {"temperature": None}


def test_gateway_responses_body_applies_intrinsic_model_overrides() -> None:
    provider = OpenAICompatProvider(
        api_key="test-key",
        api_base="https://openrouter.ai/api/v1",
        default_model="anthropic/claude-opus-4-7",
        spec=find_by_name("openrouter"),
        provider_name="openrouter",
    )

    def body(model: str) -> dict:
        return provider._build_responses_body(
            messages=[{"role": "user", "content": "hi"}],
            tools=None,
            model=model,
            max_tokens=256,
            temperature=0.7,
            reasoning_effort=None,
            tool_choice=None,
        )

    assert "temperature" not in body("anthropic/claude-opus-4-7")
    assert body("anthropic/claude-opus-4-6")["temperature"] == pytest.approx(0.7)


def test_configured_binding_wins_over_the_vendor_fallback() -> None:
    """An explicit binding is the user's statement about the route; the
    vendor lookup is only consulted when it says nothing about this model."""
    moonshot = find_by_name("moonshot")
    assert model_overrides_for("kimi-k3", moonshot) == {"temperature": None}
    # Same answer with no binding at all — resolved from the model itself.
    assert model_overrides_for("kimi-k3", None) == {"temperature": None}


def test_a_model_with_no_intrinsic_override_resolves_to_nothing() -> None:
    assert model_overrides_for("gpt-4o", find_by_name("openai")) == {}
    assert model_overrides_for("", find_by_name("moonshot")) == {}
    assert model_overrides_for(None, None) == {}


def test_vendor_prefixed_routing_still_finds_the_model() -> None:
    """Routers advertise Moonshot models as ``moonshotai/kimi-...``; the
    upstream API enforces the same limit whichever name reaches it."""
    assert model_overrides_for("moonshotai/kimi-k2", find_by_name("openai")) == {
        "temperature": None
    }


def test_the_k3_family_covers_its_variants_without_capturing_short_ids() -> None:
    """One family name, not one rule per released id.

    ``k3-256k`` was added to the Kimi coding endpoint after ``k3`` and got
    HTTP 400 on every call (#1227), because the rule named the one id that
    existed when it was written. A sibling that ships tomorrow is covered
    here; an unrelated short id still is not.
    """
    moonshot = find_by_name("moonshot")
    assert model_overrides_for("k3", moonshot) == {"temperature": None}
    assert model_overrides_for("k3-256k", moonshot) == {"temperature": None}
    assert model_overrides_for("k3-1m", moonshot) == {"temperature": None}
    assert model_overrides_for("k3.1-pro", moonshot) == {"temperature": None}
    assert model_overrides_for("k3.1-pro-highspeed", moonshot) == {"temperature": None}
    assert model_overrides_for("k3.2-flash", moonshot) == {"temperature": None}
    assert model_overrides_for("sk3", moonshot) == {}
    assert model_overrides_for("k30", moonshot) == {}
    assert model_overrides_for("k3x", moonshot) == {}
    assert find_by_model("k3") is moonshot
    assert find_by_model("k3-256k") is moonshot
    assert find_by_model("k3-1m") is moonshot
    assert find_by_model("k3.1-pro") is moonshot
    assert find_by_model("k3.1-pro-highspeed") is moonshot
    assert find_by_model("sk3") is None
    assert find_by_model("k30") is None
    assert find_by_model("k3x") is None
