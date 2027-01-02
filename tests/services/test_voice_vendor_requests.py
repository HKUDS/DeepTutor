"""What each speech vendor is actually sent, and how its answers are read."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from typing import Any

import aiohttp
import httpx
import pytest

from deeptutor.services.azure_openai import azure_openai_url
from deeptutor.services.config.provider_runtime import (
    TTS_PROVIDERS,
    resolve_tts_runtime_config,
)
from deeptutor.services.voice.adapters import get_tts_adapter, openai_realtime
from deeptutor.services.voice.adapters.dashscope import DashScopeSTTAdapter, _tts_url
from deeptutor.services.voice.adapters.mistral import MistralSTTAdapter, MistralTTSAdapter
from deeptutor.services.voice.adapters.openai_compat import (
    OpenAICompatSTTAdapter,
    OpenAICompatTTSAdapter,
)
from deeptutor.services.voice.adapters.xai import XaiSTTAdapter
from deeptutor.services.voice.audio import pcm_to_wav
from deeptutor.services.voice.base import (
    BaseTTSAdapter,
    VoiceProviderError,
    VoiceProviderHTTPError,
)
from deeptutor.services.voice.config import STTConfig, TTSConfig
from deeptutor.services.voice.options import voice_model_options
from deeptutor.services.voice.segments import (
    MAX_SPOKEN_CHARS,
    join_audio,
    split_for_speech,
    stream_segments,
    synthesize_segments,
)


@pytest.fixture
def http(monkeypatch):
    """Answer every request with ``http.reply`` and keep what was sent."""
    sent: list[httpx.Request] = []
    state = SimpleNamespace(sent=sent, reply=lambda request: httpx.Response(200, content=b"ID3"))

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return state.reply(request)

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handle), **kw),
    )
    return state


def tts(**values: Any) -> TTSConfig:
    return TTSConfig(
        **{"model": "speech", "api_key": "k", "base_url": "https://speech.example/v1", **values}
    )


def stt(**values: Any) -> STTConfig:
    return STTConfig(
        **{"model": "listen", "api_key": "k", "base_url": "https://speech.example/v1", **values}
    )


# ── long text ─────────────────────────────────────────────────────────────


def test_long_text_is_cut_between_sentences_and_nothing_is_lost():
    text = "第一句话在这里。第二句话也在这里！第三句比较长，中间有逗号，但是没有结束？最后一句。"
    pieces = split_for_speech(text, tts(max_input_chars=20))
    assert "".join(pieces) == text
    assert all(len(piece) <= 20 for piece in pieces)
    assert pieces[0] == "第一句话在这里。第二句话也在这里！"


def test_wide_characters_use_up_more_of_the_limit():
    assert len(split_for_speech("字" * 100, tts(max_input_chars=100))) == 1
    assert len(split_for_speech("字" * 100, tts(max_input_chars=100, wide_char_cost=2))) == 2
    assert len(split_for_speech("a" * 100, tts(max_input_chars=100, wide_char_cost=2))) == 1


def test_a_decimal_point_is_not_a_sentence_end():
    pieces = split_for_speech("The value is 3.14159 and it stays whole", tts(max_input_chars=20))
    assert not any(piece.endswith("3.") for piece in pieces)


def test_text_far_beyond_one_reading_is_refused():
    with pytest.raises(ValueError, match="limited to"):
        split_for_speech("a" * (MAX_SPOKEN_CHARS + 1), tts())


class Echo(BaseTTSAdapter):
    """Speaks a text as its own bytes in a WAV file."""

    def __init__(self) -> None:
        self.formats: list[str] = []

    def stream_pcm(self, text, config):
        async def chunks():
            yield text.encode()

        return chunks()

    async def synthesize(self, text, config):
        self.formats.append(config.response_format)
        return pcm_to_wav(text.encode()), "audio/wav"


@pytest.mark.asyncio
async def test_pieces_are_joined_in_order_into_one_wav():
    adapter = Echo()
    audio, content_type = await synthesize_segments(
        adapter, ["aaaa", "bbbb", "cccc"], tts(response_format="opus")
    )
    assert content_type == "audio/wav"
    assert audio == pcm_to_wav(b"aaaabbbbcccc")
    assert adapter.formats == ["wav"] * 3  # Opus files cannot be joined.
    await synthesize_segments(adapter, ["aaaa"], tts(response_format="opus"))
    assert adapter.formats[-1] == "opus"


@pytest.mark.asyncio
async def test_pieces_stream_one_after_another():
    stream = stream_segments(Echo(), ["ab", "cd"], tts())
    assert stream is not None
    assert [chunk async for chunk in stream] == [b"ab", b"cd"]


@pytest.mark.asyncio
async def test_negotiated_mp3_keeps_every_piece_and_removes_duration_tags(monkeypatch):
    from deeptutor.services import voice

    frame = b"\xff\xfb\x90\x00" + bytes(413)
    info = b"\xff\xfb\x90\x00" + bytes(32) + b"Info" + bytes(377)
    tag = b"ID3\x04\x00\x00\x00\x00\x00\x02xx"
    requests = []
    finished = []

    class Reader(Echo):
        async def stream_mp3(self, text, config):
            requests.append(text)
            yield tag[:4]
            yield tag[4:] + info + frame[:-2] + text.encode()
            yield b"TAG" + bytes(125)
            finished.append(text)

    config = tts(max_input_chars=2)
    monkeypatch.setattr(voice, "_prepare_speech", lambda text, **_: (Reader(), text, config))
    stream = await voice.synthesize_for_playback("abcd", stream_mp3=True)
    first = await anext(stream)
    assert first and requests == ["ab"] and not finished
    assert first + b"".join([chunk async for chunk in stream]) == (
        frame[:-2] + b"ab" + frame[:-2] + b"cd"
    )
    assert finished == ["ab", "cd"]


def test_joined_mp3_drops_the_tags_that_state_the_first_length():
    frame = b"\xff\xfb\x90\x00" + b"\0" * 413
    info = b"\xff\xfb\x90\x00" + b"\0" * 32 + b"Info" + b"\0" * 377
    tag = b"ID3\x04\x00\x00\x00\x00\x00\x02xx"
    audio, content_type = join_audio(
        [(tag + info + frame, "audio/mpeg"), (tag + info + frame, "audio/mpeg")]
    )
    assert audio == frame * 2 and content_type == "audio/mpeg"


def test_streamed_wav_without_a_length_still_joins():
    whole = pcm_to_wav(b"abcd")
    streamed = whole[:40] + b"\xff\xff\xff\xff" + whole[44:]
    assert join_audio([(streamed, "audio/wav"), (whole, "audio/wav")])[0] == pcm_to_wav(b"abcdabcd")


def test_formats_that_cannot_be_joined_say_so():
    with pytest.raises(VoiceProviderError, match="WAV or MP3"):
        join_audio([(b"OggS", "audio/ogg"), (b"OggS", "audio/ogg")])


# ── OpenAI Realtime ───────────────────────────────────────────────────────


class Realtime:
    """A Realtime socket that answers a script of events."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        self.events = events
        self.sent: list[dict[str, Any]] = []
        self.url = ""
        self.headers: dict[str, str] = {}

    def ws_connect(self, url, *, headers, heartbeat):
        self.url, self.headers = url, headers
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def send_str(self, value: str) -> None:
        self.sent.append(json.loads(value))

    async def __aiter__(self):
        for event in self.events:
            yield SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(event))


def audio_event(samples: bytes) -> dict[str, Any]:
    return {
        "type": "response.output_audio.delta",
        "delta": base64.b64encode(samples).decode(),
    }


def realtime(monkeypatch, *events: dict[str, Any]) -> Realtime:
    socket = Realtime([{"type": "session.created"}, {"type": "session.updated"}, *events])
    monkeypatch.setattr(openai_realtime.aiohttp, "ClientSession", lambda **_: socket)
    return socket


REALTIME = {
    "model": "gpt-realtime-2.1-mini",
    "base_url": "https://api.openai.com/v1",
    "response_format": "wav",
    "voice": "marin",
}


@pytest.mark.asyncio
async def test_realtime_model_reads_the_text_over_its_socket(monkeypatch):
    done = {"type": "response.done", "response": {"status": "completed"}}
    socket = realtime(monkeypatch, audio_event(b"ab"), audio_event(b"cd"), done)
    config = tts(**REALTIME, speed=1.2, instructions="Calm")
    audio = await get_tts_adapter("openai_tts").synthesize("What is 1+1?", config)

    assert audio == (pcm_to_wav(b"abcd"), "audio/wav")
    assert socket.url == "wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1-mini"
    assert socket.headers == {"Authorization": "Bearer k"}
    session = socket.sent[0]["session"]
    assert session["audio"]["output"] == {
        "format": {"type": "audio/pcm", "rate": 24000},
        "voice": "marin",
        "speed": 1.2,
    }
    assert "exactly as written" in session["instructions"]
    assert session["instructions"].endswith("Calm")
    assert socket.sent[1]["response"]["input"][0]["content"][0]["text"] == "What is 1+1?"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "event,reason",
    [
        ({"type": "error", "error": {"message": "bad voice"}}, "bad voice"),
        (
            {
                "type": "response.done",
                "response": {
                    "status": "incomplete",
                    "status_details": {"reason": "max_output_tokens"},
                },
            },
            "max_output_tokens",
        ),
        ({"type": "response.done", "response": {"status": "completed"}}, "empty audio"),
        ({"type": "rate_limits.updated"}, "before finishing"),
    ],
)
async def test_an_unfinished_realtime_reading_is_an_error(monkeypatch, event, reason):
    realtime(monkeypatch, event)
    with pytest.raises(VoiceProviderError, match=reason):
        await get_tts_adapter("openai_tts").synthesize("Hello", tts(**REALTIME))


@pytest.mark.asyncio
async def test_other_openai_models_keep_the_speech_endpoint(http):
    audio = await get_tts_adapter("openai_tts").synthesize("Hello", tts(model="tts-1"))
    assert audio[0] == b"ID3"
    assert http.sent[0].url == "https://speech.example/v1/audio/speech"


def test_retiring_openai_models_say_when_they_stop():
    for model in ("gpt-4o-mini-tts", "tts-1", "tts-1-hd"):
        note = voice_model_options("openai", "tts", model)["configuration_note"]
        assert "January 6, 2027" in note
        assert "configuration_note" not in voice_model_options("azure_openai", "tts", model)
    assert TTS_PROVIDERS["openai"].default_model == "gpt-realtime-2.1-mini"


# ── OpenAI-compatible endpoints ───────────────────────────────────────────


@pytest.mark.parametrize(
    "base_url,api_version,expected",
    [
        ("https://r.openai.azure.com", None, "https://r.openai.azure.com/openai/v1/audio/speech"),
        (
            "https://r.openai.azure.com/openai/v1/",
            "preview",
            "https://r.openai.azure.com/openai/v1/audio/speech",
        ),
        (
            "https://r.openai.azure.com",
            "2025-04-01-preview",
            "https://r.openai.azure.com/openai/deployments/my%20tts/audio/speech"
            "?api-version=2025-04-01-preview",
        ),
        (
            "https://r.openai.azure.com/openai/deployments/d/audio/speech?api-version=1",
            "2",
            "https://r.openai.azure.com/openai/deployments/d/audio/speech?api-version=1",
        ),
    ],
)
def test_azure_addresses(base_url, api_version, expected):
    url = azure_openai_url(base_url, "audio/speech", deployment="my tts", api_version=api_version)
    assert url == expected


@pytest.mark.asyncio
async def test_azure_speech_reaches_the_users_deployment(http):
    config = {"provider_name": "azure_openai", "base_url": "https://r.openai.azure.com"}
    await OpenAICompatTTSAdapter().synthesize("Hi", tts(**config, api_version="2025-04-01"))
    http.reply = lambda request: httpx.Response(200, json={"text": "hi"})
    await OpenAICompatSTTAdapter().transcribe(b"a", stt(**config, api_version="2025-04-01"))
    assert [request.url.path for request in http.sent] == [
        "/openai/deployments/speech/audio/speech",
        "/openai/deployments/listen/audio/transcriptions",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b'{"error": "no quota"}', b"<html>login</html>", b""])
async def test_a_message_sent_as_audio_is_an_error(http, body):
    http.reply = lambda request: httpx.Response(200, content=body)
    with pytest.raises(VoiceProviderError):
        await OpenAICompatTTSAdapter().synthesize("Hi", tts())


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 429, 500])
async def test_timed_transcripts_do_not_retry_what_cannot_work(http, status):
    http.reply = lambda request: httpx.Response(status, json={"error": "no"})
    with pytest.raises(VoiceProviderHTTPError):
        await OpenAICompatSTTAdapter().transcribe_cues(b"audio", stt())
    assert len(http.sent) == 1


@pytest.mark.asyncio
async def test_untimed_text_in_the_first_answer_is_not_bought_twice(http):
    http.reply = lambda request: httpx.Response(200, json={"text": "Hello."})
    cues = await OpenAICompatSTTAdapter().transcribe_cues(b"audio", stt())
    assert [(cue.text, cue.timed) for cue in cues] == [("Hello.", False)]
    assert len(http.sent) == 1


# ── DashScope ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "host,model,allowed",
    [
        ("dashscope.aliyuncs.com", "qwen-audio-3.0-tts-plus", True),
        ("dashscope-intl.aliyuncs.com", "qwen-audio-3.1-tts-flash", True),
        ("w.ap-southeast-1.maas.aliyuncs.com", "qwen-audio-3.1-tts-plus", True),
        ("w.eu-central-1.maas.aliyuncs.com", "qwen-audio-3.1-tts-flash", True),
        ("w.eu-central-1.maas.aliyuncs.com", "qwen-audio-3.1-tts-plus", False),
        ("dashscope-us.aliyuncs.com", "qwen-audio-3.1-tts-flash", False),
        ("dashscope-us.aliyuncs.com", "qwen3-tts-flash", True),
        ("gateway.example", "qwen-audio-3.1-tts-plus", True),
    ],
)
def test_qwen_audio_regions(host, model, allowed):
    config = tts(model=model, base_url=f"https://{host}/api/v1")
    if allowed:
        assert _tts_url(config).startswith(f"https://{host}/")
    else:
        with pytest.raises(ValueError, match="not available in the region"):
            _tts_url(config)


@pytest.mark.asyncio
async def test_paraformer_keeps_only_finished_sentences():
    def result(text, end, task="t"):
        sentence = {"text": text, "sentence_end": end}
        return {
            "header": {"event": "result-generated", "task_id": task},
            "payload": {"output": {"sentence": sentence}},
        }

    script = [
        result("今天", False),
        result("别的任务。", True, task="other"),
        result("今天天气", False),
        result("今天天气很好。", True),
        result("我们", False),
        result("我们出门", False),
        {"header": {"event": "task-finished", "task_id": "t"}, "payload": {"output": {}}},
    ]

    class Socket:
        async def receive(self):
            data = script.pop(0)
            return SimpleNamespace(
                type=aiohttp.WSMsgType.TEXT, data=json.dumps(data), json=lambda: data
            )

    text = await DashScopeSTTAdapter()._read_transcript(Socket(), "t")
    assert text == "今天天气很好。我们出门"


# ── xAI, Mistral, Zhipu, StepFun ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_xai_formats_only_a_stated_language(http):
    http.reply = lambda request: httpx.Response(200, json={"text": "ok"})
    await XaiSTTAdapter().transcribe(b"a", stt(language="fr"))
    await XaiSTTAdapter().transcribe(b"a", stt())
    assert b'name="format"' in http.sent[0].content
    assert b'name="format"' not in http.sent[1].content


@pytest.mark.asyncio
async def test_mistral_sends_the_language_and_requires_a_voice(http):
    config = {"model": "voxtral-mini-tts-3-0", "language": "fr"}
    with pytest.raises(VoiceProviderError, match="voice"):
        await MistralTTSAdapter().synthesize("Bonjour", tts(**config))
    assert not http.sent
    await MistralTTSAdapter().synthesize("Bonjour", tts(**config, voice="eve"))
    assert json.loads(http.sent[0].content)["language"] == "fr"


@pytest.mark.asyncio
async def test_mistral_cues_carry_times_and_fall_back_to_text(http):
    timed = {"text": "a b", "segments": [{"start": 0, "end": 1.5, "text": "a b"}]}
    http.reply = lambda request: httpx.Response(200, json=timed)
    cues = await MistralSTTAdapter().transcribe_cues(b"a", stt())
    assert [(cue.end_seconds, cue.timed) for cue in cues] == [(1.5, True)]
    assert b'name="timestamp_granularities"' in http.sent[0].content

    http.reply = lambda request: (
        httpx.Response(422, json={"message": "unsupported"})
        if b"timestamp_granularities" in request.content
        else httpx.Response(200, json={"text": "plain"})
    )
    cues = await MistralSTTAdapter().transcribe_cues(b"a", stt())
    assert [(cue.text, cue.timed) for cue in cues] == [("plain", False)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "binding,model,url",
    [
        ("zhipuai", "glm-tts", "https://open.bigmodel.cn/api/paas/v4/audio/speech"),
        ("stepfun", "stepaudio-3-tts", "https://api.stepfun.com/v1/audio/speech"),
    ],
)
async def test_added_vendors_speak_through_the_common_protocol(http, binding, model, url):
    row = {"id": "m", "model": model, "voice": "v"}
    profile = {"id": "p", "binding": binding, "api_key": "k", "models": [row]}
    config = resolve_tts_runtime_config(
        {
            "services": {
                "tts": {"active_profile_id": "p", "active_model_id": "m", "profiles": [profile]}
            }
        }
    )
    await get_tts_adapter(config.adapter).synthesize("你好", config)
    assert str(http.sent[0].url) == url
    assert json.loads(http.sent[0].content)["voice"] == "v"
