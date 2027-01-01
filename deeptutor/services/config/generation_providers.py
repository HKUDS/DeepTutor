"""The image- and video-generation providers DeepTutor knows.

Tools speak one generation request; ``adapter`` names the module that turns it
into a vendor's own API call.
"""

from __future__ import annotations

from dataclasses import dataclass

from deeptutor.services.generation_http import (
    AUTH_API_KEY_HEADER,
    AUTH_BEARER,
    AUTH_GOOGLE,
    AUTH_TOKEN,
)


@dataclass(frozen=True)
class GenerationProviderSpec:
    """Metadata for one image- or video-generation provider entry.

    ``default_api_base`` is the provider's **API base** (e.g.
    ``https://api.openai.com/v1`` or ``https://ark.cn-beijing.volces.com/api/v3``);
    the adapter appends the relative path (``images/generations`` or
    ``contents/generations/tasks``). ``adapter`` selects the module that speaks
    the vendor's protocol; gateways that copy OpenAI share ``openai_compat``.
    """

    label: str
    default_api_base: str
    adapter: str = "openai_compat"
    auth_style: str = AUTH_BEARER
    default_model: str = ""
    is_local: bool = False
    # Documented model IDs, offered when the vendor's own listing omits them.
    models: tuple[str, ...] = ()


# ``default_model`` is only a Settings prefill hint. Retired models are left out:
# a saved configuration keeps its own model name either way.
IMAGEGEN_PROVIDERS: dict[str, GenerationProviderSpec] = {
    "atlascloud": GenerationProviderSpec(
        label="Atlas Cloud",
        default_api_base="https://api.atlascloud.ai/api/v1",
        adapter="atlascloud",
        default_model="bytedance/seedream-v4.7/text-to-image",
    ),
    "dashscope": GenerationProviderSpec(
        label="Aliyun DashScope",
        default_api_base="https://dashscope.aliyuncs.com/api/v1",
        adapter="dashscope",
        default_model="qwen-image-3.0",
        models=(
            "qwen-image-3.0-pro",
            "wan2.7-image",
            "wan2.7-image-pro",
            "qwen-image-2.1-turbo",
            "qwen-image-2.1-pro",
            "z-image-turbo",
        ),
    ),
    "gemini": GenerationProviderSpec(
        label="Google Gemini",
        default_api_base="https://generativelanguage.googleapis.com/v1beta",
        adapter="gemini",
        auth_style=AUTH_GOOGLE,
        default_model="gemini-nano-banana-3",
        models=(
            "gemini-nano-banana-2.1",
            "gemini-3.1-flash-image",
            "gemini-3.1-flash-lite-image",
            "gemini-3-pro-image",
        ),
    ),
    "minimax": GenerationProviderSpec(
        label="MiniMax",
        default_api_base="https://api.minimax.io/v1",
        adapter="minimax",
        default_model="MiniMax-H3-Image",
        models=("MiniMax-H3-Image-Highspeed", "image-01"),
    ),
    "modelflare": GenerationProviderSpec(
        label="Modelflare",
        default_api_base="https://modelflare.dev/v1",
        adapter="modelflare",
        default_model="gpt-image-2.6-flare",
        models=(
            "gpt-image-2.6-sunburst",
            "gemini-nano-banana-3",
            "seedream-5-5",
            "flux-3.1-image",
            "qwen-image-3.0-pro",
            "wan2.7-image-pro",
        ),
    ),
    "openai": GenerationProviderSpec(
        label="OpenAI",
        default_api_base="https://api.openai.com/v1",
        default_model="gpt-image-2.6-flare",
        models=("gpt-image-2.6-sunburst", "gpt-image-2.5-flare", "gpt-image-2.5-sunburst"),
    ),
    "xai": GenerationProviderSpec(
        label="xAI (Grok Imagine)",
        default_api_base="https://api.x.ai/v1",
        adapter="xai",
        default_model="grok-imagine-image-2.0",
        models=("grok-imagine-image",),
    ),
    "volcengine": GenerationProviderSpec(
        label="Volcengine Ark (Seedream)",
        default_api_base="https://ark.cn-beijing.volces.com/api/v3",
        adapter="volcengine",
        default_model="doubao-seedream-5-5-261028",
        models=(
            "doubao-seedream-5-0-flash-260915",
            "doubao-seedream-5-0-pro-260628",
            "doubao-seedream-4-0-260415",
        ),
    ),
    "siliconflow": GenerationProviderSpec(
        label="SiliconFlow",
        default_api_base="https://api.siliconflow.cn/v1",
        adapter="siliconflow",
        default_model="Qwen/Qwen-Image",
        models=(
            "Tongyi-MAI/Z-Image-Turbo",
            "black-forest-labs/FLUX.2-pro",
            "black-forest-labs/FLUX.2-flex",
        ),
    ),
    "openrouter": GenerationProviderSpec(
        label="OpenRouter",
        default_api_base="https://openrouter.ai/api/v1",
        adapter="openrouter",
        default_model="google/gemini-3.1-flash-image",
    ),
    "tencent_tokenhub": GenerationProviderSpec(
        label="Tencent TokenHub (Hunyuan)",
        default_api_base="https://tokenhub.tencentmaas.com/v1",
        adapter="tencent",
        default_model="hy-image-v3.5",
    ),
    "vidu": GenerationProviderSpec(
        label="Vidu",
        default_api_base="https://api.vidu.com/ent/v2",
        adapter="vidu",
        auth_style=AUTH_TOKEN,
        default_model="viduq2",
    ),
    "zhipu": GenerationProviderSpec(
        label="Zhipu AI",
        default_api_base="https://open.bigmodel.cn/api/paas/v4",
        adapter="zhipu",
        default_model="glm-image",
        models=("cogview-4", "cogview-3-flash"),
    ),
    # Azure addresses the user's own deployment, so there is no name to prefill.
    "azure_openai": GenerationProviderSpec(
        label="Azure OpenAI",
        default_api_base="",
        adapter="azure",
        auth_style=AUTH_API_KEY_HEADER,
    ),
    "custom": GenerationProviderSpec(
        label="OpenAI Compatible",
        default_api_base="",
        default_model="",
    ),
    # Generic chat-completions image output (any OpenRouter-style gateway).
    "custom_chat": GenerationProviderSpec(
        label="Chat Completions (Custom)",
        default_api_base="",
        adapter="chat_completions",
        default_model="",
    ),
}

# Video-generation providers. Text-to-video has no synchronous standard; nearly
# all of these follow a task (submit → poll → download).
VIDEOGEN_PROVIDERS: dict[str, GenerationProviderSpec] = {
    "atlascloud": GenerationProviderSpec(
        label="Atlas Cloud",
        default_api_base="https://api.atlascloud.ai/api/v1",
        adapter="atlascloud",
        default_model="bytedance/seedance-2.0-fast/text-to-video",
    ),
    "dashscope": GenerationProviderSpec(
        label="Aliyun DashScope",
        default_api_base="https://dashscope.aliyuncs.com/api/v1",
        adapter="dashscope",
        default_model="wan3.0-video",
        models=(
            "wan3.0-video-prime",
            "happyhorse-1.1-t2v",
            "happywan",
            "happywan-prime",
        ),
    ),
    "gemini": GenerationProviderSpec(
        label="Google Gemini",
        default_api_base="https://generativelanguage.googleapis.com/v1beta",
        adapter="gemini",
        auth_style=AUTH_GOOGLE,
        default_model="gemini-omni-1.2-flash",
    ),
    "loopling": GenerationProviderSpec(
        label="loopling",
        default_api_base="https://loopling.ai/v1",
        adapter="loopling",
        default_model="seedance-2.0-mini",
    ),
    "minimax": GenerationProviderSpec(
        label="MiniMax",
        default_api_base="https://api.minimax.io/v1",
        adapter="minimax",
        default_model="MiniMax-H3",
        models=(
            "MiniMax-H3-Highspeed",
            "MiniMax-H3-Lite",
            "MiniMax-H3-Max",
            "MiniMax-Hailuo-2.3",
        ),
    ),
    "modelflare": GenerationProviderSpec(
        label="Modelflare",
        default_api_base="https://modelflare.dev/v1",
        adapter="modelflare",
        default_model="seedance-2.6",
        models=("kling-v4", "wan3.0-video", "veo3.1-lite", "grok-imagine-video-1.5"),
    ),
    "openrouter": GenerationProviderSpec(
        label="OpenRouter",
        default_api_base="https://openrouter.ai/api/v1",
        adapter="openrouter",
        default_model="google/veo-3.1",
    ),
    "siliconflow": GenerationProviderSpec(
        label="SiliconFlow",
        default_api_base="https://api.siliconflow.cn/v1",
        adapter="siliconflow",
        default_model="MiniMaxAI/MiniMax-H3",
    ),
    "tencent_tokenhub": GenerationProviderSpec(
        label="Tencent TokenHub (Hunyuan)",
        default_api_base="https://tokenhub.tencentmaas.com/v1",
        adapter="tencent",
        default_model="hy-video-v1.5",
    ),
    "vidu": GenerationProviderSpec(
        label="Vidu",
        default_api_base="https://api.vidu.com/ent/v2",
        adapter="vidu",
        auth_style=AUTH_TOKEN,
        default_model="viduq3-pro",
        models=("viduq3-turbo", "viduq4-preview", "viduq2"),
    ),
    "volcengine": GenerationProviderSpec(
        label="Volcengine Ark (Seedance)",
        default_api_base="https://ark.cn-beijing.volces.com/api/v3",
        adapter="async_task",
        default_model="doubao-seedance-2-6-flash-261215",
        models=(
            "doubao-seedance-2-6-261215",
            "doubao-seedance-2-5-260628",
            "doubao-seedance-2-5-flash-261115",
            "doubao-seedance-2-0-260128",
            "doubao-seedance-2-0-fast-260128",
            "doubao-seedance-2-0-mini-260615",
        ),
    ),
    "xai": GenerationProviderSpec(
        label="xAI (Grok Imagine Video)",
        default_api_base="https://api.x.ai/v1",
        adapter="xai",
        default_model="grok-imagine-video-1.5",
        models=("grok-imagine-video-1.5-lite", "grok-imagine-video"),
    ),
    "zhipu": GenerationProviderSpec(
        label="Zhipu AI",
        default_api_base="https://open.bigmodel.cn/api/paas/v4",
        adapter="zhipu",
        default_model="cogvideox-3",
    ),
    "custom": GenerationProviderSpec(
        label="Async Task (Custom)",
        default_api_base="",
        adapter="async_task",
        default_model="",
    ),
}

# Provider-name aliases accepted from older/loose catalog values.
GENERATION_PROVIDER_ALIASES = {
    "model_flare": "modelflare",
    "aliyun": "dashscope",
    "bailian": "dashscope",
    "ark": "volcengine",
    "volces": "volcengine",
    "doubao": "volcengine",
    "seedream": "volcengine",
    "seedance": "volcengine",
    "azure": "azure_openai",
    "aoai": "azure_openai",
    "openai_compatible": "custom",
    "x_ai": "xai",
    "grok": "xai",
    "google": "gemini",
    "bigmodel": "zhipu",
    "zhipuai": "zhipu",
    "hailuo": "minimax",
    "tencent": "tencent_tokenhub",
    "hunyuan": "tencent_tokenhub",
}


def _canonical_generation_provider(
    name: str | None, table: dict[str, GenerationProviderSpec]
) -> str:
    key = (name or "").strip().lower().replace("-", "_")
    key = GENERATION_PROVIDER_ALIASES.get(key, key)
    return key if key in table else "custom"
