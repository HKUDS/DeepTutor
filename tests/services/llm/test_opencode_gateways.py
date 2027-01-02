"""Gateway routing should follow the chat even when sharing a pooled client."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.runtime.agentic import client as agentic_client
from deeptutor.services.llm.capabilities import threads_session_id
from deeptutor.services.llm.model_listing import plan_listing
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.provider_registry import find_by_name, find_gateway


@pytest.mark.parametrize(
    "name,prefix", [("opencode_zen", "/inference"), ("opencode_go", "/inference/go")]
)
@pytest.mark.asyncio
async def test_gateway_audience_and_conversation_isolation(monkeypatch, name, prefix):
    spec = find_by_name(name)
    assert spec and spec.default_api_base == f"https://opencode.ai{prefix}/openai/v1"
    assert find_gateway(api_base=spec.default_api_base) is spec
    assert plan_listing(name, spec.default_api_base).url == f"https://opencode.ai{prefix}/v1/models"
    assert threads_session_id(name) == (name == "opencode_go")
    sent = AsyncMock()

    def make(**kwargs):
        assert kwargs["default_headers"]["User-Agent"].startswith("DeepTutor/")
        assert "x-opencode-session" not in kwargs["default_headers"]
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=sent)))

    monkeypatch.setattr(agentic_client, "AsyncOpenAI", make)
    cfg = agentic_client.LLMClientConfig(
        binding=name, api_key="fake", base_url=spec.default_api_base, model="model"
    )
    client = agentic_client._build_openai_client(cfg, disable_ssl_verify=False)
    shared = {"x-test": "ok"}

    async def send(sid):
        await client.chat.completions.create(
            messages=[], deeptutor_session_id=sid, extra_headers=shared
        )

    await asyncio.gather(*(send(s) for s in ["learner-1", "learner-2", "learner-1", None, None]))
    assert shared == {"x-test": "ok"}
    assert all("deeptutor_session_id" not in entry.kwargs for entry in sent.call_args_list)
    headers = [entry.kwargs["extra_headers"] for entry in sent.call_args_list]
    if name == "opencode_go":
        ids = [h["x-opencode-session"] for h in headers]
        assert ids[0] == ids[2] and len(set(ids)) == 4
        assert all("learner" not in value for value in ids)
    else:
        assert headers == [shared] * 5


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.asyncio
async def test_provider_routes_conversation_header_to_sdk_only(stream, monkeypatch):
    spec = find_by_name("opencode_go")
    provider = OpenAICompatProvider(
        api_key="fake",
        api_base=spec.default_api_base,
        spec=spec,
        default_model="model",
        wire_api="chat_completions",
        configure_env=False,
    )

    class Captured(BaseException):
        pass

    seen = []

    async def capture(create, kwargs):
        seen.append(kwargs)
        raise Captured

    monkeypatch.setattr(provider, "_create_with_key_rotation", capture)
    try:
        for _ in range(2):
            with pytest.raises(Captured):
                await (provider.chat_stream if stream else provider.chat)(
                    messages=[{"role": "user", "content": "Hello"}],
                    deeptutor_session_id="example",
                    extra_headers={"x-test": "1"},
                )
    finally:
        await provider._client.close()
    assert seen[0]["extra_headers"] == seen[1]["extra_headers"]
    assert seen[0]["extra_headers"]["x-test"] == "1"
    assert seen[0]["extra_headers"]["x-opencode-session"] != "example"
    assert "deeptutor_session_id" not in seen[0]
