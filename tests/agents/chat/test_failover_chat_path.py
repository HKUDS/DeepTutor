"""Chat path fails over to the next candidate (#2693 P1 integration)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.agentic.chain_client import ChainClient
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm import failover
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import (
    LLMAPIError,
    LLMOperationPaused,
    LLMProviderTransportError,
    LLMRateLimitError,
)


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


def _candidate(i: int) -> failover.Candidate:
    model = f"m{i}"
    return failover.Candidate(
        f"p{i}", model, LLMConfig(model=model, api_key="test", provider_name="openai")
    )


async def _run_chain(client: ChainClient) -> list[Any]:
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
    consumer = asyncio.create_task(consume())
    try:
        await pipeline.run(
            UnifiedContext(session_id="s1", user_message="hi", enabled_tools=[]), bus
        )
    finally:
        await bus.close()
        await consumer
    return events


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "errors",
    [
        [LLMRateLimitError("429")],
        [LLMAPIError("gateway", status_code=code) for code in (502, 503, 504)],
        [ConnectionError("disconnected") for _ in range(failover.MAX_CANDIDATES - 1)],
    ],
    ids=["rate-limit", "gateway-errors", "transport-errors"],
)
async def test_chat_reaches_the_healthy_backup_in_the_same_round(errors, monkeypatch) -> None:
    monkeypatch.setattr("deeptutor.agents.loop.agent_loop._PROVIDER_RETRY_DELAYS", (0, 0))
    clients = [_FailingClient(error) for error in errors] + [_StreamingClient()]
    candidates = [_candidate(i) for i in range(len(clients))]
    events = await _run_chain(ChainClient(candidates, clients, owner_id="u1"))

    streamed = "".join(str(event.content or "") for event in events)
    assert "Hello " in streamed and "from the backup." in streamed
    assert all(client.calls == 1 for client in clients)
    assert all(not failover.REGISTRY.is_available("u1", item) for item in candidates[:-1])
    assert sum(e.metadata.get("error_code") == "provider_failover" for e in events) == len(errors)
    # Falling through to empty-answer recovery consumes a round and changes the prompt.
    assert sum(e.metadata.get("call_state") == "complete" for e in events) == 1


@pytest.mark.asyncio
async def test_exhausted_transport_chain_raises_instead_of_completing_an_empty_round(monkeypatch):
    monkeypatch.setattr("deeptutor.agents.loop.agent_loop._PROVIDER_RETRY_DELAYS", (0, 0))
    candidates = [_candidate(i) for i in range(failover.MAX_CANDIDATES)]
    clients = [_FailingClient(ConnectionError("disconnected")) for _ in candidates]
    with pytest.raises(LLMProviderTransportError):
        await _run_chain(ChainClient(candidates, clients, owner_id="u1"))
    assert all(client.calls == 1 for client in clients)
    assert all(not failover.REGISTRY.is_available("u1", item) for item in candidates)


@pytest.mark.asyncio
async def test_chat_does_not_switch_away_from_a_paused_operation() -> None:
    primary, backup = _candidate(0), _candidate(1)
    paused, working = _FailingClient(LLMOperationPaused("pending")), _StreamingClient()
    client = ChainClient([primary, backup], [paused, working], owner_id="u1")

    with pytest.raises(LLMOperationPaused):
        await _run_chain(client)
    assert paused.calls == 1 and working.calls == 0
    assert failover.REGISTRY.is_available("u1", primary)


@pytest.mark.asyncio
async def test_long_chain_does_not_evict_a_healthy_primary(monkeypatch) -> None:
    """Building unused backups must not close the primary before its first call."""
    from deeptutor.runtime.agentic import client as pool
    from deeptutor.runtime.agentic.chain_client import build_chain_client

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
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)), close=close
        )

    monkeypatch.setattr(pool, "_build_openai_client", build)
    template = pool.LLMClientConfig(binding="openai", model="m0", api_key="k", base_url="http://x")
    candidates = [_candidate(i) for i in range(failover.MAX_CANDIDATES)]
    await pool.close_agentic_client_pool()
    try:
        chain = build_chain_client(template, candidates=candidates, owner_id="u1")
        await asyncio.sleep(0)  # give scheduled pool evictions a chance to finish
        assert await chain.chat.completions.create() == "m0"
        assert built == ["m0"]
    finally:
        await pool.close_agentic_client_pool()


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
