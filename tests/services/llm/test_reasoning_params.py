"""Tests for the centralized reasoning-effort registry."""

from __future__ import annotations

import pytest

from deeptutor.services.llm.reasoning_params import (
    build_openai_compatible_reasoning_kwargs,
    default_reasoning_effort_for,
)


class TestDefaultReasoningEffortFor:
    """Single source of truth for the implicit per-provider/model effort."""

    @pytest.mark.parametrize(
        "model, expected",
        [
            ("gemini-2.5-flash", "none"),
            ("gemini-2.5-flash-lite", "none"),
            ("GEMINI-2.5-FLASH", "none"),
            ("models/gemini-2.5-flash", "none"),
            ("gemini-2.5-pro", "minimal"),
            ("gemini-3.0-pro", "minimal"),
            ("gemini-3.6-flash", "minimal"),
            ("gemini-3.6-flash-latest", "minimal"),
            ("models/gemini-3.6-flash", "minimal"),
        ],
    )
    def test_gemini_thinking_models_default(self, model: str, expected: str) -> None:
        assert default_reasoning_effort_for("gemini", model) == expected

    @pytest.mark.parametrize(
        "model",
        ["gemini-1.5-flash", "gemini-1.5-pro", "gemini-2.0-flash"],
    )
    def test_gemini_legacy_models_unaffected(self, model: str) -> None:
        assert default_reasoning_effort_for("gemini", model) is None

    def test_other_providers_unaffected(self) -> None:
        assert default_reasoning_effort_for("openai", "gpt-5") is None
        assert default_reasoning_effort_for("deepseek", "deepseek-v4") is None
        assert default_reasoning_effort_for("dashscope", "qwen3-max") is None

    def test_missing_provider_or_model(self) -> None:
        assert default_reasoning_effort_for(None, "gemini-2.5-flash") is None
        assert default_reasoning_effort_for("gemini", None) is None
        assert default_reasoning_effort_for("", "") is None

    def test_provider_name_case_insensitive(self) -> None:
        assert default_reasoning_effort_for("Gemini", "gemini-2.5-flash") == "none"
        assert default_reasoning_effort_for("GEMINI", "gemini-2.5-flash") == "none"


class TestBuildOpenAICompatibleReasoningKwargsForGemini:
    """The OpenAI-compat helper consults the same registry."""

    def test_gemini_25_defaults_off_when_unspecified(self) -> None:
        kwargs = build_openai_compatible_reasoning_kwargs(
            spec=None, binding="gemini", model="gemini-2.5-flash", reasoning_effort=None
        )
        assert kwargs == {"reasoning_effort": "none"}

    def test_models_prefix_still_matches(self) -> None:
        kwargs = build_openai_compatible_reasoning_kwargs(
            spec=None,
            binding="gemini",
            model="models/gemini-2.5-flash",
            reasoning_effort=None,
        )
        assert kwargs == {"reasoning_effort": "none"}

    def test_explicit_effort_takes_precedence(self) -> None:
        kwargs = build_openai_compatible_reasoning_kwargs(
            spec=None,
            binding="gemini",
            model="gemini-2.5-flash",
            reasoning_effort="high",
        )
        assert kwargs == {"reasoning_effort": "high"}

    def test_gemini_15_left_untouched(self) -> None:
        kwargs = build_openai_compatible_reasoning_kwargs(
            spec=None,
            binding="gemini",
            model="gemini-1.5-flash",
            reasoning_effort=None,
        )
        assert kwargs == {}

    def test_openai_left_untouched(self) -> None:
        kwargs = build_openai_compatible_reasoning_kwargs(
            spec=None, binding="openai", model="gpt-4o", reasoning_effort=None
        )
        assert kwargs == {}


def test_an_explicitly_requested_off_is_narrowed_like_an_inferred_one() -> None:
    """A caller that names ``"none"`` gets the same vendor limit as one that
    says nothing.

    ``default_reasoning_effort_for`` narrowed ``"none"`` to ``"minimal"`` for
    the Gemini families that answer HTTP 400 to it (#734), but it only ran
    when the caller passed nothing. The reader-facing Book blocks name
    ``"none"`` on purpose — so they bypassed the narrowing and shipped the
    exact 400 the table exists to prevent.
    """
    from deeptutor.services.llm.reasoning_params import (
        build_openai_compatible_reasoning_kwargs,
        thinking_off_effort_for,
    )

    def effort(model: str) -> str | None:
        kwargs = build_openai_compatible_reasoning_kwargs(
            spec=None, binding="gemini", model=model, reasoning_effort="none"
        )
        return kwargs.get("reasoning_effort")

    assert effort("gemini-3-pro") == "minimal"
    assert effort("gemini-2.5-pro") == "minimal"
    # A sibling that does accept "none" keeps it, and so does everyone else.
    assert effort("gemini-2.5-flash") == "none"
    assert thinking_off_effort_for("openai", "gpt-4o") == "none"
    assert thinking_off_effort_for(None, None) == "none"


@pytest.mark.parametrize("binding", ["custom", "openai", "dashscope"])
@pytest.mark.parametrize("effort", [None, "high", "none", "minimal"])
@pytest.mark.parametrize("model", ["Qwen/Qwen3-VL-30B-A3B-Instruct", "qwen3_235b_instruct_2507"])
def test_qwen_instruct_omits_unsupported_reasoning_controls(binding, effort, model) -> None:
    assert (
        build_openai_compatible_reasoning_kwargs(
            spec=None, binding=binding, model=model, reasoning_effort=effort
        )
        == {}
    )


@pytest.mark.parametrize("binding", ["custom", "dashscope"])
@pytest.mark.parametrize("effort,enabled", [(None, True), ("high", True), ("none", False)])
def test_qwen_thinking_models_keep_native_controls(binding, effort, enabled) -> None:
    assert build_openai_compatible_reasoning_kwargs(
        spec=None, binding=binding, model="qwen3-235b-a22b", reasoning_effort=effort
    ) == {"extra_body": {"enable_thinking": enabled}}


def test_resolve_reasoning_control_single_source_of_truth():
    from deeptutor.services.llm.reasoning_params import (
        has_reasoning_kwargs,
        resolve_reasoning_control,
        strip_reasoning_kwargs,
    )

    for flash_model in ("deepseek-flash", "deepseek-v4-flash", "deepseek-v4.1-flash"):
        assert resolve_reasoning_control("deepseek", flash_model) == {
            "mode": "toggle",
            "off_value": "minimal",
            "on_value": "high",
            "default_on": True,
        }
        assert (
            build_openai_compatible_reasoning_kwargs(
                spec=None, binding="deepseek", model=flash_model, reasoning_effort=None
            )
            == {}
        )
        assert build_openai_compatible_reasoning_kwargs(
            spec=None, binding="deepseek", model=flash_model, reasoning_effort="minimal"
        ) == {"extra_body": {"thinking": {"type": "disabled"}}}
    assert resolve_reasoning_control("deepseek", "deepseek-chat") == {
        "mode": "toggle",
        "off_value": "minimal",
        "on_value": "high",
        "default_on": False,
    }
    assert resolve_reasoning_control("deepseek", "deepseek-reasoner") == {
        "mode": "toggle",
        "off_value": "minimal",
        "on_value": "high",
        "default_on": True,
    }
    assert resolve_reasoning_control("dashscope", "qwen3-max") == {
        "mode": "toggle",
        "off_value": "minimal",
        "on_value": "high",
        "default_on": True,
    }
    assert resolve_reasoning_control("deepseek", "deepseek-chat", configured_effort="high") == {
        "mode": "toggle",
        "off_value": "minimal",
        "on_value": "high",
        "default_on": True,
    }
    assert resolve_reasoning_control("custom", "relay/my-model") == {
        "mode": "toggle",
        "off_value": "none",
        "on_value": "high",
        "default_on": False,
    }
    assert resolve_reasoning_control("openai", "gpt-5.2")["mode"] == "levels"
    assert resolve_reasoning_control(
        "openai_codex",
        "gpt-5.3-codex",
        supported_reasoning_efforts=["low", "medium", "high"],
    ) == {"mode": "levels", "levels": ["low", "medium", "high"]}
    assert resolve_reasoning_control("openai", "gpt-4o", declared_reasoning=False) == {
        "mode": "none"
    }

    raw = {
        "model": "deepseek-flash",
        "reasoning_effort": "high",
        "extra_body": {"thinking": {"type": "enabled"}, "custom_flag": 1},
    }
    assert has_reasoning_kwargs(raw) is True
    stripped = strip_reasoning_kwargs(raw)
    assert has_reasoning_kwargs(stripped) is False
    assert stripped == {"model": "deepseek-flash", "extra_body": {"custom_flag": 1}}


@pytest.mark.parametrize("binding", ["dashscope", "siliconflow", "custom"])
@pytest.mark.parametrize(
    "model",
    ["Qwen/Qwen3-VL-30B-A3B-Instruct", "qwen3_235b_instruct_2507", "Qwen/Qwen2.5-72B-Instruct"],
)
def test_resolve_reasoning_control_excludes_qwen_instruct_variants(
    binding: str, model: str
) -> None:
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    assert resolve_reasoning_control(binding, model) == {"mode": "none"}
    assert resolve_reasoning_control(binding, model, declared_reasoning=True)["mode"] == "toggle"


def test_resolve_reasoning_control_matches_r1_on_word_boundaries_only() -> None:
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    for matching in ("deepseek-ai/DeepSeek-R1", "r1-distill-qwen-32b", "vendor/r1"):
        ctrl = resolve_reasoning_control("siliconflow", matching)
        assert ctrl["mode"] == "toggle"
    for non_matching in ("tier1-chat", "bar1-model", "sonar1-pro", "ernie-4.5"):
        assert resolve_reasoning_control("siliconflow", non_matching) == {"mode": "none"}


def test_domestic_provider_thinking_styles_wire_mapping() -> None:
    assert build_openai_compatible_reasoning_kwargs(
        spec=None, binding="siliconflow", model="deepseek-ai/DeepSeek-R1", reasoning_effort="high"
    ) == {"extra_body": {"enable_thinking": True}}
    assert build_openai_compatible_reasoning_kwargs(
        spec=None,
        binding="siliconflow",
        model="deepseek-ai/DeepSeek-R1",
        reasoning_effort="minimal",
    ) == {"extra_body": {"enable_thinking": False}}
    assert build_openai_compatible_reasoning_kwargs(
        spec=None, binding="zhipu", model="glm-5", reasoning_effort="minimal"
    ) == {"extra_body": {"thinking": {"type": "disabled"}}}
    assert build_openai_compatible_reasoning_kwargs(
        spec=None, binding="zhipu", model="glm-5", reasoning_effort="high"
    ) == {"reasoning_effort": "high", "extra_body": {"thinking": {"type": "enabled"}}}
    assert build_openai_compatible_reasoning_kwargs(
        spec=None, binding="zhipu", model="glm-5.3", reasoning_effort="low"
    ) == {"reasoning_effort": "low"}
    assert build_openai_compatible_reasoning_kwargs(
        spec=None, binding="zhipu", model="glm-5.3", reasoning_effort="minimal"
    ) == {"reasoning_effort": "low"}
    assert build_openai_compatible_reasoning_kwargs(
        spec=None, binding="moonshot", model="kimi-k2.5", reasoning_effort="minimal"
    ) == {"extra_body": {"thinking": {"type": "disabled"}}}
    assert build_openai_compatible_reasoning_kwargs(
        spec=None, binding="moonshot", model="kimi-k2.5", reasoning_effort="high"
    ) == {"reasoning_effort": "high", "extra_body": {"thinking": {"type": "enabled"}}}


def test_resolve_reasoning_control_respects_declared_reasoning_for_unlisted_anthropic_models() -> (
    None
):
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    for provider, model in (
        ("anthropic", "claude-custom-preview"),
        ("custom_anthropic", "my-gateway-model"),
        ("custom", "claude-future-thinking"),
    ):
        assert resolve_reasoning_control(provider, model) == {"mode": "none"}
        assert resolve_reasoning_control(provider, model, declared_reasoning=True) == {
            "mode": "levels",
            "levels": ["none", "low", "medium", "high"],
        }
    assert resolve_reasoning_control("anthropic", "claude-sonnet-4", declared_reasoning=False) == {
        "mode": "none"
    }


@pytest.mark.parametrize("provider", ["minimax", "minimax_anthropic"])
def test_minimax_m3_toggle_uses_turn_legal_values_that_map_to_vendor_modes(provider):
    """MiniMax-M3 toggles none/high: both pass the turn contract (adaptive does
    not) and map to thinking disabled/adaptive on the wire (PR #2938 review)."""
    from deeptutor.services.llm.reasoning_params import (
        minimax_reasoning_kwargs,
        resolve_reasoning_control,
    )
    from deeptutor.services.model_selection.llm import VALID_REASONING_EFFORTS

    control = resolve_reasoning_control(provider, "MiniMax-M3")
    assert control["mode"] == "toggle"
    assert control["off_value"] == "none"
    assert control["on_value"] == "high"
    assert {control["off_value"], control["on_value"]} <= set(VALID_REASONING_EFFORTS)

    anthropic = provider == "minimax_anthropic"
    on = minimax_reasoning_kwargs("MiniMax-M3", control["on_value"], anthropic=anthropic)
    off = minimax_reasoning_kwargs("MiniMax-M3", control["off_value"], anthropic=anthropic)
    thinking = (
        (lambda kw: kw["thinking"]) if anthropic else (lambda kw: kw["extra_body"]["thinking"])
    )
    assert thinking(on) == {"type": "adaptive"}
    assert thinking(off) == {"type": "disabled"}

    saved_on = resolve_reasoning_control(provider, "MiniMax-M3", configured_effort="adaptive")
    assert saved_on["default_on"] is True


@pytest.mark.parametrize("model", ["gemini-3.8-flash", "models/gemini-3.8-flash"])
@pytest.mark.parametrize("effort", [None, "none", "minimal", "minimum"])
def test_gemini_3_8_never_sends_rejected_minimal(model: str, effort: str | None) -> None:
    """gemini-3.8-flash accepts "none" and rejects "minimal" with a 400 (#2702).

    The ``gemini-3`` prefix rule (#734) must not narrow its off value to
    ``"minimal"``: not for the implicit default, not for an explicit "none",
    and a saved "minimal" is sent as the accepted off value instead.
    """
    from deeptutor.services.llm.reasoning_params import thinking_off_effort_for

    kwargs = build_openai_compatible_reasoning_kwargs(
        spec=None, binding="gemini", model=model, reasoning_effort=effort
    )
    assert kwargs.get("reasoning_effort") == "none"
    assert default_reasoning_effort_for("gemini", model) == "none"
    assert thinking_off_effort_for("gemini", model) == "none"


def test_gemini_3_8_keeps_real_effort_levels() -> None:
    for level in ("low", "medium", "high"):
        kwargs = build_openai_compatible_reasoning_kwargs(
            spec=None, binding="gemini", model="gemini-3.8-flash", reasoning_effort=level
        )
        assert kwargs.get("reasoning_effort") == level
    # Siblings that reject "none" keep the #734 narrowing.
    kwargs = build_openai_compatible_reasoning_kwargs(
        spec=None, binding="gemini", model="gemini-3.6-flash", reasoning_effort="none"
    )
    assert kwargs.get("reasoning_effort") == "minimal"


def test_gemini_3_8_selector_offers_none_not_minimal() -> None:
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control
    from deeptutor.services.model_selection.reasoning import supported_reasoning_efforts

    assert supported_reasoning_efforts("gemini", "models/gemini-3.8-flash") == [
        "none",
        "low",
        "medium",
        "high",
    ]
    assert resolve_reasoning_control("gemini", "models/gemini-3.8-flash") == {
        "mode": "levels",
        "levels": ["none", "low", "medium", "high"],
    }
    assert supported_reasoning_efforts("gemini", "gemini-3.6-flash") == [
        "minimal",
        "low",
        "medium",
        "high",
    ]
    assert resolve_reasoning_control("gemini", "gemini-3.6-flash") == {
        "mode": "levels",
        "levels": ["minimal", "low", "medium", "high"],
    }
    assert resolve_reasoning_control("anthropic", "claude-haiku-5") == {
        "mode": "levels",
        "levels": ["none", "low", "medium", "high", "xhigh", "max"],
    }


@pytest.mark.parametrize(
    "binding,model",
    [
        ("minimax", "minimax-m3.1-flash"),
        ("deepseek", "deepseek-reasoner"),
        ("gemini", "gemini-3-pro"),
    ],
)
def test_explicit_auto_omits_implicit_reasoning_parameters(binding, model):
    from deeptutor.services.provider_registry import find_by_name

    assert (
        build_openai_compatible_reasoning_kwargs(
            spec=find_by_name(binding), binding=binding, model=model, reasoning_effort=""
        )
        == {}
    )


@pytest.mark.parametrize("binding", ["minimax", "minimax_anthropic"])
@pytest.mark.parametrize("model", ["MiniMax-M4", "MiniMax-M3.1-Flash"])
def test_native_adaptive_minimax_controls_exclude_off_values(binding, model):
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    assert resolve_reasoning_control(binding, model) == {
        "mode": "levels",
        "levels": ["low", "medium", "high", "xhigh", "max"],
    }
    assert resolve_reasoning_control(
        binding,
        model,
        enabled_reasoning_efforts=["none", "minimal", "low", "max"],
        supported_reasoning_efforts=["none", "low", "high", "max"],
    ) == {"mode": "levels", "levels": ["low", "max"]}


@pytest.mark.parametrize(
    "binding,model,expected",
    [
        ("openai", "gpt-6.2-sol", ["low", "medium", "high", "xhigh", "max"]),
        ("openai", "gpt-6-luna", ["none", "low", "medium", "high", "xhigh", "max"]),
        ("azure_openai", "gpt-6.1-terra", ["low", "medium", "high", "xhigh", "max"]),
        ("anthropic", "claude-opus-5", ["none", "low", "medium", "high", "xhigh", "max"]),
        ("anthropic", "claude-haiku-5-5", ["none", "low", "medium", "high", "xhigh", "max"]),
        (
            "anthropic",
            "anthropic/claude-opus-4-8-20261101",
            ["none", "low", "medium", "high", "xhigh", "max"],
        ),
    ],
)
def test_documented_native_defaults_are_consistent(binding, model, expected):
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control
    from deeptutor.services.model_selection.reasoning import supported_reasoning_efforts

    assert resolve_reasoning_control(binding, model) == {"mode": "levels", "levels": expected}
    assert supported_reasoning_efforts(binding, model) == expected
    assert resolve_reasoning_control(
        binding, model, supported_reasoning_efforts=["high"], enabled_reasoning_efforts=expected
    ) == {"mode": "levels", "levels": ["high"]}


@pytest.mark.parametrize(
    "binding", [None, "", "zhipu", "custom", "openai_compatible", "openai-compatible", "openai"]
)
@pytest.mark.parametrize(
    "model",
    [
        "glm-5.3",
        "GLM-5.3",
        "glm-5.3-flash",
        "GLM-5.3-Flash",
        "glm-5.3-flashx",
        "GLM-5.3-FlashX",
        "glm-5.3-flashx-legal",
        "glm-5.3-prime",
        "glm-5.4",
        "GLM-5.4",
        "z-ai/glm-5.3",
        "z-ai/glm-5.3-flash",
        "z-ai/glm-5.3-flashx",
        "z-ai/glm-5.3-flashx-legal",
        "z-ai/glm-5.3-prime",
        "z-ai/glm-5.4",
    ],
)
@pytest.mark.parametrize("effort", ["none", "minimal", "minimum"])
def test_forced_thinking_glm_maps_explicit_off_to_low(
    binding: str | None, model: str, effort: str
) -> None:
    kwargs = build_openai_compatible_reasoning_kwargs(
        spec=None, binding=binding, model=model, reasoning_effort=effort
    )
    assert kwargs == {"reasoning_effort": "low"}


@pytest.mark.parametrize("provider_name", ["zhipu", "custom"])
@pytest.mark.parametrize(
    "model",
    [
        "glm-5.3",
        "glm-5.3-flash",
        "glm-5.3-flashx",
        "glm-5.3-flashx-legal",
        "glm-5.3-prime",
        "glm-5.4",
    ],
)
def test_forced_thinking_glm_with_provider_spec_object(provider_name: str, model: str) -> None:
    from types import SimpleNamespace

    spec = SimpleNamespace(name=provider_name, backend="openai_compat")
    kwargs = build_openai_compatible_reasoning_kwargs(
        spec=spec,
        binding=spec.name,
        model=model,
        reasoning_effort="none",
    )
    assert kwargs == {"reasoning_effort": "low"}


@pytest.mark.parametrize("binding", [None, "zhipu", "custom", "openrouter"])
@pytest.mark.parametrize("model", ["glm-5.3", "glm-5.3-flash", "glm-5.3-flashx", "glm-5.4"])
@pytest.mark.parametrize("effort", [None, ""])
def test_forced_thinking_glm_preserves_vendor_default_when_unset(
    binding: str | None, model: str, effort: str | None
) -> None:
    kwargs = build_openai_compatible_reasoning_kwargs(
        spec=None, binding=binding, model=model, reasoning_effort=effort
    )
    assert kwargs == {}


@pytest.mark.parametrize("binding", [None, "zhipu", "custom", "openai_compatible"])
@pytest.mark.parametrize(
    "model",
    ["glm-5.3", "glm-5.3-flash", "glm-5.3-flashx", "glm-5.3-prime", "glm-5.4", "z-ai/glm-5.4"],
)
@pytest.mark.parametrize(
    "effort, expected",
    [
        ("low", "low"),
        ("medium", "high"),
        ("high", "high"),
        ("xhigh", "max"),
        ("max", "max"),
    ],
)
def test_forced_thinking_glm_maps_effort_levels(
    binding: str | None, model: str, effort: str, expected: str
) -> None:
    kwargs = build_openai_compatible_reasoning_kwargs(
        spec=None, binding=binding, model=model, reasoning_effort=effort
    )
    assert kwargs == {"reasoning_effort": expected}


@pytest.mark.parametrize("model", ["glm-5", "glm-5.1", "glm-5.2"])
def test_older_glm_models_keep_disabled_thinking(model: str) -> None:
    kwargs = build_openai_compatible_reasoning_kwargs(
        spec=None, binding="zhipu", model=model, reasoning_effort="none"
    )
    assert kwargs == {"extra_body": {"thinking": {"type": "disabled"}}}


@pytest.mark.parametrize(
    "model",
    ["glm-5.3-unknown", "glm-5.3-flash-custom", "glm-5.4-unknown", "my-glm-5.3", "glm-5.99"],
)
def test_unknown_glm_variants_are_not_matched_as_forced_thinking(model: str) -> None:
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    kwargs = build_openai_compatible_reasoning_kwargs(
        spec=None, binding="zhipu", model=model, reasoning_effort="none"
    )
    assert kwargs == {"extra_body": {"thinking": {"type": "disabled"}}}
    assert resolve_reasoning_control("openai", model) == {"mode": "none"}


@pytest.mark.parametrize(
    "model",
    [
        "z-ai/glm-5.3",
        "z-ai/glm-5.3-flash",
        "z-ai/glm-5.3-flashx",
        "z-ai/glm-5.3-flashx-legal",
        "z-ai/glm-5.3-prime",
        "z-ai/glm-5.4",
    ],
)
@pytest.mark.parametrize(
    "effort, expected",
    [
        ("none", "low"),
        ("minimal", "low"),
        ("minimum", "low"),
        ("low", "low"),
        ("medium", "high"),
        ("high", "high"),
        ("xhigh", "max"),
        ("max", "max"),
    ],
)
def test_forced_thinking_glm_openrouter_maps_effort_in_reasoning_object(
    model: str, effort: str, expected: str
) -> None:
    kwargs = build_openai_compatible_reasoning_kwargs(
        spec=None, binding="openrouter", model=model, reasoning_effort=effort
    )
    assert kwargs == {"extra_body": {"reasoning": {"effort": expected}}}


@pytest.mark.parametrize("binding", ["zhipu", "custom", "openai_compatible", "openai", "azure"])
@pytest.mark.parametrize(
    "model",
    [
        "glm-5.3",
        "glm-5.3-flash",
        "glm-5.3-flashx",
        "glm-5.3-flashx-legal",
        "glm-5.3-prime",
        "glm-5.4",
        "z-ai/glm-5.4",
    ],
)
def test_forced_thinking_glm_controls_and_selector_consistency(binding: str, model: str) -> None:
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control
    from deeptutor.services.model_selection.reasoning import supported_reasoning_efforts

    assert resolve_reasoning_control(binding, model) == {
        "mode": "levels",
        "levels": ["low", "high", "max"],
    }
    assert supported_reasoning_efforts(binding, model) == ["low", "high", "max"]


def test_forced_thinking_glm_selector_respects_explicit_metadata_precedence() -> None:
    from deeptutor.services.model_selection.reasoning import supported_reasoning_efforts

    assert (
        supported_reasoning_efforts(
            "zhipu", "glm-5.3-flash", metadata={"capabilities": {"reasoning": False}}
        )
        == []
    )
    assert supported_reasoning_efforts(
        "zhipu",
        "glm-5.3-flash",
        metadata={"codex_supported_reasoning_levels": ["low", "high"]},
    ) == ["low", "high"]


@pytest.mark.asyncio
@pytest.mark.parametrize("binding", [None, "zhipu", "custom"])
@pytest.mark.parametrize("model", ["glm-5.3", "glm-5.3-flash", "glm-5.3-flashx", "glm-5.4"])
async def test_openai_compat_provider_e2e_sends_low_effort_for_glm5_models(
    binding: str | None, model: str
) -> None:
    """End-to-end wire check through OpenAICompatProvider.chat(), including spec=None."""
    from types import SimpleNamespace

    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    captured: list[dict[str, object]] = []

    class _FakeCompletions:
        async def create(self, **kwargs: object) -> object:
            captured.append(dict(kwargs))
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content="ok", tool_calls=None),
                        finish_reason="stop",
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2, total_tokens=12),
                model=model,
            )

    spec = find_by_name(binding) if binding else None
    provider = OpenAICompatProvider(
        api_key="test-key",
        api_base="https://open.bigmodel.cn/api/paas/v4",
        default_model=model,
        spec=spec,
        provider_name=binding,
    )
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))

    response = await provider.chat(
        messages=[{"role": "user", "content": "hi"}],
        model=model,
        max_tokens=256,
        reasoning_effort="none",
    )

    assert response.content == "ok"
    assert len(captured) == 1
    assert captured[0].get("reasoning_effort") == "low"
    assert "extra_body" not in captured[0]


@pytest.mark.asyncio
async def test_openai_compat_provider_e2e_maps_openrouter_reasoning_to_low_for_glm5() -> None:
    """OpenRouter maps explicit off to effort=low inside extra_body.reasoning without exclude."""
    from types import SimpleNamespace

    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    captured: list[dict[str, object]] = []

    class _FakeCompletions:
        async def create(self, **kwargs: object) -> object:
            captured.append(dict(kwargs))
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content="ok", tool_calls=None),
                        finish_reason="stop",
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2, total_tokens=12),
                model="z-ai/glm-5.4",
            )

    provider = OpenAICompatProvider(
        api_key="test-key",
        api_base="https://openrouter.ai/api/v1",
        default_model="z-ai/glm-5.4",
        spec=find_by_name("openrouter"),
        provider_name="openrouter",
    )
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))

    response = await provider.chat(
        messages=[{"role": "user", "content": "hi"}],
        model="z-ai/glm-5.4",
        max_tokens=256,
        reasoning_effort="none",
    )

    assert response.content == "ok"
    assert len(captured) == 1
    assert "reasoning_effort" not in captured[0]
    assert captured[0].get("extra_body") == {"reasoning": {"effort": "low"}}


def test_codex_managed_levels_take_precedence_over_native_mapping():
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    assert resolve_reasoning_control(
        "openai_codex",
        "gpt-6.2-sol",
        supported_reasoning_efforts=["none", "low"],
        enabled_reasoning_efforts=["none", "high"],
    ) == {"mode": "levels", "levels": ["none"]}


def test_responses_never_offers_unrepresentable_off():
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    control = resolve_reasoning_control("custom", "qwen3-test", responses=True)
    assert control["mode"] == "levels"
    assert "high" in control["levels"]
    assert "none" not in control["levels"]


def test_budget_based_anthropic_levels_exclude_fallback_aliases():
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    control = resolve_reasoning_control(
        "anthropic",
        "claude-sonnet-4-6",
        enabled_reasoning_efforts=["none", "minimal", "low", "medium", "high", "xhigh", "max"],
    )
    assert control == {"mode": "levels", "levels": ["none", "low", "medium", "high"]}


def test_advertised_binary_off_survives_before_selection():
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    assert resolve_reasoning_control(
        "custom", "deepseek-r1", supported_reasoning_efforts=["none", "high"]
    ) == {"mode": "levels", "levels": ["none", "high"]}
