"""What each video vendor is sent, how its task is followed, what is refused."""

from __future__ import annotations

import base64
from collections.abc import Callable
import json
from typing import Any

import httpx
import pytest

from deeptutor.services.config.generation_providers import VIDEOGEN_PROVIDERS
from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.videogen.adapters import get_videogen_adapter
from deeptutor.services.videogen.config import VideogenConfig

MP4 = b"\x00\x00\x00\x18ftypisomclip"
LINK = "https://cdn.invalid/clip"
Handler = Callable[[httpx.Request], httpx.Response]
ASK = {"aspect_ratio": "16:9", "duration": "5", "resolution": "720p"}


def _serve(monkeypatch: pytest.MonkeyPatch, answer: Handler) -> list[httpx.Request]:
    """Answer API calls with *answer* and every storage link with a clip."""
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.invalid":
            assert "authorization" not in request.headers
            return httpx.Response(200, content=MP4)
        seen.append(request)
        return answer(request)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    return seen


def _config(provider: str, model: str, **settings: Any) -> VideogenConfig:
    spec = VIDEOGEN_PROVIDERS[provider]
    base = settings.pop("base_url", spec.default_api_base)
    return VideogenConfig(
        model=model,
        provider_name=provider,
        adapter=spec.adapter,
        auth_style=spec.auth_style,
        api_key="key",
        base_url=base,
        poll_interval=0,
        **settings,
    )


async def _generate(config: VideogenConfig) -> tuple[bytes, str]:
    return await get_videogen_adapter(config.adapter).generate("a wave", config)


FLAT = {"prompt": "a wave", "duration": 5}
# provider, model, settings, submit path, body without the model, accepted, status path, finished
CASES: list[tuple[str, str, dict[str, Any], str, dict[str, Any], dict, str, dict]] = [
    (
        "volcengine",
        "doubao-seedance-2-6-flash-261215",
        ASK,
        "/api/v3/contents/generations/tasks",
        {"content": [{"type": "text", "text": "a wave"}]}
        | {"ratio": "16:9", "duration": 5, "resolution": "720p"},
        {"id": "t1"},
        "/api/v3/contents/generations/tasks/t1",
        {"status": "succeeded", "content": {"video_url": LINK}},
    ),
    (
        "dashscope",
        "wan3.0-video",
        ASK,
        "/api/v1/services/aigc/video-generation/video-synthesis",
        {
            "input": {"prompt": "a wave"},
            "parameters": {"resolution": "720P", "ratio": "16:9", "duration": 5},
        },
        {"output": {"task_id": "t1"}},
        "/api/v1/tasks/t1",
        {"output": {"task_status": "SUCCEEDED", "video_url": LINK}},
    ),
    (
        "dashscope",
        "happyhorse-1.1-t2v",
        {"aspect_ratio": "9:21"},
        "/api/v1/services/aigc/video-generation/video-synthesis",
        {"input": {"prompt": "a wave"}, "parameters": {"ratio": "9:21"}},
        {"output": {"task_id": "t1"}},
        "/api/v1/tasks/t1",
        {"output": {"task_status": "SUCCEEDED", "video_url": LINK}},
    ),
    (
        "siliconflow",
        "MiniMaxAI/MiniMax-H3",
        {**ASK, "resolution": "768p"},
        "/v1/video/submit",
        {**FLAT, "resolution": "768p", "ratio": "16:9"},
        {"requestId": "t1"},
        "/v1/video/status",
        {"status": "Succeed", "results": {"videos": [{"url": LINK}]}},
    ),
    (
        "openrouter",
        "google/veo-3.1",
        {**ASK, "resolution": "4k"},
        "/api/v1/videos",
        {**FLAT, "resolution": "4K", "aspect_ratio": "16:9"},
        {"id": "t1", "status": "pending"},
        "/api/v1/videos/t1",
        {"status": "completed", "unsigned_urls": [LINK]},
    ),
    (
        "zhipu",
        "cogvideox-3",
        ASK,
        "/api/paas/v4/videos/generations",
        {**FLAT, "size": "1280x720"},
        {"id": "t1", "task_status": "PROCESSING"},
        "/api/paas/v4/async-result/t1",
        {"task_status": "SUCCESS", "video_result": [{"url": LINK}]},
    ),
    (
        "minimax",
        "MiniMax-H3",
        {},
        "/v2/video_generation",
        {"content": [{"type": "text", "text": "a wave"}]}
        | {"resolution": "768P", "ratio": "16:9", "duration": 5},
        {"task_id": "t1"},
        "/v2/query/video_generation/t1",
        {"task": {"id": "t1", "status": "succeeded", "content": {"url": LINK}}},
    ),
    (
        "vidu",
        "viduq3-pro",
        ASK,
        "/ent/v2/text2video",
        {**FLAT, "aspect_ratio": "16:9", "resolution": "720p"},
        {"task_id": "t1", "state": "created"},
        "/ent/v2/tasks/t1/creations",
        {"state": "success", "creations": [{"url": LINK}]},
    ),
    (
        "tencent_tokenhub",
        "hy-video-v1.5",
        ASK,
        "/v1/wand/hunyuan-video/generation",
        {"prompt": "a wave", "aspect_ratio": "16:9"},
        {"task_id": "t1"},
        "/v1/wand/hunyuan-video/tasks/t1",
        {"status": "succeeded", "videos": [{"url": LINK}]},
    ),
    (
        "loopling",
        "seedance-2.0-mini",
        {**ASK, "duration": "8"},
        "/v1/video/generations",
        {**FLAT, "duration": 8, "aspect_ratio": "16:9", "resolution": "720p"}
        | {"metadata": {"client": "DeepTutor"}},
        {"id": "t1", "status": "queued"},
        "/v1/video/generations/t1",
        {"status": "succeeded", "video_url": LINK},
    ),
    (
        "loopling",
        "happywan",
        {},
        "/v1/video/generations",
        {**FLAT, "metadata": {"client": "DeepTutor"}},
        {"id": "t1", "status": "queued"},
        "/v1/video/generations/t1",
        {"status": "succeeded", "video_url": LINK},
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("pasted_endpoint", [False, True])
@pytest.mark.parametrize(
    ("provider", "model", "settings", "submit", "sent", "accepted", "status", "finished"),
    CASES,
    ids=[f"{case[0]}-{case[1]}" for case in CASES],
)
async def test_submit_follow_and_download(
    monkeypatch: pytest.MonkeyPatch,
    pasted_endpoint: bool,
    provider: str,
    model: str,
    settings: dict[str, Any],
    submit: str,
    sent: dict[str, Any],
    accepted: dict,
    status: str,
    finished: dict,
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=accepted if request.url.path == submit else finished)

    seen = _serve(monkeypatch, answer)
    if pasted_endpoint:
        # Somebody copied the whole submit address out of the vendor's docs.
        base = httpx.URL(VIDEOGEN_PROVIDERS[provider].default_api_base)
        settings = {**settings, "base_url": str(base.copy_with(path=submit))}

    assert await _generate(_config(provider, model, **settings)) == (MP4, "video/mp4")

    assert [request.url.path for request in seen] == [submit, status]
    assert json.loads(seen[0].content) == {"model": model, **sent}
    assert "x-dashscope-async" not in seen[1].headers


@pytest.mark.asyncio
async def test_openrouter_downloads_its_own_files_with_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = "https://openrouter.ai/api/v1/videos/t1/content?index=0"

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"id": "t1"})
        if str(request.url) == content:
            assert request.headers["authorization"] == "Bearer key"
            return httpx.Response(200, content=MP4)
        return httpx.Response(200, json={"status": "completed", "unsigned_urls": [content]})

    _serve(monkeypatch, answer)
    assert await _generate(_config("openrouter", "google/veo-3.1")) == (MP4, "video/mp4")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "settings", "sent"),
    [
        ("kling-v4", ASK, {**FLAT, "resolution": "720p", "ratio": "16:9"}),
        ("seedance-2-6-flash", ASK, {**FLAT, "resolution": "720p", "ratio": "16:9"}),
        (
            "seedance-2.6",
            ASK,
            {"content": [{"type": "text", "text": "a wave"}]}
            | {"resolution": "720p", "ratio": "16:9", "duration": 5},
        ),
        (
            "happywan",
            ASK,
            {"input": {"prompt": "a wave"}}
            | {"parameters": {"resolution": "720P", "ratio": "16:9", "duration": 5}},
        ),
        ("MiniMax-H3", {"resolution": "2K"}, {"prompt": "a wave", "resolution": "2K"}),
        ("wan3.0-video", {}, {"prompt": "a wave"}),
    ],
)
async def test_modelflare_requests_and_downloads_by_task(
    monkeypatch: pytest.MonkeyPatch, model: str, settings: dict[str, Any], sent: dict[str, Any]
) -> None:
    states = iter(["queued", "in_progress", "completed"])

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer key"
        if request.method == "POST":
            assert json.loads(request.content) == {"model": model, **sent}
            return httpx.Response(200, json={"id": "t1", "status": "queued"})
        if request.url.path.endswith("/content"):
            # Storage gets no key: ``_serve`` checks it.
            return httpx.Response(302, headers={"location": LINK})
        return httpx.Response(200, json={"id": "t1", "status": next(states)})

    seen = _serve(monkeypatch, answer)
    assert await _generate(_config("modelflare", model, **settings)) == (MP4, "video/mp4")
    task = "/v1/videos/t1"
    assert [request.url.path for request in seen] == [
        "/v1/videos",
        *[task] * 3,
        f"{task}/content",
    ]


@pytest.mark.asyncio
async def test_modelflare_reports_a_failed_task(monkeypatch: pytest.MonkeyPatch) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        failed = {"id": "t1", "status": "failed", "error_message": "prompt blocked"}
        return httpx.Response(200, json={"id": "t1"} if request.method == "POST" else failed)

    _serve(monkeypatch, answer)
    with pytest.raises(GenerationProviderError, match="prompt blocked"):
        await _generate(_config("modelflare", "kling-v4"))


@pytest.mark.asyncio
async def test_hailuo_turns_its_file_id_into_a_link(monkeypatch: pytest.MonkeyPatch) -> None:
    ok = {"base_resp": {"status_code": 0}}

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"task_id": "t1", **ok})
        if request.url.path.endswith("/files/retrieve"):
            return httpx.Response(200, json={"file": {"download_url": LINK}, **ok})
        return httpx.Response(200, json={"status": "Success", "file_id": "f1", **ok})

    seen = _serve(monkeypatch, answer)
    assert await _generate(_config("minimax", "MiniMax-Hailuo-2.3")) == (MP4, "video/mp4")
    assert [request.url.raw_path.decode() for request in seen] == [
        "/v1/video_generation",
        "/v1/query/video_generation?task_id=t1",
        "/v1/files/retrieve?file_id=f1",
    ]


@pytest.mark.asyncio
async def test_gemini_answers_with_the_clip_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    clip = {"type": "video", "mime_type": "video/mp4", "data": base64.b64encode(MP4).decode()}
    body = {"status": "completed", "steps": [{"type": "model_output", "content": [clip]}]}
    seen = _serve(monkeypatch, lambda _r: httpx.Response(200, json=body))

    config = _config("gemini", "gemini-omni-1.2-flash", **ASK)
    assert await _generate(config) == (MP4, "video/mp4")

    assert seen[0].headers["x-goog-api-key"] == "key"
    assert json.loads(seen[0].content) == {
        "model": "gemini-omni-1.2-flash",
        "input": "a wave",
        "response_format": {
            "type": "video",
            "aspect_ratio": "16:9",
            "duration": "5s",
            "resolution": "720p",
        },
    }


@pytest.mark.asyncio
async def test_gemini_is_tested_without_rendering(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _serve(monkeypatch, lambda _r: httpx.Response(200, json={"name": "models/omni"}))
    config = _config("gemini", "gemini-omni-1.2-flash")
    assert await get_videogen_adapter("gemini").probe("a wave", config) == "models/omni"
    assert [(r.method, r.url.path) for r in seen] == [
        ("GET", "/v1beta/models/gemini-omni-1.2-flash")
    ]


@pytest.mark.asyncio
async def test_a_connection_test_asks_for_the_shortest_video(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seedance picks up to 30 seconds by itself, and a test clip is billed."""
    seen = _serve(monkeypatch, lambda _r: httpx.Response(200, json={"id": "t1"}))
    config = _config("volcengine", "doubao-seedance-2-6-flash-261215")
    assert await get_videogen_adapter(config.adapter).probe("a wave", config) == "t1"
    assert json.loads(seen[0].content)["duration"] == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "model", "settings", "message"),
    [
        ("volcengine", "doubao-seedance-2-0-260128", {"duration": "20"}, "4-15 seconds"),
        ("volcengine", "doubao-seedance-2-5-flash-261115", {"resolution": "4k"}, "480p, 720p"),
        ("dashscope", "wan2.5-t2v-preview", {"duration": "7"}, "5 or 10 seconds"),
        ("dashscope", "wan2.7-t2v", {"aspect_ratio": "21:9"}, "aspect ratio 21:9"),
        ("atlascloud", "bytedance/seedance-2.0-fast/text-to-video", {"resolution": "1080p"}, "SR"),
        ("xai", "grok-imagine-video", {"resolution": "1080p"}, "480p, 720p"),
        ("zhipu", "cogvideox-3", {"aspect_ratio": "4:3"}, "720p 16:9"),
        ("minimax", "MiniMax-Hailuo-2.3", {"aspect_ratio": "16:9"}, "no aspect ratio setting"),
        ("minimax", "MiniMax-Hailuo-2.3", {"duration": "10", "resolution": "1080p"}, "768P only"),
        ("tencent_tokenhub", "hy-video-v1.5", {"duration": "10"}, "5 seconds, not 10"),
        ("gemini", "gemini-omni-1.2-flash", {"aspect_ratio": "1:1"}, "16:9, 9:16"),
        ("loopling", "m", {"base_url": "https://relay.invalid/v1"}, "loopling.ai/v1 only"),
        ("loopling", "m", {"base_url": "http://loopling.ai/v1"}, "loopling.ai/v1 only"),
    ],
)
async def test_impossible_requests_are_refused_before_anything_is_billed(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    model: str,
    settings: dict[str, str],
    message: str,
) -> None:
    seen = _serve(monkeypatch, lambda _r: httpx.Response(500))
    with pytest.raises(GenerationProviderError, match=message):
        await _generate(_config(provider, model, **settings))
    assert seen == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "model", "accepted", "status", "message"),
    [
        (
            "volcengine",
            "m",
            {"id": "t1"},
            {"status": "succeeded", "content": {}},
            "finished without a video",
        ),
        (
            "atlascloud",
            "m",
            {"data": {"id": "t1"}},
            {"data": {"status": "timeout"}},
            "timeout",
        ),
        (
            "xai",
            "m",
            {"request_id": "t1"},
            {"status": "done", "video": {"respect_moderation": False}},
            "content rules",
        ),
        (
            "vidu",
            "m",
            {"task_id": "t1"},
            {"state": "failed", "err_code": "FieldLacking"},
            "FieldLacking",
        ),
        (
            "minimax",
            "T2V-01",
            {"base_resp": {"status_code": 1004, "status_msg": "bad key"}},
            {},
            "1004.*bad key",
        ),
        (
            "tencent_tokenhub",
            "m",
            {"task_id": "", "status": "failed", "error": {"message": "invalid"}},
            {},
            "invalid",
        ),
        (
            "dashscope",
            "wan3.0-video",
            {"output": {"task_id": "t1"}},
            {"output": {"task_status": "UNKNOWN"}},
            "unknown",
        ),
        (
            "loopling",
            "m",
            {"id": "t1"},
            {"status": "failed", "error": {"message": "a reason"}},
            r"failed: a reason\. .* https://loopling.ai/developers/usage\?request=t1 ",
        ),
    ],
)
async def test_failures_end_the_wait(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    model: str,
    accepted: dict,
    status: dict,
    message: str,
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=accepted if request.method == "POST" else status)

    _serve(monkeypatch, answer)
    with pytest.raises(GenerationProviderError, match=message):
        await _generate(_config(provider, model))
