"""Long text in several requests, one recording out.

Every speech API caps its input, and some count a Chinese character twice. The
text is cut at sentence ends, each piece is spoken on its own and the pieces are
joined, so the end of a long answer is never dropped.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import replace
import re

from deeptutor.services.voice.base import (
    BaseTTSAdapter,
    VoiceProviderError,
    speech_meter,
    synthesize_with_timeout,
)
from deeptutor.services.voice.config import TTSConfig

#: More than an hour of Chinese speech. Beyond this one click would run up a
#: large bill and a recording too big to hold in memory.
MAX_SPOKEN_CHARS = 20_000
_PARALLEL_REQUESTS = 3

_SENTENCE_END = re.compile(r"[。！？；…]+[”’」』）]*|[.!?;]+[\"')\]]*(?=\s)|\n+")
_PAUSE = re.compile(r"[，、：]|[,:](?=\s)|\s+")

_WAV_TYPES = {"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"}
_MP3_TYPES = {"audio/mpeg", "audio/mp3"}
_PLAIN_TYPES = {"audio/pcm", "audio/x-pcm", "audio/l16", "audio/aac"}
#: Opus and FLAC recordings carry one header for the whole file.
_JOINABLE_FORMATS = {"mp3", "wav", "pcm", "pcm16", "aac"}


def split_for_speech(text: str, config: TTSConfig) -> list[str]:
    """Cut *text* into pieces the provider accepts, preferably between sentences."""
    if len(text) > MAX_SPOKEN_CHARS:
        raise ValueError(
            f"Speech is limited to {MAX_SPOKEN_CHARS:,} characters at a time. "
            "Choose a shorter passage."
        )
    pieces: list[str] = []
    start = 0
    while start < len(text):
        end, cost = start, 0
        while end < len(text):
            cost += 1 if text[end].isascii() else config.wide_char_cost
            if cost > config.max_input_chars:
                break
            end += 1
        if end < len(text):
            end = _best_cut(text, start, max(end, start + 1))
        if piece := text[start:end].strip():
            pieces.append(piece)
        start = end
    return pieces


def _best_cut(text: str, start: int, end: int) -> int:
    """The last sentence end or pause in the second half of the window."""
    for boundary in (_SENTENCE_END, _PAUSE):
        cuts = [match.end() for match in boundary.finditer(text, start, end)]
        if cuts and cuts[-1] - start > (end - start) // 2:
            return cuts[-1]
    return end


async def synthesize_segments(
    adapter: BaseTTSAdapter, pieces: list[str], config: TTSConfig
) -> tuple[bytes, str]:
    """Speak every piece, a few at a time, and join them in order."""
    if len(pieces) == 1:
        return await synthesize_with_timeout(adapter, pieces[0], config)
    if config.response_format not in _JOINABLE_FORMATS:
        config = replace(config, response_format="wav")
    gate = asyncio.Semaphore(_PARALLEL_REQUESTS)

    async def speak(piece: str) -> tuple[bytes, str]:
        async with gate:
            return await synthesize_with_timeout(adapter, piece, config)

    tasks = [asyncio.create_task(speak(piece)) for piece in pieces]
    try:
        parts = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
    return await asyncio.to_thread(join_audio, parts)


async def _counted(
    stream: AsyncGenerator[bytes, None], piece: str, config: TTSConfig
) -> AsyncGenerator[bytes, None]:
    """Count one streamed speech request in the usage ledger when its stream ends."""
    from deeptutor.services.llm.service_usage import CHARACTERS

    meter = speech_meter("tts", config)
    # Until the stream has been read to its end, the listener stopped or the
    # turn was cancelled.
    status = "interrupted"
    try:
        async with aclosing(stream):
            async for chunk in stream:
                yield chunk
        status = "completed"
    except BaseException as exc:
        if not isinstance(exc, (GeneratorExit, asyncio.CancelledError)):
            status = "failed"
        raise
    finally:
        meter.finish(status=status, units={CHARACTERS: len(piece)})


def stream_segments(
    adapter: BaseTTSAdapter, pieces: list[str], config: TTSConfig
) -> AsyncGenerator[bytes, None] | None:
    """The pieces as one PCM stream, or ``None`` when the provider cannot stream."""
    first = adapter.stream_pcm(pieces[0], config)
    if first is not None:
        first = _counted(first, pieces[0], config)
    if first is None or len(pieces) == 1:
        return first

    async def chained() -> AsyncGenerator[bytes, None]:
        for index, piece in enumerate(pieces):
            stream = (
                first if index == 0 else _counted(adapter.stream_pcm(piece, config), piece, config)
            )
            async with aclosing(stream):
                async for chunk in stream:
                    yield chunk

    return chained()


def join_audio(parts: list[tuple[bytes, str]]) -> tuple[bytes, str]:
    """Join recordings of one format into a single playable file."""
    content_type = parts[0][1]
    media_types = {kind.partition(";")[0].strip().lower() for _, kind in parts}
    recordings = [audio for audio, _ in parts]
    if all(audio[:4] == b"RIFF" for audio in recordings) or media_types <= _WAV_TYPES:
        return _join_wav(recordings), "audio/wav"
    if media_types <= _MP3_TYPES:
        return b"".join(_mp3_frames(audio) for audio in recordings), "audio/mpeg"
    if media_types <= _PLAIN_TYPES and len({kind for _, kind in parts}) == 1:
        return b"".join(recordings), content_type
    raise VoiceProviderError(
        "The provider returned audio that cannot be joined. Choose WAV or MP3 for long text."
    )


def _join_wav(recordings: list[bytes]) -> bytes:
    parts = [_wav_chunks(audio) for audio in recordings]
    layout = parts[0][0]
    if any(part[0][:16] != layout[:16] for part in parts):
        raise VoiceProviderError("The provider changed its audio format midway.")
    samples = b"".join(part[1] for part in parts)
    body = b"WAVE" + _chunk(b"fmt ", layout) + _chunk(b"data", samples)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def _chunk(name: bytes, body: bytes) -> bytes:
    return name + len(body).to_bytes(4, "little") + body + b"\0" * (len(body) % 2)


def _wav_chunks(audio: bytes) -> tuple[bytes, bytes]:
    """The format description and the samples of one WAV file."""
    layout = b""
    position = 12
    while position + 8 <= len(audio):
        name, start = audio[position : position + 4], position + 8
        size = int.from_bytes(audio[position + 4 : start], "little")
        if name == b"data" and layout:
            # A streamed file states no length, or a placeholder.
            known = 0 < size <= len(audio) - start
            return layout, audio[start : start + size] if known else audio[start:]
        if name == b"fmt ":
            layout = audio[start : start + size]
        position = start + size + size % 2
    raise VoiceProviderError("The provider returned an unreadable WAV file.")


def _mp3_frames(audio: bytes) -> bytes:
    """Drop the tags around one MP3, including the frame that states its length.

    A player would take the first recording's length for the whole file.
    """
    if audio[:3] == b"ID3" and len(audio) > 10:
        size = sum((byte & 0x7F) << shift for byte, shift in zip(audio[6:10], (21, 14, 7, 0)))
        audio = audio[10 + size :]
    if audio[-128:-125] == b"TAG":
        audio = audio[:-128]
    length = _mp3_frame_length(audio)
    if length and any(tag in audio[:length] for tag in (b"Xing", b"Info", b"VBRI")):
        audio = audio[length:]
    return audio


def _mp3_frame_length(audio: bytes) -> int:
    """Bytes in the leading Layer III frame, or 0 when there is none."""
    if len(audio) < 4 or audio[0] != 0xFF or audio[1] & 0xE6 != 0xE2:
        return 0
    version = (audio[1] >> 3) & 3  # 3 is MPEG-1, 2 is MPEG-2, 0 is MPEG-2.5
    bitrates = (
        (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
        if version == 3
        else (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)
    )
    bitrate = bitrates[audio[2] >> 4] * 1000
    rate = (44100, 48000, 32000, 0)[(audio[2] >> 2) & 3] // {3: 1, 2: 2, 0: 4}.get(version, 1)
    if not bitrate or not rate:
        return 0
    return (144 if version == 3 else 72) * bitrate // rate + ((audio[2] >> 1) & 1)


__all__ = [
    "MAX_SPOKEN_CHARS",
    "join_audio",
    "split_for_speech",
    "stream_segments",
    "synthesize_segments",
]
