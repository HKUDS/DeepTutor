"""Chat path fails over to the next candidate (#2693 P1 integration)."""

from __future__ import annotations

import contextlib
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.agentic.chain_client import ChainClient
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm import failover
from deeptutor.services.llm.exceptions import LLMRateLimitError


def _chunk(text: str = "", *, finish: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content=text, tool_calls=None, reasoning_content=None),
                finish_reason=finish,
                provider_specific_fields=None,
            )
        ],
        usage=None,
    )


class _StreamingClient:
    def __init__(self) -> None:
        self.calls = 0

        async def _stream():
            yield _chunk("Hello ")
            yield _chunk("from the backup.", finish="stop")

        parent = self

        class _Completions:
            async def create(self, **kwargs):  # noqa: ANN003
                parent.calls += 1
                return _stream()

        self.chat = SimpleNamespace(completions=_Completions())


class _FailingClient:
    def __init__(self, exc: Exception) -> None:
        self.calls = 0
        self._exc = exc
        parent = self

        class _Completions:
            async def create(self, **kwargs):  # noqa: ANN003
                parent.calls += 1
                raise parent._exc

        self.chat = SimpleNamespace(completions=_Completions())


class _Registry:
    def deferred_tools(self):
        return []

    def build_prompt_text(self, _enabled, **_kwargs):
        return ""

    def build_openai_schemas(self, _enabled):
        return []

    async def execute(self, *_args, **_kwargs):  # pragma: no cover - no tools here
        raise AssertionError("no tool should run")


@pytest.fixture(autouse=True)
def _clean_registry():
    failover.REGISTRY.reset()
    yield
    failover.REGISTRY.reset()


@pytest.fixture(autouse=True)
def isolated_failover_workspace(tmp_path, monkeypatch):
    (tmp_path / "data/user/workspace").mkdir(parents=True)
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))


@pytest.mark.asyncio
async def test_rate_limited_primary_continues_on_the_declared_backup() -> None:
    primary = failover.Candidate("primary", "m1", None)  # type: ignore[arg-type]
    backup = failover.Candidate("backup", "m2", None)  # type: ignore[arg-type]
    failing, working = _FailingClient(LLMRateLimitError("429")), _StreamingClient()
    client = ChainClient([primary, backup], [failing, working], owner_id="u1")

    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()
    pipeline._compose_enabled_tools = lambda _context: []  # type: ignore[method-assign]
    pipeline._build_openai_client = lambda: client  # type: ignore[method-assign]

    bus = StreamBus()
    events: list[Any] = []

    async def consume():
        async for event in bus.subscribe():
            events.append(event)

    # StreamBus needs a subscriber before the run starts.
    import asyncio

    consumer = asyncio.create_task(consume())
    result = await pipeline.run(
        UnifiedContext(session_id="s1", user_message="hi", enabled_tools=[]), bus
    )
    await bus.close()
    await consumer

    streamed = "".join(str(getattr(event, "content", "") or "") for event in events)
    assert "Hello " in streamed and "from the backup." in streamed
    assert failing.calls == 1 and working.calls == 1
    # The failed candidate is cooling down, so the next turn starts on the backup.
    assert failover.REGISTRY.is_available("u1", primary) is False
    codes = [getattr(e, "metadata", {}).get("error_code") for e in events]
    assert "provider_failover" in codes


@pytest.mark.asyncio
async def test_native_tool_retry_does_not_send_empty_effort_to_raw_backup() -> None:
    from unittest.mock import AsyncMock

    from deeptutor.runtime.agentic.client import _ProviderOpenAIAdapter
    from deeptutor.services.llm.request_compat import without_reasoning_effort

    primary = failover.Candidate("primary", "m1", None)  # type: ignore[arg-type]
    backup = failover.Candidate("backup", "m2", None)  # type: ignore[arg-type]
    create = AsyncMock()
    raw = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    native = _ProviderOpenAIAdapter(object(), "high")
    client = ChainClient([primary, backup], [native, raw], owner_id="u1")
    tools = [{"type": "function", "function": {"name": "search"}}]
    retry = without_reasoning_effort({"tools": tools, "reasoning_effort": "high"}, client=client)
    assert retry and retry["reasoning_effort"] == ""
    assert client.advance() is backup
    await client.chat.completions.create(**retry, deeptutor_session_id="primary-only")
    create.assert_awaited_once_with(tools=tools)


@pytest.mark.asyncio
@pytest.mark.parametrize("cooling", [False, True])
@pytest.mark.parametrize("effort", [None, "", "low"])
async def test_anthropic_backup_uses_its_own_effort(
    monkeypatch, cooling: bool, effort: str | None
) -> None:
    from unittest.mock import AsyncMock

    from deeptutor.runtime.agentic.chain_client import build_chain_client
    from deeptutor.runtime.agentic.client import LLMClientConfig
    from deeptutor.services.llm.config import LLMConfig

    anthropic = pytest.importorskip("anthropic")
    create = AsyncMock(return_value=SimpleNamespace(content=[], stop_reason="end_turn", usage=None))
    monkeypatch.setattr(
        anthropic,
        "AsyncAnthropic",
        lambda **_: SimpleNamespace(messages=SimpleNamespace(create=create)),
    )
    template = LLMClientConfig(
        binding="openai", model="gpt-5-mini", api_key="test", base_url=None, reasoning_effort="high"
    )
    config = LLMConfig(
        provider_name="anthropic",
        binding="anthropic",
        model="claude-opus-4-6",
        api_key="test",
        reasoning_effort=effort,
    )
    backup = failover.Candidate("backup", config.model, config)
    monkeypatch.setattr(failover, "declared_candidates", lambda owner: [backup])
    if cooling:
        primary = failover.Candidate("openai", "gpt-5-mini", template)  # type: ignore[arg-type]
        failover.REGISTRY.record_failure("u1", primary, LLMRateLimitError("429"))

    client = build_chain_client(template, owner_id="u1")
    if not cooling:
        assert client.advance() is backup
    kwargs = dict(
        model=template.model,
        messages=[{"role": "user", "content": "hello"}],
        reasoning_effort="high",
        max_completion_tokens=4096,
        tools=[
            {"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}
        ],
    )
    await client.chat.completions.create(**kwargs)
    request = create.call_args.kwargs
    assert client.last_reasoning_effort == (effort or None)
    assert request["model"] == config.model
    assert request["tools"][0]["name"] == "lookup"
    if effort == "low":
        assert request["thinking"] == {"type": "enabled", "budget_tokens": 1024}
        from deeptutor.runtime.agentic.chain_client import reasoning_effort_retry_kwargs

        # The previous provider's tool retry must not disable this candidate's default.
        await client.chat.completions.create(**{**kwargs, "reasoning_effort": ""})
        assert client.last_reasoning_effort == "low"
        retry = reasoning_effort_retry_kwargs(client, kwargs, "omit")
        assert retry is not None and retry["reasoning_effort"] == ""
        await client.chat.completions.create(**retry)
        assert "thinking" not in create.call_args.kwargs
        assert client.last_reasoning_effort is None
    else:
        assert "thinking" not in request
        assert request["max_tokens"] == 4096


async def _answer(client: Any, monkeypatch: pytest.MonkeyPatch, *, retries: int) -> str:
    from deeptutor.agents.loop import agent_loop

    async def no_wait(_seconds: float) -> None:
        return None

    limits = {"llm_chat_max_retries": retries}
    monkeypatch.setattr(agent_loop, "harness_limit", limits.__getitem__)
    monkeypatch.setattr(agent_loop, "_PROVIDER_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(agent_loop, "_RATE_LIMIT_RETRY_DELAYS", (0, 0))
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()
    pipeline._compose_enabled_tools = lambda _context: []  # type: ignore[method-assign]
    pipeline._build_openai_client = lambda: client  # type: ignore[method-assign]
    result = await pipeline.run(
        UnifiedContext(session_id="s1", user_message="hi", enabled_tools=[]), StreamBus()
    )
    return str(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("retries", [0, 2])
async def test_every_model_of_a_long_chain_gets_its_call(monkeypatch, retries) -> None:
    """The last switch used to end the turn without calling the model it chose."""
    candidates = [
        failover.Candidate(name, f"m-{name}", None)  # type: ignore[arg-type]
        for name in ("primary", "second", "third", "fourth")
    ]
    failing = [_FailingClient(LLMRateLimitError("429")) for _ in range(3)]
    working = _StreamingClient()
    client = ChainClient(candidates, [*failing, working], owner_id="u1")

    await _answer(client, monkeypatch, retries=retries)

    assert [item.calls for item in failing] == [1, 1, 1]
    assert working.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("retries", [0, 1, 4])
async def test_a_single_model_is_retried_as_often_as_the_setting_says(monkeypatch, retries) -> None:
    client = _FailingClient(ConnectionError("connection reset by peer"))

    with contextlib.suppress(Exception):
        await _answer(client, monkeypatch, retries=retries)

    assert client.calls == retries + 1


def test_chain_starts_from_the_turn_model_not_the_catalog_default(monkeypatch) -> None:
    """A per-turn model choice must stay the primary of the chain.

    The user can pick a model in the composer; that turn's client template is
    built from the pick. Seeding the chain from the catalog's active model would
    silently run the turn on the wrong model.
    """
    from deeptutor.runtime.agentic import chain_client as chain_module
    from deeptutor.runtime.agentic.client import LLMClientConfig

    backup = failover.Candidate("backup", "backup-model", None)  # type: ignore[arg-type]
    monkeypatch.setattr(chain_module.failover, "declared_candidates", lambda owner: [backup])
    built: list[object] = []
    monkeypatch.setattr(
        chain_module,
        "build_openai_client",
        lambda config: built.append(config) or object(),
    )

    template = LLMClientConfig(
        binding="openai", model="user-picked-model", api_key="k", base_url="http://x"
    )
    client = chain_module.build_chain_client(template, owner_id="u1")

    assert isinstance(client, chain_module.ChainClient)
    assert client.current.model_id == "user-picked-model"
    assert client.remaining == 1


class _RecordingClient:
    """Captures what each candidate's client is actually asked to send."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        parent = self

        class _Completions:
            async def create(self, **kwargs):  # noqa: ANN003
                parent.requests.append(kwargs)
                return SimpleNamespace()

        self.chat = SimpleNamespace(completions=_Completions())


def _primary_request() -> dict[str, Any]:
    """What the loop builds for a DeepSeek thinking primary."""
    from deeptutor.runtime.agentic.client import build_completion_kwargs

    kwargs = build_completion_kwargs(
        temperature=0.2,
        model="deepseek-reasoner",
        max_tokens=4096,
        binding="deepseek",
        reasoning_effort="high",
    )
    assert kwargs["reasoning_effort"] == "high"
    assert kwargs["extra_body"] == {"thinking": {"type": "enabled"}}
    return {
        "model": "deepseek-reasoner",
        "messages": [{"role": "user", "content": "hi"}],
        "stream": True,
        **kwargs,
    }


def _deepseek_template():
    from deeptutor.runtime.agentic.client import LLMClientConfig

    return LLMClientConfig(
        binding="deepseek",
        model="deepseek-reasoner",
        api_key="sk-primary",
        base_url="https://api.deepseek.com/v1",
        reasoning_effort="high",
    )


def _openai_backup() -> failover.Candidate:
    from deeptutor.services.llm.config import LLMConfig

    return failover.Candidate(
        "openai-profile",
        "gpt-4o-mini",
        LLMConfig(
            model="gpt-4o-mini",
            api_key="sk-backup",
            base_url="https://api.openai.com/v1",
            binding="openai",
            provider_name="openai",
        ),
    )


def _assert_backup_request(request: dict[str, Any]) -> None:
    assert request["model"] == "gpt-4o-mini"
    # OpenAI answers these with "Unrecognized request arguments supplied".
    assert "reasoning_effort" not in request
    assert "thinking" not in (request.get("extra_body") or {})
    # The backup's own token-limit key (OpenAI: max_completion_tokens).
    assert request["max_completion_tokens"] == 4096
    assert "max_tokens" not in request
    assert request["temperature"] == 0.2
    assert request["stream"] is True
    assert request["messages"] == [{"role": "user", "content": "hi"}]


@pytest.mark.asyncio
async def test_switched_backup_gets_its_own_request_parameters(monkeypatch) -> None:
    """After a switch, the primary's reasoning/thinking flags stay behind."""
    from deeptutor.runtime.agentic import chain_client as chain_module

    template = _deepseek_template()
    backup = _openai_backup()
    clients: dict[str, _RecordingClient] = {}

    def _build(config):
        return clients.setdefault(str(config.model), _RecordingClient())

    monkeypatch.setattr(chain_module.failover, "declared_candidates", lambda owner: [backup])
    monkeypatch.setattr(chain_module, "build_openai_client", _build)

    client = chain_module.build_chain_client(template, owner_id="u1")
    assert isinstance(client, chain_module.ChainClient)

    await client.chat.completions.create(**_primary_request())
    assert clients["deepseek-reasoner"].requests[-1]["reasoning_effort"] == "high"

    client.record_failure(LLMRateLimitError("429"))
    assert client.advance() is backup
    await client.chat.completions.create(**_primary_request())
    _assert_backup_request(clients["gpt-4o-mini"].requests[-1])


@pytest.mark.asyncio
async def test_cooling_primary_sends_the_next_turn_to_the_backup_model(monkeypatch) -> None:
    """With the primary cooling, the only healthy candidate is the backup.

    The loop still builds its request for the primary's model, so the backup
    must not be asked for ``deepseek-reasoner`` with DeepSeek's thinking flags.
    """
    from deeptutor.runtime.agentic import chain_client as chain_module

    template = _deepseek_template()
    backup = _openai_backup()
    recorder = _RecordingClient()
    built: list[Any] = []

    def _build(config):
        built.append(config)
        return recorder

    monkeypatch.setattr(chain_module.failover, "declared_candidates", lambda owner: [backup])
    monkeypatch.setattr(chain_module, "build_openai_client", _build)
    primary = failover.Candidate("deepseek", "deepseek-reasoner", template)  # type: ignore[arg-type]
    failover.REGISTRY.record_failure("u1", primary, LLMRateLimitError("429"))

    client = chain_module.build_chain_client(template, owner_id="u1")

    assert built == []  # Clients are pooled lazily on the first request.
    await client.chat.completions.create(**_primary_request())
    assert [config.model for config in built] == ["gpt-4o-mini"]
    _assert_backup_request(recorder.requests[-1])


class _EffortWithToolsRejectingClient:
    """A ``gpt-5`` backup that rejects reasoning effort only alongside tools."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        parent = self

        class _Completions:
            async def create(self, **kwargs):  # noqa: ANN003
                parent.requests.append(kwargs)
                if kwargs.get("tools") and "reasoning_effort" in kwargs:
                    raise ValueError("Error code: 400 - reasoning_effort cannot be used with tools")

                async def _stream():
                    yield _chunk("Answered by the backup.", finish="stop")

                return _stream()

        self.chat = SimpleNamespace(completions=_Completions())


class _ToolRegistry(_Registry):
    def build_openai_schemas(self, _enabled):
        return [
            {
                "type": "function",
                "function": {
                    "name": "web_search",
                    "description": "Search the web.",
                    "parameters": {
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                    },
                },
            }
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["advance", "cooldown"])
@pytest.mark.parametrize("primary_effort", ["high", None], ids=["primary-high", "primary-auto"])
async def test_backup_rejecting_effort_with_tools_retries_without_effort(
    monkeypatch, path: str, primary_effort: str | None
) -> None:
    """A backup's own effort is dropped on the retry, with the tools kept.

    The backup's effort is rebuilt from its config on every attempt, so the
    retry must follow what the backup was sent, not the loop's own kwargs:
    on High it re-sent ``low``; on Auto it never retried at all.
    """
    from deeptutor.runtime.agentic import chain_client as chain_module
    from deeptutor.runtime.agentic.client import LLMClientConfig
    from deeptutor.services.llm.config import LLMConfig

    template = LLMClientConfig(
        binding="openai",
        model="gpt-5-mini",
        api_key="sk-primary",
        base_url="https://api.openai.com/v1",
        reasoning_effort=primary_effort,
    )
    backup = failover.Candidate(
        "backup",
        "gpt-5",
        LLMConfig(
            model="gpt-5",
            api_key="sk-backup",
            base_url="https://api.openai.com/v1",
            binding="openai",
            provider_name="openai",
            reasoning_effort="low",
        ),
    )
    primary_client = _FailingClient(LLMRateLimitError("429"))
    backup_client = _EffortWithToolsRejectingClient()
    clients = {"gpt-5-mini": primary_client, "gpt-5": backup_client}
    monkeypatch.setattr(chain_module.failover, "declared_candidates", lambda owner: [backup])
    monkeypatch.setattr(
        chain_module, "build_openai_client", lambda config: clients[str(config.model)]
    )
    if path == "cooldown":
        primary = failover.Candidate("openai", "gpt-5-mini", template)  # type: ignore[arg-type]
        failover.REGISTRY.record_failure("u1", primary, LLMRateLimitError("429"))
    client = chain_module.build_chain_client(template, owner_id="u1")
    assert isinstance(client, ChainClient)

    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _ToolRegistry()
    pipeline._compose_enabled_tools = lambda _context: ["web_search"]  # type: ignore[method-assign]
    pipeline._build_openai_client = lambda: client  # type: ignore[method-assign]
    effort = {"reasoning_effort": primary_effort} if primary_effort else {}
    pipeline._completion_kwargs = (  # type: ignore[method-assign]
        lambda max_tokens=4096: {"max_completion_tokens": max_tokens, **effort}
    )

    import asyncio

    bus = StreamBus()
    events: list[Any] = []

    async def consume():
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(consume())
    await pipeline.run(
        UnifiedContext(session_id="s1", user_message="search", enabled_tools=["web_search"]),
        bus,
    )
    await bus.close()
    await consumer

    assert primary_client.calls == (1 if path == "advance" else 0)
    sent = backup_client.requests
    assert [request.get("reasoning_effort") for request in sent] == ["low", None]
    assert "reasoning_effort" not in sent[1]
    assert client.last_reasoning_effort is None
    assert all(request["model"] == "gpt-5" for request in sent)
    assert sent[1]["tools"] == sent[0]["tools"]
    assert [tool["function"]["name"] for tool in sent[1]["tools"]] == ["web_search"]
    streamed = "".join(str(getattr(event, "content", "") or "") for event in events)
    assert "Answered by the backup." in streamed


@pytest.mark.asyncio
async def test_only_available_backup_keeps_route_and_strips_foreign_state(monkeypatch):
    from deeptutor.runtime.agentic import chain_client
    from deeptutor.runtime.agentic.client import LLMClientConfig

    template = LLMClientConfig(binding="openai", model="primary", api_key="x", base_url="http://a")
    primary = failover.Candidate("a", "primary", template)
    backup = failover.Candidate(
        "b", "standby", SimpleNamespace(model="standby", context_window=8192)
    )
    monkeypatch.setattr(
        failover.REGISTRY, "is_available", lambda owner, candidate: candidate is backup
    )

    async def create(**kwargs):
        return kwargs

    monkeypatch.setattr(
        chain_client,
        "build_openai_client",
        lambda config: SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        ),
    )
    client = chain_client.build_chain_client(
        template, owner_id="test", candidates=[primary, backup]
    )
    assert client.current.config.context_window == 8192
    response = await client.chat.completions.create(
        model="primary",
        messages=[
            {
                "role": "assistant",
                "content": "public",
                "reasoning_content": "private",
                "_provider_response_state": {"secret": True},
            }
        ],
    )
    assert response["model"] == "standby"
    assert response["messages"] == [{"role": "assistant", "content": "public"}]


@pytest.mark.asyncio
async def test_chat_does_not_switch_away_from_a_paused_operation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.llm.config import LLMConfig
    from deeptutor.services.llm.exceptions import LLMOperationPaused

    primary = failover.Candidate(
        "p0", "m0", LLMConfig(model="m0", api_key="test", provider_name="openai")
    )
    backup = failover.Candidate(
        "p1", "m1", LLMConfig(model="m1", api_key="test", provider_name="openai")
    )
    paused = _FailingClient(LLMOperationPaused("pending"))
    working = _StreamingClient()
    client = ChainClient([primary, backup], [paused, working], owner_id="u1")

    with pytest.raises(LLMOperationPaused):
        await _answer(client, monkeypatch, retries=2)
    assert paused.calls == 1 and working.calls == 0
    assert failover.REGISTRY.is_available("u1", primary)


@pytest.mark.asyncio
async def test_long_chain_does_not_evict_a_healthy_primary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Building unused backups must not close the primary before its first call."""
    import asyncio

    from deeptutor.runtime.agentic import client as pool
    from deeptutor.runtime.agentic.chain_client import build_chain_client
    from deeptutor.services.llm.config import LLMConfig

    built: list[str] = []
    closed: set[str] = set()

    def build(config, **_kwargs):
        model = config.model
        built.append(model)

        async def create(**kwargs):
            assert model not in closed
            return model

        async def close():
            closed.add(model)

        return SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
            close=close,
        )

    monkeypatch.setattr(pool, "_build_openai_client", build)
    template = pool.LLMClientConfig(binding="openai", model="m0", api_key="k", base_url="http://x")
    candidates = [
        failover.Candidate(
            f"p{i}",
            f"m{i}",
            LLMConfig(model=f"m{i}", api_key="test", provider_name="openai"),
        )
        for i in range(failover.MAX_CANDIDATES)
    ]
    await pool.close_agentic_client_pool()
    try:
        chain = build_chain_client(template, candidates=candidates, owner_id="u1")
        await asyncio.sleep(0)
        assert await chain.chat.completions.create() == "m0"
        assert built == ["m0"]
    finally:
        await pool.close_agentic_client_pool()
