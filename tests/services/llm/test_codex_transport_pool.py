"""Keep-alive reuse, eviction and failure diagnostics of the Codex HTTP transport."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import asynccontextmanager
import json
import threading
import time
from typing import Any, AsyncIterator

import httpx
from loguru import logger
import pytest
import pytest_asyncio

from deeptutor.services.codex_auth.constants import CODEX_RESPONSES_URL
from deeptutor.services.codex_auth.contracts import CodexToken
from deeptutor.services.config.runtime_settings import RuntimeSettingsService
from deeptutor.services.llm import stream_timeout
from deeptutor.services.llm.exceptions import LLMProviderTransportError
from deeptutor.services.llm.provider_core import openai_codex_provider as module
from deeptutor.services.llm.provider_core.openai_codex_provider import OpenAICodexProvider

pytestmark = pytest.mark.asyncio

TERMINAL = 'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
CONNECT_ERROR = httpx.ConnectError("the network changed under the pool")
READ_TIMEOUT = httpx.ReadTimeout("no bytes for 90 seconds")


class _FakeCodexService:
    def __init__(self) -> None:
        self.token = CodexToken(
            access_token="secret-access-token",
            account_id="secret-account",
            expires_at=2_000_000_000,
            generation=1,
        )

    async def get_token(self) -> CodexToken:
        return self.token

    async def recover_after_unauthorized(self, generation: int) -> None:
        del generation

    def validate_runtime_profile(self, token: CodexToken, model: str, effort: str | None) -> None:
        del token, model, effort

    @asynccontextmanager
    async def inference_guard(self) -> AsyncIterator[None]:
        yield


class _Stream(httpx.AsyncByteStream):
    """Yields *chunks*; a stalled stream first waits for *release*."""

    def __init__(self, chunks: list[bytes], error: Exception | None = None, release=None) -> None:
        self.chunks = chunks
        self.error = error
        self.release = release

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if self.release is not None:
            await self.release.wait()
        for chunk in self.chunks:
            yield chunk
        if self.error is not None:
            raise self.error


class _Mount(httpx.MockTransport):
    """The transport of one pooled client; it remembers serving a request."""

    def __init__(self, upstream: _Upstream) -> None:
        super().__init__(self._handle)
        self.upstream = upstream

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.upstream.mounts.append(self)
        self.upstream.requests.append(request)
        return self.upstream.respond(request)


class _Upstream:
    """A Codex endpoint that remembers which client served each request."""

    def __init__(self) -> None:
        self.clients: list[httpx.AsyncClient] = []
        self.mounts: list[_Mount] = []
        self.requests: list[httpx.Request] = []
        self.respond = self.ok

    @staticmethod
    def ok(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, content=TERMINAL.encode())

    @staticmethod
    def failing(error: Exception) -> Any:
        def respond(request: httpx.Request) -> httpx.Response:
            del request
            raise error

        return respond

    def install(self, monkeypatch: pytest.MonkeyPatch) -> _Upstream:
        real_client = httpx.AsyncClient
        upstream = self

        def build(**kwargs: Any) -> httpx.AsyncClient:
            client = real_client(transport=_Mount(upstream), **kwargs)
            upstream.clients.append(client)
            return client

        monkeypatch.setattr(module.httpx, "AsyncClient", build)
        return self

    @property
    def closed(self) -> list[bool]:
        return [client.is_closed for client in self.clients]


@pytest_asyncio.fixture(autouse=True)
async def _no_pooled_clients() -> AsyncIterator[None]:
    await module.close_codex_transports()
    yield
    await module.close_codex_transports()
    assert module.pooled_codex_transports() == 0


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch) -> _Upstream:
    monkeypatch.setattr(module, "get_codex_oauth_service", _FakeCodexService)
    return _Upstream().install(monkeypatch)


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path) -> RuntimeSettingsService:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(stream_timeout, "get_runtime_settings_service", lambda: service)
    return service


@pytest.fixture
def warnings(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Warning lines, with the machine's own proxy settings kept out of them."""
    monkeypatch.setattr(module, "getproxies", lambda: {})
    lines: list[str] = []
    sink = logger.add(lines.append, level="WARNING", format="{message}")
    yield lines
    logger.remove(sink)


def sse(*events: dict[str, Any]) -> bytes:
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()


def fields(line: str) -> dict[str, str]:
    prefix = "Codex transport request failed: "
    assert line.startswith(prefix)
    return dict(part.split("=", 1) for part in line[len(prefix) :].split())


async def send(**kwargs: Any) -> Any:
    """One request straight to the transport, which lets the httpx error through."""
    return await module._request_codex(CODEX_RESPONSES_URL, {}, {"model": "gpt-5.6-sol"}, **kwargs)


async def ask(content: str, **kwargs: Any) -> Any:
    return await OpenAICodexProvider().chat([{"role": "user", "content": content}], **kwargs)


async def test_requests_on_one_loop_share_one_client(upstream: _Upstream) -> None:
    first, second = OpenAICodexProvider(), OpenAICodexProvider()
    await first.chat([{"role": "user", "content": "one"}])
    await second.chat_stream([{"role": "user", "content": "two"}])
    await send(verify=True)

    assert len(upstream.clients) == 1
    assert len({id(mount) for mount in upstream.mounts}) == 1
    assert upstream.closed == [False]

    await first.aclose()
    assert upstream.closed == [True]
    # A later request reconnects rather than inheriting the closed client.
    await second.chat([{"role": "user", "content": "three"}])
    assert len(upstream.clients) == 2
    assert upstream.mounts[-1] is not upstream.mounts[0]


@pytest.mark.parametrize(
    "error",
    [
        httpx.RemoteProtocolError("the server closed a kept-alive connection"),
        httpx.ReadError("connection reset"),
        CONNECT_ERROR,
        httpx.ConnectTimeout("timed out connecting"),
        httpx.WriteError("broken pipe"),
    ],
)
async def test_an_unhealthy_connection_replaces_the_client(
    upstream: _Upstream, error: Exception
) -> None:
    upstream.respond = upstream.failing(error)
    with pytest.raises(type(error)):
        await send(verify=True)
    assert upstream.closed == [True]

    upstream.respond = upstream.ok
    await send(verify=True)
    assert len(upstream.clients) == 2
    assert upstream.mounts[-1] is not upstream.mounts[0]


@pytest.mark.parametrize(
    "error",
    [
        READ_TIMEOUT,
        httpx.WriteTimeout("timed out sending"),
        httpx.PoolTimeout("no free connection"),
        httpx.ProxyError("the proxy refused"),
        httpx.CloseError("already closed"),
    ],
)
async def test_other_transport_errors_keep_the_client(
    upstream: _Upstream, error: Exception
) -> None:
    upstream.respond = upstream.failing(error)
    with pytest.raises(type(error)):
        await send(verify=True)
    assert upstream.closed == [False]
    assert module.pooled_codex_transports() == 1

    upstream.respond = upstream.ok
    await send(verify=True)
    assert len(upstream.clients) == 1
    assert upstream.mounts[0] is upstream.mounts[1]


async def test_a_busy_client_closes_only_after_its_last_request_returns(
    upstream: _Upstream,
) -> None:
    arrived, release = asyncio.Event(), asyncio.Event()

    def respond(request: httpx.Request) -> httpx.Response:
        if "long turn" in request.content.decode():
            arrived.set()
            return httpx.Response(
                200,
                stream=_Stream(
                    [
                        sse({"type": "response.output_text.delta", "delta": "long reply"}),
                        TERMINAL.encode(),
                    ],
                    release=release,
                ),
            )
        raise CONNECT_ERROR

    upstream.respond = respond
    long_turn = asyncio.create_task(ask("a long turn"))
    await arrived.wait()
    with pytest.raises(LLMProviderTransportError):
        await ask("a short turn")

    assert len(upstream.clients) == 1
    assert upstream.closed == [False]
    # Unusable for new requests already, so nothing is pooled while it drains.
    assert module.pooled_codex_transports() == 0

    release.set()
    assert (await long_turn).content == "long reply"
    assert upstream.closed == [True]


async def test_closing_the_provider_cuts_no_stream_short(upstream: _Upstream) -> None:
    arrived, release = asyncio.Event(), asyncio.Event()

    def stalled(request: httpx.Request) -> httpx.Response:
        del request
        arrived.set()
        return httpx.Response(200, stream=_Stream([TERMINAL.encode()], release=release))

    upstream.respond = stalled
    turn = asyncio.create_task(ask("keep going"))
    await arrived.wait()
    # A provider built for a single request has nobody to close it; another
    # one's ``aclose`` still releases the client they share.
    await OpenAICodexProvider().aclose()
    assert upstream.closed == [False]

    release.set()
    assert (await turn).finish_reason == "stop"
    assert upstream.closed == [True]


async def test_the_tls_setting_selects_the_client(upstream: _Upstream) -> None:
    for verify in (True, False, True, False):
        await send(verify=verify)
    assert len(upstream.clients) == 2
    assert upstream.mounts[0] is upstream.mounts[2]
    assert upstream.mounts[1] is upstream.mounts[3]


async def test_each_request_carries_the_timeouts_in_force(
    upstream: _Upstream, settings: RuntimeSettingsService
) -> None:
    settings.save_system(
        {
            "llm_connect_timeout_seconds": 10,
            "llm_write_timeout_seconds": 20,
            "llm_pool_timeout_seconds": 30,
            "llm_stream_idle_timeout_seconds": 300,
        }
    )
    await send(verify=True)
    # Saving replaces the stored page, as the Settings form submits it whole.
    settings.save_system(
        {
            "llm_connect_timeout_seconds": 40,
            "llm_write_timeout_seconds": 50,
            "llm_pool_timeout_seconds": 30,
            "llm_stream_idle_timeout_seconds": 300,
        }
    )
    await send(verify=True)

    assert [request.extensions["timeout"] for request in upstream.requests] == [
        {"connect": 10.0, "read": 300.0, "write": 20.0, "pool": 30.0},
        {"connect": 40.0, "read": 300.0, "write": 50.0, "pool": 30.0},
    ]
    assert len(upstream.clients) == 1  # a saved limit needs no new connection


async def test_a_failure_before_headers_logs_the_settings_and_nothing_private(
    upstream: _Upstream, warnings: list[str]
) -> None:
    upstream.respond = upstream.failing(httpx.ConnectTimeout("proxy.internal:3128 refused"))
    with pytest.raises(LLMProviderTransportError):
        await ask(
            "a private lesson prompt",
            model="gpt-5.6-sol",
            reasoning_effort="high",
            tools=[{"type": "function", "function": {"name": "read_source"}}],
            extra_headers={"x-trace": "private-trace"},
        )

    assert len(warnings) == 1
    line = fields(warnings[0])
    elapsed = float(line.pop("elapsed_s"))
    assert 0 <= elapsed < 60
    assert line == {
        "exc": "ConnectTimeout",
        "phase": "before_headers",
        "started": "false",
        "has_tools": "true",
        "events": "0",
        "bytes": "0",
        "attempt": "1",
        "model": "gpt-5.6-sol",
        "effort": "high",
        "http": "none",
        "connect": "60.0",
        "read": "90.0",
        "write": "60.0",
        "pool": "60.0",
        "proxy": "false",
    }
    for private in (
        "private lesson prompt",
        "read_source",
        "secret-access-token",
        "secret-account",
        "private-trace",
        "proxy.internal",
        "refused",
    ):
        assert private not in warnings[0]


@pytest.mark.parametrize(
    ("event", "error", "phase", "started"),
    [
        (
            {"type": "response.reasoning_summary_text.delta", "delta": "weighing options"},
            READ_TIMEOUT,
            "before_output",
            "false",
        ),
        (
            {"type": "response.output_text.delta", "delta": "a partial answer"},
            httpx.RemoteProtocolError("cut off mid-answer"),
            "mid_stream",
            "true",
        ),
    ],
)
async def test_a_stream_that_breaks_reports_how_far_it_got(
    upstream: _Upstream,
    warnings: list[str],
    event: dict[str, Any],
    error: Exception,
    phase: str,
    started: str,
) -> None:
    stream = sse(event)
    upstream.respond = lambda request: httpx.Response(
        200,
        headers={"x-request-id": "req_123", "cf-ray": "7f3a-AMS"},
        stream=_Stream([stream], error),
    )
    for _ in range(2):
        with pytest.raises(LLMProviderTransportError):
            await ask("continue", model="gpt-5.6-sol")

    for line in warnings:
        # The reply itself — a delta, the error's text — never reaches the log.
        assert event["delta"] not in line
        assert str(error) not in line
    first, second = (fields(line) for line in warnings)
    for line in (first, second):
        assert {key: line[key] for key in ("phase", "started", "events", "bytes", "http")} == {
            "phase": phase,
            "started": started,
            "events": "1",
            "bytes": str(len(stream)),
            "http": "200",
        }
        assert line["request_id"] == "req_123"
        assert line["cf_ray"] == "7f3a-AMS"
    # The second failure is the retry: the second in a row on this loop.
    assert (first["attempt"], second["attempt"]) == ("1", "2")


async def test_a_reply_ends_the_failure_streak(upstream: _Upstream, warnings: list[str]) -> None:
    upstream.respond = upstream.failing(CONNECT_ERROR)
    with pytest.raises(LLMProviderTransportError):
        await ask("one")
    upstream.respond = upstream.ok
    await ask("two")
    upstream.respond = upstream.failing(CONNECT_ERROR)
    with pytest.raises(LLMProviderTransportError):
        await ask("three")

    assert [fields(line)["attempt"] for line in warnings] == ["1", "1"]


@pytest.mark.parametrize("proxy", [{}, {"https": "http://proxy.internal:3128"}])
async def test_the_log_says_whether_a_proxy_is_in_use(
    upstream: _Upstream, monkeypatch: pytest.MonkeyPatch, proxy: dict[str, str]
) -> None:
    monkeypatch.setattr(module, "getproxies", lambda: proxy)
    lines: list[str] = []
    sink = logger.add(lines.append, level="WARNING", format="{message}")
    upstream.respond = upstream.failing(CONNECT_ERROR)
    try:
        with pytest.raises(LLMProviderTransportError):
            await ask("one")
    finally:
        logger.remove(sink)

    # Whether one is in use, never which: the address may carry credentials.
    assert fields(lines[0])["proxy"] == str(bool(proxy)).lower()
    assert "proxy.internal" not in lines[0]


async def test_only_well_formed_correlation_ids_reach_the_log(
    upstream: _Upstream, warnings: list[str]
) -> None:
    upstream.respond = lambda request: httpx.Response(
        200,
        headers={"x-request-id": "Bearer secret-access-token", "cf-ray": "a" * 200},
        stream=_Stream([], READ_TIMEOUT),
    )
    with pytest.raises(LLMProviderTransportError):
        await ask("one")

    line = fields(warnings[0])
    assert line["phase"] == "before_output"
    assert "request_id" not in line
    assert "cf_ray" not in line
    assert "secret-access-token" not in warnings[0]
    assert "a" * 20 not in warnings[0]


async def test_clients_of_finished_loops_are_forgotten(upstream: _Upstream) -> None:
    async def one_request() -> None:
        await send(verify=True)

    # Each ``asyncio.run`` owns a loop, closed once it returns.
    await asyncio.to_thread(asyncio.run, one_request())
    await asyncio.to_thread(asyncio.run, one_request())

    assert len(upstream.clients) == 2
    assert module.pooled_codex_transports() == 0


async def test_closing_releases_the_clients_of_every_loop(upstream: _Upstream) -> None:
    ready, stop = threading.Event(), threading.Event()

    def worker() -> None:
        async def run() -> None:
            await send(verify=True)
            ready.set()
            while not stop.is_set():
                await asyncio.sleep(0.01)

        asyncio.run(run())

    await send(verify=True)
    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert await asyncio.to_thread(ready.wait, 5)
        # Called from this loop; the worker's own loop has to close its client.
        await module.close_codex_transports()
        assert upstream.closed == [True, False]
        deadline = time.monotonic() + 5
        while not upstream.clients[1].is_closed and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert upstream.closed == [True, True]
    finally:
        stop.set()
        thread.join(5)
