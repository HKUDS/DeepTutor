"""Reasoning-content handling for OpenAI-compatible providers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from deeptutor.services.llm.provider_core.openai_compat_provider import (
    OpenAICompatProvider as ServicesOpenAICompatProvider,
)
from deeptutor.services.provider_registry import find_by_name as find_service_provider


def _response_with_reasoning_only():
    message = SimpleNamespace(
        content=None,
        reasoning_content="internal reasoning",
        reasoning=None,
        tool_calls=None,
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
    )


def _reasoning_only_chunk():
    delta = SimpleNamespace(
        content=None,
        reasoning_content="internal reasoning",
        reasoning=None,
        tool_calls=[],
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=delta, finish_reason="stop")],
    )


def _response_with_reasoning_alias(alias: str):
    message = SimpleNamespace(
        content=None,
        reasoning_content=None,
        reasoning=None,
        tool_calls=None,
    )
    setattr(message, alias, "Let me draft ~320 words.\nWord budget matters.")
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
    )


@pytest.mark.parametrize(
    "provider_cls",
    [ServicesOpenAICompatProvider],
)
def test_parse_keeps_reasoning_content_out_of_visible_content(provider_cls) -> None:
    provider = provider_cls.__new__(provider_cls)

    response = provider._parse(_response_with_reasoning_only())

    assert response.content is None
    assert response.reasoning_content == "internal reasoning"


@pytest.mark.parametrize("alias", ["reasoning", "reasoning_content"])
def test_parse_never_promotes_untagged_reasoning_to_content(alias: str) -> None:
    provider = ServicesOpenAICompatProvider.__new__(ServicesOpenAICompatProvider)

    response = provider._parse(_response_with_reasoning_alias(alias))

    assert response.content is None
    assert response.reasoning_content == "Let me draft ~320 words.\nWord budget matters."


def test_parse_keeps_visible_content_separate_from_reasoning() -> None:
    provider = ServicesOpenAICompatProvider.__new__(ServicesOpenAICompatProvider)
    message = SimpleNamespace(
        content="Polished reader paragraph.",
        reasoning="Let me draft ~320 words.",
        reasoning_content=None,
        tool_calls=None,
    )
    response = provider._parse(
        SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])
    )

    assert response.content == "Polished reader paragraph."
    assert response.reasoning_content == "Let me draft ~320 words."


def test_parse_drops_content_when_gateway_duplicates_reasoning() -> None:
    provider = ServicesOpenAICompatProvider.__new__(ServicesOpenAICompatProvider)
    message = SimpleNamespace(
        content="Let me draft ~320 words.",
        reasoning="Let me draft ~320 words.",
        reasoning_content=None,
        tool_calls=None,
    )
    response = provider._parse(
        SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])
    )

    assert response.content is None
    assert response.reasoning_content == "Let me draft ~320 words."


@pytest.mark.parametrize(
    "provider_cls",
    [ServicesOpenAICompatProvider],
)
def test_parse_chunks_keeps_reasoning_content_out_of_visible_content(provider_cls) -> None:
    response = provider_cls._parse_chunks([_reasoning_only_chunk()])

    assert response.content is None
    assert response.reasoning_content == "internal reasoning"


def _build_services_kwargs(
    provider_name: str,
    reasoning_effort: str | None,
    *,
    model: str = "deepseek-v4-pro",
) -> dict:
    provider = ServicesOpenAICompatProvider.__new__(ServicesOpenAICompatProvider)
    provider.default_model = model
    provider._spec = find_service_provider(provider_name)
    return provider._build_kwargs(
        messages=[{"role": "user", "content": "hello"}],
        tools=None,
        model=None,
        max_tokens=32,
        temperature=0.7,
        reasoning_effort=reasoning_effort,
        tool_choice=None,
    )


def test_services_provider_minimal_reasoning_uses_extra_body_only() -> None:
    kwargs = _build_services_kwargs("deepseek", "minimal")

    assert "reasoning_effort" not in kwargs
    assert kwargs["extra_body"] == {"thinking": {"type": "disabled"}}


def test_openrouter_none_reasoning_is_excluded_from_response() -> None:
    kwargs = _build_services_kwargs(
        "openrouter",
        "none",
        model="z-ai/glm-4.5-air",
    )

    assert "reasoning_effort" not in kwargs
    assert kwargs["extra_body"] == {
        "reasoning": {"effort": "none", "exclude": True},
    }

    qwen_kwargs = _build_services_kwargs("openrouter", "none", model="qwen/qwen3-30b-a3b")
    assert qwen_kwargs["extra_body"] == {
        "reasoning": {"effort": "none", "exclude": True},
    }


@pytest.mark.parametrize("provider", ["deepseek", "dashscope"])
@pytest.mark.parametrize("effort", ["none", "minimal", "minimum"])
def test_provider_native_off_reasoning_disables_thinking(provider: str, effort: str) -> None:
    kwargs = _build_services_kwargs(provider, effort)

    assert "reasoning_effort" not in kwargs
    if provider == "deepseek":
        assert kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
    else:
        assert kwargs["extra_body"] == {"enable_thinking": False}


@pytest.mark.parametrize("binding", ["deepseek", "openai"])
def test_deepseek_v4_flash_is_left_to_its_own_default(binding: str) -> None:
    """We no longer switch flash's thinking off, on any binding.

    It used to be disabled to dodge the mid-conversation ``reasoning_content
    must be passed back`` 400 (#1058). What actually fixes that is echoing the
    previous round's reasoning on the assistant turn that issued the tool calls
    — see ``test_assistant_message_with_tool_calls_replays_reasoning_content``, which is the
    test that guards #1058. Disabling thinking as well bought nothing and cost
    every flash user their whole reasoning stream, so the request now says
    nothing about thinking and the provider applies its own default (on).
    """
    kwargs = _build_services_kwargs(binding, None, model="deepseek-v4-flash")

    assert "reasoning_effort" not in kwargs
    assert "extra_body" not in kwargs


def test_openai_binding_deepseek_v4_pro_enables_thinking_by_default() -> None:
    kwargs = _build_services_kwargs(
        "openai",
        None,
        model="deepseek-v4-pro",
    )

    assert kwargs["reasoning_effort"] == "high"
    assert kwargs["extra_body"] == {"thinking": {"type": "enabled"}}


def test_services_deepseek_v4_pro_enables_thinking_by_default() -> None:
    kwargs = _build_services_kwargs("deepseek", None)

    assert kwargs["reasoning_effort"] == "high"
    assert kwargs["extra_body"] == {"thinking": {"type": "enabled"}}


def test_services_deepseek_replays_persisted_reasoning_content() -> None:
    provider = ServicesOpenAICompatProvider.__new__(ServicesOpenAICompatProvider)
    provider.default_model = "deepseek-v4-pro"
    provider._spec = find_service_provider("deepseek")

    kwargs = provider._build_kwargs(
        messages=[
            {
                "role": "assistant",
                "content": "previous answer",
                "_provider_response_state": {"reasoning_content": "private reasoning"},
            },
            {"role": "user", "content": "next question"},
        ],
        tools=None,
        model=None,
        max_tokens=32,
        temperature=0.7,
        reasoning_effort=None,
        tool_choice=None,
    )

    assistant_message = kwargs["messages"][0]
    assert assistant_message["reasoning_content"] == "private reasoning"
    assert "_provider_response_state" not in assistant_message


def test_replay_is_not_gated_on_the_model_being_named_deepseek() -> None:
    """Volcengine Ark takes an endpoint id as the model name.

    The replay used to require ``"deepseek" in model``, so an ``ep-…`` model
    (and every Doubao / GLM / Qwen / Kimi thinking model) lost its reasoning
    the moment a turn replayed history — and the provider answered "the
    reasoning_content in the thinking mode must be passed back to the API".
    Only a provider that sent the field can have put it in this state, so
    replaying it is symmetric rather than additive.
    """
    provider = ServicesOpenAICompatProvider.__new__(ServicesOpenAICompatProvider)
    provider.default_model = "ep-20260101120000-abcde"
    provider._spec = find_service_provider("volcengine")

    kwargs = provider._build_kwargs(
        messages=[
            {
                "role": "assistant",
                "content": "previous answer",
                "_provider_response_state": {"reasoning_content": "private reasoning"},
            }
        ],
        tools=None,
        model=None,
        max_tokens=32,
        temperature=0.7,
        reasoning_effort=None,
        tool_choice=None,
    )

    assert kwargs["messages"][0]["reasoning_content"] == "private reasoning"
    assert "_provider_response_state" not in kwargs["messages"][0]


def test_a_model_that_never_reasoned_carries_no_reasoning_content() -> None:
    """No state, no field — the replay adds nothing to an ordinary history."""
    provider = ServicesOpenAICompatProvider.__new__(ServicesOpenAICompatProvider)
    provider.default_model = "gpt-test"
    provider._spec = find_service_provider("openai")

    kwargs = provider._build_kwargs(
        messages=[{"role": "assistant", "content": "previous answer"}],
        tools=None,
        model="gpt-test",
        max_tokens=32,
        temperature=0.7,
        reasoning_effort=None,
        tool_choice=None,
    )

    assert "reasoning_content" not in kwargs["messages"][0]
    assert "_provider_response_state" not in kwargs["messages"][0]


def test_responses_body_replays_persisted_native_output_items() -> None:
    provider = ServicesOpenAICompatProvider.__new__(ServicesOpenAICompatProvider)
    provider.default_model = "gpt-test"
    provider._spec = find_service_provider("openai")
    native_items = [{"type": "reasoning", "id": "rs_1", "summary": []}]

    body = provider._build_responses_body(
        messages=[
            {
                "role": "assistant",
                "content": "previous answer",
                "_provider_response_state": {"responses_output_items": native_items},
            }
        ],
        tools=None,
        model="gpt-test",
        max_tokens=32,
        temperature=0.7,
        reasoning_effort=None,
        tool_choice=None,
    )

    assert body["input"] == native_items


def test_services_dashscope_minimal_reasoning_uses_enable_thinking_only() -> None:
    kwargs = _build_services_kwargs("dashscope", "minimal")

    assert "reasoning_effort" not in kwargs
    assert kwargs["extra_body"] == {"enable_thinking": False}


def test_services_custom_qwen_enables_thinking_without_top_level_effort() -> None:
    kwargs = _build_services_kwargs(
        "custom",
        None,
        model="qwen3.6-plus",
    )

    assert "reasoning_effort" not in kwargs
    assert kwargs["extra_body"] == {"enable_thinking": True}


@pytest.mark.parametrize(
    "model",
    [
        "kimi-k3",
        "kimi-k2.7-code",
        "kimi-k2.7-code-highspeed",
        "kimi-k2.6",
        "kimi-k2.5",
        "kimi-latest",
    ],
)
def test_services_moonshot_kimi_drops_temperature(model: str) -> None:
    # Kimi models reject any explicit temperature (HTTP 400 "only 1 is
    # allowed for this model"); the parameter must be omitted entirely.
    kwargs = _build_services_kwargs("moonshot", None, model=model)

    assert "temperature" not in kwargs


def test_services_moonshot_v1_keeps_temperature() -> None:
    # The tunable moonshot-v1-* series must still receive the caller's value.
    kwargs = _build_services_kwargs("moonshot", None, model="moonshot-v1-8k")

    assert kwargs["temperature"] == 0.7


@pytest.mark.parametrize(
    "model, expected", [("gpt-6", False), ("openai/gpt-6.1", False), ("custom-gpt-6-proxy", True)]
)
def test_temperature_for_gpt6_on_both_wires(model, expected):
    provider = ServicesOpenAICompatProvider.__new__(ServicesOpenAICompatProvider)
    provider.default_model = model
    provider._spec = find_service_provider("openai")
    for build in (provider._build_kwargs, provider._build_responses_body):
        body = build(
            messages=[{"role": "user", "content": "hello"}],
            tools=None,
            model=model,
            max_tokens=64,
            temperature=0.5,
            reasoning_effort=None,
            tool_choice=None,
        )
        assert ("temperature" in body) is expected


def _tool_round(reasoning: str | None) -> dict:
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "research_lit", "arguments": "{}"},
            }
        ],
    }
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    return message


def test_reasoning_less_tool_round_gets_an_empty_reasoning_field() -> None:
    """A thinking model sometimes streams a tool call with no reasoning.

    DeepSeek then rejected the next request of the turn: "The
    `reasoning_content` in the thinking mode must be passed back to the API".
    Once the request already carries reasoning elsewhere, the reasoning-less
    tool round is sent with an explicit empty field.
    """
    messages = ServicesOpenAICompatProvider._sanitize_messages(
        [
            {"role": "user", "content": "find papers"},
            _tool_round("load the search tool first"),
            {"role": "tool", "tool_call_id": "call_1", "content": "loaded"},
            _tool_round(None),
            {"role": "tool", "tool_call_id": "call_1", "content": "results"},
        ]
    )

    assert messages[1]["reasoning_content"] == "load the search tool first"
    assert messages[3]["reasoning_content"] == ""


def test_history_without_reasoning_gets_no_reasoning_field() -> None:
    messages = ServicesOpenAICompatProvider._sanitize_messages(
        [
            {"role": "user", "content": "find papers"},
            _tool_round(None),
            {"role": "tool", "tool_call_id": "call_1", "content": "results"},
        ]
    )

    assert "reasoning_content" not in messages[1]


def test_a_null_reasoning_field_on_a_tool_round_is_sent_as_empty() -> None:
    """A field that is present but ``None`` would go out as ``null``."""
    null_round = {**_tool_round(None), "reasoning_content": None}
    messages = ServicesOpenAICompatProvider._sanitize_messages(
        [
            {"role": "user", "content": "find papers"},
            _tool_round("load the search tool first"),
            {"role": "tool", "tool_call_id": "call_1", "content": "loaded"},
            null_round,
            {"role": "tool", "tool_call_id": "call_1", "content": "results"},
        ]
    )

    assert messages[3]["reasoning_content"] == ""
