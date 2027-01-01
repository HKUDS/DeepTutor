"""Each model is only sent a thinking level its vendor documents."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from deeptutor.services.llm.provider_core.azure_openai_provider import AzureOpenAIProvider
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.llm.reasoning_params import (
    build_openai_compatible_reasoning_kwargs,
    resolve_reasoning_control,
)
from deeptutor.services.llm.thinking_levels import _VENDOR_LEVELS, vendor_levels
from deeptutor.services.model_selection.reasoning import supported_reasoning_efforts
from deeptutor.services.provider_registry import find_by_name

FIVE = ["low", "medium", "high", "xhigh", "max"]


@pytest.mark.parametrize(
    "provider,model,levels",
    [
        ("openai", "gpt-6-luna", ["none", *FIVE]),
        ("openai", "gpt-6.2-sol", FIVE),
        ("azure_openai", "gpt-6.3-astra", FIVE),
        ("openrouter", "openai/gpt-6.3-astra", FIVE),
        ("anthropic", "claude-opus-5-6", FIVE),
        ("anthropic", "claude-haiku-5-5", ["none", *FIVE]),
        ("anthropic", "claude-opus-5-20260401", ["none", *FIVE]),
        ("gemini", "gemini-helium", ["minimal", "low", "medium", "high", "xhigh"]),
        ("gemini", "models/gemini-4-carbon", ["low", "medium", "high"]),
        ("moonshot", "kimi-k3", ["low", "high", "max"]),
        ("moonshot", "kimi-k3.1-pro", ["low", "high", "max"]),
        ("custom", "k3-256k", ["low", "high", "max"]),
        ("moonshot", "kimi-k3.2-flash", FIVE),
        ("minimax", "MiniMax-M4", FIVE),
        ("minimax_anthropic", "MiniMax-M4-Highspeed", FIVE),
    ],
)
def test_the_chat_and_index_pickers_list_the_same_levels(provider, model, levels) -> None:
    assert resolve_reasoning_control(provider, model) == {"mode": "levels", "levels": levels}
    assert supported_reasoning_efforts(provider, model) == levels


@pytest.mark.parametrize(
    "model", ["gpt-60", "my-gpt-6-clone", "gemini-45", "claude-opus-4-70", "k30"]
)
def test_other_names_are_not_guessed(model) -> None:
    assert vendor_levels("custom", model) == ()


def _sent(binding: str, model: str, effort: str | None) -> dict:
    return build_openai_compatible_reasoning_kwargs(
        spec=find_by_name(binding), binding=binding, model=model, reasoning_effort=effort
    )


@pytest.mark.parametrize(
    "binding,model,effort,expected",
    [
        ("moonshot", "kimi-k3.1-pro", "minimal", {"reasoning_effort": "low"}),
        ("moonshot", "kimi-k3.1-pro", "medium", {"reasoning_effort": "high"}),
        ("moonshot", "kimi-k3.1-pro", None, {}),
        ("gemini", "gemini-helium", "none", {"reasoning_effort": "minimal"}),
        ("gemini", "gemini-4-carbon", "minimal", {"reasoning_effort": "low"}),
        ("gemini", "gemini-4-carbon", "max", {"reasoning_effort": "high"}),
        ("openai", "gpt-6.2-sol", "none", {"reasoning_effort": "low"}),
        ("openai", "gpt-6-luna", "none", {"reasoning_effort": "none"}),
        (
            "openrouter",
            "openai/gpt-6.3-astra",
            "none",
            {"extra_body": {"reasoning": {"effort": "low"}}},
        ),
        (
            "openrouter",
            "openai/gpt-6-sol",
            "none",
            {"extra_body": {"reasoning": {"effort": "none", "exclude": True}}},
        ),
    ],
)
def test_a_level_the_model_lacks_becomes_the_nearest_one(binding, model, effort, expected) -> None:
    assert _sent(binding, model, effort) == expected


@pytest.mark.parametrize("effort", ["none", "low", "max"])
def test_minimax_m4_never_gets_a_disabled_thinking_field(effort) -> None:
    sent = _sent("minimax", "MiniMax-M4", effort)
    assert sent["extra_body"] == {"thinking": {"type": "adaptive"}, "reasoning_split": True}
    assert sent.get("reasoning_effort") == (None if effort == "none" else effort)


def _responses_body(provider_type: type, model: str, effort: str | None) -> dict:
    if provider_type is AzureOpenAIProvider:
        provider = AzureOpenAIProvider(
            api_key="k", api_base="https://a.example", default_model=model
        )
        build = provider._build_body
    else:
        provider = OpenAICompatProvider(
            api_key="k", default_model=model, spec=find_by_name("openai")
        )
        build = provider._build_responses_body
    return build([{"role": "user", "content": "hi"}], None, model, 100, 0.7, effort, None)


@pytest.mark.parametrize("provider_type", [OpenAICompatProvider, AzureOpenAIProvider])
@pytest.mark.parametrize(
    "model,effort,expected",
    [
        ("gpt-6.2-sol", "none", {"effort": "low"}),
        ("gpt-6-luna", "none", {"effort": "none"}),
        ("gpt-6.2-sol", None, None),
        ("gpt-5.2", "none", None),
        ("gpt-5.2", "high", {"effort": "high"}),
    ],
)
def test_responses_requests_carry_the_level_and_get_the_reasoning_back(
    provider_type, model, effort, expected
) -> None:
    body = _responses_body(provider_type, model, effort)
    assert body.get("reasoning") == expected
    assert body["include"] == ["reasoning.encrypted_content"]


def test_the_settings_page_holds_the_same_table() -> None:
    source = (Path(__file__).resolve().parents[3] / "web/lib/reasoning-effort.ts").read_text(
        encoding="utf-8"
    )
    table = source.split("const VENDOR_LEVELS", 1)[1].split("];\n", 1)[0]
    names = {
        "LOW_TO_MAX": FIVE,
        "NON_NONE_STD": ["low", "medium", "high"],
    }
    rows = []
    for pattern, levels in re.findall(r"\[\s*/(.+?)/,\s*(\[[^\]]*\]|\w+),?\s*\]", table):
        parts = re.findall(r"\.\.\.(\w+)|\"(\w+)\"|^(\w+)$", levels)
        rows.append((pattern, [x for a, b, c in parts for x in ([b] if b else names[a or c])]))
    assert [levels for _pattern, levels in rows] == [list(levels) for _p, levels in _VENDOR_LEVELS]


@pytest.mark.parametrize(
    "provider,model",
    [
        ("dashscope", "qwen4-max"),
        ("volcengine", "doubao-seed-2-1-lite-260915"),
        ("zhipu", "glm-4.7-flash"),
        ("moonshot", "kimi-k2.6"),
    ],
)
def test_the_switch_starts_on_for_models_that_think_by_default(provider, model) -> None:
    control = resolve_reasoning_control(provider, model)
    assert (control["mode"], control["default_on"]) == ("toggle", True)


def test_ernie_thinks_only_when_asked() -> None:
    control = resolve_reasoning_control("qianfan", "ernie-5.1")
    assert (control["mode"], control["default_on"]) == ("toggle", False)
    assert _sent("qianfan", "ernie-5.1", None) == {}
    assert _sent("qianfan", "ernie-5.1", control["on_value"]) == {
        "extra_body": {"enable_thinking": True}
    }
    assert _sent("qianfan", "ernie-5.1", control["off_value"]) == {
        "extra_body": {"enable_thinking": False}
    }
