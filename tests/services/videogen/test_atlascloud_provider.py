"""Atlas Cloud video-generation provider tests."""

from __future__ import annotations

import json

import httpx
import pytest

from deeptutor.services.config.provider_runtime import VIDEOGEN_PROVIDERS
from deeptutor.services.videogen.adapters import get_videogen_adapter
from deeptutor.services.videogen.adapters.atlascloud import AtlasCloudVideogenAdapter
from deeptutor.services.videogen.config import VideogenConfig


def transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )


def test_atlascloud_videogen_spec() -> None:
    spec = VIDEOGEN_PROVIDERS["atlascloud"]

    assert spec.default_api_base == "https://api.atlascloud.ai/api/v1"
    assert spec.adapter == "atlascloud"
    assert spec.default_model == "bytedance/seedance-2.0-fast/text-to-video"
    assert isinstance(get_videogen_adapter("atlascloud"), AtlasCloudVideogenAdapter)


@pytest.mark.asyncio
async def test_atlascloud_videogen_submit_poll_download(monkeypatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/model/generateVideo":
            assert json.loads(request.content) == {
                "model": "bytedance/seedance-2.0-fast/text-to-video",
                "prompt": "A cat",
                "duration": 5,
                "ratio": "16:9",
                "resolution": "720p",
            }
            return httpx.Response(200, json={"data": {"id": "v1", "status": "processing"}})
        if request.url.path == "/api/v1/model/prediction/v1":
            return httpx.Response(
                200,
                json={"data": {"status": "completed", "outputs": ["https://cdn/v.mp4"]}},
            )
        if request.url.host == "cdn":
            return httpx.Response(200, content=b"MP4", headers={"content-type": "video/mp4"})
        raise AssertionError(f"unexpected request: {request.url}")

    transport(monkeypatch, handle)
    config = VideogenConfig(
        model="bytedance/seedance-2.0-fast/text-to-video",
        adapter="atlascloud",
        api_key="test-key",
        base_url="https://api.atlascloud.ai/api/v1",
        aspect_ratio="16:9",
        duration="5",
        resolution="720p",
        poll_interval=0,
    )

    content, content_type = await AtlasCloudVideogenAdapter().generate("A cat", config)

    assert (content, content_type) == (b"MP4", "video/mp4")


def test_video_rejects_scalar_outputs():
    from deeptutor.services.generation_http import GenerationProviderError
    from deeptutor.services.videogen.adapters.atlascloud import AtlasCloudVideogenAdapter

    with pytest.raises(GenerationProviderError, match="outputs must be a list"):
        AtlasCloudVideogenAdapter._extract_status(
            httpx.Response(
                200, json={"data": {"status": "completed", "outputs": "https://example.org/video"}}
            )
        )
