---
title: Provider Reference
description: Reference catalog of DeepTutor's LLM, task, embedding, search, voice, multimodal, and local model providers.
quadrant: reference
---

New to model setup? Start with the [Model setup guide](/docs/get-started/models/) to learn what providers, API keys, and the seven model categories do before looking up endpoints here.

DeepTutor's model catalog covers LLM, Task Models, Embedding, Search, Text-to-Speech, Speech-to-Text, Image Generation, and Video Generation. Configure provider profiles through **Settings → Models & services**, `deeptutor init`, or `data/user/settings/model_catalog.json`. Model profiles and selections are resolved from that catalog; legacy `LLM_*`, `EMBEDDING_*`, and `SEARCH_*` environment recipes no longer configure them. Project-root `.env` files are not auto-loaded.


## Configuration surfaces and precedence

Use **Settings → Models & services** for normal setup; it writes `data/user/settings/model_catalog.json` and applies changes. `deeptutor init` covers first-boot LLM, embedding, and search setup.

**Quick setup (`/settings/quick-setup`).** Walks through a three-stage **Provider → Connect → Models** flow and shows one status row per service (`LLM`, `Embedding`, `Search`, `TTS`, `STT`, `Image Gen`, `Video Gen`) alongside saved provider connections. One saved key is reused across every service that vendor offers, and each service page can also keep its own connection. **DeepTutor** is listed first alongside **ModelGo**, **Modelflare**, and **SiliconFlow**. OAuth sign-in supports **OpenAI Codex** (browser sign-in), **GitHub Copilot** (device login), and **CodeBuddy / WorkBuddy**, with owner-private credentials.

**Model configuration (`/settings/model-config`).** Picks the default model for every service, configures the background task model (**Follow the chat model** or a dedicated model, with foldable overrides for 10 individual background tasks), and manages **Fallback models** (up to 4 ordered fallback LLMs tried if the primary fails before output). The **Global context window** (`131,072` tokens by default), temperature, max rounds, and **Harness limits** (chat/task retries, stream idle timeout, search result count, image/video timeouts) live here and apply across providers.

## LLM Providers

| Provider                | Binding               | Default Base URL                                          |
| :---------------------- | :-------------------- | :-------------------------------------------------------- |
| <img src="/provider-icons/aihubmix-color.svg" alt="" width="16" height="16" /> AiHubMix | `aihubmix` | `https://aihubmix.com/v1`                                |
| <img src="/provider-icons/anthropic.svg" alt="" width="16" height="16" /> Anthropic | `anthropic` | `https://api.anthropic.com/v1`                           |
| API Route               | `api_route`           | `https://global.api-route.com/v1`                        |
| Atlas Cloud             | `atlascloud`          | `https://api.atlascloud.ai/v1`                           |
| <img src="/provider-icons/azure-color.svg" alt="" width="16" height="16" /> Azure OpenAI | `azure_openai` | —                                                        |
| <img src="/provider-icons/bytedance-color.svg" alt="" width="16" height="16" /> BytePlus | `byteplus` | `https://ark.ap-southeast.bytepluses.com/api/v3`         |
| <img src="/provider-icons/bytedance-color.svg" alt="" width="16" height="16" /> BytePlus Coding Plan | `byteplus_coding_plan` | `https://ark.ap-southeast.bytepluses.com/api/coding/v3`  |
| Cheaper Inference       | `cheaperinference`    | `https://api.cheaperinference.com/v1`                     |
| Custom (OpenAI-compat)  | `custom`              | —                                                        |
| CodeBuddy / WorkBuddy   | `codebuddy`           | — (SDK sign-in)                                          |
| <img src="/provider-icons/qwen-color.svg" alt="" width="16" height="16" /> DashScope (Qwen) | `dashscope` | `https://dashscope.aliyuncs.com/compatible-mode/v1`      |
| <img src="/provider-icons/deepseek-color.svg" alt="" width="16" height="16" /> DeepSeek | `deepseek` | `https://api.deepseek.com`                               |
| DeepTutor               | `deeptutor`           | `https://api.deeptutor.studio/v1`                        |
| Eden AI                 | `edenai`              | `https://api.edenai.run/v3`                              |
| FutureInfra             | `futureinfra`         | `https://futureinfra.ai/v1/ai`                            |
| <img src="/provider-icons/gemini-color.svg" alt="" width="16" height="16" /> Gemini | `gemini` | `https://generativelanguage.googleapis.com/v1beta/openai/`|
| <img src="/provider-icons/githubcopilot.svg" alt="" width="16" height="16" /> GitHub Copilot | `github_copilot` | `https://api.githubcopilot.com`                          |
| <img src="/provider-icons/groq.svg" alt="" width="16" height="16" /> Groq | `groq` | `https://api.groq.com/openai/v1`                         |
| Lemonade                | `lemonade`            | `http://localhost:13305/api/v1`                          |
| llama.cpp               | `llama_cpp`           | `http://localhost:8080/v1`                               |
| <img src="/provider-icons/lmstudio.svg" alt="" width="16" height="16" /> LM Studio | `lm_studio` | `http://localhost:1234/v1`                               |
| <img src="/provider-icons/minimax-color.svg" alt="" width="16" height="16" /> MiniMax | `minimax` | `https://api.minimax.io/v1`                              |
| <img src="/provider-icons/mistral-color.svg" alt="" width="16" height="16" /> Mistral | `mistral` | `https://api.mistral.ai/v1`                              |
| ModelGo                 | `modelgo`             | `https://api.modelgo.ai/v1`                              |
| Modelflare              | `modelflare`          | `https://modelflare.dev/v1`                              |
| <img src="/provider-icons/moonshot.svg" alt="" width="16" height="16" /> Moonshot (Kimi) | `moonshot` | `https://api.moonshot.cn/v1`                             |
| Novita AI               | `novita`              | `https://api.novita.ai/openai`                           |
| <img src="/provider-icons/ollama.svg" alt="" width="16" height="16" /> Ollama | `ollama` | `http://localhost:11434/v1`                              |
| <img src="/provider-icons/nvidia-color.svg" alt="" width="16" height="16" /> NVIDIA NIM | `nvidia_nim` | `https://integrate.api.nvidia.com/v1`                    |
| onomeo                  | `onomeo`              | `https://onomeo.com/v1`                                 |
| <img src="/provider-icons/openai.svg" alt="" width="16" height="16" /> OpenAI | `openai` | `https://api.openai.com/v1`                              |
| <img src="/provider-icons/openai.svg" alt="" width="16" height="16" /> OpenAI Codex | `openai_codex` | `https://chatgpt.com/backend-api`                        |
| <img src="/provider-icons/openrouter.svg" alt="" width="16" height="16" /> OpenRouter | `openrouter` | `https://openrouter.ai/api/v1`                           |
| Opper                   | `opper`               | `https://api.opper.ai/v3/compat`                          |
| OpenVINO Model Server   | `ovms`                | `http://localhost:8000/v3`                               |
| <img src="/provider-icons/baiducloud-color.svg" alt="" width="16" height="16" /> Qianfan (Ernie) | `qianfan` | `https://qianfan.baidubce.com/v2`                        |
| Requesty                | `requesty`            | `https://router.requesty.ai/v1`                           |
| <img src="/provider-icons/siliconcloud-color.svg" alt="" width="16" height="16" /> SiliconFlow | `siliconflow` | `https://api.siliconflow.cn/v1`                          |
| <img src="/provider-icons/stepfun-color.svg" alt="" width="16" height="16" /> Step Fun | `stepfun` | `https://api.stepfun.com/v1`                             |
| OpenCode Zen | `opencode_zen` | `https://opencode.ai/inference/openai/v1` |
| OpenCode Go | `opencode_go` | `https://opencode.ai/inference/go/openai/v1` |
| Standard Compute | `standardcompute` | `https://api.stdcmpt.com/v1` |
| QuickSilver Pro | `quicksilverpro` | `https://api.quicksilverpro.io/v1` |
| Unifically              | `unifically`          | `https://api.unifically.com/v1`                          |
| <img src="/provider-icons/vllm-color.svg" alt="" width="16" height="16" /> vLLM | `vllm` | — (configure explicitly)                                 |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> VolcEngine | `volcengine` | `https://ark.cn-beijing.volces.com/api/v3`               |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> VolcEngine Coding Plan | `volcengine_coding_plan` | `https://ark.cn-beijing.volces.com/api/coding/v3`       |
| <img src="/provider-icons/xiaomimimo.svg" alt="" width="16" height="16" /> Xiaomi MIMO | `xiaomi_mimo` | `https://api.xiaomimimo.com/v1`                          |
| xAI (Grok)              | `xai`                 | `https://api.x.ai/v1`                                    |
| Y-API                   | `y_api`               | `https://api.y-api.bestvirtualgoods.com/v1`               |
| <img src="/provider-icons/zhipu-color.svg" alt="" width="16" height="16" /> Zhipu AI (GLM) | `zhipu` | `https://open.bigmodel.cn/api/paas/v4`                   |

For general learning requests, use [OpenCode Zen](https://opencode.ai/docs/console/models/). [OpenCode Go](https://opencode.ai/docs/console/go/) is designed for coding agent workloads. Select its dedicated provider for those sessions. DeepTutor identifies the client and sends a separate routing ID per conversation.

### Configuration

```text
Settings → Language models
Provider: OpenAI
Model: gpt-6-luna
API format: OpenAI Responses
API key: sk-xxx
Base URL: https://api.openai.com/v1
```

:::tip
Choose a provider-supported **API format** per LLM or Task profile. **Auto** routes automatically. Default URLs follow the selected format; custom URLs stay unchanged. Credential edits trigger model discovery; select matching models for bulk import. Per-model controls override detected capabilities.
:::

## Embedding Providers

| Provider             | Binding       | Model Example             | Default Dim |
| :------------------- | :------------ | :------------------------ | :---------: |
| <img src="/provider-icons/openai.svg" alt="" width="16" height="16" /> OpenAI | `openai` | `text-embedding-3-large`  |    3072     |
| <img src="/provider-icons/gemini-color.svg" alt="" width="16" height="16" /> Gemini | `gemini` | `gemini-embedding-2`     |    3072     |
| <img src="/provider-icons/azure-color.svg" alt="" width="16" height="16" /> Azure OpenAI | `azure_openai` | deployment name           |      —      |
| <img src="/provider-icons/cohere-color.svg" alt="" width="16" height="16" /> Cohere | `cohere` | `embed-v4.0`              |    1024     |
| <img src="/provider-icons/jina.svg" alt="" width="16" height="16" /> Jina | `jina` | `jina-embeddings-v3`      |    1024     |
| <img src="/provider-icons/mistral-color.svg" alt="" width="16" height="16" /> Mistral | `mistral` | `mistral-embed`        |    1024     |
| <img src="/provider-icons/ollama.svg" alt="" width="16" height="16" /> Ollama | `ollama` | `nomic-embed-text`        |     768     |
| Lemonade Server       | `lemonade`    | Any local embedding model |      —      |
| <img src="/provider-icons/vllm-color.svg" alt="" width="16" height="16" /> vLLM / LM Studio | `vllm` | Any embedding model       |      —      |
| <img src="/provider-icons/siliconcloud-color.svg" alt="" width="16" height="16" /> SiliconFlow | `siliconflow` | `Qwen/Qwen3-Embedding-8B` |    4096     |
| <img src="/provider-icons/qwen-color.svg" alt="" width="16" height="16" /> Aliyun DashScope | `aliyun` | `qwen3-vl-embedding`     |    2560     |
| <img src="/provider-icons/openrouter.svg" alt="" width="16" height="16" /> OpenRouter | `openrouter` | provider-dependent        |      —      |
| Opper                | `opper`      | `openai/text-embedding-3-large` | 3072    |
| Any OpenAI-compatible| `custom`      | —                         |      —      |
| NVIDIA NIM | `nvidia_nim` | `nvidia/nemotron-3.5-embed-8b` | 4096 |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> Volcengine Ark | `volcengine` | `doubao-embedding-vision-251215` | 2048 |
| <img src="/provider-icons/zhipu-color.svg" alt="" width="16" height="16" /> Zhipu AI | `zhipu` | `embedding-3` | 2048 |
| <img src="/provider-icons/baiducloud-color.svg" alt="" width="16" height="16" /> Baidu Qianfan | `qianfan` | `qwen3-embedding-8b` | 4096 |
| Tencent TokenHub | `tencent_tokenhub` | `kinfra-text-embedding-4b` | 2560 |
| Custom OpenAI SDK    | `custom_openai_sdk` | —                    |      —      |

### Configuration

The embedding profile's **Base URL** resolves to the full embedding endpoint; recognized provider roots are normalized automatically.

```text
Settings → Embedding models
Provider: OpenAI
Model: text-embedding-3-large
API key: sk-xxx
Base URL: https://api.openai.com/v1/embeddings
Dimension: 3072
```

:::caution
Changing the embedding model after creating a knowledge base will cause a mismatch. DeepTutor detects this and warns you — rebuild the knowledge base if you switch models.
:::

## Search Providers

| Provider | Provider ID | Required | Notes |
| :--- | :--- | :--- | :--- |
| <img src="/provider-icons/brave.svg" alt="" width="16" height="16" /> Brave | `brave` | API key | Ranked results |
| <img src="/provider-icons/tavily-color.svg" alt="" width="16" height="16" /> Tavily | `tavily` | API key | Writes an answer |
| <img src="/provider-icons/exa-color.svg" alt="" width="16" height="16" /> Exa | `exa` | API key | Semantic search with matching passages |
| <img src="/provider-icons/jina.svg" alt="" width="16" height="16" /> Jina | `jina` | API key | Adds page text |
| <img src="/provider-icons/perplexity-color.svg" alt="" width="16" height="16" /> Perplexity | `perplexity` | API key | Writes an answer through the Agent API |
| <img src="/provider-icons/perplexity-color.svg" alt="" width="16" height="16" /> Perplexity Search | `perplexity_search` | API key | Results only, same key |
| Linkup | `linkup` | API key | Ranked results |
| Parallel | `parallel` | API key | Long page excerpts |
| Valyu | `valyu` | API key | Adds page text |
| Kagi | `kagi` | API key | Ranked results |
| You.com | `you` | API key | Results with passages |
| Firecrawl | `firecrawl` | API key | Optional page extraction |
| Serper | `serper` | API key | Google results; web and Scholar |
| Serply | `serply` | API key | Google results; web, News and Scholar |
| SerpApi | `serpapi` | API key | Google results |
| SearchApi | `searchapi` | API key | Google results; web, News and Scholar |
| SpecStream | `specstream` | API key | Writes an answer |
| <img src="/provider-icons/deepseek-color.svg" alt="" width="16" height="16" /> DeepSeek | `deepseek` | API key | China-hosted; same key as its chat models |
| <img src="/provider-icons/moonshot.svg" alt="" width="16" height="16" /> Moonshot (Kimi) | `moonshot` | API key | China-hosted; same key as its chat models |
| <img src="/provider-icons/zhipu-color.svg" alt="" width="16" height="16" /> Zhipu | `zhipu` | API key | China-hosted; same key as its chat models |
| <img src="/provider-icons/baiducloud-color.svg" alt="" width="16" height="16" /> Baidu Qianfan | `qianfan` | API key | China-hosted |
| Bocha | `bocha` | API key | China-hosted |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> Doubao | `doubao` | API key | China-hosted; a Doubao model writes the answer |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> Doubao Search Custom | `doubao_custom` | API key | China-hosted; its own key |
| Tencent Cloud Search | `tencent_search` | API key | China-hosted |
| Aliyun IQS | `aliyun_iqs` | API key | China-hosted |
| Qiniu Search | `qiniu_search` | API key | China-hosted |
| <img src="/provider-icons/searxng.svg" alt="" width="16" height="16" /> SearXNG | `searxng` | Base URL | Self-hosted, no API key needed |
| SERP Maven (Google Browser Scraper) | `google_browser_scraper` | Base URL | Self-hosted; reads Google in a real browser |
| <img src="/provider-icons/duckduckgo.svg" alt="" width="16" height="16" /> DuckDuckGo | `duckduckgo` | None | No API key needed. Uses other free engines while DuckDuckGo refuses |
| WebRouter | `webrouter` | None | Routes one search across several engines |
| None | `none` | None | Turns web search off |

### Configuration

```text
Settings → Search
Provider: Brave
API key: your-api-key
```

The `web_search` tool is enabled by default. With no search profile configured, it uses credential-free DuckDuckGo; add a profile when you want another provider, or select `none` to disable web search explicitly. Search honors the selected engine and resolves vendor search endpoints from saved chat connections where available; DeepSeek V4 chat models use DeepSeek's native web search only when no search profile is configured or DeepSeek is the selected search provider. Older `baidu` and `openrouter` values remain deprecated compatibility choices.

The number of results per search is set once in **Settings → Model configuration** (`/settings/model-config`). Providers that accept only certain counts are asked for the next larger one, and the extra results are dropped.

## Voice and Generation Providers

The unified **Voice** (`/settings/voice`, with live voice discovery and audio test) and **Multimodal generation** (`/settings/multimodal`, with live generation preview test) pages carry four services beyond LLM, embedding, and search. They are configured the same way — reusing a saved provider connection or adding a dedicated one plus a catalog of model ids — and each unlocks a specific surface.

| Service | Providers | What it unlocks |
| :------ | :-------- | :-------------- |
| **Text-to-Speech** | `openai`, `azure_openai`, `gemini`, `mistral`, `xai`, `groq`, `openrouter`, `siliconflow`, `dashscope`, `volcengine_speech`, `minimax`, `xiaomi_mimo`, `deepseek`, `zhipu`, `stepfun`, `deepgram`, `edge`, `vllm`, `custom` | Reply and reading-material read-aloud. |
| **Speech-to-Text** | `openai`, `azure_openai`, `mistral`, `xai`, `groq`, `openrouter`, `siliconflow`, `dashscope`, `volcengine_speech`, `deepgram`, `vllm`, `custom` | The composer microphone. |
| **Image Generation** | `openai`, `azure_openai`, `gemini`, `xai`, `volcengine` (Seedream), `dashscope` (Qwen-Image, Wan), `minimax`, `zhipu`, `tencent_tokenhub` (Hunyuan), `vidu`, `siliconflow`, `openrouter`, `atlascloud`, `modelflare`, `custom`, `custom_chat` | The `imagegen` chat tool. |
| **Video Generation** | `volcengine` (Seedance), `dashscope` (Wan, HappyHorse), `gemini`, `xai`, `minimax` (Hailuo), `zhipu` (CogVideoX), `tencent_tokenhub` (Hunyuan), `vidu`, `siliconflow`, `openrouter`, `atlascloud`, `modelflare`, `custom` | The `videogen` chat tool. |

Image and video generation are **tools, not modes**: once a model is configured, ask for a picture in plain language and the agent calls the tool, then previews the result inline with a downloadable file. Video generation runs as an asynchronous job, so the turn reports progress rather than blocking.

:::caution
`custom_chat` exists for providers that expose image generation through their *chat* endpoint rather than a dedicated `images/generations` one. If the wrong profile type is selected, a working key may still produce no image.
:::

### How requests are adapted

DeepTutor asks for a shape, size, length, and voice in one vocabulary, and an adapter turns that into each vendor's own fields. A video length or resolution the chosen model cannot make is refused before anything is billed. Text longer than one speech request allows is read in several parts and joined.

A chat model's reasoning effort is sent as one of the levels its vendor publishes. A level the model lacks becomes the nearest one it has, and turning thinking off on a model that always thinks uses its lowest level.

**Preview** on a video model starts a real, billed clip, except for Gemini, where it only looks the model up.

:::note
OpenAI ends its older speech models on January 6, 2027. New OpenAI voice setups use `gpt-realtime-2.1-mini`, a conversational model whose reading may occasionally differ from the text. Existing setups keep their model until you change it.
:::

## Local Models

DeepTutor works with locally-hosted models through several providers. In Docker, `localhost` means the container itself; use `host.docker.internal` or the pattern in the [Docker guide](/docs/self-hosting/docker/#connecting-to-a-local-llm-ollama--lm-studio--llamacpp--vllm) when the model server runs on the host.

### Ollama

```text
LLM profile: Ollama | llama3.1 | http://localhost:11434/v1
Embedding profile: Ollama | nomic-embed-text | http://localhost:11434/api/embed | 768
API key: leave blank
```

### LM Studio

```text
Provider: LM Studio
Model: your-model-name
Base URL: http://localhost:1234/v1
API key: leave blank
```

### vLLM

```text
Provider: vLLM
Model: your-model-name
Base URL: http://localhost:8000/v1
API key: leave blank unless the server requires one
```

### llama.cpp

```text
Provider: llama.cpp
Model: your-model-name
Base URL: http://localhost:8080/v1
API key: leave blank
```

### Lemonade

```text
Provider: Lemonade
Model: your-model-name
Base URL: http://localhost:13305/api/v1
API key: leave blank
```
