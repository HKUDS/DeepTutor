---
title: 提供方与参数参考
description: DeepTutor 语言模型、任务模型、嵌入模型、搜索、语音、多模态与本地模型提供方的完整参数参考。
quadrant: reference
---

第一次接触模型配置？先看[模型配置指南](/zh-cn/docs/get-started/models/)了解提供方、API Key 与七类模型的分工，再回到本页速查具体地址与参数。

DeepTutor 的模型 catalog 覆盖 LLM、Task Models、Embedding、Search、语音合成、语音识别、文生图与文生视频。请通过 **设置 → 模型与服务**、`deeptutor init` 或 `data/user/settings/model_catalog.json` 配置 provider profiles。模型 profiles 和选择从该 catalog 解析；旧的 `LLM_*`、`EMBEDDING_*`、`SEARCH_*` 环境变量写法已不能配置它们。项目根目录的 `.env` 文件不会自动加载。


## 配置入口和优先级

日常配置请用 **设置 → 模型与服务**；它会写入 `data/user/settings/model_catalog.json` 并 apply 变更。`deeptutor init` 只覆盖首次启动的 LLM、embedding 与 search 设置。

**快速配置（`/settings/quick-setup`）。** 按 **供应商 → 连接 → 模型** 三步完成接入，首页按服务逐行展示状态（LLM、嵌入、搜索、TTS、STT、文生图、文生视频）及已保存的供应商连接。同一个 key 会自动复用于该供应商支持的全部服务，各服务页也可单独保存连接。**DeepTutor** 与 **ModelGo**、**Modelflare**、**SiliconFlow** 列在最前；OAuth 登录支持 **OpenAI Codex**（浏览器登录）、**GitHub Copilot**（设备登录）与 **CodeBuddy / WorkBuddy**，凭据按用户私有保存。

**模型配置（`/settings/model-config`）。** 统一指定各项服务的默认模型，配置后台任务模型（默认**跟随对话模型**，或单独选型并展开覆写 10 项后台任务），并管理 **备用模型（Fallback models）**（最多 4 个按序排列的备用语言模型，主模型在输出前失败时自动切换）。**全局上下文窗口**（默认 `131,072` tokens）、温度、最大轮次以及 **运行上限（Harness limits）**（重试次数、流式空闲超时、每次搜索结果数、图像/视频超时）均在此统一设置，对所有供应商生效。

## LLM Providers

| Provider                | Binding               | 默认 Base URL                                             |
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
| CodeBuddy / WorkBuddy   | `codebuddy`           | —（SDK 登录）                                            |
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
| <img src="/provider-icons/vllm-color.svg" alt="" width="16" height="16" /> vLLM | `vllm` | —（需显式配置）                                          |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> VolcEngine | `volcengine` | `https://ark.cn-beijing.volces.com/api/v3`               |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> VolcEngine Coding Plan | `volcengine_coding_plan` | `https://ark.cn-beijing.volces.com/api/coding/v3`       |
| <img src="/provider-icons/xiaomimimo.svg" alt="" width="16" height="16" /> Xiaomi MIMO | `xiaomi_mimo` | `https://api.xiaomimimo.com/v1`                          |
| xAI (Grok)              | `xai`                 | `https://api.x.ai/v1`                                    |
| Y-API                   | `y_api`               | `https://api.y-api.bestvirtualgoods.com/v1`               |
| <img src="/provider-icons/zhipu-color.svg" alt="" width="16" height="16" /> Zhipu AI (GLM) | `zhipu` | `https://open.bigmodel.cn/api/paas/v4`                   |

常规学习请求可使用 [OpenCode Zen](https://opencode.ai/docs/console/models/)。[OpenCode Go](https://opencode.ai/docs/console/go/) 面向编程智能体。处理此类任务时请选择对应的服务商，DeepTutor 会发送客户端标识，并为每段对话使用独立的路由标识。

### 配置

```text
Settings → Language models
Provider: OpenAI
Model: gpt-6-luna
API format: OpenAI Responses
API key: sk-xxx
Base URL: https://api.openai.com/v1
```

:::tip
LLM/Task 按提供方选 **API format**，**Auto** 自动路由；默认 URL 随格式变，自填保留。凭据修改后自动发现模型，可批量选择导入，能力可覆盖。
:::

## Embedding Providers

| Provider             | Binding       | 模型示例                  | 默认维度    |
| :------------------- | :------------ | :------------------------ | :---------: |
| <img src="/provider-icons/openai.svg" alt="" width="16" height="16" /> OpenAI | `openai` | `text-embedding-3-large`  |    3072     |
| <img src="/provider-icons/gemini-color.svg" alt="" width="16" height="16" /> Gemini | `gemini` | `gemini-embedding-2`     |    3072     |
| <img src="/provider-icons/azure-color.svg" alt="" width="16" height="16" /> Azure OpenAI | `azure_openai` | 部署名称                  |      —      |
| <img src="/provider-icons/cohere-color.svg" alt="" width="16" height="16" /> Cohere | `cohere` | `embed-v4.0`              |    1024     |
| <img src="/provider-icons/jina.svg" alt="" width="16" height="16" /> Jina | `jina` | `jina-embeddings-v3`      |    1024     |
| <img src="/provider-icons/mistral-color.svg" alt="" width="16" height="16" /> Mistral | `mistral` | `mistral-embed`        |    1024     |
| <img src="/provider-icons/ollama.svg" alt="" width="16" height="16" /> Ollama | `ollama` | `nomic-embed-text`        |     768     |
| Lemonade Server       | `lemonade`    | 任意本地 embedding 模型   |      —      |
| <img src="/provider-icons/vllm-color.svg" alt="" width="16" height="16" /> vLLM / LM Studio | `vllm` | 任意 embedding 模型       |      —      |
| <img src="/provider-icons/siliconcloud-color.svg" alt="" width="16" height="16" /> SiliconFlow | `siliconflow` | `Qwen/Qwen3-Embedding-8B` |    4096     |
| <img src="/provider-icons/qwen-color.svg" alt="" width="16" height="16" /> Aliyun DashScope | `aliyun` | `qwen3-vl-embedding`     |    2560     |
| <img src="/provider-icons/openrouter.svg" alt="" width="16" height="16" /> OpenRouter | `openrouter` | 取决于 provider           |      —      |
| Opper                | `opper`      | `openai/text-embedding-3-large` | 3072    |
| 任意 OpenAI 兼容     | `custom`      | —                         |      —      |
| NVIDIA NIM | `nvidia_nim` | `nvidia/nemotron-3.5-embed-8b` | 4096 |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> Volcengine Ark | `volcengine` | `doubao-embedding-vision-251215` | 2048 |
| <img src="/provider-icons/zhipu-color.svg" alt="" width="16" height="16" /> Zhipu AI | `zhipu` | `embedding-3` | 2048 |
| <img src="/provider-icons/baiducloud-color.svg" alt="" width="16" height="16" /> Baidu Qianfan | `qianfan` | `qwen3-embedding-8b` | 4096 |
| Tencent TokenHub | `tencent_tokenhub` | `kinfra-text-embedding-4b` | 2560 |
| Custom OpenAI SDK    | `custom_openai_sdk` | —                    |      —      |

### 配置

Embedding profile 的 **Base URL** 会解析为完整 endpoint；可识别的 provider API root 会自动补全。

```text
Settings → Embedding models
Provider: OpenAI
Model: text-embedding-3-large
API key: sk-xxx
Base URL: https://api.openai.com/v1/embeddings
Dimension: 3072
```

:::caution
建好知识库之后再换 embedding 模型会引发维度不匹配。DeepTutor 会检测到并提醒你 —— 换了模型就要把知识库重建。
:::

## 搜索 Providers

| Provider | Provider ID | 必填 | 备注 |
| :--- | :--- | :--- | :--- |
| <img src="/provider-icons/brave.svg" alt="" width="16" height="16" /> Brave | `brave` | API key | 返回搜索结果 |
| <img src="/provider-icons/tavily-color.svg" alt="" width="16" height="16" /> Tavily | `tavily` | API key | 直接返回答案 |
| <img src="/provider-icons/exa-color.svg" alt="" width="16" height="16" /> Exa | `exa` | API key | 语义搜索，附相关段落 |
| <img src="/provider-icons/jina.svg" alt="" width="16" height="16" /> Jina | `jina` | API key | 附带网页正文 |
| <img src="/provider-icons/perplexity-color.svg" alt="" width="16" height="16" /> Perplexity | `perplexity` | API key | 通过 Agent API 直接返回答案 |
| <img src="/provider-icons/perplexity-color.svg" alt="" width="16" height="16" /> Perplexity Search | `perplexity_search` | API key | 只返回搜索结果，使用同一个 key |
| Linkup | `linkup` | API key | 返回搜索结果 |
| Parallel | `parallel` | API key | 附较长的网页摘录 |
| Valyu | `valyu` | API key | 附带网页正文 |
| Kagi | `kagi` | API key | 返回搜索结果 |
| You.com | `you` | API key | 搜索结果，附相关段落 |
| Firecrawl | `firecrawl` | API key | 可附带整页抽取 |
| Serper | `serper` | API key | Google 结果；网页与 Scholar |
| Serply | `serply` | API key | Google 结果；网页、News 与 Scholar |
| SerpApi | `serpapi` | API key | Google 结果 |
| SearchApi | `searchapi` | API key | Google 结果；网页、News 与 Scholar |
| SpecStream | `specstream` | API key | 直接返回答案 |
| <img src="/provider-icons/deepseek-color.svg" alt="" width="16" height="16" /> DeepSeek | `deepseek` | API key | 国内托管；与对话模型共用 key |
| <img src="/provider-icons/moonshot.svg" alt="" width="16" height="16" /> Moonshot (Kimi) | `moonshot` | API key | 国内托管；与对话模型共用 key |
| <img src="/provider-icons/zhipu-color.svg" alt="" width="16" height="16" /> Zhipu 智谱 | `zhipu` | API key | 国内托管；与对话模型共用 key |
| <img src="/provider-icons/baiducloud-color.svg" alt="" width="16" height="16" /> 百度千帆 | `qianfan` | API key | 国内托管 |
| Bocha 博查 | `bocha` | API key | 国内托管 |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> Doubao 豆包 | `doubao` | API key | 国内托管；由豆包模型直接返回答案 |
| <img src="/provider-icons/volcengine-color.svg" alt="" width="16" height="16" /> 豆包搜索 Custom 版 | `doubao_custom` | API key | 国内托管；使用单独的 key |
| 腾讯云联网搜索 | `tencent_search` | API key | 国内托管 |
| 阿里云 IQS | `aliyun_iqs` | API key | 国内托管 |
| 七牛云全网搜索 | `qiniu_search` | API key | 国内托管 |
| <img src="/provider-icons/searxng.svg" alt="" width="16" height="16" /> SearXNG | `searxng` | Base URL | 自部署，不需要 API key |
| SERP Maven（原 Google Browser Scraper） | `google_browser_scraper` | Base URL | 自部署；用真实浏览器读取 Google |
| <img src="/provider-icons/duckduckgo.svg" alt="" width="16" height="16" /> DuckDuckGo | `duckduckgo` | 无 | 不需要 API key。DuckDuckGo 拒绝访问时改用其他免费引擎 |
| WebRouter | `webrouter` | 无 | 在多个搜索引擎之间自动切换 |
| None | `none` | 无 | 关闭网页搜索 |

### 配置

```text
Settings → Search
Provider: Brave
API key: your-api-key
```

`web_search` 工具默认启用。没有配置 search profile 时，它使用无需凭据的 DuckDuckGo；需要其他引擎时添加 profile，或选择 `none` 显式关闭。搜索严格遵循所选引擎，并自动从已保存的对话连接解析厂商搜索端点；DeepSeek V4 对话模型只有在未配置 search profile 或搜索提供方选了 DeepSeek 时，才使用模型自带的原生联网搜索。旧的 `baidu`、`openrouter` 值仍只是弃用的兼容选项。

每次搜索的结果数统一在 **设置 → 模型配置**（`/settings/model-config`）中设置。有些供应商只接受固定的数量，DeepTutor 会请求更大的一档，再去掉多出的结果。

## 语音与生成提供商

整合后的 **语音**（`/settings/voice`，支持实时音色发现与试听测试）与 **多模态生成**（`/settings/multimodal`，支持实时预览测试）页面承载了除 LLM、嵌入和搜索外的四项服务。配置方式相同——复用已保存的供应商连接或添加独立连接，加一份模型 id 目录——各自解锁一个具体的功能面。

| 服务 | 提供商 | 解锁什么 |
| :--- | :----- | :------- |
| **语音合成（TTS）** | `openai`、`azure_openai`、`gemini`、`mistral`、`xai`、`groq`、`openrouter`、`siliconflow`、`dashscope`、`volcengine_speech`、`minimax`、`xiaomi_mimo`、`deepseek`、`zhipu`、`stepfun`、`deepgram`、`edge`、`vllm`、`custom` | 助手回复和阅读材料的朗读。 |
| **语音识别（STT）** | `openai`、`azure_openai`、`mistral`、`xai`、`groq`、`openrouter`、`siliconflow`、`dashscope`、`volcengine_speech`、`deepgram`、`vllm`、`custom` | 输入框上的麦克风。 |
| **文生图** | `openai`、`azure_openai`、`gemini`、`xai`、`volcengine`（Seedream）、`dashscope`（Qwen-Image、Wan）、`minimax`、`zhipu`、`tencent_tokenhub`（混元）、`vidu`、`siliconflow`、`openrouter`、`atlascloud`、`modelflare`、`custom`、`custom_chat` | `imagegen` 聊天工具。 |
| **文生视频** | `volcengine`（Seedance）、`dashscope`（Wan、HappyHorse）、`gemini`、`xai`、`minimax`（Hailuo）、`zhipu`（CogVideoX）、`tencent_tokenhub`（混元）、`vidu`、`siliconflow`、`openrouter`、`atlascloud`、`modelflare`、`custom` | `videogen` 聊天工具。 |

图像与视频生成是**工具，不是模式**：配好模型之后，用自然语言要一张图，智能体就会调用工具，并把结果内联预览、附上可下载的文件。视频生成以异步任务运行，所以这一轮会报告进度，而不是干等着。

:::caution
`custom_chat` 是给那些通过 *chat* 端点而非专门的 `images/generations` 端点提供图像生成的提供商用的。如果 profile 类型选错，key 有效也可能无法出图。
:::

### 请求如何适配

DeepTutor 用同一套说法描述比例、尺寸、时长和音色，再由适配层转换成各家供应商自己的字段。所选模型做不到的视频时长或分辨率，会在计费之前直接提示。超过单次朗读上限的文字会分段合成，再拼接成一段音频。

对话模型的思考强度也按供应商公布的档位发送。所选模型没有的档位，会换成它支持的最接近一档；始终思考的模型无法关闭思考，选择关闭时使用最低一档。

视频模型的**预览**会真实生成一段短片并计费，只有 Gemini 是仅查询模型信息。

:::note
OpenAI 将于 2027 年 1 月 6 日停用旧的朗读模型。新建的 OpenAI 语音配置使用 `gpt-realtime-2.1-mini`，它是对话模型，读出的内容偶尔会与原文略有出入。已有配置会保留原来的模型，需要你自行更换。
:::

## 本地模型

DeepTutor 通过若干 provider 支持本地托管的模型。Docker 里连接宿主机模型时，`localhost` 指容器自身；请用 `host.docker.internal` 或参考 [Docker 部署与运维](/zh-cn/docs/self-hosting/docker/#连本地-llmollama--lm-studio--llamacpp--vllm)。

### Ollama

```text
LLM profile: Ollama | llama3.1 | http://localhost:11434/v1
Embedding profile: Ollama | nomic-embed-text | http://localhost:11434/api/embed | 768
API key: 留空
```

### LM Studio

```text
Provider: LM Studio
Model: your-model-name
Base URL: http://localhost:1234/v1
API key: 留空
```

### vLLM

```text
Provider: vLLM
Model: your-model-name
Base URL: http://localhost:8000/v1
API key: 留空；只有服务端要求时才填写
```

### llama.cpp

```text
Provider: llama.cpp
Model: your-model-name
Base URL: http://localhost:8080/v1
API key: 留空
```

### Lemonade

```text
Provider: Lemonade
Model: your-model-name
Base URL: http://localhost:13305/api/v1
API key: 留空
```
