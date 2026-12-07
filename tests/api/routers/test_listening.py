from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from deeptutor.api.routers import listening


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(listening.router, prefix="/api/listening")
    return TestClient(app)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=TcHeUQ0XNf4&t=1m12s",
        "https://youtu.be/TcHeUQ0XNf4?t=72",
        "https://youtube.com/shorts/TcHeUQ0XNf4?start=72",
    ],
)
def test_resolve_youtube_link(client: TestClient, url: str) -> None:
    response = client.post("/api/listening/resolve", json={"url": url})
    assert response.status_code == 200
    assert response.json() == {
        "provider": "youtube",
        "video_id": "TcHeUQ0XNf4",
        "page": 1,
        "start_seconds": 72,
        "original_url": "https://www.youtube.com/watch?v=TcHeUQ0XNf4&t=72",
    }


def test_resolve_bilibili_short_link_keeps_part_and_time(client: TestClient) -> None:
    def redirect(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://b23.tv/ABC123"
        return httpx.Response(
            302, headers={"Location": "https://www.bilibili.com/video/BV1B7411m7LV/?p=3&t=9"}
        )

    async_client = httpx.AsyncClient(transport=httpx.MockTransport(redirect))
    with patch.object(listening.httpx, "AsyncClient", return_value=async_client):
        response = client.post("/api/listening/resolve", json={"url": "https://b23.tv/ABC123?t=18.5"})

    assert response.status_code == 200
    assert response.json() == {
        "provider": "bilibili",
        "video_id": "BV1B7411m7LV",
        "page": 3,
        "start_seconds": 18.5,
        "original_url": "https://www.bilibili.com/video/BV1B7411m7LV/?p=3&t=18.5",
    }


def test_resolve_bilibili_short_link_does_not_follow_unrecognized_host(client: TestClient) -> None:
    def redirect(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "b23.tv"
        return httpx.Response(302, headers={"Location": "https://example.com/video/BV1B7411m7LV/"})

    async_client = httpx.AsyncClient(transport=httpx.MockTransport(redirect))
    with patch.object(listening.httpx, "AsyncClient", return_value=async_client):
        response = client.post("/api/listening/resolve", json={"url": "https://b23.tv/ABC123"})

    assert response.status_code == 502


def test_bilibili_captions_use_selected_part_and_public_track(client: TestClient) -> None:
    def response_for(request: httpx.Request) -> httpx.Response:
        responses = {
            "/x/web-interface/view": {"data": {"pages": [{"cid": 12}, {"cid": 34}]}},
            "/x/player/v2": {
                "data": {
                    "subtitle": {
                        "subtitles": [
                            {"lan": "zh", "subtitle_url": "//aisubtitle.hdslb.com/zh.json"},
                            {"lan": "en", "subtitle_url": "//aisubtitle.hdslb.com/en.json"},
                        ]
                    }
                }
            },
            "/en.json": {"body": [{"from": 1.25, "to": 4, "content": "Hello there."}]},
        }
        if request.url.path == "/x/player/v2":
            assert request.url.params["cid"] == "34"
        return httpx.Response(200, json=responses[request.url.path])

    async_client = httpx.AsyncClient(transport=httpx.MockTransport(response_for))
    with patch.object(listening.httpx, "AsyncClient", return_value=async_client):
        response = client.post(
            "/api/listening/captions",
            json={"url": "https://www.bilibili.com/video/BV1B7411m7LV/?p=2"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "language": "en",
        "cues": [{"start_seconds": 1.25, "text": "Hello there."}],
    }
