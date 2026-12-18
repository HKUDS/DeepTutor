"""Yir image-generation provider tests."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from deeptutor.services.config.provider_runtime import (
    IMAGEGEN_PROVIDERS,
    resolve_imagegen_runtime_config,
)
from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.imagegen.adapters import get_imagegen_adapter
from deeptutor.services.imagegen.adapters.yir import YirImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig


def transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )


def test_yir_imagegen_spec_and_runtime_resolution() -> None:
    spec = IMAGEGEN_PROVIDERS["yir"]
    assert spec.default_api_base == "https://gateway.yir.ai/v1"
    assert spec.default_model == "google/nano-banana-2"
    assert isinstance(get_imagegen_adapter(spec.adapter), YirImagegenAdapter)

    profile = {"id": "p", "binding": "yir", "api_key": "yir-key"}
    profile["models"] = [{"id": "m", "model": "google/nano-banana-2"}]
    service = {"active_profile_id": "p", "active_model_id": "m", "profiles": [profile]}
    resolved = resolve_imagegen_runtime_config(
        catalog={"version": 1, "services": {"imagegen": service}}
    )

    assert (resolved.provider_name, resolved.adapter) == ("yir", "yir")
    assert resolved.base_url == "https://gateway.yir.ai/v1"


@pytest.mark.asyncio
async def test_yir_imagegen_submit_poll_download(monkeypatch) -> None:
    keys: list[str] = []
    polls = {"count": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "gateway.yir.ai":
            assert request.headers["authorization"] == "Bearer test-key"
            assert request.headers["user-agent"].startswith("DeepTutor/")
        else:
            assert "authorization" not in request.headers
        if request.url.path == "/v1/images/generations":
            keys.append(request.headers["idempotency-key"])
            assert json.loads(request.content) == {
                "model": "google/nano-banana-2",
                "input": {"type": "text", "prompt": "a red apple"},
                "parameters": {"aspect_ratio": "16:9"},
            }
            return httpx.Response(202, json={"id": f"job{len(keys)}", "status": "queued"})
        if request.url.path.startswith("/v1/jobs/job"):
            polls["count"] += 1
            if polls["count"] == 1:
                return httpx.Response(200, json={"status": "running"})
            files = [{"url": "https://cdn/img.png", "media_type": "image/png"}]
            return httpx.Response(200, json={"status": "succeeded", "result": {"files": files}})
        if request.url.host == "cdn":
            return httpx.Response(200, content=b"PNG", headers={"content-type": "image/png"})
        raise AssertionError(f"unexpected request: {request.url}")

    transport(monkeypatch, handle)
    config = ImagegenConfig(
        model="google/nano-banana-2",
        adapter="yir",
        api_key="test-key",
        base_url="https://gateway.yir.ai/v1/images/generations",
        size="1792x1024",
        quality="hd",
        poll_interval=0,
    )

    images = await YirImagegenAdapter().generate("a red apple", config, n=2)

    assert images == [(b"PNG", "image/png")] * 2
    assert len(set(keys)) == 2  # one Idempotency-Key per job


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "missing"])
async def test_yir_imagegen_keeps_other_images_when_one_job_fails(
    monkeypatch, failure, caplog
) -> None:
    keys = []

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            keys.append(request.headers["idempotency-key"])
            return httpx.Response(
                202, json={"id": str(len(keys)), "status": "queued", "error": None}
            )
        if request.url.path == "/v1/jobs/1":
            if failure == "timeout":
                raise httpx.ReadTimeout("poll timed out")
            return httpx.Response(404, json={"error": {"code": "YIR_JOB_NOT_FOUND"}})
        if request.url.path == "/v1/jobs/2":
            await asyncio.sleep(0)  # finish after the other job has failed
            files = [{"url": "https://cdn/img.jpg", "media_type": "image/jpeg"}]
            return httpx.Response(
                200, json={"status": "succeeded", "error": None, "result": {"files": files}}
            )
        assert request.url.host == "cdn" and "authorization" not in request.headers
        return httpx.Response(200, content=b"JPEG", headers={"content-type": "image/jpeg"})

    transport(monkeypatch, handle)
    config = ImagegenConfig(model="m", adapter="yir", api_key="k", base_url="https://x/v1")
    images = await YirImagegenAdapter().generate("a paper boat", config, n=2)

    assert images == [(b"JPEG", "image/jpeg")]
    assert len(keys) == len(set(keys)) == 2
    assert "Check the Yir console" in caplog.text


@pytest.mark.asyncio
async def test_yir_imagegen_reports_failure_when_all_jobs_time_out(monkeypatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("submission timed out")

    transport(monkeypatch, handle)
    config = ImagegenConfig(model="m", adapter="yir", api_key="k", base_url="https://x/v1")
    with pytest.raises(GenerationProviderError, match="Yir image request timed out"):
        await YirImagegenAdapter().generate("a paper boat", config, n=2)


@pytest.mark.asyncio
async def test_yir_imagegen_cancels_pending_requests_with_caller(monkeypatch) -> None:
    started = asyncio.Event()
    pending = set()

    async def handle(request: httpx.Request) -> httpx.Response:
        pending.add(request)
        if len(pending) == 2:
            started.set()
        try:
            await asyncio.Event().wait()
        finally:
            pending.remove(request)
        raise AssertionError("unexpected completion")

    transport(monkeypatch, handle)
    config = ImagegenConfig(model="m", adapter="yir", api_key="k", base_url="https://x/v1")
    task = asyncio.create_task(YirImagegenAdapter().generate("a paper boat", config, n=2))
    await asyncio.wait_for(started.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not pending


@pytest.mark.parametrize(
    ("size", "parameters"),
    [
        ("", {}),
        ("1024x1024", {"aspect_ratio": "1:1"}),
        ("1024*1536", {"aspect_ratio": "2:3"}),
        ("2k", {"resolution": "2K"}),
        ("9:16", {"aspect_ratio": "9:16"}),
        ("large", {"size": "large"}),
    ],
)
def test_yir_imagegen_size_parameters(size, parameters) -> None:
    assert YirImagegenAdapter._size_parameters(size) == parameters


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("job", "message"),
    [
        (
            {"status": "failed", "error": {"code": "YIR_CONTENT_REJECTED", "message": "rejected"}},
            "failed: YIR_CONTENT_REJECTED: rejected",
        ),
        ({"status": "succeeded", "result": {"availability": "expired"}}, "returned no files"),
        ({"status": "succeeded", "result": {"files": True}}, "returned no files"),
        ({"status": "succeeded", "result": {"files": [{"url": "https://cdn/img"}]}}, "non-image"),
    ],
)
async def test_yir_imagegen_unusable_jobs(monkeypatch, job, message) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("images/generations"):
            return httpx.Response(202, json={"id": "job", "status": "queued"})
        if request.url.host == "cdn":
            return httpx.Response(200, text="<html>Error page</html>")
        return httpx.Response(200, json=job)

    transport(monkeypatch, handle)
    config = ImagegenConfig(model="m", adapter="yir", api_key="k", base_url="https://x/v1")

    with pytest.raises(GenerationProviderError, match=message):
        await YirImagegenAdapter().generate("p", config)
