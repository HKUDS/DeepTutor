"""A caller can mark where the reusable part of a request ends (#4039)."""

from copy import deepcopy
import json

import pytest

from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider
from deeptutor.services.llm.provider_core.base import CACHE_BREAKPOINT_KEY, last_cache_breakpoint
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.provider_registry import find_by_name

EPHEMERAL = {"type": "ephemeral"}
IMAGE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,cGFnZQ=="}}


def _messages(answer="A", *, image=False):
    question = {"role": "user", "content": "Question and sources"}
    page = {"role": "user", "content": [{"type": "text", "text": "Page 1"}, IMAGE]}
    prefix = [question, page] if image else [question]
    prefix[-1][CACHE_BREAKPOINT_KEY] = True
    return [
        {"role": "system", "content": "Grade."},
        *deepcopy(prefix),
        {"role": "user", "content": answer},
    ]


def _tools(count):
    return [
        {"type": "function", "function": {"name": f"tool_{i}", "parameters": {"type": "object"}}}
        for i in range(count)
    ]


def _kwargs(provider, messages, tools=None):
    return provider._build_kwargs(
        messages=messages,
        tools=tools,
        model=None,
        max_tokens=1024,
        temperature=0.7,
        reasoning_effort=None,
        tool_choice=None,
    )


def _anthropic(**kwargs):
    return AnthropicProvider(api_key="test", default_model="claude-sonnet-4-5", **kwargs)


def _compat(name, model):
    return OpenAICompatProvider(api_key="test", default_model=model, spec=find_by_name(name))


@pytest.mark.parametrize("image", [False, True])
def test_anthropic_marks_the_end_of_the_prefix_inside_the_merged_message(image):
    messages = _messages(image=image)
    before = deepcopy(messages)
    kwargs = _kwargs(_anthropic(), messages)

    (user,) = kwargs["messages"]
    marked = [i for i, block in enumerate(user["content"]) if "cache_control" in block]
    assert marked == [len(user["content"]) - 2, len(user["content"]) - 1]
    if image:
        assert user["content"][marked[0]]["type"] == "image"
    assert messages == before


def test_anthropic_prefix_is_identical_when_only_the_answer_changes():
    first, second = (
        _kwargs(_anthropic(), _messages(answer))["messages"][0]["content"] for answer in ("A", "B")
    )
    assert first[:-1] == second[:-1]
    assert first[-2]["cache_control"] == EPHEMERAL


def test_anthropic_stays_within_four_breakpoints_with_many_tools():
    kwargs = _kwargs(_anthropic(), _messages(), _tools(15))
    assert json.dumps(kwargs).count('"cache_control"') == 4


def test_anthropic_without_prompt_caching_sends_no_marker():
    kwargs = _kwargs(_anthropic(supports_prompt_caching=False), _messages())
    assert "cache_control" not in json.dumps(kwargs)
    assert CACHE_BREAKPOINT_KEY not in json.dumps(kwargs)


def test_claude_through_openrouter_marks_the_prefix():
    kwargs = _kwargs(_compat("openrouter", "anthropic/claude-sonnet-4.5"), _messages(image=True))

    assert [
        isinstance(message["content"], list) and "cache_control" in message["content"][-1]
        for message in kwargs["messages"]
    ] == [True, False, True, True]
    assert CACHE_BREAKPOINT_KEY not in json.dumps(kwargs)


@pytest.mark.parametrize(
    "name,model", [("openrouter", "openai/gpt-4o"), ("openai", "gpt-4o"), ("custom", "local")]
)
def test_automatic_caching_providers_receive_plain_messages(name, model):
    kwargs = _kwargs(_compat(name, model), _messages())

    assert kwargs["messages"] == [
        {"role": "system", "content": "Grade."},
        {"role": "user", "content": "Question and sources"},
        {"role": "user", "content": "A"},
    ]


def test_unmarked_requests_keep_their_existing_breakpoints():
    messages = [{k: v for k, v in m.items() if k != CACHE_BREAKPOINT_KEY} for m in _messages()]
    assert last_cache_breakpoint(messages) is None

    (user,) = _kwargs(_anthropic(), messages)["messages"]
    assert ["cache_control" in block for block in user["content"]] == [False, True]


def test_only_the_last_marked_message_becomes_a_breakpoint():
    messages = [
        {"role": "user", "content": f"Part {i}", CACHE_BREAKPOINT_KEY: True} for i in range(5)
    ] + [{"role": "user", "content": "A"}]

    (user,) = _kwargs(_anthropic(), messages)["messages"]
    assert [i for i, block in enumerate(user["content"]) if "cache_control" in block] == [4, 5]
