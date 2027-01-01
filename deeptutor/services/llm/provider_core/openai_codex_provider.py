"""OpenAI Codex Responses provider backed by DeepTutor's private OAuth service."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import contextlib
import re
import threading
import time
from typing import Any
from urllib.request import getproxies
from weakref import WeakKeyDictionary

import httpx
from loguru import logger

from deeptutor.services.codex_auth import CodexAuthError, get_codex_oauth_service
from deeptutor.services.codex_auth.constants import CODEX_DEFAULT_MODEL_ID, CODEX_RESPONSES_URL
from deeptutor.services.codex_auth.contracts import CodexToken
from deeptutor.services.llm.exceptions import LLMProviderTransportError
from deeptutor.services.llm.openai_http_client import disable_ssl_verify_enabled
from deeptutor.services.llm.provider_core.base import LLMProvider, LLMResponse, ToolCallRequest
from deeptutor.services.llm.provider_core.openai_responses import (
    build_prompt_cache_key,
    consume_sse,
    convert_messages,
    convert_tool_choice,
    convert_tools,
)
from deeptutor.services.llm.request_compat import is_transient_transport_error
from deeptutor.services.llm.stream_timeout import get_http_timeout

DEFAULT_ORIGINATOR = "DeepTutor"


class CodexHTTPError(RuntimeError):
    def __init__(self, status_code: int, safe_message: str) -> None:
        super().__init__(safe_message)
        self.status_code = status_code


# A failure of one of these leaves every connection in the pooled client
# suspect: the server dropped a kept-alive socket mid-response, or the route to
# it changed. The client is dropped at once and the next request reconnects,
# instead of inheriting a connection that already proved unreliable.
_UNHEALTHY_TRANSPORT_ERRORS = (
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.WriteError,
)

# Stream events that carry what the model itself produced: visible text or a
# tool call's arguments. Reasoning summaries are not counted as output.
_OUTPUT_EVENT_TYPES = frozenset(
    {"response.output_text.delta", "response.function_call_arguments.delta"}
)

# Server correlation ids are short opaque tokens; anything else is not logged.
_CORRELATION_ID = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


class _CodexTransport:
    """One keep-alive HTTP client, shared by the Codex requests of an event loop."""

    def __init__(
        self, client: httpx.AsyncClient, verify: bool, loop: asyncio.AbstractEventLoop
    ) -> None:
        self.client = client
        self.verify = verify
        self.loop = loop
        self.in_flight = 0
        # A retired client serves only the requests already using it.
        self.retired = False


class _LoopTransports:
    def __init__(self) -> None:
        self.by_verify: dict[bool, _CodexTransport] = {}
        self.failures = 0  # transport failures in a row, reset by any success


# One client per event loop and TLS setting. A loop owns its sockets, so a
# client never crosses loops: a worker thread running its own loop gets its own.
# Every caller shares them, including providers built for a single request.
_transports: "WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopTransports]" = WeakKeyDictionary()
_transports_lock = threading.Lock()


def _drop_finished_loops() -> None:
    """A finished loop's sockets are gone with it, so its client has nothing to close."""
    for loop in [loop for loop in _transports if loop.is_closed()]:
        del _transports[loop]


async def _acquire_transport(verify: bool) -> _CodexTransport:
    """The running loop's client for ``verify``, built on first use."""
    loop = asyncio.get_running_loop()
    with _transports_lock:
        _drop_finished_loops()
        shared = _transports.get(loop)
        if shared is None:
            shared = _transports[loop] = _LoopTransports()
        transport = shared.by_verify.get(verify)
        if transport is None:
            # Timeouts travel with each request, so a saved limit or a changed
            # setting never needs a new client.
            transport = _CodexTransport(httpx.AsyncClient(verify=verify), verify, loop)
            shared.by_verify[verify] = transport
        transport.in_flight += 1
        return transport


def _retire_transport(transport: _CodexTransport) -> None:
    """Take the client out of its loop's pool; requests already on it finish there."""
    with _transports_lock:
        transport.retired = True
        shared = _transports.get(transport.loop)
        if shared is not None and shared.by_verify.get(transport.verify) is transport:
            del shared.by_verify[transport.verify]


async def _release_transport(transport: _CodexTransport) -> None:
    """Return from a request. A retired client closes once nothing uses it."""
    with _transports_lock:
        transport.in_flight -= 1
        unused = transport.retired and transport.in_flight == 0
    if unused:
        await _close_client(transport.client)


def _count_outcome(loop: asyncio.AbstractEventLoop, *, failed: bool) -> int:
    """Update the loop's failure streak; returns its length including this request."""
    with _transports_lock:
        shared = _transports.get(loop)
        if shared is None:
            return 1
        shared.failures = shared.failures + 1 if failed else 0
        return shared.failures


async def _close_client(client: httpx.AsyncClient) -> None:
    with contextlib.suppress(Exception):
        await client.aclose()


def _close_on(client: httpx.AsyncClient, loop: asyncio.AbstractEventLoop) -> None:
    """Close *client* on *loop*, the loop that owns its sockets."""
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        loop.create_task(_close_client(client))
        return
    with contextlib.suppress(RuntimeError):  # the loop is (or just got) closed
        loop.call_soon_threadsafe(lambda: loop.create_task(_close_client(client)))


async def close_codex_transports() -> None:
    """Retire every pooled client.

    An idle client closes now, on its own loop. A busy one closes when its last
    request returns, so a stream still in progress is never cut off.
    """
    with _transports_lock:
        _drop_finished_loops()
        transports = [
            transport
            for shared in list(_transports.values())
            for transport in shared.by_verify.values()
        ]
        _transports.clear()
        idle = []
        for transport in transports:
            transport.retired = True
            if not transport.in_flight:
                idle.append(transport)
    running = asyncio.get_running_loop()
    own = []
    for transport in idle:
        if transport.loop.is_closed():
            continue  # nothing can be awaited on a finished loop
        if transport.loop is running:
            own.append(transport.client)
        else:
            _close_on(transport.client, transport.loop)
    for client in own:
        await _close_client(client)


def pooled_codex_transports() -> int:
    """How many clients are pooled right now, for diagnostics and regression tests."""
    with _transports_lock:
        _drop_finished_loops()
        return sum(len(shared.by_verify) for shared in _transports.values())


class _TransportTrace:
    """How far one Codex request got, for the log line written when it fails.

    Holds settings, counts and timings only. No prompt, header, cookie or
    response text passes through it, so that line is safe to keep and share.
    """

    def __init__(self, body: dict[str, Any]) -> None:
        self.started = time.perf_counter()
        # A model id is configuration, but it is typed by the operator: keep it
        # to one word so it cannot break the ``key=value`` shape of the line.
        self.model = " ".join(str(body.get("model") or "").split())[:64]
        reasoning = body.get("reasoning")
        self.effort = str(reasoning.get("effort") or "") if isinstance(reasoning, dict) else ""
        self.has_tools = bool(body.get("tools"))
        self.timeout: httpx.Timeout | None = None
        self.status: int | None = None
        self.events = 0
        self.bytes = 0
        self.output_started = False
        self.attempt = 0
        self.request_id = ""
        self.cf_ray = ""
        self._response: httpx.Response | None = None

    def responded(self, response: httpx.Response) -> None:
        """Headers arrived: record the status and the server's correlation ids."""
        self.status = response.status_code
        self._response = response
        # ``x-request-id`` (OpenAI) and ``cf-ray`` (Cloudflare) let an operator
        # match the line to the provider's own logs. They name a request and
        # nothing else.
        self.request_id = response.headers.get("x-request-id", "")
        self.cf_ray = response.headers.get("cf-ray", "")

    def observe(self, event: dict[str, Any]) -> None:
        """Count a stream event and note when the model's own output begins."""
        self.events += 1
        if event.get("type") in _OUTPUT_EVENT_TYPES:
            self.output_started = True

    @property
    def phase(self) -> str:
        """Where the request was when it failed."""
        if self.status is None:
            return "before_headers"
        return "mid_stream" if self.output_started else "before_output"

    def describe(self, exc: Exception) -> str:
        """The failure as ``key=value`` fields, safe for operators to paste in a report."""
        response = self._response
        if response is not None:
            self.bytes = response.num_bytes_downloaded
        fields = [
            f"exc={type(exc).__name__}",
            f"phase={self.phase}",
            f"elapsed_s={time.perf_counter() - self.started:.1f}",
            f"started={str(self.output_started).lower()}",
            f"has_tools={str(self.has_tools).lower()}",
            f"events={self.events}",
            f"bytes={self.bytes}",
            f"attempt={self.attempt}",
            f"model={self.model}",
            f"effort={self.effort or 'none'}",
            f"http={self.status if self.status is not None else 'none'}",
        ]
        if self.timeout is not None:
            fields += [
                f"connect={self.timeout.connect}",
                f"read={self.timeout.read}",
                f"write={self.timeout.write}",
                f"pool={self.timeout.pool}",
            ]
        try:
            fields.append(f"proxy={str(bool(getproxies())).lower()}")
        except Exception:
            fields.append("proxy=unknown")
        for name, header in (("request_id", self.request_id), ("cf_ray", self.cf_ray)):
            if _CORRELATION_ID.match(header):
                fields.append(f"{name}={header}")
        return " ".join(fields)


class OpenAICodexProvider(LLMProvider):
    """Use OpenAI Codex OAuth tokens to call the Responses API."""

    def __init__(
        self,
        default_model: str = CODEX_DEFAULT_MODEL_ID,
        extra_headers: dict[str, str] | None = None,
    ):
        super().__init__(api_key=None, api_base=None)
        self.default_model = default_model
        self.extra_headers = dict(extra_headers or {})

    async def _load_token(self) -> CodexToken:
        return await get_codex_oauth_service().get_token()

    async def _call_codex(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        model: str | None,
        reasoning_effort: str | None,
        tool_choice: str | dict[str, Any] | None,
        on_content_delta: Callable[[str], Awaitable[None]] | None = None,
        session_id: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> LLMResponse:
        model_name = model or self.default_model
        model_slug = _strip_model_prefix(model_name)
        system_prompt, input_items = convert_messages(messages)

        prompt_cache_key = _prompt_cache_key(messages, session_id)
        body: dict[str, Any] = {
            "model": model_slug,
            "store": False,
            "stream": True,
            "instructions": system_prompt,
            "input": input_items,
            "text": {"verbosity": "medium"},
            "include": ["reasoning.encrypted_content"],
            "prompt_cache_key": prompt_cache_key,
            "tool_choice": convert_tool_choice(tool_choice) or "auto",
            "parallel_tool_calls": True,
        }
        if reasoning_effort:
            body["reasoning"] = {"effort": reasoning_effort}
        if tools:
            body["tools"] = convert_tools(tools)
            # Preserve optional parameters instead of letting Responses normalize
            # every field into a required strict-schema argument.
            for tool in body["tools"]:
                if tool.get("type") == "function":
                    tool.setdefault("strict", False)

        service = get_codex_oauth_service()
        async with service.inference_guard():
            try:
                token = await self._load_token()
                service.validate_runtime_profile(token, model_slug, reasoning_effort)
                resolved_effort = _runtime_reasoning_effort(model_slug, reasoning_effort)
                if resolved_effort:
                    body["reasoning"] = {"effort": resolved_effort}
                headers = _build_headers(
                    token.account_id,
                    token.access_token,
                    session_id=prompt_cache_key,
                    extra_headers={**self.extra_headers, **(extra_headers or {})},
                )
                usage: dict[str, int] = {}
                trace = _TransportTrace(body)

                def _collect_provider_event(kind: str, payload: dict[str, Any]) -> None:
                    if kind == "usage" and payload:
                        usage.update(payload)

                try:
                    content, tool_calls, finish_reason = await _request_codex(
                        CODEX_RESPONSES_URL,
                        headers,
                        body,
                        verify=not disable_ssl_verify_enabled(),
                        on_content_delta=on_content_delta,
                        on_provider_event=_collect_provider_event,
                        trace=trace,
                    )
                except CodexHTTPError as exc:
                    if exc.status_code == 401:
                        try:
                            await service.recover_after_unauthorized(token.generation)
                        except CodexAuthError as refresh_error:
                            # Only promise a retry when the session really was
                            # renewed; a dead refresh token needs a new sign-in.
                            logger.warning("Codex token renewal after HTTP 401 failed")
                            if refresh_error.code in {
                                "authentication_required",
                                "token_refresh_rejected",
                            }:
                                raise CodexHTTPError(
                                    exc.status_code,
                                    "Codex login expired and could not be renewed. Sign in again.",
                                ) from None
                            raise
                    raise
                return LLMResponse(
                    content=content,
                    tool_calls=tool_calls,
                    finish_reason=finish_reason,
                    usage=usage,
                )
            except CodexHTTPError as exc:
                return LLMResponse(
                    content=f"Error calling Codex: {exc}",
                    finish_reason="error",
                    provider_specific_fields={"status_code": exc.status_code},
                )
            except CodexAuthError as exc:
                return LLMResponse(
                    content=f"Error calling Codex: {exc.public_message}",
                    finish_reason="error",
                )
            except Exception as exc:
                if is_transient_transport_error(exc):
                    # Preserve a structured retry signal without exposing the
                    # URL, response body, or token-bearing request.
                    logger.warning("Codex transport request failed: {}", trace.describe(exc))
                    raise LLMProviderTransportError("Codex transport request failed.") from exc
                # The user-facing text stays generic so upstream payloads never
                # leak, but an operator still needs the real cause in the log.
                logger.exception("Codex request failed")
                return LLMResponse(
                    content="Error calling Codex: Codex request failed. Please try again.",
                    finish_reason="error",
                )

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        del max_tokens, temperature
        session_id = _pop_session_id(kwargs)
        return await self._call_codex(
            messages,
            tools,
            model,
            reasoning_effort,
            tool_choice,
            session_id=session_id,
            extra_headers=kwargs.pop("extra_headers", None),
        )

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        on_content_delta: Callable[[str], Awaitable[None]] | None = None,
        on_reasoning_delta: Callable[[str], Awaitable[None]] | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        del max_tokens, temperature, on_reasoning_delta
        session_id = _pop_session_id(kwargs)
        return await self._call_codex(
            messages,
            tools,
            model,
            reasoning_effort,
            tool_choice,
            on_content_delta,
            session_id=session_id,
            extra_headers=kwargs.pop("extra_headers", None),
        )

    async def aclose(self) -> None:
        # The HTTP client is pooled per event loop rather than owned by this
        # instance, so closing retires it for every caller at once.
        await super().aclose()
        await close_codex_transports()

    def get_default_model(self) -> str:
        return self.default_model


def _normalize_reasoning_effort(requested: str | None, supported_levels: object) -> str | None:
    """Honor low-reasoning callers without sending an unsupported off switch."""
    if requested not in {"none", "minimal"} or not isinstance(supported_levels, (list, tuple)):
        return requested
    if requested in supported_levels:
        return requested
    for effort in ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"):
        if effort in supported_levels:
            return effort
    return requested


def _runtime_reasoning_effort(model_slug: str, requested: str | None) -> str | None:
    # Book blocks request "none" to favor visible output. Codex model support
    # varies; use the owner's advertised capabilities after account validation.
    if requested not in {"none", "minimal"}:
        return requested
    from deeptutor.multi_user.personal_models import owner_catalog_service

    catalog = owner_catalog_service().load()
    for profile in catalog.get("services", {}).get("llm", {}).get("profiles", []):
        if profile.get("managed_by") != "openai_codex_oauth":
            continue
        for model in profile.get("models", []):
            if model.get("model") == model_slug:
                return _normalize_reasoning_effort(
                    requested, model.get("codex_supported_reasoning_levels")
                )
    return requested


def _strip_model_prefix(model: str) -> str:
    if model.startswith("openai-codex/") or model.startswith("openai_codex/"):
        return model.split("/", 1)[1]
    return model


def _build_headers(
    account_id: str,
    token: str,
    session_id: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, str]:
    if not token:
        raise RuntimeError(
            "OpenAI Codex is not logged in. Run `deeptutor provider login openai-codex`."
        )
    headers = {
        "Authorization": f"Bearer {token}",
        "OpenAI-Beta": "responses=experimental",
        "originator": DEFAULT_ORIGINATOR,
        "User-Agent": "DeepTutor (python)",
        "accept": "text/event-stream",
        "content-type": "application/json",
    }
    if account_id:
        headers["chatgpt-account-id"] = str(account_id)
    if session_id:
        headers["session-id"] = session_id
    # OAuth identity and the request's transport/session contract belong to
    # this adapter. Other profile/call headers follow HTTP's case-insensitive
    # override rules, matching the SDK-backed providers.
    managed = {
        "authorization",
        "chatgpt-account-id",
        "cookie",
        "cookie2",
        "host",
        "content-length",
        "connection",
        "transfer-encoding",
        "accept",
        "content-type",
        "session-id",
    }
    for name, value in (extra_headers or {}).items():
        if name.lower() in managed:
            continue
        for existing in list(headers):
            if existing.lower() == name.lower():
                del headers[existing]
        headers[name] = value
    return headers


async def _request_codex(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    verify: bool,
    on_content_delta: Callable[[str], Awaitable[None]] | None = None,
    on_provider_event: Callable[[str, dict[str, Any]], None] | None = None,
    trace: _TransportTrace | None = None,
) -> tuple[str, list[ToolCallRequest], str]:
    trace = trace if trace is not None else _TransportTrace(body)
    # Read per request, so a saved limit applies to the next call.
    trace.timeout = get_http_timeout()
    transport = await _acquire_transport(verify)
    completed = False
    try:
        async with transport.client.stream(
            "POST", url, headers=headers, json=body, timeout=trace.timeout
        ) as response:
            trace.responded(response)
            if response.status_code != 200:
                raw = await response.aread()
                # Kept out of the reply the learner sees, but an operator cannot
                # diagnose an upstream rejection without the body.
                logger.debug(
                    "Codex API returned HTTP {}: {}",
                    response.status_code,
                    raw.decode("utf-8", "ignore")[:500],
                )
                raise CodexHTTPError(
                    response.status_code,
                    _friendly_error(response.status_code),
                )
            result = await consume_sse(
                response, on_content_delta, on_provider_event, on_event=trace.observe
            )
            completed = True
            return result
    except httpx.TransportError as exc:
        trace.attempt = _count_outcome(transport.loop, failed=True)
        if isinstance(exc, _UNHEALTHY_TRANSPORT_ERRORS):
            _retire_transport(transport)
        raise
    finally:
        if completed:
            _count_outcome(transport.loop, failed=False)
        await _release_transport(transport)


def _pop_session_id(kwargs: dict[str, Any]) -> str | None:
    return str(kwargs.pop("deeptutor_session_id", "") or "").strip() or None


_prompt_cache_key = build_prompt_cache_key


def _friendly_error(status_code: int) -> str:
    if status_code == 401:
        return "Codex login expired. The session was refreshed; retry this request."
    if status_code == 403:
        return "This Codex account is not allowed to make the requested call."
    if status_code == 429:
        return "Codex usage quota exceeded or rate limit triggered. Please try again later."
    return f"Codex returned HTTP {status_code}."
