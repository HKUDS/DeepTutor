"""Tests for LLM capability helpers."""

import pytest

from deeptutor.services.llm.capabilities import (
    effective_capabilities,
    get_capability,
    get_effective_temperature,
    has_thinking_tags,
    supports_response_format,
    supports_tools,
    supports_vision,
)


def test_model_override_capability() -> None:
    """Model overrides should take precedence over provider defaults."""
    assert supports_response_format("openai", "deepseek-reasoner") is False
    assert has_thinking_tags("openai", "deepseek-reasoner") is True


def test_gemma_response_format_disabled() -> None:
    """Gemma models do not support json_object response_format (only json_schema/text).

    LM Studio with gemma-4 and similar models returns a 400 error when
    response_format={"type": "json_object"} is used.  See issue #344.
    """
    assert supports_response_format("lm_studio", "gemma-4-e2b") is False
    assert supports_response_format("lm_studio", "gemma-3-4b") is False
    assert supports_response_format("lm_studio", "gemma-2-9b") is False
    # Other non-gemma local models should still support response_format
    assert supports_response_format("lm_studio", "mistral-7b") is True
    assert supports_response_format("lm_studio", "llama-3") is True


def test_capability_fallback_default() -> None:
    """Unknown provider should fall back to defaults and explicit values."""
    assert get_capability("unknown", "supports_streaming") is True
    assert get_capability("unknown", "nonexistent", default=False) is False


def test_effective_temperature_override() -> None:
    """Forced temperature overrides should be applied for reasoning models."""
    assert get_effective_temperature("openai", "gpt-5") == 1.0
    assert get_effective_temperature("openai", "gpt-6-luna") == 1.0
    assert get_effective_temperature("openai", "gpt-4o", requested_temp=0.4) == 0.4


def test_openai_codex_provider_is_vision_capable() -> None:
    """The Codex Responses provider accepts image input for its model catalog."""
    assert supports_vision("openai_codex", "gpt-5.6-sol") is True


def test_moonshot_vision_models() -> None:
    """Per Kimi docs the five vision-capable IDs flip supports_vision to True;
    other Moonshot models stay at the binding default (False).

    https://platform.kimi.com/docs/guide/use-kimi-vision-model
    """
    assert supports_vision("moonshot", "moonshot-v1-8k-vision-preview") is True
    assert supports_vision("moonshot", "moonshot-v1-32k-vision-preview") is True
    assert supports_vision("moonshot", "moonshot-v1-128k-vision-preview") is True
    assert supports_vision("moonshot", "kimi-k2.5") is True
    assert supports_vision("moonshot", "kimi-k2.6") is True
    # Text-only Moonshot models stay False
    assert supports_vision("moonshot", "moonshot-v1-8k") is False
    assert supports_vision("moonshot", "kimi-latest") is False


def test_minimax_openai_compat_supports_tools_without_response_format() -> None:
    """MiniMax M-series models support OpenAI-compatible tool calls, but
    the provider still should not receive json_object response_format."""
    assert supports_tools("minimax", "MiniMax-M3") is True
    assert supports_response_format("minimax", "MiniMax-M3") is False
    # M2.7 and M2.7-highspeed remain as alternatives.
    assert supports_tools("minimax", "MiniMax-M2.7") is True
    assert supports_response_format("minimax", "MiniMax-M2.7") is False
    assert supports_tools("minimax", "MiniMax-M2.7-highspeed") is True
    assert supports_response_format("minimax", "MiniMax-M2.7-highspeed") is False


def test_minimax_openai_compat_recognizes_documented_vision_ids() -> None:
    for model in ("MiniMax-M3", "MiniMax-M3.1-Flash", "MiniMax-M4"):
        assert effective_capabilities("minimax", model)["vision"] is True
        assert supports_vision("minimax", model) is True
        assert supports_response_format("minimax", model) is False
    assert supports_vision("minimax", "models/MiniMax-M3.1-Flash") is True
    assert supports_vision("minimax", "MiniMax-M3-private") is False
    assert supports_vision("minimax", "MiniMax-M2.7") is False
    assert supports_vision("custom", "MiniMax-M3") is False


def test_siliconflow_openai_compat_supports_tools_for_deepseek() -> None:
    assert supports_tools("siliconflow", "deepseek-ai/DeepSeek-V4-Pro") is True
    assert supports_response_format("siliconflow", "deepseek-ai/DeepSeek-V4-Pro") is False
    assert has_thinking_tags("siliconflow", "deepseek-ai/DeepSeek-V4-Pro") is True


def test_custom_and_dashscope_openai_compat_support_native_tools_for_qwen() -> None:
    assert supports_tools("custom", "qwen3.6-plus") is True
    assert supports_tools("dashscope", "qwen-plus") is True
    assert has_thinking_tags("custom", "qwen3.6-plus") is True


def test_codebuddy_capabilities_use_agent_sdk_mcp_tools() -> None:
    assert supports_tools("codebuddy", "codebuddy/default") is True
    assert supports_response_format("codebuddy", "codebuddy/default") is False
    assert supports_vision("codebuddy", "codebuddy/default") is False


def test_qwen_model_override_enables_vision() -> None:
    assert supports_vision("dashscope", "qwen-vl-plus") is True
    assert supports_vision("openai", "qwen2.5-vl-72b-instruct") is True
    assert supports_vision("openai", "Qwen/Qwen3-VL-235B-A22B-Instruct") is True
    assert supports_vision("openai", "qwen-plus") is False
    assert supports_vision("openai", "Qwen/Qwen3-235B-A22B-Instruct") is False


def test_claude_model_ids_are_vision_capable() -> None:
    """Anthropic's post-Claude-3 ids are `claude-<family>-<version>`.

    The old "claude-4" override matched no real id, so every model from Sonnet 4
    onward fell through to the binding default and reported no vision support on
    OpenAI-compatible endpoints, including the Anthropic adapter's own default
    model.
    """
    for model in (
        "claude-3-5-sonnet-20241022",
        "claude-sonnet-4-20250514",
        "claude-sonnet-4-6",
        "claude-opus-4-1",
        "claude-opus-4-6",
        "claude-opus-4-7",
        "claude-haiku-4-5-20251001",
        "claude-opus-5",
        "claude-sonnet-5",
        "claude-fable-5",
    ):
        assert supports_vision("custom", model) is True, model


def test_claude_override_does_not_leak_to_other_vendors() -> None:
    assert supports_vision("custom", "gpt-3.5-turbo") is False
    assert supports_vision("lm_studio", "gemma-2-9b") is False


def test_kimi_k3_is_vision_capable() -> None:
    """Kimi K3 is natively multimodal, like the K2.5/K2.6 entries above it."""
    assert supports_vision("moonshot", "kimi-k3") is True
    assert supports_vision("custom", "kimi-k3") is True


def test_qwen38_max_enables_vision_without_legacy_vl_suffix() -> None:
    """Qwen3.8-Max is multimodal despite not carrying the legacy ``-vl`` suffix."""
    assert supports_vision("dashscope", "qwen3.8-max") is True


def test_gemini_models_resource_prefix_is_vision_capable() -> None:
    """Google's model list hands back resource names like ``models/gemini-2.5-flash``.

    ``MODEL_OVERRIDES`` keys are bare ids and ``_static_capability`` matched them
    with ``startswith``, so a catalog-supplied ``models/``-prefixed id missed the
    Gemini rule and fell through to the binding default. On an OpenAI-compatible
    binding that default is no vision, so a model card left on **Vision: Auto**
    resolved to text-only and the model could not be selected as a LightRAG VLM.
    The embedding layer already strips this prefix, so capability resolution now
    matches against the same normalized form.
    """
    for model in (
        "models/gemini-2.5-flash",
        "models/gemini-2.5-pro",
        "models/gemini-3.5-flash-lite",
        "MODELS/Gemini-2.5-Flash",
    ):
        assert supports_vision("custom", model) is True, model


def test_models_prefix_does_not_change_other_vendor_verdicts() -> None:
    """Normalizing the resource-name prefix must not alter any other verdict."""
    # `gemma` explicitly opts out of vision, and must keep doing so prefixed.
    assert supports_vision("custom", "models/gemma-2-9b") is False
    assert supports_vision("custom", "gemma-2-9b") is False
    # Only Google's `models/` resource prefix is normalized, not any slash.
    assert supports_vision("custom", "openai/gpt-3.5-turbo") is False
    # The bare id keeps resolving exactly as before.
    assert supports_vision("custom", "gemini-2.5-flash") is True


def test_deepseek_v41_flash_is_vision_capable() -> None:
    """DeepSeek-V4.1-Flash is natively multimodal under each of its published ids."""
    for model in (
        "deepseek-flash",
        "deepseek-v4.1-flash",
        "deepseek-v4.1-flash-1017",
        "DeepSeek-V4.1-Flash-1017",
        "deepseek-v4-flash-vision-exp",
        # Gateways namespace the id; resolution must survive the prefix.
        "deepseek/deepseek-flash",
        "deepseek/deepseek-v4.1-flash-1017",
        "vanchin/deepseek-v4.1-flash-1017",
    ):
        assert supports_vision("dashscope", model) is True, model
        assert supports_vision("deepseek", model) is True, model


def test_deepseek_text_models_stay_fail_closed() -> None:
    """The vision overrides must not leak to other DeepSeek models."""
    for model in ("deepseek-chat", "deepseek-reasoner", "deepseek-v3.2"):
        assert supports_vision("deepseek", model) is False, model


def test_deepseek_vision_override_keeps_sibling_capabilities() -> None:
    """Vision-only overrides still fall through to the broader ``deepseek`` entry."""
    assert has_thinking_tags("deepseek", "deepseek-v4.1-flash-1017") is True
    assert supports_response_format("deepseek", "deepseek-v4.1-flash-1017") is False


@pytest.mark.parametrize(
    "binding,model",
    [
        ("dashscope", "qwen3.7-plus"),
        ("dashscope", "qwen4-max"),
        ("dashscope", "qwen3.8-flash"),
        ("zhipu", "glm-5.4"),
        ("zhipu", "glm-5.3-flash"),
        ("moonshot", "kimi-k3.1-pro"),
        ("siliconflow", "deepseek-ai/DeepSeek-V4.1-Flash"),
        ("siliconflow", "Qwen/Qwen3.5-9B"),
    ],
)
def test_current_multimodal_models_take_images(binding: str, model: str) -> None:
    assert supports_vision(binding, model) is True


@pytest.mark.parametrize(
    "binding,model",
    [("zhipu", "glm-4.7-flash"), ("siliconflow", "zai-org/GLM-5.3"), ("dashscope", "qwen3-max")],
)
def test_text_models_beside_them_do_not(binding: str, model: str) -> None:
    assert supports_vision(binding, model) is False
