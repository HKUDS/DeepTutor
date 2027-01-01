"""Image-generation adapter registry.

Adapters are stateless singletons keyed by the ``adapter`` field on the resolved
config. The OpenAI-compatible adapter covers OpenAI and compatible gateways;
register other protocols by adding new keys here.
"""

from __future__ import annotations

from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.imagegen.adapters.atlascloud import AtlasCloudImagegenAdapter
from deeptutor.services.imagegen.adapters.chat_completions import ChatCompletionsImagegenAdapter
from deeptutor.services.imagegen.adapters.dashscope import DashScopeImagegenAdapter
from deeptutor.services.imagegen.adapters.gemini import GeminiImagegenAdapter
from deeptutor.services.imagegen.adapters.minimax import MiniMaxImagegenAdapter
from deeptutor.services.imagegen.adapters.modelflare import ModelflareImagegenAdapter
from deeptutor.services.imagegen.adapters.openai_compat import (
    AzureImagegenAdapter,
    OpenAICompatImagegenAdapter,
)
from deeptutor.services.imagegen.adapters.openrouter import OpenRouterImagegenAdapter
from deeptutor.services.imagegen.adapters.siliconflow import SiliconFlowImagegenAdapter
from deeptutor.services.imagegen.adapters.tencent import TencentImagegenAdapter
from deeptutor.services.imagegen.adapters.vidu import ViduImagegenAdapter
from deeptutor.services.imagegen.adapters.volcengine import VolcengineImagegenAdapter
from deeptutor.services.imagegen.adapters.xai import XaiImagegenAdapter
from deeptutor.services.imagegen.adapters.zhipu import ZhipuImagegenAdapter
from deeptutor.services.imagegen.base import BaseImagegenAdapter

IMAGEGEN_ADAPTERS: dict[str, BaseImagegenAdapter] = {
    # OpenAI Images API shape (OpenAI and compatible gateways).
    "openai_compat": OpenAICompatImagegenAdapter(),
    # Image output of a chat model, for gateways without an Images API.
    "chat_completions": ChatCompletionsImagegenAdapter(),
    "atlascloud": AtlasCloudImagegenAdapter(),
    "azure": AzureImagegenAdapter(),
    "dashscope": DashScopeImagegenAdapter(),
    "gemini": GeminiImagegenAdapter(),
    "minimax": MiniMaxImagegenAdapter(),
    "modelflare": ModelflareImagegenAdapter(),
    "openrouter": OpenRouterImagegenAdapter(),
    "siliconflow": SiliconFlowImagegenAdapter(),
    "tencent": TencentImagegenAdapter(),
    "vidu": ViduImagegenAdapter(),
    "volcengine": VolcengineImagegenAdapter(),
    "xai": XaiImagegenAdapter(),
    "zhipu": ZhipuImagegenAdapter(),
}


def get_imagegen_adapter(name: str) -> BaseImagegenAdapter:
    adapter = IMAGEGEN_ADAPTERS.get(name or "openai_compat")
    if adapter is None:
        raise GenerationProviderError(f"Unsupported imagegen adapter: {name!r}")
    return adapter


__all__ = [
    "IMAGEGEN_ADAPTERS",
    "get_imagegen_adapter",
    "AtlasCloudImagegenAdapter",
    "DashScopeImagegenAdapter",
]
