"""Yir video-generation provider tests."""

from __future__ import annotations

import json

import httpx
import pytest

from deeptutor.services.config.provider_runtime import VIDEOGEN_PROVIDERS
from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.videogen.adapters import get_videogen_adapter
from deeptutor.services.videogen.adapters.yir import YirVideogenAdapter
from deeptutor.services.videogen.config import VideogenConfig


def transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )


def test_yir_videogen_spec() -> None:
    spec = VIDEOGEN_PROVIDERS["yir"]

    assert spec.default_api_base == "https://gateway.yir.ai/v1"
    assert spec.default_model == "bytedance/seedance-2.0-mini"
    assert isinstance(get_videogen_adapter(spec.adapter), YirVideogenAdapter)


def _mock_video_job(monkeypatch, download: httpx.Response) -> VideogenConfig:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "gateway.yir.ai":
            assert request.headers["authorization"] == "Bearer test-key"
            assert request.headers["user-agent"].startswith("DeepTutor/")
        else:
            assert "authorization" not in request.headers
        if request.url.path == "/v1/videos/generations":
            assert request.headers["idempotency-key"]
            assert json.loads(request.content) == {
                "model": "bytedance/seedance-2.0-mini",
                "input": {"type": "text", "prompt": "A cat"},
                "parameters": {"duration": 5, "aspect_ratio": "16:9", "resolution": "480p"},
            }
            return httpx.Response(202, json={"id": "job_v1", "status": "queued"})
        if request.url.path == "/v1/jobs/job_v1":
            assert "idempotency-key" not in request.headers
            files = [{"url": "https://cdn/v.mp4"}]
            return httpx.Response(200, json={"status": "succeeded", "result": {"files": files}})
        if request.url.host == "cdn":
            return download
        raise AssertionError(f"unexpected request: {request.url}")

    transport(monkeypatch, handle)
    return VideogenConfig(
        model="bytedance/seedance-2.0-mini",
        adapter="yir",
        api_key="test-key",
        base_url="https://gateway.yir.ai/v1",
        aspect_ratio="16:9",
        duration="5",
        resolution="480p",
        poll_interval=0,
    )


@pytest.mark.asyncio
async def test_yir_videogen_submit_poll_download(monkeypatch) -> None:
    download = httpx.Response(200, content=b"MP4", headers={"content-type": "video/mp4"})
    config = _mock_video_job(monkeypatch, download)
    assert await YirVideogenAdapter().generate("A cat", config) == (b"MP4", "video/mp4")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "headers", "body"),
    [
        (200, {"content-type": "text/html"}, b"<html>expired</html>"),
        (302, {"content-type": "video/mp4", "location": "https://cdn/next"}, b"redirect"),
        (200, {}, b"missing type"),
        (200, {"content-type": "video/mp4"}, b"\xef\xbb\xbf  <!doctype html>"),
        (200, {"content-type": "application/json"}, b"{}"),
        (206, {"content-type": "video/mp4"}, b"partial"),
    ],
)
async def test_yir_videogen_rejects_invalid_download(monkeypatch, status, headers, body) -> None:
    config = _mock_video_job(monkeypatch, httpx.Response(status, headers=headers, content=body))
    with pytest.raises(GenerationProviderError, match="Yir video download"):
        await YirVideogenAdapter().generate("A cat", config)


@pytest.mark.parametrize(
    ("job", "expected"),
    [
        ({"status": "running"}, ("running", "", "")),
        (
            {"status": "succeeded", "result": {"files": True}},
            ("failed", "", "the job succeeded but returned no files"),
        ),
        (
            {"status": "failed", "error": {"code": "YIR_JOB_TIMEOUT", "message": "timed out"}},
            ("failed", "", "YIR_JOB_TIMEOUT: timed out"),
        ),
        (
            {"status": "succeeded", "result": {"availability": "expired"}},
            ("failed", "", "the job succeeded but returned no files"),
        ),
    ],
)
def test_yir_videogen_extract_status(job, expected) -> None:
    assert YirVideogenAdapter._extract_status(httpx.Response(200, json=job)) == expected


@pytest.mark.parametrize(
    "extract", [YirVideogenAdapter._extract_task_id, YirVideogenAdapter._extract_status]
)
def test_yir_videogen_invalid_json_is_a_provider_error(extract) -> None:
    with pytest.raises(GenerationProviderError):
        extract(httpx.Response(200, content=b"{"))


@pytest.mark.parametrize(
    "base_url", ["https://gateway.yir.ai/v1", "https://gateway.yir.ai/v1/videos/generations/"]
)
def test_yir_videogen_polls_jobs_at_api_root(base_url) -> None:
    config = VideogenConfig(model="m", base_url=base_url)
    assert YirVideogenAdapter._status_url(config, "j1") == "https://gateway.yir.ai/v1/jobs/j1"
