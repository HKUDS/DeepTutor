"""What each image vendor is sent, and where its pictures are read from."""

from __future__ import annotations

import base64
from collections.abc import Callable
import json
from typing import Any

import httpx
import pytest

from deeptutor.services.config.generation_providers import IMAGEGEN_PROVIDERS
from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.imagegen.adapters import get_imagegen_adapter
from deeptutor.services.imagegen.config import ImagegenConfig

PNG = b"\x89PNG\r\n\x1a\npicture"
JPEG = b"\xff\xd8\xffpicture"
LINK = "https://cdn.invalid/picture"
MODELFLARE = "https://modelflare.dev/v1/images/generations"
Handler = Callable[[httpx.Request], httpx.Response]


def _serve(monkeypatch: pytest.MonkeyPatch, answer: Handler) -> list[httpx.Request]:
    """Answer API calls with *answer* and every picture link with a PNG."""
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.invalid":
            assert "authorization" not in request.headers
            return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
        seen.append(request)
        return answer(request)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    return seen


def _config(provider: str, model: str, **settings: Any) -> ImagegenConfig:
    spec = IMAGEGEN_PROVIDERS[provider]
    base = settings.pop("base_url", spec.default_api_base)
    return ImagegenConfig(
        model=model,
        provider_name=provider,
        adapter=spec.adapter,
        auth_style=spec.auth_style,
        api_key="key",
        base_url=base,
        poll_interval=0,
        **settings,
    )


async def _generate(config: ImagegenConfig, n: int = 1) -> list[tuple[bytes, str]]:
    return await get_imagegen_adapter(config.adapter).generate("a cat", config, n=n)


OPENAI_STYLE = {"size": "1024x1024", "quality": "hd", "style": "vivid"}

CASES: list[tuple[str, str, dict[str, Any], str, dict[str, Any], dict[str, Any]]] = [
    (
        "openai",
        "gpt-image-2.6-flare",
        {**OPENAI_STYLE, "response_format": "b64_json"},
        "https://api.openai.com/v1/images/generations",
        {"model": "gpt-image-2.6-flare", "prompt": "a cat", "n": 1}
        | {"size": "1024x1024", "quality": "high"},
        {"data": [{"url": LINK}]},
    ),
    (
        "custom",
        "some-model",
        {**OPENAI_STYLE, "base_url": "https://gateway.invalid/v1"},
        "https://gateway.invalid/v1/images/generations",
        {"model": "some-model", "prompt": "a cat", "n": 1, **OPENAI_STYLE},
        {"data": [{"url": LINK}]},
    ),
    (
        "volcengine",
        "doubao-seedream-5-5-261028",
        OPENAI_STYLE,
        "https://ark.cn-beijing.volces.com/api/v3/images/generations",
        {"model": "doubao-seedream-5-5-261028", "prompt": "a cat", "size": "1024x1024"},
        {"data": [{"url": LINK, "size": "1024x1024"}]},
    ),
    (
        "volcengine",
        "doubao-seedream-5-5-261028",
        {"size": "4K 16:9"},
        "https://ark.cn-beijing.volces.com/api/v3/images/generations",
        {"model": "doubao-seedream-5-5-261028", "prompt": "a cat", "size": "3840x2160"},
        {"data": [{"url": LINK}]},
    ),
    (
        "xai",
        "grok-imagine-image-2.0",
        {"size": "1792x1024", "quality": "hd", "style": "vivid"},
        "https://api.x.ai/v1/images/generations",
        {"model": "grok-imagine-image-2.0", "prompt": "a cat", "n": 1}
        | {"aspect_ratio": "16:9", "resolution": "1k", "quality": "medium"},
        {"data": [{"url": LINK}]},
    ),
    (
        "siliconflow",
        "Qwen/Qwen-Image",
        {"size": "1792x1024", "quality": "hd", "style": "vivid"},
        "https://api.siliconflow.cn/v1/images/generations",
        {"model": "Qwen/Qwen-Image", "prompt": "a cat", "image_size": "1664x928"},
        {"images": [{"url": LINK}]},
    ),
    (
        "siliconflow",
        "black-forest-labs/FLUX-1.1-pro",
        {"size": "1024x768"},
        "https://api.siliconflow.cn/v1/images/generations",
        {"model": "black-forest-labs/FLUX-1.1-pro", "prompt": "a cat", "width": 1024}
        | {"height": 768},
        {"images": [{"url": LINK}]},
    ),
    (
        "dashscope",
        "qwen-image-2.0",
        {"size": "1024x1024", "style": "vivid"},
        "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
        {
            "model": "qwen-image-2.0",
            "input": {"messages": [{"role": "user", "content": [{"text": "a cat"}]}]},
            "parameters": {"n": 1, "size": "1024*1024"},
        },
        {"output": {"choices": [{"message": {"content": [{"image": LINK}]}}]}},
    ),
    (
        "gemini",
        "models/gemini-nano-banana-3",
        {"size": "2048x1152", "quality": "hd"},
        "https://generativelanguage.googleapis.com/v1beta/interactions",
        {
            "model": "gemini-nano-banana-3",
            "input": [{"type": "text", "text": "a cat"}],
            "response_format": {"type": "image", "aspect_ratio": "16:9", "image_size": "2K"},
        },
        {
            "status": "completed",
            "steps": [
                {"type": "thought"},
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "image",
                            "mime_type": "image/png",
                            "data": base64.b64encode(PNG).decode(),
                        }
                    ],
                },
            ],
        },
    ),
    (
        "zhipu",
        "glm-image",
        {"size": "1024x1024", "quality": "hd", "style": "vivid"},
        "https://open.bigmodel.cn/api/paas/v4/images/generations",
        {"model": "glm-image", "prompt": "a cat", "size": "1024x1024"},
        {"data": [{"url": LINK}]},
    ),
    (
        "zhipu",
        "cogview-4",
        {"size": "1792x1024", "quality": "high"},
        "https://open.bigmodel.cn/api/paas/v4/images/generations",
        {"model": "cogview-4", "prompt": "a cat", "size": "1792x1024", "quality": "hd"},
        {"data": [{"url": LINK}]},
    ),
    (
        "minimax",
        "MiniMax-H3-Image",
        {"size": "2K 16:9", "quality": "hd"},
        "https://api.minimax.io/v1/images/generations",
        {"model": "MiniMax-H3-Image", "prompt": "a cat", "n": 1}
        | {"area": "2K", "aspect_ratio": "16:9"},
        {"data": [{"url": LINK}]},
    ),
    (
        "minimax",
        "image-01",
        {"size": "1024x1024", "response_format": "url"},
        "https://api.minimax.io/v1/image_generation",
        {"model": "image-01", "prompt": "a cat", "n": 1, "width": 1024, "height": 1024}
        | {"response_format": "url"},
        {"data": {"image_urls": [LINK]}, "base_resp": {"status_code": 0}},
    ),
    (
        "tencent_tokenhub",
        "hy-image-v3.5",
        {"quality": "hd"},
        "https://tokenhub.tencentmaas.com/v1/wand/hunyuan-image/generation",
        {
            "model": "hy-image-v3.5",
            "task_type": "text2image",
            "messages": [{"role": "user", "content": "a cat"}],
            "size": "1024x1024",
        },
        {"choices": [{"delta": {"type": "image", "image": {"url": LINK}}}]},
    ),
    (
        "openrouter",
        "google/gemini-3.1-flash-image",
        {"size": "1792x1024", "quality": "hd", "style": "vivid"},
        "https://openrouter.ai/api/v1/images",
        {"model": "google/gemini-3.1-flash-image", "prompt": "a cat"}
        | {"aspect_ratio": "16:9", "resolution": "1K", "quality": "high"},
        {"data": [{"b64_json": base64.b64encode(PNG).decode(), "media_type": "image/png"}]},
    ),
    # Modelflare: OpenAI's format, Google's format, and a tier with a ratio for the rest.
    (
        "modelflare",
        "gpt-image-2.6-flare",
        {"size": "1536x1024", "quality": "hd", "style": "vivid"},
        MODELFLARE,
        {"model": "gpt-image-2.6-flare", "prompt": "a cat", "n": 1}
        | {"size": "1536x1024", "quality": "high"},
        {"data": [{"b64_json": base64.b64encode(PNG).decode()}]},
    ),
    (
        "modelflare",
        "gpt-image-2.6-flare-mf",
        {"size": "1792x1024", "quality": "hd"},
        MODELFLARE,
        {"model": "gpt-image-2.6-flare-mf", "prompt": "a cat", "n": 1}
        | {"size": "1K", "ratio": "16:9", "quality": "high"},
        {"data": [{"url": LINK}]},
    ),
    (
        "modelflare",
        "gemini-nano-banana-3",
        {"size": "1792x1024"},
        "https://modelflare.dev/v1/models/gemini-nano-banana-3:generateContent",
        {
            "contents": [{"role": "user", "parts": [{"text": "a cat"}]}],
            "generationConfig": {
                "responseModalities": ["TEXT", "IMAGE"],
                "imageConfig": {"aspectRatio": "16:9", "imageSize": "1K"},
            },
        },
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": "Here it is"},
                            {
                                "inlineData": {
                                    "mimeType": "image/png",
                                    "data": base64.b64encode(PNG).decode(),
                                }
                            },
                        ]
                    }
                }
            ]
        },
    ),
    (
        "modelflare",
        "gemini-nano-banana-3-mf",
        {"size": "1024x1024"},
        MODELFLARE,
        {
            "model": "gemini-nano-banana-3-mf",
            "prompt": "a cat",
            "n": 1,
            "size": "1K",
            "ratio": "1:1",
        },
        {"data": [{"url": LINK}]},
    ),
    (
        "modelflare",
        "seedream-5-5",
        {"size": "2K 16:9", "quality": "hd"},
        MODELFLARE,
        {"model": "seedream-5-5", "prompt": "a cat", "n": 1, "size": "2K"},
        {"data": [{"url": LINK}]},
    ),
    (
        "modelflare",
        "flux-3.1-image",
        {"size": "1024x1024"},
        MODELFLARE,
        {"model": "flux-3.1-image", "prompt": "a cat", "n": 1, "size": "1MP", "ratio": "1:1"},
        {"data": [{"url": LINK}]},
    ),
    (
        "modelflare",
        "wan2.7-image-pro",
        {"size": "1024x768"},
        MODELFLARE,
        {"model": "wan2.7-image-pro", "prompt": "a cat", "n": 1, "size": "1024x768"},
        {"data": [{"url": LINK}]},
    ),
    (
        "modelflare",
        "qwen-image-3.0-pro",
        {},
        MODELFLARE,
        {"model": "qwen-image-3.0-pro", "prompt": "a cat", "n": 1},
        {"data": [{"url": LINK}]},
    ),
]


@pytest.mark.asyncio
async def test_modelflare_says_why_gemini_drew_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = {"candidates": [{"finishReason": "IMAGE_SAFETY"}]}
    _serve(monkeypatch, lambda request: httpx.Response(200, json=refusal))
    with pytest.raises(GenerationProviderError, match="IMAGE_SAFETY"):
        await _generate(_config("modelflare", "gemini-nano-banana-3"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "model", "settings", "url", "sent", "answer"),
    CASES,
    ids=[f"{case[0]}-{case[1]}-{index}" for index, case in enumerate(CASES)],
)
async def test_request_and_answer(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    model: str,
    settings: dict[str, Any],
    url: str,
    sent: dict[str, Any],
    answer: dict[str, Any],
) -> None:
    seen = _serve(monkeypatch, lambda _request: httpx.Response(200, json=answer))

    assert await _generate(_config(provider, model, **settings)) == [(PNG, "image/png")]

    assert [str(request.url) for request in seen] == [url]
    assert json.loads(seen[0].content) == sent
    assert "x-dashscope-async" not in seen[0].headers


@pytest.mark.parametrize(
    ("provider", "header", "value"),
    [
        ("gemini", "x-goog-api-key", "key"),
        ("vidu", "authorization", "Token key"),
        ("azure_openai", "api-key", "key"),
        ("zhipu", "authorization", "Bearer key"),
    ],
)
def test_keys_travel_the_vendors_way(provider: str, header: str, value: str) -> None:
    config = _config(provider, "m", base_url="https://api.invalid/v1")
    headers = get_imagegen_adapter(config.adapter).headers(config)
    assert {name.lower(): text for name, text in headers.items()}[header] == value


@pytest.mark.asyncio
async def test_vendors_without_a_count_get_one_request_per_picture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _serve(monkeypatch, lambda _r: httpx.Response(200, json={"data": [{"url": LINK}]}))
    images = await _generate(_config("volcengine", "doubao-seedream-5-5-261028"), n=3)
    assert len(images) == len(seen) == 3
    assert all("n" not in json.loads(request.content) for request in seen)


@pytest.mark.asyncio
async def test_one_failed_picture_does_not_lose_the_paid_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = iter(range(3))

    def answer(_request: httpx.Request) -> httpx.Response:
        if next(calls) == 1:
            return httpx.Response(429, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json={"data": [{"url": LINK}]})

    _serve(monkeypatch, answer)
    images = await _generate(_config("volcengine", "doubao-seedream-5-5-261028"), n=3)
    assert len(images) == 2


@pytest.mark.asyncio
async def test_a_mislabelled_file_keeps_its_real_type(monkeypatch: pytest.MonkeyPatch) -> None:
    encoded = base64.b64encode(JPEG).decode()
    _serve(monkeypatch, lambda _r: httpx.Response(200, json={"data": [{"b64_json": encoded}]}))
    assert await _generate(_config("openai", "gpt-image-2.6-flare")) == [(JPEG, "image/jpeg")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "model", "answer", "message"),
    [
        (
            "minimax",
            "image-01",
            {"base_resp": {"status_code": 1008, "status_msg": "Insufficient balance"}},
            r"1008.*Insufficient balance",
        ),
        (
            "gemini",
            "gemini-nano-banana-3",
            {
                "status": "completed",
                "steps": [
                    {"type": "model_output", "content": [{"type": "text", "text": "I can't"}]}
                ],
            },
            "no image.*I can't",
        ),
        ("dashscope", "qwen-image-2.0", {"output": {"choices": []}}, "no image URLs"),
        ("siliconflow", "Qwen/Qwen-Image", {"images": []}, "no `images`"),
        ("tencent_tokenhub", "hy-image-v3.5", {"error": {"message": "blocked"}}, "blocked"),
    ],
)
async def test_refusals_inside_a_200_are_reported(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    model: str,
    answer: dict[str, Any],
    message: str,
) -> None:
    _serve(monkeypatch, lambda _r: httpx.Response(200, json=answer))
    with pytest.raises(GenerationProviderError, match=message):
        await _generate(_config(provider, model))


@pytest.mark.asyncio
async def test_an_html_answer_is_an_error_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, lambda _r: httpx.Response(200, text="<html>Sign in</html>"))
    with pytest.raises(GenerationProviderError, match="malformed response"):
        await _generate(_config("openai", "gpt-image-2.6-flare"))


@pytest.mark.parametrize(
    ("base_url", "api_version", "expected"),
    [
        (
            "https://res.openai.azure.com",
            None,
            "https://res.openai.azure.com/openai/v1/images/generations",
        ),
        (
            "https://res.openai.azure.com/openai/v1",
            "2026-04-01-preview",
            "https://res.openai.azure.com/openai/v1/images/generations",
        ),
        (
            "https://res.openai.azure.com",
            "2026-04-01-preview",
            "https://res.openai.azure.com/openai/deployments/pics/images/generations"
            "?api-version=2026-04-01-preview",
        ),
        (
            "https://res.openai.azure.com/openai/deployments/pics/images/generations"
            "?api-version=2025-04-01",
            "2026-04-01-preview",
            "https://res.openai.azure.com/openai/deployments/pics/images/generations"
            "?api-version=2025-04-01",
        ),
    ],
)
def test_azure_addresses(base_url: str, api_version: str | None, expected: str) -> None:
    config = _config("azure_openai", "pics", base_url=base_url, api_version=api_version)
    assert get_imagegen_adapter("azure").url(config) == expected


@pytest.mark.asyncio
async def test_openrouter_falls_back_to_chat_for_models_outside_the_images_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/images"):
            return httpx.Response(404, json={"error": {"message": "not an image endpoint"}})
        return httpx.Response(
            200, json={"choices": [{"message": {"images": [{"image_url": {"url": LINK}}]}}]}
        )

    seen = _serve(monkeypatch, answer)
    images = await _generate(_config("openrouter", "vendor/chat-image", size="16:9"))

    assert images == [(PNG, "image/png")]
    assert [request.url.path for request in seen] == [
        "/api/v1/images",
        "/api/v1/chat/completions",
    ]
    assert json.loads(seen[1].content)["image_config"] == {"aspect_ratio": "16:9"}


@pytest.mark.asyncio
async def test_openrouter_reports_the_first_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        images_api = request.url.path.endswith("/images")
        return httpx.Response(400, text="prompt blocked" if images_api else "no such model")

    _serve(monkeypatch, answer)
    with pytest.raises(GenerationProviderError, match="prompt blocked"):
        await _generate(_config("openrouter", "vendor/image"))


@pytest.mark.asyncio
@pytest.mark.parametrize("pasted", ["", "/reference2image"])
async def test_vidu_waits_for_its_task(monkeypatch: pytest.MonkeyPatch, pasted: str) -> None:
    states = iter(["processing", "success"])

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            assert json.loads(request.content) == {
                "model": "viduq2",
                "prompt": "a cat",
                "aspect_ratio": "1:1",
                "resolution": "1080p",
            }
            return httpx.Response(200, json={"task_id": "t1", "state": "created"})
        return httpx.Response(200, json={"state": next(states), "creations": [{"url": LINK}]})

    seen = _serve(monkeypatch, answer)
    base = "https://api.vidu.com/ent/v2" + pasted
    config = _config("vidu", "viduq2", base_url=base, size="1024x1024")
    assert await _generate(config) == [(PNG, "image/png")]
    assert seen[-1].url.path == "/ent/v2/tasks/t1/creations"


@pytest.mark.parametrize(
    ("model", "size", "expected"),
    [
        # 1024x1024 is below what these two generations accept.
        ("wan2.6-t2i", "1024x1024", "1280*1280"),
        ("wan2.5-t2i-preview", "1024x1024", "1280*1280"),
        ("qwen-image-3.0", "16:9", "1365*768"),
        ("z-image-turbo", "1024x1536", "1024*1536"),
        ("a-model-from-next-year", "1024x1024", "1024*1024"),
    ],
)
def test_dashscope_sizes_fit_the_generation(model: str, size: str, expected: str) -> None:
    from deeptutor.services.imagegen.adapters.dashscope import DashScopeImagegenAdapter

    assert DashScopeImagegenAdapter._size(model, size) == expected
