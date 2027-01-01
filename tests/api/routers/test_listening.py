from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from deeptutor.api.routers import listening, sessions
from deeptutor.api.routers.listening import analysis as listening_analysis
from deeptutor.api.routers.listening import sessions as listening_sessions
from deeptutor.services.listening import (
    media_resolver as listening_media_resolver,
)
from deeptutor.services.listening import (
    remote_captions as listening_remote_captions,
)
from deeptutor.services.listening import (
    store as listening_store,
)
from deeptutor.services.listening import (
    transcription_jobs as listening_transcription_jobs,
)
from deeptutor.services.listening import (
    translation_jobs as listening_translation_jobs,
)
from deeptutor.services.session import SQLiteSessionStore
from deeptutor.services.storage import LocalDiskAttachmentStore
from deeptutor.services.voice import STTConfig


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    session_store = SQLiteSessionStore(tmp_path / "sessions.db")
    attachment_store = LocalDiskAttachmentStore(tmp_path / "attachments")
    for module in (listening_sessions, listening_store, sessions):
        monkeypatch.setattr(module, "get_session_store", lambda: session_store)
        monkeypatch.setattr(module, "get_attachment_store", lambda: attachment_store)
    app = FastAPI()
    app.include_router(listening.router, prefix="/api/listening")
    app.include_router(sessions.router, prefix="/api/sessions")
    with TestClient(app) as client:
        yield client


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


def test_youtube_captions_include_the_end_of_each_timed_cue(client: TestClient) -> None:
    from youtube_transcript_api import FetchedTranscriptSnippet

    with patch("youtube_transcript_api.YouTubeTranscriptApi") as api:
        track = api.return_value.list.return_value.find_transcript.return_value
        track.language_code = "en"
        track.fetch.return_value = [
            FetchedTranscriptSnippet(text="First line", start=2.5, duration=1.25),
            FetchedTranscriptSnippet(text="Second line", start=8, duration=0),
        ]
        response = client.post(
            "/api/listening/captions",
            json={"url": "https://youtu.be/TcHeUQ0XNf4"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "language": "en",
        "cues": [
            {"start_seconds": 2.5, "end_seconds": 3.75, "text": "First line"},
            {"start_seconds": 8, "text": "Second line"},
        ],
    }


def test_resolve_bilibili_short_link_keeps_part_and_time(client: TestClient) -> None:
    def redirect(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://b23.tv/ABC123"
        return httpx.Response(
            302, headers={"Location": "https://www.bilibili.com/video/BV1B7411m7LV/?p=3&t=9"}
        )

    async_client = httpx.AsyncClient(transport=httpx.MockTransport(redirect))
    with patch.object(listening_media_resolver.httpx, "AsyncClient", return_value=async_client):
        response = client.post(
            "/api/listening/resolve", json={"url": "https://b23.tv/ABC123?t=18.5"}
        )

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
    with patch.object(listening_media_resolver.httpx, "AsyncClient", return_value=async_client):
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
    with patch.object(listening_remote_captions.httpx, "AsyncClient", return_value=async_client):
        response = client.post(
            "/api/listening/captions",
            json={"url": "https://www.bilibili.com/video/BV1B7411m7LV/?p=2"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "language": "en",
        "cues": [{"start_seconds": 1.25, "text": "Hello there."}],
    }


@pytest.mark.parametrize(
    ("url", "provider", "title"),
    [
        ("https://youtu.be/TcHeUQ0XNf4?t=72", "youtube", "YouTube · TcHeUQ0XNf4"),
        ("https://www.bilibili.com/video/BV1B7411m7LV/?p=3", "bilibili", "Bilibili · BV1B7411m7LV"),
        (
            "https://example.com/Practice%20Audio.m4a?token=example",
            "audio-link",
            "Practice Audio.m4a",
        ),
    ],
)
def test_import_link_creates_a_reopenable_empty_conversation(client, url, provider, title):
    data = {"request_id": str(uuid4()), "url": url}
    response = client.post("/api/listening/sessions", data=data)
    assert response.status_code == 201
    saved = response.json()
    assert saved["media"]["provider"] == provider
    assert client.post("/api/listening/sessions", data=data).json() == saved

    history = client.get("/api/sessions").json()["sessions"]
    assert [(row["title"], row["message_count"]) for row in history] == [(title, 0)]
    conversation = client.get(f"/api/sessions/{saved['session_id']}").json()
    assert conversation["messages"] == []
    assert conversation["preferences"]["listening_media"] == saved["media"]


def test_concurrent_upload_retries_share_one_session_and_file(client, tmp_path):
    data = {"request_id": str(uuid4()), "kind": "audio"}

    def import_audio():
        return client.post(
            "/api/listening/sessions",
            data=data,
            files={"file": ("Practice.mp3", b"0123456789", "audio/mpeg")},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(import_audio), pool.submit(import_audio)
        first, second = first.result(), second.result()
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert len(list((tmp_path / "attachments").glob("*/*_media"))) == 1

    session_id = first.json()["session_id"]
    url = f"/api/listening/sessions/{session_id}/media"
    playback = client.get(url, headers={"Range": "bytes=2-5"})
    assert playback.status_code == 206
    assert playback.headers["content-type"] == "audio/mpeg"
    assert playback.content == b"2345"
    assert client.head(url).headers["content-length"] == "10"

    assert client.delete(f"/api/sessions/{session_id}").status_code == 200
    assert client.get(url).status_code == 404
    assert not list((tmp_path / "attachments").glob("*/*_media"))


def test_invalid_import_does_not_create_a_conversation(client):
    data = {"request_id": str(uuid4()), "kind": "video"}
    response = client.post(
        "/api/listening/sessions",
        data=data,
        files={"file": ("text.html", b"<html>", "text/html")},
    )
    assert response.status_code == 415
    assert client.get("/api/sessions").json()["sessions"] == []


def test_saved_caption_track_can_be_reloaded_replaced_and_removed(client, tmp_path):
    def create_session():
        response = client.post(
            "/api/listening/sessions",
            data={"request_id": str(uuid4()), "url": "https://example.com/practice.mp3"},
        )
        assert response.status_code == 201
        return response.json()["session_id"]

    session_id = create_session()
    url = f"/api/listening/sessions/{session_id}/captions"
    other_url = f"/api/listening/sessions/{create_session()}/captions"
    track = {
        "name": "lesson.VTT",
        "cues": [{"start_seconds": 1.25, "end_seconds": 2.5, "text": "Hello.\n你好。"}],
    }
    assert client.get(url).json() is None
    assert client.put(url, json=track).status_code == 204
    loaded = client.get(url)
    assert loaded.headers["Cache-Control"] == "private, no-store"
    assert loaded.json() == {**track, "offset_seconds": 0}
    assert client.get(other_url).json() is None

    shifted = {**track, "offset_seconds": -1.5}
    assert client.put(url, json=shifted).status_code == 204
    assert client.get(url).json() == shifted

    invalid = {**track, "cues": [{"start_seconds": 2, "end_seconds": 1, "text": "Invalid"}]}
    assert client.put(url, json=invalid).status_code == 422
    assert client.put(url, json={**track, "offset_seconds": 9999}).status_code == 422
    assert client.get(url).json() == shifted

    replacement = {**track, "name": "replacement.srt"}
    assert client.put(url, json=replacement).status_code == 204
    assert client.get(url).json() == {**replacement, "offset_seconds": 0}
    assert client.delete(url).status_code == 204
    assert client.delete(url).status_code == 204
    assert client.get(url).json() is None

    assert client.put(url, json=track).status_code == 204
    assert client.delete(f"/api/sessions/{session_id}").status_code == 200
    assert client.get(url).status_code == 404
    assert client.put(url, json=track).status_code == 404
    assert client.delete(url).status_code == 404
    assert not (tmp_path / "attachments" / session_id).exists()


def test_speech_analyses_persist_cache_and_clear_on_caption_replacement(
    client: TestClient, monkeypatch
) -> None:
    from deeptutor.services.listening_speech import ListeningSpeechAnalysis, SpeechAnalysisItem
    from deeptutor.services.llm.exceptions import LLMConfigError

    created = client.post(
        "/api/listening/sessions",
        data={"request_id": str(uuid4()), "url": "https://example.com/practice.mp3"},
    )
    assert created.status_code == 201
    session_id = created.json()["session_id"]
    captions_url = f"/api/listening/sessions/{session_id}/captions"
    speech_url = f"/api/listening/sessions/{session_id}/speech-analyses"

    track = {
        "name": "lesson.vtt",
        "cues": [
            {"start_seconds": 0.0, "end_seconds": 3.0, "text": "I'm gonna get a cup of coffee."}
        ],
    }
    assert client.put(captions_url, json=track).status_code == 204
    assert client.get(speech_url).json() == {"analyses": {}}

    calls = 0

    async def fake_analyze(sentence: str, **kwargs) -> ListeningSpeechAnalysis:
        nonlocal calls
        calls += 1
        return ListeningSpeechAnalysis(
            sentence=sentence,
            annotated_text="I'm ˘gonna ˈge~t‿˘a ˈcup‿˘o(f) ˈcoffee.",
            items=[
                SpeechAnalysisItem(
                    kind="linking",
                    target="get a",
                    pronunciation="/ˈɡedə/",
                    explanation="连读且 t 闪音化为轻 d。",
                )
            ],
            language=kwargs.get("language", "zh"),
            analyzed_at=f"2026-12-10T00:00:0{calls}Z",
        )

    monkeypatch.setattr(listening_analysis, "analyze_listening_sentence", fake_analyze)

    first = client.post(
        speech_url,
        json={"sentence": "I'm gonna  get a cup of coffee.", "language": "zh"},
    )
    assert first.status_code == 200
    assert first.json()["cached"] is False
    assert first.json()["key"] == "I'm gonna get a cup of coffee."
    assert calls == 1

    # Second call hits cache without invoking the LLM again.
    second = client.post(
        speech_url,
        json={"sentence": "I'm gonna get a cup of coffee.", "language": "zh"},
    )
    assert second.status_code == 200
    assert second.json()["cached"] is True
    assert calls == 1

    # Persisted GET returns the cached analysis.
    persisted = client.get(speech_url)
    assert persisted.status_code == 200
    assert "I'm gonna get a cup of coffee." in persisted.json()["analyses"]

    # force=True bypasses cache and updates it.
    forced = client.post(
        speech_url,
        json={"sentence": "I'm gonna get a cup of coffee.", "language": "zh", "force": True},
    )
    assert forced.status_code == 200
    assert forced.json()["cached"] is False
    assert calls == 2

    # Adjusting caption offset_seconds alone preserves cached speech analyses.
    assert client.put(captions_url, json={**track, "offset_seconds": 1.25}).status_code == 204
    assert "I'm gonna get a cup of coffee." in client.get(speech_url).json()["analyses"]

    # Replacing with a different subtitle track clears stale speech analyses.
    new_track = {
        "name": "other.vtt",
        "cues": [{"start_seconds": 0.0, "end_seconds": 2.0, "text": "Brand new line."}],
    }
    assert client.put(captions_url, json=new_track).status_code == 204
    assert client.get(speech_url).json() == {"analyses": {}}

    # Missing LLM config surfaces as HTTP 503.
    async def missing_llm(*_args, **_kwargs):
        raise LLMConfigError("no llm")

    monkeypatch.setattr(listening_analysis, "analyze_listening_sentence", missing_llm)
    failed = client.post(speech_url, json={"sentence": "Brand new line.", "language": "zh"})
    assert failed.status_code == 503


def _parse_sse_events(body: str) -> list[dict]:
    import json

    events: list[dict] = []
    for block in body.strip().split("\n\n"):
        data_lines = [line[5:].lstrip() for line in block.splitlines() if line.startswith("data:")]
        if data_lines:
            events.append(json.loads("\n".join(data_lines)))
    return events


def test_caption_translations_stream_persist_resume_and_clear(
    client: TestClient, monkeypatch
) -> None:
    from deeptutor.services.llm.exceptions import LLMConfigError

    created = client.post(
        "/api/listening/sessions",
        data={"request_id": str(uuid4()), "url": "https://example.com/practice.mp3"},
    )
    assert created.status_code == 201
    session_id = created.json()["session_id"]
    captions_url = f"/api/listening/sessions/{session_id}/captions"
    translations_url = f"/api/listening/sessions/{session_id}/translations"
    stream_url = f"{translations_url}/stream"

    track = {
        "name": "lesson.vtt",
        "cues": [
            {"start_seconds": 0.0, "end_seconds": 2.0, "text": "Hello world."},
            {"start_seconds": 2.0, "end_seconds": 4.0, "text": "How are you?"},
            {"start_seconds": 4.0, "end_seconds": 6.0, "text": "Nice to meet you."},
        ],
    }
    assert client.put(captions_url, json=track).status_code == 204
    assert client.get(translations_url).json()["translations"] == {}

    batches_seen: list[list[str]] = []

    async def fake_stream_translate_batch(sentences: list[str], **_kwargs):
        batches_seen.append(list(sentences))
        for idx, text in enumerate(sentences, start=1):
            yield idx, f"译:{text}"

    monkeypatch.setattr(listening_translation_jobs, "DEFAULT_TRANSLATION_BATCH_SIZE", 2)
    monkeypatch.setattr(
        listening_translation_jobs, "stream_translate_listening_batch", fake_stream_translate_batch
    )

    streamed = client.post(
        stream_url,
        json={
            "sentences": ["Hello  world.", "How are you?", "Hello world.", "Nice to meet you."],
            "target_language": "zh",
        },
    )
    assert streamed.status_code == 200
    assert streamed.headers["content-type"].startswith("text/event-stream")
    assert streamed.headers["content-encoding"] == "identity"
    assert "no-transform" in streamed.headers["cache-control"]
    events = _parse_sse_events(streamed.text)
    assert events == [
        {"type": "start", "total": 3, "completed": 0},
        {
            "type": "batch",
            "translations": {"Hello world.": "译:Hello world."},
            "completed": 1,
            "total": 3,
        },
        {
            "type": "batch",
            "translations": {"How are you?": "译:How are you?"},
            "completed": 2,
            "total": 3,
        },
        {
            "type": "batch",
            "translations": {"Nice to meet you.": "译:Nice to meet you."},
            "completed": 3,
            "total": 3,
        },
        {"type": "done", "total": 3, "completed": 3},
    ]
    assert batches_seen == [["Hello world.", "How are you?"], ["Nice to meet you."]]

    # Persisted GET returns all translations.
    persisted = client.get(translations_url)
    assert persisted.status_code == 200
    assert persisted.headers["Cache-Control"] == "private, no-store"
    assert persisted.json()["translations"] == {
        "Hello world.": "译:Hello world.",
        "How are you?": "译:How are you?",
        "Nice to meet you.": "译:Nice to meet you.",
    }
    assert persisted.json()["active"] is False

    # Re-streaming skips already translated lines without calling the LLM.
    resumed = client.post(
        stream_url,
        json={"sentences": ["Hello world.", "How are you?", "Nice to meet you."]},
    )
    assert _parse_sse_events(resumed.text) == [
        {"type": "start", "total": 3, "completed": 3},
        {"type": "done", "total": 3, "completed": 3},
    ]
    assert len(batches_seen) == 2

    # Adjusting offset_seconds preserves persisted translations.
    assert client.put(captions_url, json={**track, "offset_seconds": 0.5}).status_code == 204
    assert len(client.get(translations_url).json()["translations"]) == 3

    # Replacing captions clears stale translations.
    new_track = {
        "name": "other.vtt",
        "cues": [{"start_seconds": 0.0, "end_seconds": 2.0, "text": "Another line."}],
    }
    assert client.put(captions_url, json=new_track).status_code == 204
    assert client.get(translations_url).json()["translations"] == {}

    # Missing LLM model emits an error SSE event.
    async def missing_llm(*_args, **_kwargs):
        raise LLMConfigError("no llm")
        yield  # pragma: no cover

    monkeypatch.setattr(listening_translation_jobs, "stream_translate_listening_batch", missing_llm)
    errored = client.post(stream_url, json={"sentences": ["Another line."]})
    error_events = _parse_sse_events(errored.text)
    assert error_events[-1]["type"] == "error"
    assert error_events[-1]["code"] == "no_model"


def test_caption_translation_jobs_are_scoped_to_the_target_language(
    client: TestClient, monkeypatch
) -> None:
    import asyncio
    from threading import Event

    started = Event()
    release = Event()
    calls = []

    async def translate(sentences, *, target_language, **_kwargs):
        calls.append(target_language)
        if target_language == "zh":
            started.set()
            assert await asyncio.to_thread(release.wait, 10)
        yield 1, f"{target_language}-{sentences[0]}"

    monkeypatch.setattr(listening_translation_jobs, "stream_translate_listening_batch", translate)
    sid = client.post(
        "/api/listening/sessions",
        data={"request_id": str(uuid4()), "url": "https://example.com/practice.mp3"},
    ).json()["session_id"]
    url = f"/api/listening/sessions/{sid}/translations"

    def start(language):
        return client.post(
            f"{url}/stream", json={"sentences": ["hello"], "target_language": language}
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(start, "zh")
        try:
            assert started.wait(10)
            assert client.get(f"{url}?target_language=zh").json()["active"]
            assert not client.get(f"{url}?target_language=fr").json()["active"]
            assert "fr-hello" in start("FR").text
            assert client.post(f"{url}/cancel?target_language=fr").status_code == 204
            assert client.get(f"{url}?target_language=zh").json()["active"]
        finally:
            release.set()
        assert "zh-hello" in first.result().text

    assert client.get(url).json()["translations"] == {"hello": "fr-hello"}
    assert "zh-hello" in client.get(f"{url}/stream?target_language=zh").text
    assert start("zh").status_code == 200
    assert calls == ["zh", "fr"]
    assert client.get(url).json()["translations"] == {"hello": "zh-hello"}
    assert client.delete(url).status_code == 204
    for language in calls:
        assert client.get(f"{url}?target_language={language}").json()["translations"] == {}


def test_stream_translate_listening_batch_parses_chunks_and_skips_thinking(monkeypatch) -> None:
    import asyncio

    from deeptutor.services import listening_translation

    async def fake_stream(*_args, **_kwargs):
        chunks = [
            "<think>internal ",
            "reasoning</think>\n1|你好",
            "，世界。\n2|今天",
            "天气不错。",
        ]
        for chunk in chunks:
            yield chunk

    monkeypatch.setattr(listening_translation, "stream", fake_stream)

    async def _collect():
        return [
            item
            async for item in listening_translation.stream_translate_listening_batch(
                ["Hello, world.", "Nice weather today."]
            )
        ]

    assert asyncio.run(_collect()) == [(1, "你好，世界。"), (2, "今天天气不错。")]


def _parse_sse_events(body: str) -> list[dict]:
    import json

    events: list[dict] = []
    for block in body.split("\n\n"):
        lines = [line[5:].strip() for line in block.splitlines() if line.startswith("data:")]
        if lines:
            events.append(json.loads("\n".join(lines)))
    return events


def test_rebase_transcript_cues_preserves_sentence_timings_and_handles_untimed() -> None:
    from deeptutor.services.listening_transcription import rebase_transcript_cues
    from deeptutor.services.voice import TranscriptCue

    timed = rebase_transcript_cues(
        [
            TranscriptCue(1.2, 3.5, "Hello there.", timed=True),
            TranscriptCue(4.0, 4.0, "Zero duration cue.", timed=True),
        ],
        chunk_start=300.0,
        chunk_end=600.0,
    )
    assert len(timed) == 2
    assert timed[0].start_seconds == 301.2
    assert timed[0].end_seconds == 303.5
    assert timed[0].text == "Hello there."
    assert timed[1].start_seconds == 304.0
    assert timed[1].end_seconds > timed[1].start_seconds

    untimed = rebase_transcript_cues(
        [TranscriptCue(0.0, 0.0, "Fallback chunk text.", timed=False)],
        chunk_start=10.0,
        chunk_end=25.0,
    )
    assert len(untimed) == 1
    assert untimed[0].start_seconds == 10.0
    assert untimed[0].end_seconds == 25.0


def test_transcribe_local_media_generates_and_persists_caption_track(
    client: TestClient, monkeypatch
) -> None:
    from deeptutor.services.listening_transcription import RebasedCaptionCue

    created = client.post(
        "/api/listening/sessions",
        data={"request_id": str(uuid4()), "kind": "audio"},
        files={"file": ("lesson-01.mp3", b"ID3fakeaudio", "audio/mpeg")},
    )
    assert created.status_code == 201
    session_id = created.json()["session_id"]

    monkeypatch.setattr(
        listening_transcription_jobs, "probe_listening_stt_ready", lambda: STTConfig(model="test")
    )

    async def fake_transcribe(path, *, stem="listening", language=None, on_progress=None, **_kw):
        assert path.is_file()
        assert stem == "lesson-01"
        if on_progress:
            on_progress("extracting", 0, 0)
            on_progress("transcribing", 1, 2)
            on_progress("transcribing", 2, 2)
        return [
            RebasedCaptionCue(0.5, 2.4, "Welcome to the lesson."),
            RebasedCaptionCue(2.8, 5.1, "Let us begin."),
        ]

    monkeypatch.setattr(listening_transcription_jobs, "transcribe_media_file", fake_transcribe)

    resp = client.post(f"/api/listening/sessions/{session_id}/captions/transcribe/stream", json={})
    assert resp.status_code == 200
    events = _parse_sse_events(resp.text)
    done = [ev for ev in events if ev.get("type") == "done"]
    assert len(done) == 1
    assert done[0]["track"]["name"] == "lesson-01-asr.vtt"
    assert len(done[0]["track"]["cues"]) == 2

    saved = client.get(f"/api/listening/sessions/{session_id}/captions")
    assert saved.status_code == 200
    assert saved.json() == done[0]["track"]


def test_transcribe_audio_link_downloads_and_cleans_temp_file(
    client: TestClient, tmp_path, monkeypatch
) -> None:
    from deeptutor.services.listening_transcription import RebasedCaptionCue

    created = client.post(
        "/api/listening/sessions",
        data={"request_id": str(uuid4()), "url": "https://cdn.example.com/podcast/ep1.mp3"},
    )
    assert created.status_code == 201
    session_id = created.json()["session_id"]

    temp_audio = tmp_path / "downloaded.mp3"
    temp_audio.write_bytes(b"ID3remote")

    monkeypatch.setattr(
        listening_transcription_jobs, "probe_listening_stt_ready", lambda: STTConfig(model="test")
    )

    async def fake_download(url: str, **_kw):
        assert url == "https://cdn.example.com/podcast/ep1.mp3"
        return temp_audio

    async def fake_transcribe(path, **_kw):
        assert path == temp_audio
        return [RebasedCaptionCue(0.0, 3.0, "Podcast intro.")]

    monkeypatch.setattr(
        listening_transcription_jobs, "download_remote_audio_to_temp", fake_download
    )
    monkeypatch.setattr(listening_transcription_jobs, "transcribe_media_file", fake_transcribe)

    resp = client.post(f"/api/listening/sessions/{session_id}/captions/transcribe/stream", json={})
    assert resp.status_code == 200
    events = _parse_sse_events(resp.text)
    done = [ev for ev in events if ev.get("type") == "done"]
    assert len(done) == 1
    assert done[0]["track"]["name"] == "ep1-asr.vtt"
    assert not temp_audio.exists()


def test_transcribe_rejects_online_video_sources(client: TestClient) -> None:
    created = client.post(
        "/api/listening/sessions",
        data={"request_id": str(uuid4()), "url": "https://youtu.be/TcHeUQ0XNf4"},
    )
    assert created.status_code == 201
    session_id = created.json()["session_id"]

    resp = client.post(f"/api/listening/sessions/{session_id}/captions/transcribe/stream", json={})
    assert resp.status_code == 400


def test_transcribe_emits_error_when_stt_not_configured(client: TestClient, monkeypatch) -> None:
    from deeptutor.services.listening_transcription import ListeningTranscriptionError

    created = client.post(
        "/api/listening/sessions",
        data={"request_id": str(uuid4()), "kind": "audio"},
        files={"file": ("clip.mp3", b"ID3fakeaudio", "audio/mpeg")},
    )
    assert created.status_code == 201
    session_id = created.json()["session_id"]

    def fail_probe() -> None:
        raise ListeningTranscriptionError("stt_not_configured", "No STT model")

    monkeypatch.setattr(listening_transcription_jobs, "probe_listening_stt_ready", fail_probe)

    resp = client.post(f"/api/listening/sessions/{session_id}/captions/transcribe/stream", json={})
    assert resp.status_code == 200
    events = _parse_sse_events(resp.text)
    errors = [ev for ev in events if ev.get("type") == "error"]
    assert len(errors) == 1
    assert errors[0]["code"] == "stt_not_configured"


def test_platform_captions_survive_reopen_and_manual_replacement(client):
    url = "https://youtu.be/TcHeUQ0XNf4"
    saved = client.post(
        "/api/listening/sessions", data={"request_id": str(uuid4()), "url": url}
    ).json()
    session_id = saved["session_id"]
    payload = {"session_id": session_id, "url": saved["media"]["original_url"]}
    endpoint = "/api/listening/captions"
    track_url = f"/api/listening/sessions/{session_id}/captions"
    platform = listening_remote_captions.ListeningCaptions(
        language="en", cues=[{"start_seconds": 2, "text": "Platform"}]
    )
    with patch("deeptutor.api.routers.listening.captions.fetch_remote_captions") as fetch:
        fetch.return_value = platform
        first = client.post(endpoint, json=payload)
        assert first.json() == platform.model_dump(exclude_none=True)
        assert client.get(track_url).json() is None
        manual = {
            "name": "manual.vtt",
            "cues": [{"start_seconds": 1, "end_seconds": 3, "text": "Manual"}],
        }
        assert client.put(track_url, json=manual).status_code == 204
        assert client.get(track_url).json()["name"] == "manual.vtt"
        assert client.delete(track_url).status_code == 204
        assert client.post(endpoint, json=payload).json() == first.json()
        assert (
            client.post(
                endpoint, json={**payload, "url": "https://youtu.be/AAAAAAAAAAA"}
            ).status_code
            == 400
        )
        fetch.assert_awaited_once_with(payload["url"])


def test_platform_caption_errors_and_empty_results_allow_retry(client):
    from fastapi import HTTPException

    saved = client.post(
        "/api/listening/sessions",
        data={
            "request_id": str(uuid4()),
            "url": "https://www.bilibili.com/video/BV1B7411m7LV/?p=3",
        },
    ).json()
    payload = {"session_id": saved["session_id"], "url": saved["media"]["original_url"]}
    endpoint = "/api/listening/captions"
    with patch("deeptutor.api.routers.listening.captions.fetch_remote_captions") as fetch:
        fetch.side_effect = [
            HTTPException(502),
            listening_remote_captions.ListeningCaptions(),
            listening_remote_captions.ListeningCaptions(
                language="en", cues=[{"start_seconds": 0, "end_seconds": 2, "text": "Retry"}]
            ),
        ]
        assert client.post(endpoint, json=payload).status_code == 502
        assert client.post(endpoint, json=payload).json()["cues"] == []
        assert client.post(endpoint, json=payload).json()["cues"][0]["text"] == "Retry"
        assert client.post(endpoint, json=payload).json()["cues"][0]["end_seconds"] == 2
        assert fetch.await_count == 3


def test_dictation_progress(client: TestClient) -> None:
    data = {"request_id": str(uuid4()), "url": "https://youtu.be/TcHeUQ0XNf4"}
    session = client.post("/api/listening/sessions", data=data).json()
    session_id = session["session_id"]
    url = f"/api/listening/sessions/{session_id}/dictation"
    initial = client.get(url)
    assert initial.status_code == 200
    assert initial.headers["cache-control"] == "private, no-store"
    assert initial.json() is None

    row = dict(
        draft="a c",
        slots=["a", "", "c"],
        checked="a c",
        score=67,
        first_score=67,
        attempts=1,
        replays=2,
        revealed=False,
    )
    progress = {"current": 1, "track": "abc", "rows": {"1": row}}
    assert client.put(url, json=progress).status_code == 204

    loaded = client.get(url)
    assert loaded.status_code == 200
    assert loaded.json() == progress

    prefs = client.get(f"/api/sessions/{session_id}").json()["preferences"]
    assert "listening_dictation" not in prefs
    assert prefs["listening_media"] == session["media"]

    assert client.put(url, json={**progress, "current": -1}).status_code == 422
    assert client.put(url, json={**progress, "rows": {"-1": row}}).status_code == 422
    assert client.get("/api/listening/sessions/invalid/dictation").status_code == 404
    assert client.put("/api/listening/sessions/invalid/dictation", json=progress).status_code == 404


def test_interrupted_transcription_resumes_only_missing_chunks(client, monkeypatch):
    from deeptutor.services import listening_transcription as stt
    from deeptutor.services.voice import TranscriptCue, VoiceProviderError
    from deeptutor.services.voice.adapters import get_stt_adapter

    session_id = client.post(
        "/api/listening/sessions",
        data={"request_id": str(uuid4()), "kind": "audio"},
        files={"file": ("lecture.mp3", b"ID3test", "audio/mpeg")},
    ).json()["session_id"]
    captions = f"/api/listening/sessions/{session_id}/captions"
    endpoint = captions + "/transcribe/stream"
    monkeypatch.setenv("DEEPTUTOR_LISTENING_STT_CONCURRENCY", "1")
    monkeypatch.setattr(
        listening_transcription_jobs, "probe_listening_stt_ready", lambda: STTConfig(model="test")
    )
    calls = []

    async def extract(path, directory, seconds):
        return [(i * seconds, (i + 1) * seconds, bytes([i])) for i in range(3)]

    async def recognize(audio, config, **kwargs):
        calls.append(audio[0])
        assert config.language == "en"
        if len(calls) == 3:
            raise VoiceProviderError("internal error")
        return [TranscriptCue(0, 1, str(audio[0]))]

    monkeypatch.setattr(stt, "_extract_chunks", extract)
    monkeypatch.setattr(get_stt_adapter("openai_compat"), "transcribe_cues", recognize)

    def submit():
        return _parse_sse_events(client.post(endpoint, json={"language": "en"}).text)

    assert submit()[-1]["type"] == "error"
    assert client.get(captions).json() is None
    assert calls == [0, 1, 2]
    events = submit()
    assert calls == [0, 1, 2, 2]
    assert [e["completed"] for e in events if e["type"] == "progress" and e["total"]] == [
        0,
        1,
        2,
        3,
    ]
    assert events[-1]["type"] == "done"
    assert [c["start_seconds"] for c in client.get(captions).json()["cues"]] == [0, 300, 600]
    # The existing regenerate button starts fresh after a successful save.
    assert submit()[-1]["type"] == "done"
    assert calls == [0, 1, 2, 2, 0, 1, 2]
