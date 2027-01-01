"""Calls that are paid for without being model calls, from the adapter to the Usage page."""

from __future__ import annotations

import asyncio
from contextlib import aclosing, nullcontext
import json
import time
from types import SimpleNamespace as NS
from typing import Any

import httpx
import pytest

from deeptutor.services.llm import metrics, service_usage, usage_ledger
from deeptutor.services.llm.service_usage import ServiceMeasurement, billing_route, reported_tokens
from deeptutor.services.session.usage_statistics import aggregate_service_usage, aggregate_usage

YEAR = time.gmtime().tm_year


def calls(service: str | None = None) -> list[dict[str, Any]]:
    """What the adapters wrote to the account's ledger, oldest first."""
    records = usage_ledger.service_usage_records(0, 9999999999)
    return [record for record in records if service is None or record["service"] == service]


# ---- The meter -----------------------------------------------------------------


def test_a_call_is_written_with_what_it_used_and_nothing_else():
    meter = ServiceMeasurement(
        "embedding", provider="openai", model="text-embedding-3-large", billing="api"
    )
    meter.finish(units={"tokens": 510, "items": 12.0, "images": 0, "text": "private prompt"})

    (record,) = calls()
    assert record["service"] == "embedding"
    assert record["provider"] == "openai"
    assert record["model"] == "text-embedding-3-large"
    assert record["billing"] == "api"
    assert record["status"] == "completed"
    assert record["duration_seconds"] >= 0
    # Only identifiers and numbers are kept; what was not used is left out.
    assert record["units"] == {"tokens": 510, "items": 12}
    assert b"private prompt" not in usage_ledger.ledger_path().read_bytes()
    assert set(record) == {
        "created_at",
        "session_id",
        "turn_id",
        "source",
        "service",
        "call_id",
        "provider",
        "model",
        "billing",
        "status",
        "duration_seconds",
        "units",
    }


def test_finishing_twice_writes_one_call_and_a_failure_keeps_its_status():
    meter = ServiceMeasurement("web_search", provider="perplexity")
    meter.finish()
    meter.finish(status="failed")  # a late second report cannot count the call again
    ServiceMeasurement("web_search", provider="perplexity").finish(status="failed")
    ServiceMeasurement("web_search", provider="perplexity").finish(model="agent-fast")

    assert [(call["status"], call["model"]) for call in calls("web_search")] == [
        ("completed", ""),
        ("failed", ""),
        ("completed", "agent-fast"),  # only the reply says which model answered
    ]


def test_a_service_the_ledger_does_not_know_is_refused():
    with pytest.raises(ValueError, match="Unknown metered service 'carrier_pigeon'"):
        ServiceMeasurement("carrier_pigeon")


def test_a_call_is_attributed_to_the_turn_it_ran_in():
    turn = metrics.TurnUsage(session_id="session", turn_id="turn", source="deep_solve")
    token = metrics.current_usage.set(turn)
    try:
        ServiceMeasurement("embedding", provider="ollama").finish(units={"items": 3})
    finally:
        metrics.current_usage.reset(token)
    ServiceMeasurement("embedding", provider="ollama").finish(units={"items": 3})

    inside, outside = calls()
    assert (inside["session_id"], inside["turn_id"], inside["source"]) == (
        "session",
        "turn",
        "deep_solve",
    )
    assert (outside["session_id"], outside["turn_id"], outside["source"]) == ("", "", "")


def test_model_calls_and_service_calls_keep_to_their_own_tables():
    ServiceMeasurement("imagegen", provider="openai", model="gpt-image-1").finish(
        units={"images": 2}
    )

    assert usage_ledger.usage_records(0, 9999999999) == []  # token accounting is unchanged
    assert len(calls()) == 1


def test_an_unwritable_ledger_does_not_fail_the_call(monkeypatch, caplog):
    def explode(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(usage_ledger, "record_service_call", explode)
    ServiceMeasurement("embedding", provider="openai").finish(units={"tokens": 5})

    assert any("Unable to persist service usage" in line for line in caplog.messages)


@pytest.mark.parametrize(
    ("spec", "base_url", "route"),
    [
        (None, "", ""),
        (None, "http://127.0.0.1:11434/v1", "local"),
        (NS(label="Ollama", is_local=True), "", "local"),
        (NS(label="Custom", is_local=False), "http://127.0.0.1:11434/v1", "local"),
        (NS(label="Rig", is_local=False), "http://rig.local/v1", "local"),
        (NS(label="Copilot", is_oauth=True), "", "subscription"),
        (NS(label="DuckDuckGo", requires_api_key=False), "", "free"),
        (NS(label="Perplexity", requires_api_key=True), "", "api"),
        (NS(label="OpenAI", is_local=False), "https://api.openai.com/v1", "api"),
    ],
)
def test_the_billing_route_is_read_off_the_registry_entry(spec, base_url, route):
    assert billing_route(spec, base_url) == route


def test_an_explicit_route_wins_over_the_registry_entry():
    meter = ServiceMeasurement("tts", billing="subscription", spec=NS(is_local=True))
    assert meter.billing == "subscription"


@pytest.mark.parametrize(
    ("usage", "tokens"),
    [
        ({"prompt_tokens": 5, "total_tokens": 5}, 5),
        ({"total_tokens": 4}, 4),
        ({"input_tokens": 7, "output_tokens": 0, "total_tokens": 7}, 7),
        ({"billed_units": {"input_tokens": {"type": "float", "value": 6.0}}}, 6),
        ({"promptTokenCount": 9, "totalTokenCount": 9}, 9),
        ({"prompt_eval_count": 3, "total_duration": 123456}, 3),
        ({}, 0),
        (None, 0),
    ],
)
def test_tokens_are_taken_from_what_the_api_reported(usage, tokens):
    assert reported_tokens(usage) == tokens


# ---- Reading it back ------------------------------------------------------------


def test_only_the_requested_window_is_read_and_an_old_ledger_reads_as_empty(tmp_path):
    path = tmp_path / "usage.sqlite3"
    # A ledger written before service calls existed holds the model table only.
    usage_ledger.record_call(
        path,
        {
            "call_id": "llm",
            "prompt_tokens": 9,
            "completion_tokens": 1,
            "total_tokens": 10,
            "estimated": False,
        },
        started_at=1,
        turn_id="t",
    )
    assert usage_ledger.service_usage_records(0, 9999999999, path=path) == []

    usage_ledger.record_service_call(
        path, "stt", {"call_id": "stt", "units": {"bytes": 9}}, started_at=10
    )
    usage_ledger.record_service_call(
        path, "stt", {"call_id": "stt", "units": {}}, started_at=10
    )  # the same call, written again
    assert [call["call_id"] for call in usage_ledger.service_usage_records(5, 15, path=path)] == [
        "stt"
    ]
    assert usage_ledger.service_usage_records(11, 999, path=path) == []
    # The model table is untouched by service calls.
    assert len(usage_ledger.usage_records(0, 9999999999, path=path)) == 1


def write(service: str, provider: str, model: str, billing: str, **more: Any) -> None:
    ServiceMeasurement(service, provider=provider, model=model, billing=billing).finish(**more)


def test_totals_are_grouped_by_service_provider_and_model_and_busiest_first():
    write("embedding", "openai", "text-embedding-3-large", "api", units={"tokens": 100, "items": 4})
    write("embedding", "openai", "text-embedding-3-large", "api", units={"tokens": 50, "items": 1})
    write("embedding", "openai", "text-embedding-3-large", "api", status="failed")
    write("embedding", "ollama", "nomic-embed-text", "local", units={"items": 9})
    write("web_search", "duckduckgo", "", "free")
    write("imagegen", "openai", "gpt-image-1", "api", units={"images": 2})

    stats = aggregate_usage([], year=YEAR, timezone="UTC", services=calls())

    assert [(group.service, group.provider) for group in stats.services] == [
        ("embedding", "openai"),
        ("embedding", "ollama"),
        ("imagegen", "openai"),
        ("web_search", "duckduckgo"),
    ]
    openai, ollama, images, search = stats.services
    assert (openai.calls, openai.failed_calls, openai.units) == (3, 1, {"tokens": 150, "items": 5})
    assert (ollama.billing, ollama.units) == ("local", {"items": 9})
    assert (images.units, images.failed_calls) == ({"images": 2}, 0)
    assert (search.calls, search.units) == (1, {})
    # A service call is not a conversation, so it adds no turn, session or model call.
    assert (stats.turns, stats.sessions, stats.totals.total_calls) == (0, 0, 0)
    assert stats.measured_services == list(service_usage.SERVICES)


def test_a_page_without_service_calls_still_says_what_is_counted():
    stats = aggregate_usage([], year=YEAR, timezone="UTC")

    assert stats.services == []
    assert stats.measured_services == list(service_usage.SERVICES)


# ---- The adapters ----------------------------------------------------------------


def _adapter_with(reply: Any):
    """An embedding adapter class with a canned reply, or a failure to raise."""

    class _Adapter:
        def __init__(self, config: dict) -> None:
            pass

        async def embed(self, request: Any) -> Any:
            if isinstance(reply, Exception):
                raise reply
            return NS(embeddings=[[0.5] * 8 for _ in request.texts], usage=reply)

    return _Adapter


def _embedding_client(monkeypatch, reply: Any, binding: str = "openai", **config: Any):
    from deeptutor.services.embedding.client import EmbeddingClient
    from deeptutor.services.embedding.config import EmbeddingConfig

    url = config.pop("base_url", "https://api.openai.com/v1/embeddings")
    monkeypatch.setattr(
        "deeptutor.services.embedding.client._resolve_adapter_class",
        lambda _binding: _adapter_with(reply),
    )
    return EmbeddingClient(
        EmbeddingConfig(
            model="text-embedding-3-small",
            api_key="sk-test",
            base_url=url,
            effective_url=url,
            binding=binding,
            provider_name=binding,
            provider_mode="standard",
            dim=8,
            batch_size=2,  # three texts make two requests
            request_timeout=30,
            **config,
        )
    )


@pytest.mark.asyncio
async def test_each_embedding_request_is_counted_with_its_tokens_and_texts(monkeypatch):
    client = _embedding_client(monkeypatch, {"prompt_tokens": 12, "total_tokens": 12})

    vectors = await client.embed(["a", "b", "c"])

    assert len(vectors) == 3
    first, second = calls("embedding")
    assert (first["units"], second["units"]) == (
        {"tokens": 12, "items": 2},
        {"tokens": 12, "items": 1},
    )
    assert (first["provider"], first["model"], first["billing"]) == (
        "openai",
        "text-embedding-3-small",
        "api",
    )


@pytest.mark.asyncio
async def test_an_embedding_provider_that_reports_no_tokens_counts_texts_only(monkeypatch):
    client = _embedding_client(
        monkeypatch,
        {"total_duration": 123456},  # Ollama reports no token count for embeddings
        binding="ollama",
        base_url="http://127.0.0.1:11434/api/embed",
    )

    await client.embed(["a"])

    (record,) = calls("embedding")
    assert (record["provider"], record["billing"], record["units"]) == (
        "ollama",
        "local",
        {"items": 1},
    )


@pytest.mark.asyncio
async def test_a_failed_embedding_request_is_counted_and_still_raises(monkeypatch):
    client = _embedding_client(monkeypatch, RuntimeError("provider down"))

    with pytest.raises(RuntimeError, match="provider down"):
        await client.embed(["a"])

    (record,) = calls("embedding")
    assert (record["status"], record["units"]) == ("failed", {})


def test_each_search_attempt_is_counted_including_the_failed_ones(monkeypatch):
    import deeptutor.services.search as search_service

    reply = NS(
        answer="An answer",
        model="agent-fast",
        citations=[],
        search_results=[],
        metadata={},
        usage={},
    )
    monkeypatch.setattr(
        search_service,
        "get_provider",
        lambda name, **kwargs: NS(
            name=name,
            supports_answer=True,
            search=lambda query, **kw: (
                (_ for _ in ()).throw(RuntimeError("429")) if name == "tavily" else reply
            ),
        ),
    )

    with pytest.raises(RuntimeError, match="429"):  # the search chain moves on to the next one
        search_service._run_provider("tavily", "query", {})
    answered, supports_answer = search_service._run_provider("duckduckgo", "query", {})
    assert answered is reply and supports_answer

    tavily, ddg = calls("web_search")
    assert (tavily["provider"], tavily["status"], tavily["billing"]) == ("tavily", "failed", "api")
    assert (ddg["provider"], ddg["status"], ddg["billing"], ddg["model"]) == (
        "duckduckgo",
        "completed",
        "free",
        "agent-fast",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", [False, True])
async def test_generating_images_is_counted_per_image(monkeypatch, failed: bool):
    from deeptutor.services import imagegen
    from deeptutor.services.config import provider_runtime
    from deeptutor.services.imagegen.config import ImagegenConfig

    class Adapter:
        async def generate(self, prompt, config, *, n=1):
            if failed:
                raise imagegen.GenerationProviderError("quota exceeded")
            return [(b"png", "image/png")] * n

    monkeypatch.setattr(
        provider_runtime,
        "resolve_imagegen_runtime_config",
        lambda catalog=None: ImagegenConfig(
            model="gpt-image-1",
            provider_name="openai",
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
        ),
    )
    monkeypatch.setattr(imagegen, "get_imagegen_adapter", lambda _adapter: Adapter())

    if failed:
        with pytest.raises(imagegen.GenerationProviderError, match="quota exceeded"):
            await imagegen.generate_image("a private prompt", n=2)
        (record,) = calls("imagegen")
        assert (record["status"], record["units"]) == ("failed", {})
    else:
        assert len(await imagegen.generate_image("a private prompt", n=2)) == 2
        (record,) = calls("imagegen")
        assert (record["units"], record["model"], record["billing"]) == (
            {"images": 2},
            "gpt-image-1",
            "api",
        )
    assert b"private prompt" not in usage_ledger.ledger_path().read_bytes()


@pytest.mark.asyncio
async def test_generating_a_video_is_counted(monkeypatch):
    from deeptutor.services import videogen
    from deeptutor.services.config import provider_runtime
    from deeptutor.services.videogen.config import VideogenConfig

    class Adapter:
        async def generate(self, prompt, config, *, progress=None):
            return b"mp4", "video/mp4"

    monkeypatch.setattr(
        provider_runtime,
        "resolve_videogen_runtime_config",
        lambda catalog=None: VideogenConfig(model="seedance-1-0-pro", provider_name="volcengine"),
    )
    monkeypatch.setattr(videogen, "get_videogen_adapter", lambda _adapter: Adapter())

    assert await videogen.generate_video("a bouncing ball") == (b"mp4", "video/mp4")

    (record,) = calls("videogen")
    assert (record["units"], record["provider"], record["model"]) == (
        {"videos": 1},
        "volcengine",
        "seedance-1-0-pro",
    )


class _Speech:
    """A speech adapter that synthesizes, fails or streams two chunks."""

    def __init__(self, failure: Exception | None = None):
        self.failure = failure
        self.closed = False

    async def synthesize(self, text, config):
        if self.failure:
            raise self.failure
        return b"wav", "audio/wav"

    async def stream_pcm(self, text, config):
        try:
            yield b"a"
            yield b"b"
            if self.failure:
                raise self.failure
        finally:
            self.closed = True


def _speech(*, local: bool = False):
    from deeptutor.services.voice.config import TTSConfig

    if local:
        return TTSConfig(model="tts-1", provider_name="vllm", base_url="http://127.0.0.1:8001/v1")
    return TTSConfig(
        model="gpt-4o-mini-tts",
        provider_name="openai",
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        request_timeout=5,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "status", "units"),
    [
        (None, "completed", {"characters": 11}),
        (TimeoutError(), "failed", {}),
        (httpx.ReadTimeout("slow"), "failed", {}),
    ],
)
async def test_each_synthesis_request_is_counted_with_its_characters(failure, status, units):
    from deeptutor.services.voice.base import VoiceProviderTimeout, synthesize_with_timeout

    adapter = _Speech(failure)
    if failure is None:
        audio = await synthesize_with_timeout(adapter, "Hello there", _speech())
        assert audio == (b"wav", "audio/wav")
    else:
        with pytest.raises(VoiceProviderTimeout):  # the adapter's own error contract holds
            await synthesize_with_timeout(adapter, "Hello there", _speech())

    (record,) = calls("tts")
    # A failed request reports nothing, so it is counted without units.
    assert (record["status"], record["units"], record["model"]) == (
        status,
        units,
        "gpt-4o-mini-tts",
    )


@pytest.mark.asyncio
async def test_a_cancelled_synthesis_is_counted_as_failed():
    from deeptutor.services.voice.base import synthesize_with_timeout

    with pytest.raises(asyncio.CancelledError):
        await synthesize_with_timeout(_Speech(asyncio.CancelledError()), "Hello", _speech())

    assert calls("tts")[0]["status"] == "failed"


@pytest.mark.asyncio
async def test_streamed_speech_counts_each_piece_when_its_stream_ends():
    from deeptutor.services.voice.segments import stream_segments

    stream = stream_segments(_Speech(), ["first", "second"], _speech(local=True))
    assert [chunk async for chunk in stream] == [b"a", b"b", b"a", b"b"]

    first, second = calls("tts")
    assert (first["units"], first["status"], second["units"], second["status"]) == (
        {"characters": 5},
        "completed",
        {"characters": 6},
        "completed",
    )
    assert {call["billing"] for call in calls()} == {"local"}


@pytest.mark.asyncio
async def test_a_stream_the_listener_abandons_is_counted_as_interrupted():
    from deeptutor.services.voice.segments import stream_segments

    adapter = _Speech()
    stream = stream_segments(adapter, ["first", "second"], _speech())
    async with aclosing(stream):
        # Both chunks of the first piece, then the listener stops in the second.
        chunks = [await stream.__anext__() for _ in range(3)]
    assert chunks == [b"a", b"b", b"a"]

    first, second = calls("tts")
    assert (first["status"], first["units"], second["status"], second["units"]) == (
        "completed",
        {"characters": 5},
        "interrupted",
        {"characters": 6},
    )
    assert adapter.closed  # the request itself is closed, not only the wrapper


@pytest.mark.asyncio
async def test_a_stream_that_breaks_is_counted_as_failed():
    from deeptutor.services.voice.segments import stream_segments

    stream = stream_segments(_Speech(httpx.ReadError("cut")), ["only"], _speech())
    with pytest.raises(httpx.ReadError, match="cut"):
        assert [chunk async for chunk in stream] == [b"a", b"b"]

    (record,) = calls("tts")
    assert (record["status"], record["units"]) == ("failed", {"characters": 4})


@pytest.mark.asyncio
@pytest.mark.parametrize("cues", [False, True])
async def test_each_transcription_is_counted_with_the_audio_size(monkeypatch, cues: bool):
    from deeptutor.services.config import provider_runtime
    import deeptutor.services.voice as voice
    from deeptutor.services.voice.base import TranscriptCue
    from deeptutor.services.voice.config import STTConfig

    class Listener:
        async def transcribe(self, audio, config, **kwargs):
            return "a transcript"

        async def transcribe_cues(self, audio, config, **kwargs):
            return [TranscriptCue(0.0, 1.0, "a transcript")]

    monkeypatch.setattr(
        provider_runtime,
        "resolve_stt_runtime_config",
        lambda catalog=None: STTConfig(
            model="whisper-1", provider_name="openai", api_key="sk-test"
        ),
    )
    monkeypatch.setattr(voice, "get_stt_adapter", lambda _adapter: Listener())

    if cues:
        assert await voice.transcribe_audio_cues(b"x" * 2048) == [
            TranscriptCue(0.0, 1.0, "a transcript")
        ]
    else:
        assert await voice.transcribe_audio(b"x" * 2048) == "a transcript"

    (record,) = calls("stt")
    assert (record["units"], record["model"], record["billing"]) == (
        {"bytes": 2048},
        "whisper-1",
        "api",
    )


def test_a_moderation_request_is_counted_with_its_texts_and_never_its_key(monkeypatch):
    import deeptutor.services.search.source_filter as source_filter

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *exc: Any) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps({"results": [{"flagged": False}, {"flagged": True}]}).encode()

    monkeypatch.setattr(source_filter.urllib.request, "urlopen", lambda *args, **kwargs: Reply())
    monkeypatch.setattr(
        source_filter.urllib.request, "Request", lambda *args, **kwargs: NS(full_url="https://x")
    )

    flagged = source_filter._request_openai_moderation(["a", "b"], api_key="sk-moderation")

    assert flagged == [False, True]
    (record,) = calls("moderation")
    assert (record["provider"], record["billing"], record["units"]) == (
        "openai",
        "api",
        {"items": 2},
    )
    assert record["model"] == ""  # the request names no model
    assert b"sk-moderation" not in usage_ledger.ledger_path().read_bytes()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "billing", "reply", "status"),
    [
        ("weknora", "free", {"answer": "found", "content": "found", "sources": []}, "completed"),
        ("ima", "api", {"answer": "found", "content": "found", "sources": []}, "completed"),
        ("kiwix", "free", {"content": "", "sources": [], "error_type": "unreachable"}, "failed"),
        # A local pipeline's cost is the model and embedding calls it makes itself.
        ("llamaindex", "", {"answer": "found", "content": "found", "sources": []}, None),
    ],
)
async def test_a_query_to_a_hosted_knowledge_base_is_counted(
    tmp_path, provider, billing, reply, status
):
    from deeptutor.services.rag.service import RAGService

    class Pipeline:
        async def search(self, **query):
            assert query["query"] == "what is photosynthesis"
            return reply

    service = RAGService(kb_base_dir=str(tmp_path), provider=provider)
    service._pipelines[provider] = Pipeline()

    result = await service.search("what is photosynthesis", "biology", rewrite=False)

    assert result["provider"] == provider
    if status is None:
        assert calls("vector_store") == []
    else:
        (record,) = calls("vector_store")
        assert (record["provider"], record["billing"], record["status"]) == (
            provider,
            billing,
            status,
        )


# ---- The Usage API ---------------------------------------------------------------


def test_the_usage_api_lists_the_service_calls_beside_the_tokens(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import settings as settings_router

    async def no_history(start: float, end: float) -> list:
        return []

    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)
    monkeypatch.setattr(
        "deeptutor.services.workspace.get_content_workspace_service",
        lambda: NS(_catalog=lambda: []),
    )
    monkeypatch.setattr(
        "deeptutor.services.workspace.context.workspace_context", lambda _id: nullcontext()
    )
    monkeypatch.setattr(
        "deeptutor.services.session.get_session_store", lambda: NS(usage_records=no_history)
    )
    ServiceMeasurement("embedding", provider="openai", model="text-embedding-3-small").finish(
        units={"tokens": 40, "items": 2}
    )
    ServiceMeasurement("web_search", provider="duckduckgo").finish()
    app = FastAPI()
    app.include_router(settings_router.router, prefix="/api/settings")

    with TestClient(app) as client:
        payload = client.get("/api/settings/usage", params={"year": YEAR, "timezone": "UTC"}).json()

    # The calls belong to the account: no conversation recorded them.
    assert payload["turns"] == 0
    assert [(row["service"], row["calls"]) for row in payload["services"]] == [
        ("embedding", 1),
        ("web_search", 1),
    ]
    assert payload["services"][0]["units"] == {"tokens": 40, "items": 2}
    assert payload["measured_services"] == list(service_usage.SERVICES)


def test_the_connection_tests_are_real_requests_and_are_counted_too(monkeypatch):
    """Settings → Test connection calls the provider for real, so it is counted."""
    from deeptutor.services import videogen
    from deeptutor.services.config import provider_runtime
    from deeptutor.services.search import providers
    from deeptutor.services.settings.provider_probe import test_search_access
    from deeptutor.services.videogen.config import VideogenConfig

    class Adapter:
        async def probe(self, prompt, config):
            return "task-1"

    monkeypatch.setattr(
        provider_runtime,
        "resolve_videogen_runtime_config",
        lambda catalog=None: VideogenConfig(model="seedance-1-0-pro", provider_name="volcengine"),
    )
    monkeypatch.setattr(videogen, "get_videogen_adapter", lambda _adapter: Adapter())
    reply = NS(answer="An answer", model="agent-fast", citations=[], search_results=[], metadata={})
    # The connection test reaches the provider registry itself.
    monkeypatch.setattr(
        providers,
        "get_provider",
        lambda name, **kwargs: NS(
            name=name, supports_answer=True, search=lambda query, **kw: reply
        ),
    )

    assert asyncio.run(videogen.probe_video("")) == "task-1"
    assert test_search_access("perplexity", "", "sk-test") is reply

    video, search = calls()
    # A probe usually starts a render the provider bills, so it is one video call.
    assert (video["service"], video["status"], video["provider"]) == (
        "videogen",
        "completed",
        "volcengine",
    )
    assert (search["service"], search["status"], search["billing"]) == (
        "web_search",
        "completed",
        "api",
    )
