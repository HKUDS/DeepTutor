"""Voice-over for video lessons: speak each scene's narration and time its captions.

Speech comes from the text-to-speech provider chosen in Settings when it is not Edge
(any provider ``synthesize_speech`` supports, e.g. OpenAI, a local OpenAI-compatible
Kokoro or Piper server, MiniMax), and otherwise from edge-tts (the free read-aloud
voices behind Microsoft Edge; no API key). When both fail, a scene keeps its captions,
timed from an estimated speaking rate, and plays silently.

Re-recording a saved lesson (``record``) is stricter: it speaks only with the voice
selected in Settings and reports a scene that voice cannot speak instead of falling back.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import importlib.util
import json
import logging
import math
import re
import shutil

from deeptutor.utils.process import no_window_kwargs

logger = logging.getLogger(__name__)

FPS = 30
VOICES = {"zh": "zh-CN-XiaoxiaoNeural", "en": "en-US-AvaNeural"}
SPEAK_TIMEOUT_S = 60
_CHARS_PER_SECOND = {"zh": 4.2, "en": 15.0}
_MP3_BYTES_PER_SECOND = 48_000 / 8  # edge-tts streams 24 kHz, 48 kbit/s mono mp3
_TICKS_PER_SECOND = 10_000_000  # edge-tts boundary offsets are in 100 ns units
_PARALLEL = 4
_PCM_RATE = 24_000
_PCM_BYTES_PER_SECOND = _PCM_RATE * 2  # 16-bit mono
_SENTENCE_GAP = bytes(int(_PCM_BYTES_PER_SECOND * 0.15) // 2 * 2)  # 0.15 s of silence
_SENTENCE_END = re.compile(r"(?<=[。！？；!?])|(?<=[.;])\s+")


@dataclass
class NarrationLine:
    id: str
    text: str


@dataclass
class Clip:
    text: str
    frames: int
    captions: list[tuple[int, str]]
    audio: bytes | None = None


def _lang(language: str) -> str:
    return "zh" if language.startswith("zh") else "en"


def estimate(text: str, language: str) -> Clip:
    """Silent clip: captions spaced by an average speaking rate."""
    rate = _CHARS_PER_SECOND[_lang(language)]
    at, captions = 0.0, []
    for sentence in (s.strip() for s in _SENTENCE_END.split(text)):
        if sentence:
            captions.append((round(at * FPS), sentence))
            at += len(sentence) / rate
    return Clip(text, max(1, math.ceil(at * FPS)), captions or [(0, text)])


async def speak(text: str, voice: str) -> Clip:
    import edge_tts

    audio = bytearray()
    captions: list[tuple[int, str]] = []
    async for chunk in edge_tts.Communicate(text, voice).stream():
        if chunk["type"] == "audio":
            audio += chunk["data"]
        elif chunk["type"] == "SentenceBoundary":
            captions.append((round(chunk["offset"] / _TICKS_PER_SECOND * FPS), chunk["text"]))
    if not audio:
        raise RuntimeError("edge-tts returned no audio")
    frames = math.ceil(len(audio) / _MP3_BYTES_PER_SECOND * FPS)
    return Clip(text, frames, captions or [(0, text)], bytes(audio))


def _configured_voice(language: str) -> str | None:
    """The Edge voice chosen in Settings > Text-to-Speech, when it speaks this language."""
    try:
        from deeptutor.services.config.provider_runtime import resolve_tts_runtime_config

        config = resolve_tts_runtime_config()
    except Exception:
        return None
    return _edge_voice(config, language)


def _edge_voice(config: object, language: str) -> str | None:
    voice = getattr(config, "voice", "") or ""
    if getattr(config, "provider_name", "") != "edge" or not voice:
        return None
    # Compare against the lesson's own language, not ``_lang``: that collapses
    # every non-Chinese language to "en", so a French lesson would reject a
    # configured ``fr-FR`` voice and accept an ``en-US`` one instead.
    base = (language or "").strip().lower().replace("_", "-").split("-", 1)[0]
    return voice if base and voice.lower().startswith(f"{base}-") else None


@dataclass(frozen=True)
class SelectedVoice:
    """The speech settings a re-recording uses: the provider, model and voice in Settings."""

    provider: str
    label: str
    model: str
    voice: str
    billed: bool


def selected_voice(language: str) -> SelectedVoice:
    from deeptutor.services.config.provider_runtime import (
        TTS_PROVIDERS,
        resolve_tts_runtime_config,
    )

    try:
        config = resolve_tts_runtime_config()
    except Exception:  # nothing configured: lessons speak with the free Edge voices
        config = None
    provider = getattr(config, "provider_name", "") or "edge"
    spec = TTS_PROVIDERS.get(provider)
    label = spec.label if spec else provider
    if provider == "edge":
        voice = _edge_voice(config, language) or VOICES[_lang(language)]
        return SelectedVoice(provider, label, "edge-tts", voice, billed=False)
    return SelectedVoice(
        provider,
        label,
        getattr(config, "model", "") or "",
        getattr(config, "voice", "") or "",
        billed=not (spec and spec.is_local),
    )


def _settings_provider() -> str | None:
    """The Settings TTS provider when it is configured and is not Edge (``speak`` covers Edge)."""
    if not shutil.which("ffmpeg"):
        return None
    try:
        from deeptutor.services.config.provider_runtime import resolve_tts_runtime_config

        provider = getattr(resolve_tts_runtime_config(), "provider_name", "") or ""
    except Exception:
        return None
    return provider if provider and provider != "edge" else None


async def _ffmpeg(args: list[str], data: bytes) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-v",
        "error",
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **no_window_kwargs(),
    )  # nosec B603 - fixed argv
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), timeout=60)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    if proc.returncode != 0 or not out:
        raise RuntimeError(f"ffmpeg failed: {err.decode(errors='ignore')[:200]}")
    return out


async def speak_with_settings(text: str) -> Clip:
    """Speak ``text`` with the Settings TTS provider, one request per sentence.

    Providers return different containers (mp3, wav, opus, pcm...) and few report word or
    sentence timings, so each sentence is decoded to PCM: its length is the exact
    caption offset, and the joined clip is re-encoded as the mp3 the player expects.
    """
    from deeptutor.services.voice import synthesize_speech
    from deeptutor.services.voice.audio import _parse_pcm_content_type

    pcm = bytearray()
    captions: list[tuple[int, str]] = []
    for sentence in (s.strip() for s in _SENTENCE_END.split(text)):
        if not sentence:
            continue
        audio, content_type = await synthesize_speech(sentence, strip_markdown=False)
        pcm_format = _parse_pcm_content_type(content_type)
        input_args = []
        if pcm_format is not None:
            rate, channels = pcm_format
            input_args = ["-f", "s16le", "-ar", str(rate), "-ac", str(channels)]
        decoded = await _ffmpeg(
            [
                *input_args,
                "-i",
                "pipe:0",
                "-f",
                "s16le",
                "-ar",
                str(_PCM_RATE),
                "-ac",
                "1",
                "pipe:1",
            ],
            audio,
        )
        captions.append((round(len(pcm) / _PCM_BYTES_PER_SECOND * FPS), sentence))
        pcm += decoded + _SENTENCE_GAP
    if not captions:
        raise RuntimeError("the TTS provider returned no audio")
    mp3 = await _ffmpeg(
        [
            "-f",
            "s16le",
            "-ar",
            str(_PCM_RATE),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-b:a",
            "64k",
            "-f",
            "mp3",
            "pipe:1",
        ],
        bytes(pcm),
    )
    return Clip(text, math.ceil(len(pcm) / _PCM_BYTES_PER_SECOND * FPS), captions, mp3)


async def narrate(
    lines: list[NarrationLine], language: str, cache: dict[str, Clip] | None = None
) -> dict[str, Clip]:
    """Record every line; ``cache`` keeps clips across retries of the same lesson."""
    cache = {} if cache is None else cache
    voiced = importlib.util.find_spec("edge_tts") is not None
    voice = _configured_voice(language) or VOICES[_lang(language)]
    provider = _settings_provider()
    gate = asyncio.Semaphore(_PARALLEL)

    async def one(text: str) -> Clip:
        if text not in cache:
            clip = None
            if provider:
                async with gate:
                    try:
                        clip = await asyncio.wait_for(
                            speak_with_settings(text), SPEAK_TIMEOUT_S * 2
                        )
                    except Exception as exc:  # fall back to Edge for this line
                        logger.warning("video lesson narration via %s failed: %s", provider, exc)
            if clip is None and voiced:
                async with gate:
                    try:
                        clip = await asyncio.wait_for(speak(text, voice), SPEAK_TIMEOUT_S)
                    except Exception as exc:  # the service is best effort; captions remain
                        logger.warning("video lesson narration failed: %s", exc)
            cache[text] = clip or estimate(text, language)
        return cache[text]

    clips = await asyncio.gather(*(one(line.text) for line in lines))
    return {line.id: clip for line, clip in zip(lines, clips)}


class NarrationUnavailable(RuntimeError):
    """The selected voice cannot speak on this server at all."""


async def record(lines: list[NarrationLine], language: str) -> dict[str, Clip | None]:
    """Record ``lines`` with the selected voice only; a line it cannot speak maps to ``None``.

    Unlike ``narrate`` nothing falls back to Edge or to silent captions, so re-recording a
    lesson never mixes in another voice and the caller sees exactly which scenes failed.
    """
    selected = selected_voice(language)
    if selected.provider == "edge":
        if importlib.util.find_spec("edge_tts") is None:
            raise NarrationUnavailable("Edge narration needs the edge-tts package on the server.")

        def say(text: str):
            return asyncio.wait_for(speak(text, selected.voice), SPEAK_TIMEOUT_S)

    else:
        if not shutil.which("ffmpeg"):
            raise NarrationUnavailable(
                f"Narration with {selected.label} needs ffmpeg on the server."
            )

        def say(text: str):
            return asyncio.wait_for(speak_with_settings(text), SPEAK_TIMEOUT_S * 2)

    gate = asyncio.Semaphore(_PARALLEL)

    async def one(line: NarrationLine) -> Clip | None:
        async with gate:
            try:
                return await say(line.text)
            except Exception as exc:  # reported per scene; cancellation still propagates
                logger.warning(
                    "video lesson narration of %s via %s failed: %s",
                    line.id,
                    selected.provider,
                    exc,
                )
                return None

    clips = await asyncio.gather(*(one(line) for line in lines))
    return {line.id: clip for line, clip in zip(lines, clips)}


VOICE_EXPORT = "export const VOICE = "


def voice_entry(clip: Clip) -> dict:
    """One scene of ``voice.ts``: text, length, captions and inline audio."""
    entry: dict = {
        "text": clip.text,
        "frames": clip.frames,
        "captions": [{"at": at, "text": text} for at, text in clip.captions],
    }
    if clip.audio:
        entry["src"] = "data:audio/mpeg;base64," + base64.b64encode(clip.audio).decode()
    return entry


def voice_source(entries: dict[str, dict]) -> str:
    return VOICE_EXPORT + json.dumps(entries, ensure_ascii=False) + ";\n"


def voice_module(clips: dict[str, Clip]) -> str:
    """The ``voice.ts`` the kit imports: text, length, captions and inline audio per scene."""
    return voice_source({key: voice_entry(clip) for key, clip in clips.items()})


def read_voice(module: str) -> dict[str, dict] | None:
    """The scene entries of a ``voice.ts`` from ``voice_module``, in scene order.

    ``None`` for anything else: the kit's empty default, a lesson without narration lines,
    or one saved before its script was kept beside it.
    """
    if not module.startswith(VOICE_EXPORT):
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(module, len(VOICE_EXPORT))
    except json.JSONDecodeError:
        return None
    if not data or not isinstance(data, dict):
        return None
    for entry in data.values():
        if not isinstance(entry, dict) or not str(entry.get("text") or "").strip():
            return None
    return data


__all__ = [
    "Clip",
    "NarrationLine",
    "NarrationUnavailable",
    "SelectedVoice",
    "VOICES",
    "estimate",
    "narrate",
    "read_voice",
    "record",
    "selected_voice",
    "speak",
    "speak_with_settings",
    "voice_entry",
    "voice_module",
    "voice_source",
]
