"""loopling video-generation provider tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import json
import time

import httpx
import pytest

from deeptutor.services.config.provider_runtime import VIDEOGEN_PROVIDERS
from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.videogen.adapters import get_videogen_adapter
from deeptutor.services.videogen.adapters.loopling import LooplingVideogenAdapter
from deeptutor.services.videogen.config import VideogenConfig

CLIENT = httpx.AsyncClient
TASK = {"id": "vgen_1", "object": "video.generation", "status": "queued", "ink_reserved": 29}
DONE = {**TASK, "status": "succeeded", "ink_charged": 29, "video": {"url": "https://cdn/v.mp4"}}
ACCEPTED = httpx.Response(202, json=TASK)
DONE_ANSWER = httpx.Response(200, json=DONE)
MP4 = httpx.Response(200, content=b"MP4", headers={"content-type": "video/mp4"})
LOST = httpx.ReadError("connection lost")
GATEWAY = httpx.Response(502, text="<html>Bad Gateway</html>")

Answer = httpx.Response | Exception


def refusal(status: int, message: str = "Not this one.") -> httpx.Response:
    return httpx.Response(status, json={"error": {"type": "t", "code": "c", "message": message}})


def serve(
    monkeypatch: pytest.MonkeyPatch,
    submit: list[Answer] | None = None,
    poll: list[Answer] | None = None,
    download: list[Answer] | None = None,
) -> Callable[[str], list[httpx.Request]]:
    """Answer each kind of request in order, repeating the last answer; return what was asked."""
    answers = {
        "submit": submit or [ACCEPTED],
        "poll": poll or [DONE_ANSWER],
        "download": download or [MP4],
    }
    asked: list[tuple[str, httpx.Request]] = []

    def sent(kind: str) -> list[httpx.Request]:
        return [request for name, request in asked if name == kind]

    def handle(request: httpx.Request) -> httpx.Response:
        kind = "download" if request.url.host == "cdn" else "poll"
        kind = "submit" if request.method == "POST" else kind
        asked.append((kind, request))
        answer = answers[kind][min(len(sent(kind)), len(answers[kind])) - 1]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer.status_code, headers=answer.headers, content=answer.content)

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: CLIENT(transport=httpx.MockTransport(handle), **kw)
    )
    return sent


def generate(**overrides) -> tuple[bytes, str]:
    config = VideogenConfig(
        model="seedance-2.0-mini",
        adapter="loopling",
        api_key="test-key",
        base_url="https://loopling.ai/v1",
        poll_interval=0,
    )
    for name, value in overrides.items():
        setattr(config, name, value)
    return asyncio.run(LooplingVideogenAdapter().generate("A cat", config))


def test_spec() -> None:
    spec = VIDEOGEN_PROVIDERS["loopling"]
    assert spec.default_api_base == "https://loopling.ai/v1"
    assert isinstance(get_videogen_adapter(spec.adapter), LooplingVideogenAdapter)


def test_submit_poll_download(monkeypatch) -> None:
    sent = serve(monkeypatch)
    assert generate(aspect_ratio="16:9", duration="5", resolution="480p") == (b"MP4", "video/mp4")

    (submit,), (poll,), (download,) = sent("submit"), sent("poll"), sent("download")
    assert submit.url == "https://loopling.ai/v1/video/generations"
    assert submit.headers["authorization"] == poll.headers["authorization"] == "Bearer test-key"
    assert submit.headers["idempotency-key"]
    assert json.loads(submit.content) == {
        "model": "seedance-2.0-mini",
        "prompt": "A cat",
        "metadata": {"client": "DeepTutor"},
        "duration": 5,
        "aspect_ratio": "16:9",
        "resolution": "480p",
    }
    assert poll.url == "https://loopling.ai/v1/video/generations/vgen_1"
    assert "authorization" not in download.headers


@pytest.mark.parametrize("unclear", [LOST, GATEWAY, refusal(500), refusal(409)])
def test_unclear_submission_is_repeated_with_the_same_key(monkeypatch, unclear) -> None:
    sent = serve(monkeypatch, submit=[unclear, ACCEPTED])
    assert generate() == (b"MP4", "video/mp4")

    first, second = sent("submit")
    assert first.headers["idempotency-key"] == second.headers["idempotency-key"]
    assert first.content == second.content


@pytest.mark.parametrize("answers", [[LOST], [LOST, refusal(402)]])
def test_submission_that_stays_unclear_warns_about_the_charge(monkeypatch, answers) -> None:
    sent = serve(monkeypatch, submit=answers)
    with pytest.raises(GenerationProviderError, match="may still be made and charged"):
        generate()
    assert len({request.headers["idempotency-key"] for request in sent("submit")}) == 1


@pytest.mark.parametrize("status", [400, 401, 402, 422, 429, 502, 503])
def test_refusal_is_final_and_shown(monkeypatch, status) -> None:
    sent = serve(monkeypatch, submit=[refusal(status, "Add funds. " + "x" * 900)])
    with pytest.raises(GenerationProviderError, match=rf"HTTP {status}\): Add funds\.") as caught:
        generate()
    assert len(sent("submit")) == 1
    assert len(str(caught.value)) < 500


def test_unreachable_api_is_not_called_a_possible_charge(monkeypatch) -> None:
    sent = serve(monkeypatch, submit=[httpx.ConnectError("no route")])
    with pytest.raises(GenerationProviderError, match="Could not reach loopling: no route"):
        generate()
    assert len(sent("submit")) == 1


def test_polling_survives_failures_and_lasts_until_the_deadline(monkeypatch) -> None:
    clock = time.time()
    monkeypatch.setattr(time, "time", lambda: clock)

    async def sleep(_delay: float) -> None:
        nonlocal clock
        clock += 300

    monkeypatch.setattr(asyncio, "sleep", sleep)
    later = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock + 1800))
    running = httpx.Response(200, json={**TASK, "status": "running", "deadline_at": later})

    sent = serve(monkeypatch, poll=[running, LOST, GATEWAY, refusal(429), running, DONE_ANSWER])
    assert generate(poll_timeout=600) == (b"MP4", "video/mp4")
    assert len(sent("submit")) == 1

    serve(monkeypatch, poll=[running])
    with pytest.raises(GenerationProviderError, match=r"has not ended.*usage\?request=vgen_1"):
        generate(poll_timeout=600)


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_failed_generation_shows_its_reason(monkeypatch, status) -> None:
    ended = {**TASK, "status": status, "ink_charged": 0, "error": {"message": "Nothing charged."}}
    serve(monkeypatch, poll=[httpx.Response(200, json=ended)])
    with pytest.raises(GenerationProviderError, match=f"vgen_1 {status}: Nothing charged."):
        generate()


def test_refused_status_check_says_where_the_clip_is(monkeypatch) -> None:
    sent = serve(monkeypatch, poll=[refusal(401, "Key revoked.")])
    with pytest.raises(GenerationProviderError, match=r"Key revoked\..*usage\?request=vgen_1"):
        generate()
    assert len(sent("poll")) == 1


def test_download_is_retried_without_a_second_clip(monkeypatch) -> None:
    expired = httpx.Response(403, text="<Error>secret-signature</Error>")
    sent = serve(monkeypatch, download=[LOST, expired, MP4])
    assert generate() == (b"MP4", "video/mp4")
    assert len(sent("submit")) == 1

    serve(monkeypatch, download=[expired])
    with pytest.raises(GenerationProviderError, match=r"HTTP 403.*usage\?request=vgen_1") as caught:
        generate()
    assert "secret-signature" not in str(caught.value)


def test_key_is_only_sent_to_loopling(monkeypatch) -> None:
    sent = serve(monkeypatch)
    with pytest.raises(GenerationProviderError, match="https://loopling.ai/v1"):
        generate(base_url="https://loopling.ai.example.com/v1")
    assert not sent("submit")
