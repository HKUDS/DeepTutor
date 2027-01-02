"""Voice services — text-to-speech and speech-to-text.

Public facade used by the API router and the config test runner. Config is
resolved from the model catalog (``services.tts`` / ``services.stt``) exactly
like embedding/LLM, so voice providers are configured through the same
Settings catalog UI.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass, replace
import re
from typing import Any

from deeptutor.services.voice.adapters import get_stt_adapter, get_tts_adapter
from deeptutor.services.voice.base import (
    BaseTTSAdapter,
    TranscriptCue,
    VoiceProviderError,
    strip_markdown_for_speech,
    synthesize_with_timeout,
)
from deeptutor.services.voice.config import STTConfig, TTSConfig
from deeptutor.services.voice.replay import read_aloud_cache, replay_key
from deeptutor.services.voice.segments import (
    MAX_SPOKEN_CHARS,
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


SpeechClip = tuple[bytes, str, bool]


@dataclass(frozen=True)
class SpeechClips:
    """Independently playable audio clips for a file-only provider."""

    chunks: AsyncGenerator[SpeechClip, None]


def stream_speech(
    text: str,
    *,
    voice: str | None = None,
    response_format: str | None = None,
    replay_for_user: str | None = None,
) -> SpeechClips:
    """Prepare a segmented read-aloud request using the configured audio format."""
    adapter, prepared, config = _prepare_speech(text, voice=voice, response_format=response_format)
    return SpeechClips(_speech_clips(adapter, prepared, config, replay_for_user))


async def _speech_clips(
    adapter: BaseTTSAdapter,
    prepared: str,
    config: TTSConfig,
    replay_for_user: str | None,
) -> AsyncGenerator[SpeechClip, None]:
    opening, remaining = _split_opening_clip(prepared)
    # Keep each request below both the provider limit and the long-response
    # timeout threshold. Respect weighted costs for non-ASCII input.
    if len(prepared) > MAX_SPOKEN_CHARS:
        split_for_speech(prepared, config)  # enforce the whole-message limit
    clips = split_for_speech(opening, config)
    if remaining:
        continuation = replace(config, max_input_chars=min(config.max_input_chars, 720))
        clips.extend(split_for_speech(remaining, continuation))
    for index, clip in enumerate(clips):
        key = (
            b"playback:clip:" + replay_key(replay_for_user, clip, config)
            if replay_for_user is not None
            else None
        )
        audio = read_aloud_cache.get(key) if key is not None else None
        if audio is None:
            audio = await synthesize_with_timeout(adapter, clip, config)
            if key is not None:
                read_aloud_cache.put(key, audio)
        yield audio[0], audio[1], index == len(clips) - 1


_OPENING_CLIP_CHARS = 240
_SENTENCE_END = re.compile(r"[。！？]|[.!?](?=\s)")


def _split_opening_clip(prepared: str) -> tuple[str, str]:
    if len(prepared) <= _OPENING_CLIP_CHARS:
        return prepared, ""
    window = prepared[:_OPENING_CLIP_CHARS]
    boundary = _SENTENCE_END.search(window)
    if boundary:
        cut = boundary.end()
    else:
        cut = max(window.rfind(" "), window.rfind("\n"))
        if cut <= _OPENING_CLIP_CHARS // 2:
            cut = _OPENING_CLIP_CHARS
    return prepared[:cut].rstrip(), prepared[cut:].lstrip()


async def synthesize_for_playback(
    text: str,
    *,
    voice: str | None = None,
    replay_for_user: str | None = None,
    stream_mp3: bool = False,
    opening_clips: bool = False,
) -> AsyncGenerator[bytes, None] | SpeechClips | tuple[bytes, str]:
    """Stream playback, optionally splitting audio for file-only adapters."""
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
    stream = stream_segments(adapter, pieces, config, stream_mp3=stream_mp3)
    if stream is None:
        if opening_clips:
            return SpeechClips(_speech_clips(adapter, prepared, config, replay_for_user))
        result = await synthesize_segments(adapter, pieces, config)
        if key is not None:
            read_aloud_cache.put(key, result)
        return result
    if key is None:
        return stream

    async def capture() -> AsyncGenerator[bytes, None]:
        audio: bytearray | None = bytearray()
        max_bytes = read_aloud_cache.max_bytes - (0 if stream_mp3 else 44)
        async with aclosing(stream):
            async for chunk in stream:
                if audio is not None:
                    if len(audio) + len(chunk) <= max_bytes:
                        audio.extend(chunk)
                    else:
                        audio = None
                yield chunk
        if audio:
            if stream_mp3:
                read_aloud_cache.put(key, (bytes(audio), "audio/mpeg"))
            else:
                wav = _pcm16_to_wav(bytes(audio), sample_rate=PLAYBACK_SAMPLE_RATE, channels=1)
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
    return await adapter.transcribe(audio, config, filename=filename, content_type=content_type)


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
    return await adapter.transcribe_cues(
        audio, config, filename=filename, content_type=content_type
    )


__all__ = [
    "TranscriptCue",
    "VoiceProviderError",
    "TTSConfig",
    "STTConfig",
    "synthesize_speech",
    "synthesize_for_playback",
    "SpeechClip",
    "SpeechClips",
    "stream_speech",
    "transcribe_audio",
    "transcribe_audio_cues",
    "strip_markdown_for_speech",
]
