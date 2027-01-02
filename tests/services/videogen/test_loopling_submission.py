"""One loopling clip is bought once, and an error says where to find it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx
import pytest

from deeptutor.services.generation_http import MAX_GET_ATTEMPTS, GenerationProviderError
from deeptutor.services.videogen.adapters.loopling import LooplingVideogenAdapter
from deeptutor.services.videogen.config import VideogenConfig

USAGE = "https://loopling.ai/developers/usage"
Answer = Callable[[], httpx.Response]


def _answer(code: int, **body: object) -> Answer:
    return lambda: httpx.Response(code, json=body)


def _refused(status: int) -> Answer:
    return _answer(status, error={"type": "a_type", "code": "a_code", "message": "a reason"})


def _broken(error: type[httpx.RequestError]) -> Answer:
    def answer() -> httpx.Response:
        # Some of httpx's errors quote the header that holds the key.
        raise error("Illegal header value b'Bearer key'")

    return answer


def _page(code: int) -> Answer:
    return lambda: httpx.Response(code, text="<html>A proxy</html>")


ACCEPTED = _answer(202, id="vgen_1", status="queued")
LOST = _broken(httpx.ReadError)


def _serve(monkeypatch: pytest.MonkeyPatch, *answers: Answer) -> list[httpx.Request]:
    """Give the answers in turn, and the last one for ever."""
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answers[min(len(seen), len(answers)) - 1]()

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    return seen


def _config(**settings: float) -> VideogenConfig:
    base = {"model": "m", "base_url": "https://loopling.ai/v1", "api_key": "key"}
    return VideogenConfig(**{**base, "poll_interval": 0, **settings})


async def _submit(**settings: float) -> str:
    return await LooplingVideogenAdapter().submit_task("a wave", _config(**settings))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unclear",
    [
        LOST,
        _broken(httpx.ReadTimeout),
        _broken(httpx.RemoteProtocolError),
        _broken(httpx.DecodingError),
        _page(200),
        _page(502),
        _answer(502, message="no upstream"),
        _answer(504, error="upstream timed out"),
        _refused(409),
        _refused(500),
    ],
)
async def test_an_unclear_answer_is_asked_for_again_under_one_key(
    monkeypatch: pytest.MonkeyPatch, unclear: Answer
) -> None:
    seen = _serve(monkeypatch, unclear, ACCEPTED)

    assert await _submit() == "vgen_1"
    assert await _submit(request_timeout=90) == "vgen_1"

    first, repeat, other = seen
    assert first.content == repeat.content
    assert first.headers["authorization"] == repeat.headers["authorization"] == "Bearer key"
    assert first.headers["idempotency-key"] == repeat.headers["idempotency-key"]
    assert first.headers["idempotency-key"] != other.headers["idempotency-key"]
    assert other.extensions["timeout"]["read"] == 90


@pytest.mark.asyncio
@pytest.mark.parametrize("last", [LOST, _refused(402), _broken(httpx.ConnectError)])
async def test_a_clip_nobody_confirmed_may_be_charged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, last: Answer
) -> None:
    """A refused repeat says nothing about the first request."""
    pauses: list[float] = []

    async def pause(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", pause)
    seen = _serve(monkeypatch, LOST, last)
    with pytest.raises(GenerationProviderError) as caught:
        await _submit(poll_interval=3)
    end = f"It may still be made and charged. Ask the user to look at {USAGE} "
    assert end in str(caught.value)
    assert len(seen) == MAX_GET_ATTEMPTS
    assert pauses == [3] * (MAX_GET_ATTEMPTS - 1)
    assert caplog.text.count("asking again") == MAX_GET_ATTEMPTS - 1
    assert "Bearer" not in str(caught.value) + caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "message"),
    [
        *(
            (_refused(status), f"HTTP {status}.*a reason")
            for status in (400, 402, 422, 429, 502, 503)
        ),
        (_broken(httpx.ConnectError), "request error"),
        (_broken(httpx.ConnectTimeout), "timed out"),
        (_broken(httpx.ProxyError), "request error"),
    ],
)
async def test_a_refusal_and_a_request_never_sent_are_final(
    monkeypatch: pytest.MonkeyPatch, answer: Answer, message: str
) -> None:
    seen = _serve(monkeypatch, answer)
    with pytest.raises(GenerationProviderError, match=message) as caught:
        await _submit()
    assert len(seen) == 1
    assert "charged" not in str(caught.value)


@pytest.mark.asyncio
async def test_a_wait_that_ends_first_says_the_clip_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch, ACCEPTED, _answer(200, status="running"))
    with pytest.raises(GenerationProviderError) as caught:
        await LooplingVideogenAdapter().generate(
            "a wave", _config(poll_interval=5, poll_timeout=0.05)
        )
    assert str(caught.value) == (
        "Video task vgen_1 timed out after 0.05s. The clip goes on and may still be charged. "
        'To wait longer, raise "Video wait (seconds)" in Settings > Model configuration. '
        f"Ask the user to look at {USAGE}?request=vgen_1 before generating it again."
    )


@pytest.mark.asyncio
async def test_a_finished_clip_that_cannot_be_fetched_is_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    finished = _answer(200, status="succeeded", video_url="https://cdn.invalid/clip")
    _serve(monkeypatch, ACCEPTED, finished, lambda: httpx.Response(403))
    with pytest.raises(GenerationProviderError) as caught:
        await LooplingVideogenAdapter().generate("a wave", _config())
    assert str(caught.value) == (
        "loopling video download failed with HTTP 403. If the clip is made, it is charged. "
        f"Ask the user to look at {USAGE}?request=vgen_1 before generating it again."
    )
