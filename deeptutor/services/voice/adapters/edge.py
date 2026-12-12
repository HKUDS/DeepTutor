"""Microsoft Edge read-aloud voices through the ``edge-tts`` package.

Edge's online voices need no account or API key, which makes them a usable
default when no paid speech provider is configured. The service is not an
official API, so it can be rate limited or change without notice.
Package: https://github.com/rany2/edge-tts
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
import math

from deeptutor.services.voice.base import BaseTTSAdapter, VoiceProviderError, VoiceProviderTimeout
from deeptutor.services.voice.config import TTSConfig

EDGE_DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"


def edge_rate(speed: float | None) -> str:
    """Map a 0.5–2 speed multiplier onto edge-tts's signed percentage."""
    if speed is None:
        return "+0%"
    if not math.isfinite(speed) or not 0.5 <= speed <= 2:
        raise VoiceProviderError("Edge speech speed must be between 0.5 and 2.")
    return f"{round((speed - 1) * 100):+d}%"


class EdgeTTSAdapter(BaseTTSAdapter):
    """Stream mp3 audio from Edge's read-aloud service."""

    async def stream_mp3(self, text: str, config: TTSConfig) -> AsyncGenerator[bytes, None]:
        try:
            import edge_tts
        except ImportError as exc:
            raise VoiceProviderError(
                "Edge speech needs the edge-tts package: pip install 'deeptutor[edge-tts]'."
            ) from exc
        if (config.response_format or "mp3") != "mp3":
            raise VoiceProviderError("Edge TTS only produces mp3 audio.")
        communicate = edge_tts.Communicate(
            text, config.voice or EDGE_DEFAULT_VOICE, rate=edge_rate(config.speed)
        )
        deadline = asyncio.get_running_loop().time() + config.request_timeout
        received_audio = False
        try:
            async with aclosing(communicate.stream()) as stream:
                while True:
                    # A stream may be primed and consumed by different tasks.
                    # Apply the request deadline to reads, never across a yield.
                    async with asyncio.timeout_at(deadline):
                        chunk = await anext(stream, None)
                    if chunk is None:
                        break
                    if chunk["type"] == "audio" and chunk["data"]:
                        received_audio = True
                        yield chunk["data"]
        except TimeoutError as exc:
            raise VoiceProviderTimeout() from exc
        except Exception as exc:  # edge-tts raises its own and aiohttp errors
            raise VoiceProviderError(f"Edge TTS request failed: {type(exc).__name__}.") from exc
        if not received_audio:
            raise VoiceProviderError("Edge TTS returned no audio.")

    async def synthesize(self, text: str, config: TTSConfig) -> tuple[bytes, str]:
        audio = bytearray()
        async with aclosing(self.stream_mp3(text, config)) as stream:
            async for chunk in stream:
                audio.extend(chunk)
        return bytes(audio), "audio/mpeg"


async def list_edge_voices() -> list[dict]:
    """Every public Edge voice, as voice-discovery rows."""
    import edge_tts

    return [
        {
            "id": row["ShortName"],
            "label": f"{row['ShortName']} ({row.get('Gender', '')})".replace(" ()", ""),
            "languages": [row["Locale"]],
        }
        for row in await edge_tts.list_voices()
        if row.get("ShortName") and row.get("Locale")
    ]
