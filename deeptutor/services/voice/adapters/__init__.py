"""Voice adapter registry.

Adapters are stateless singletons keyed by the ``adapter`` field on the
resolved config. The OpenAI-compatible pair covers OpenAI, Groq, SiliconFlow,
OpenRouter, Azure OpenAI and local vLLM/LM Studio; bespoke providers
(DashScope native, Gemini, Deepgram, ...) register their own keys here.
"""

from __future__ import annotations

from deeptutor.services.voice.adapters.dashscope import (
    DashScopeSTTAdapter,
    DashScopeTTSAdapter,
)
from deeptutor.services.voice.adapters.deepgram import DeepgramSTTAdapter, DeepgramTTSAdapter
from deeptutor.services.voice.adapters.deepseek import DeepSeekTTSAdapter
from deeptutor.services.voice.adapters.edge import EdgeTTSAdapter
from deeptutor.services.voice.adapters.gemini import GeminiTTSAdapter
from deeptutor.services.voice.adapters.mimo import MiMoTTSAdapter
from deeptutor.services.voice.adapters.minimax import MiniMaxTTSAdapter
from deeptutor.services.voice.adapters.mistral import MistralSTTAdapter, MistralTTSAdapter
from deeptutor.services.voice.adapters.openai_compat import (
    OpenAICompatSTTAdapter,
    OpenAICompatTTSAdapter,
    OpenRouterTTSAdapter,
)
from deeptutor.services.voice.adapters.openai_realtime import OpenAITTSAdapter
from deeptutor.services.voice.adapters.volcengine import VolcengineSTTAdapter, VolcengineTTSAdapter
from deeptutor.services.voice.adapters.xai import XaiSTTAdapter, XaiTTSAdapter
from deeptutor.services.voice.base import BaseSTTAdapter, BaseTTSAdapter, VoiceProviderError

TTS_ADAPTERS: dict[str, BaseTTSAdapter] = {
    "mimo_tts": MiMoTTSAdapter(),
    "minimax": MiniMaxTTSAdapter(),
    "volcengine": VolcengineTTSAdapter(),
    "openai_tts": OpenAITTSAdapter(),
    "openai_compat": OpenAICompatTTSAdapter(),
    "openrouter_tts": OpenRouterTTSAdapter(),
    "dashscope": DashScopeTTSAdapter(),
    "gemini": GeminiTTSAdapter(),
    "edge": EdgeTTSAdapter(),
    "mistral_tts": MistralTTSAdapter(),
    "xai_tts": XaiTTSAdapter(),
    "deepseek_tts": DeepSeekTTSAdapter(),
    "deepgram_tts": DeepgramTTSAdapter(),
}

STT_ADAPTERS: dict[str, BaseSTTAdapter] = {
    "volcengine": VolcengineSTTAdapter(),
    "openai_compat": OpenAICompatSTTAdapter(),
    "dashscope": DashScopeSTTAdapter(),
    "mistral_stt": MistralSTTAdapter(),
    "xai_stt": XaiSTTAdapter(),
    "deepgram_stt": DeepgramSTTAdapter(),
}


def get_tts_adapter(name: str) -> BaseTTSAdapter:
    adapter = TTS_ADAPTERS.get(name or "openai_compat")
    if adapter is None:
        raise VoiceProviderError(f"Unsupported TTS adapter: {name!r}")
    return adapter


def get_stt_adapter(name: str) -> BaseSTTAdapter:
    adapter = STT_ADAPTERS.get(name or "openai_compat")
    if adapter is None:
        raise VoiceProviderError(f"Unsupported STT adapter: {name!r}")
    return adapter


__all__ = [
    "TTS_ADAPTERS",
    "STT_ADAPTERS",
    "get_tts_adapter",
    "get_stt_adapter",
    "DashScopeSTTAdapter",
    "DashScopeTTSAdapter",
    "DeepgramSTTAdapter",
    "DeepgramTTSAdapter",
    "DeepSeekTTSAdapter",
]
