"""Voice services — text-to-speech and speech-to-text.

Public facade used by the API router and the config test runner. Config is
resolved from the model catalog (``services.tts`` / ``services.stt``) exactly
like embedding/LLM, so voice providers are configured through the same
Settings catalog UI.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

from deeptutor.services.voice.adapters import get_stt_adapter, get_tts_adapter
from deeptutor.services.voice.base import (
    BaseTTSAdapter,
    TranscriptCue,
    VoiceProviderError,
    speech_meter,
    strip_markdown_for_speech,
)
from deeptutor.services.voice.config import STTConfig, TTSConfig
from deeptutor.services.voice.replay import read_aloud_cache, replay_key
from deeptutor.services.voice.segments import (
    split_for_speech,
    stream_segments,
    synthesize_segments,
)


def _math_speak_from_settings() -> bool:
    """Read the Math Speak UI preference; default on if settings are unavailable."""
    try:
        from deeptutor.services.settings.interface_settings import get_ui_settings

        return bool(get_ui_settings().get("voice_math_speak", True))
    except Exception:
        return True


def _prepare_speech(
    text: str,
    *,
    catalog: dict[str, Any] | None = None,
    voice: str | None = None,
    response_format: str | None = None,
    strip_markdown: bool = True,
    math_speak: bool | None = None,
) -> tuple[BaseTTSAdapter, str, TTSConfig]:
    from deeptutor.services.config.provider_runtime import resolve_tts_runtime_config

    config = resolve_tts_runtime_config(catalog=catalog)
    if voice:
        config.voice = voice
    if response_format:
        config.response_format = response_format
    speak_math = _math_speak_from_settings() if math_speak is None else math_speak
    prepared = (
        strip_markdown_for_speech(text, math_speak=speak_math, language=config.language)
        if strip_markdown
        else text.strip()
    )
    if not prepared:
        raise VoiceProviderError("Nothing to speak after cleaning the text.")
    return get_tts_adapter(config.adapter), prepared, config


async def synthesize_speech(
    text: str,
    *,
    catalog: dict[str, Any] | None = None,
    voice: str | None = None,
    response_format: str | None = None,
    strip_markdown: bool = True,
    math_speak: bool | None = None,
    replay_for_user: str | None = None,
) -> tuple[bytes, str]:
    """Synthesize a complete audio file using the active TTS catalog selection."""
    adapter, prepared, config = _prepare_speech(
        text,
        catalog=catalog,
        voice=voice,
        response_format=response_format,
        strip_markdown=strip_markdown,
        math_speak=math_speak,
    )
    key = replay_key(replay_for_user, prepared, config) if replay_for_user is not None else None
    if key is not None and (cached := read_aloud_cache.get(key)) is not None:
        return cached
    audio = await synthesize_segments(adapter, split_for_speech(prepared, config), config)
    if key is not None:
        read_aloud_cache.put(key, audio)
    return audio


async def synthesize_for_playback(
    text: str,
    *,
    voice: str | None = None,
    replay_for_user: str | None = None,
) -> AsyncGenerator[bytes, None] | tuple[bytes, str]:
    """Stream first playback, caching only complete audio for the same listener."""
    from contextlib import aclosing

    from .audio import _pcm16_to_wav
    from .base import PLAYBACK_SAMPLE_RATE

    adapter, prepared, config = _prepare_speech(text, voice=voice)
    key = None
    if replay_for_user is not None:
        key = b"playback:" + replay_key(replay_for_user, prepared, config)
        if (cached := read_aloud_cache.get(key)) is not None:
            return cached
    pieces = split_for_speech(prepared, config)
    stream = stream_segments(adapter, pieces, config)
    if stream is None:
        result = await synthesize_segments(adapter, pieces, config)
        if key is not None:
            read_aloud_cache.put(key, result)
        return result
    if key is None:
        return stream

    async def capture() -> AsyncGenerator[bytes, None]:
        pcm: bytearray | None = bytearray()
        async with aclosing(stream):
            async for chunk in stream:
                if pcm is not None:
                    if len(pcm) + len(chunk) + 44 <= read_aloud_cache.max_bytes:
                        pcm.extend(chunk)
                    else:
                        pcm = None
                yield chunk
        if pcm:
            wav = _pcm16_to_wav(bytes(pcm), sample_rate=PLAYBACK_SAMPLE_RATE, channels=1)
            read_aloud_cache.put(key, (wav, "audio/wav"))

    return capture()


async def transcribe_audio(
    audio: bytes,
    *,
    catalog: dict[str, Any] | None = None,
    filename: str = "audio.webm",
    content_type: str = "application/octet-stream",
    language: str | None = None,
) -> str:
    """Transcribe ``audio`` using the active STT catalog selection."""
    from deeptutor.services.config.provider_runtime import resolve_stt_runtime_config

    config = resolve_stt_runtime_config(catalog=catalog)
    if language:
        config.language = language
    adapter = get_stt_adapter(config.adapter)
    return await _counted_transcription(
        config,
        audio,
        lambda: adapter.transcribe(audio, config, filename=filename, content_type=content_type),
    )


async def transcribe_audio_cues(
    audio: bytes,
    *,
    catalog: dict[str, Any] | None = None,
    filename: str = "audio.webm",
    content_type: str = "application/octet-stream",
    language: str | None = None,
) -> list[TranscriptCue]:
    """Transcribe ``audio`` into timed cues using the active STT selection.

    Providers that cannot report timings answer with a single untimed cue, so
    the caller decides how to place it rather than losing the transcript.
    """
    from deeptutor.services.config.provider_runtime import resolve_stt_runtime_config

    config = resolve_stt_runtime_config(catalog=catalog)
    if language:
        config.language = language
    adapter = get_stt_adapter(config.adapter)
    return await _counted_transcription(
        config,
        audio,
        lambda: adapter.transcribe_cues(
            audio, config, filename=filename, content_type=content_type
        ),
    )


async def _counted_transcription(
    config: STTConfig, audio: bytes, request: Callable[[], Awaitable[Any]]
) -> Any:
    """Run one speech-to-text request and count it in the account's usage ledger."""
    from deeptutor.services.llm.service_usage import BYTES

    meter = speech_meter("stt", config)
    try:
        result = await request()
    except BaseException:
        meter.finish(status="failed")
        raise
    meter.finish(units={BYTES: len(audio)})
    return result


__all__ = [
    "TranscriptCue",
    "VoiceProviderError",
    "TTSConfig",
    "STTConfig",
    "synthesize_speech",
    "synthesize_for_playback",
    "transcribe_audio",
    "transcribe_audio_cues",
    "strip_markdown_for_speech",
]
