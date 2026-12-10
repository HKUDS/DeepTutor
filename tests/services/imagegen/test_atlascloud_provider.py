"""Atlas Cloud image-generation provider tests."""

from __future__ import annotations

import json

import httpx
import pytest

from deeptutor.services.config.provider_runtime import (
    IMAGEGEN_PROVIDERS,
    resolve_imagegen_runtime_config,
)
from deeptutor.services.imagegen.adapters import get_imagegen_adapter
from deeptutor.services.imagegen.adapters.atlascloud import AtlasCloudImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig


def transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )


def test_atlascloud_imagegen_spec() -> None:
    spec = IMAGEGEN_PROVIDERS["atlascloud"]

    assert spec.default_api_base == "https://api.atlascloud.ai/api/v1"
    assert spec.adapter == "atlascloud"
    assert spec.default_model == "bytedance/seedream-v4.7/text-to-image"
    assert isinstance(get_imagegen_adapter("atlascloud"), AtlasCloudImagegenAdapter)


def test_atlascloud_imagegen_runtime_resolution() -> None:
    catalog = {
        "version": 1,
        "services": {
            "imagegen": {
                "active_profile_id": "imagegen-p",
                "active_model_id": "imagegen-m",
                "profiles": [
                    {
                        "id": "imagegen-p",
                        "name": "Atlas Cloud",
                        "binding": "atlascloud",
                        "base_url": "",
                        "api_key": "atlas-key",
                        "api_version": "",
                        "extra_headers": {},
                        "models": [
                            {
                                "id": "imagegen-m",
                                "name": "Seedream 4.7",
                                "model": "bytedance/seedream-v4.7/text-to-image",
                            }
                        ],
                    }
                ],
            }
        },
    }

    resolved = resolve_imagegen_runtime_config(catalog=catalog)

    assert resolved.provider_name == "atlascloud"
    assert resolved.adapter == "atlascloud"
    assert resolved.base_url == "https://api.atlascloud.ai/api/v1"


@pytest.mark.asyncio
async def test_atlascloud_imagegen_submit_poll_download(monkeypatch) -> None:
    polls = {"count": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.atlascloud.ai":
            assert request.headers["authorization"] == "Bearer test-key"
        if request.url.path == "/api/v1/model/generateImage":
            assert json.loads(request.content) == {
                "model": "bytedance/seedream-v4.7/text-to-image",
                "prompt": "a red apple",
                "size": "2048*2048",
            }
            return httpx.Response(200, json={"data": {"id": "p1", "status": "processing"}})
        if request.url.path == "/api/v1/model/prediction/p1":
            polls["count"] += 1
            if polls["count"] == 1:
                return httpx.Response(200, json={"data": {"id": "p1", "status": "processing"}})
            return httpx.Response(
                200,
                json={"data": {"status": "completed", "outputs": ["https://cdn/img.jpeg"]}},
            )
        if request.url.host == "cdn":
            return httpx.Response(200, content=b"JPEG", headers={"content-type": "image/jpeg"})
        raise AssertionError(f"unexpected request: {request.url}")

    transport(monkeypatch, handle)
    config = ImagegenConfig(
        model="bytedance/seedream-v4.7/text-to-image",
        adapter="atlascloud",
        api_key="test-key",
        base_url="https://api.atlascloud.ai/api/v1",
        size="2048x2048",
        poll_interval=0,
    )

    images = await AtlasCloudImagegenAdapter().generate("a red apple", config)

    assert images == [(b"JPEG", "image/jpeg")]
    assert polls["count"] == 2


@pytest.mark.asyncio
async def test_atlascloud_imagegen_failed_prediction(monkeypatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("generateImage"):
            return httpx.Response(200, json={"data": {"id": "p2"}})
        return httpx.Response(200, json={"data": {"status": "failed", "error": "bad prompt"}})

    transport(monkeypatch, handle)
    config = ImagegenConfig(
        model="m", adapter="atlascloud", api_key="k", base_url="https://x/api/v1", poll_interval=0
    )

    with pytest.raises(Exception, match="failed: bad prompt"):
        await AtlasCloudImagegenAdapter().generate("p", config)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outputs", "message"), [("https://cdn/img", "no outputs"), (["https://cdn/img"], "non-image")]
)
async def test_invalid_image_results(monkeypatch, outputs, message):
    from deeptutor.services.generation_http import GenerationProviderError

    def handle(request):
        if request.url.path.endswith("generateImage"):
            return httpx.Response(200, json={"data": {"id": "p2"}})
        if request.url.host == "cdn":
            return httpx.Response(200, text="<html>Error page</html>")
        return httpx.Response(200, json={"data": {"status": "completed", "outputs": outputs}})

    transport(monkeypatch, handle)
    config = ImagegenConfig(
        model="m", adapter="atlascloud", api_key="k", base_url="https://x/api/v1"
    )
    with pytest.raises(GenerationProviderError, match=message):
        await AtlasCloudImagegenAdapter().generate("p", config)
