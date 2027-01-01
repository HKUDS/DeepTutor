---
title: Model setup guide
description: A beginner-friendly guide to DeepTutor's providers, API keys, Codex sign-in, and seven model categories—showing what you need on day one.
quadrant: explanation
---

When you open **Settings → Models & services**, you see seven sections: **Quick setup** (`/settings/quick-setup`), **Model configuration** (`/settings/model-config`), **Language models** (`/settings/llm`), **Embedding models** (`/settings/embedding`), **Search** (`/settings/search`), **Voice** (`/settings/voice`), and **Multimodal generation** (`/settings/multimodal`). You do not need to configure all of them to start using DeepTutor.

This guide explains what those terms mean, which single model you need on day one, how account sign-in (such as OpenAI Codex) works, and how to avoid the most common beginner mistakes. If you already know the concepts and want default base URLs or local endpoints, go to [Provider reference](/docs/get-started/providers/).

![Settings → Models & services navigation rail showing all seven service sections](/screenshots/dev/models-settings-overview.png)

## 1. Four core terms in plain language

| Term | Where you see it | What it means |
| --- | --- | --- |
| **Provider** | **Quick setup** | **Where your AI comes from**—for example **DeepTutor**, **ModelGo**, **Modelflare**, **SiliconFlow**, OpenAI, DeepSeek, DashScope (Qwen), OpenRouter, or a local Ollama server. Save credentials once through Quick setup's three-stage **Provider → Connect → Models** wizard, and every service that vendor supports can reuse the same saved connection. |
| **Model** | **Language models**, etc. | **The specific AI model doing the work.** One provider usually offers multiple models—some optimize for fast chat, some for step-by-step reasoning, and some for reading images. |
| **API key** | **API key** | **An access credential for programs.** It is a token issued by a platform (often starting with `sk-`) used to authenticate requests and bill usage. It is **not** your website login password. |
| **Base URL** | **Provider URL / Base URL** | **The server address where DeepTutor sends requests.** Leave it blank for official cloud defaults; enter the platform's documented API endpoint only for gateways or self-hosted servers (never the vendor's marketing homepage). |

## 2. Seven services: what you need now vs. later

In **Settings → Runtime status**, DeepTutor grades each capability as a blocker, warning, or suggestion. Optional services that you have not configured are never treated as errors.

### Required on day one (only one)

- **Language models**: The main brain behind Chat, Solve, Practice, Deep Research, Mastery Path, Books, and the Learning Notebook. **Configure one language model and most of DeepTutor works right away.**

### Ready out of the box (no setup needed)

- **Search (`/settings/search`)**: The `web_search` tool is enabled by default and uses credential-free **DuckDuckGo** when no search provider is configured. Configure **Search** when you want another engine (such as Brave, Tavily, Exa, Bocha, Doubao, DeepSeek, Kimi, or self-hosted SearXNG), want to tune the web fetch backend, or want to select `none` to turn web search off. Search strictly honors your selected engine and reuses saved provider connections for vendor search endpoints; **DeepSeek V4** native web search is used only when no search profile is set or DeepSeek is selected.

### Optional (add only when you need the feature)

| Service | What it unlocks | When to configure it |
| --- | --- | --- |
| **Embedding models** | Converts your PDFs and notes into searchable vectors so DeepTutor can retrieve exact passages across large collections. | **When you are ready to build a Knowledge Base.** Attaching a single file in Chat with `+` does not require an embedding model. |
| **Background task model** | Handles background jobs such as chat titles, starter suggestions, reading helpers, and Math Animator / Video Lesson code repairs. | Set under **Model configuration** (`/settings/model-config`): defaults to **Follow the chat model**, or pick a faster/cheaper model with optional overrides for 10 individual background tasks. |
| **Voice (`/settings/voice`)** | Unified **Text-to-Speech (TTS)** (reads replies, study materials, Video Lesson narration, and Audio Overviews aloud) and **Speech-to-Text (STT)** (composer microphone), with live voice discovery and an audio test button. | When you want spoken explanations, podcasts, or voice input. |
| **Multimodal generation (`/settings/multimodal`)** | Unified **Image Generation** (`imagegen`) and **Video Generation** (`videogen`) chat tools, with a live generation preview test. | When you want the tutor to generate illustrations or short videos in chat. |

:::caution[Solving a photo does not require Multimodal image generation]
Reading an uploaded problem photo, screenshot, or PDF figure relies on your **Language model's image-input (Vision) capability**, not on the **Multimodal** image-generation service. Choose a vision-capable language model if you plan to use Vision Solver or study illustrated papers.
:::

## 3. Three ways to get a model (including OpenAI Codex sign-in)

| Path | Best for | Cost & setup | Examples |
| --- | --- | --- | --- |
| **Account sign-in (OAuth)** | Readers who already have an eligible subscription and prefer browser login over API keys | Uses your existing account permissions and allowance | **OpenAI Codex** (ChatGPT account), **GitHub Copilot**, **CodeBuddy / WorkBuddy** |
| **Cloud API key (pay-as-you-go)** | Most learners; flexible access to strong models with no local GPU required | Create a key in the provider's developer console and add credit; billed by actual usage | **DeepTutor**, **ModelGo**, **Modelflare**, **SiliconFlow**, **OpenAI**, **Anthropic**, **Gemini**, **DeepSeek**, **DashScope (Qwen)**, **Zhipu AI**, **OpenRouter** |
| **Local models** | Privacy-focused or offline study on a computer with enough RAM or GPU | Free, no API key required; speed and quality depend on your hardware | **Ollama**, **LM Studio**, **llama.cpp**, **Lemonade**, **vLLM** |

:::caution[A chat web subscription is not the same as API credit]
Paid web chat plans (such as ChatGPT Plus or standard consumer web memberships) do not automatically include API console credits. For API-key providers, create your key in the vendor's **API developer console** and verify available balance. If you want to reuse a ChatGPT plan directly, choose **OpenAI Codex** (account sign-in) instead of **OpenAI** (API key).
:::

### Signing in with OpenAI Codex

OpenAI Codex sign-in uses your own ChatGPT subscription without an `OPENAI_API_KEY`:

1. Open **Settings → Quick setup** and choose **OpenAI Codex**.
2. Complete the browser sign-in opened by DeepTutor. The provider redirects back to `GET /api/auth/openai-codex/callback` with `code` and `state` (or `error` if declined).
3. Once the callback page confirms authentication was received, return to DeepTutor. Models load from your account's live catalog (becoming the active model automatically only if no LLM was configured yet).

Tokens live exclusively in `data/system/user-secrets/<owner>/private/openai-codex/`—DeepTutor never reads or modifies `~/.codex`, and tokens are isolated to each signed-in account rather than shared via user grants. On local Docker or Podman deployments, use the temporary loopback callback bridge documented in the repository's [containerization guide](https://github.com/HKUDS/DeepTutor/blob/dev/docs-for-dev/CONTAINERIZATION.md#temporary-local-codex-oauth-bridge).

## 4. Reading model capability toggles

In **Settings → Models & services → Language models**, DeepTutor detects each model's capabilities automatically, and you can override four switches per model when needed:

![Language model card in Settings → Language models showing the Tool calling, Vision, JSON output, and Reasoning toggles](/screenshots/dev/models-capabilities.png)

| Capability | What it affects | How to choose |
| --- | --- | --- |
| **Tool calling** | Lets the tutor search files, run web search, save notes, and invoke workspace tools | Pick a model with reliable tool calling to get the full DeepTutor workflow. |
| **Image input (Vision)** | Lets the tutor read photos of homework, screenshots, and figures inside PDFs | Needed for Vision Solver and reading illustrated documents. |
| **Reasoning** | Enables deeper step-by-step thinking and the **Reasoning effort** control | Helpful for difficult math proofs and Deep Research; lower effort speeds up everyday chat. |
| **JSON output** | Improves reliability when generating quizzes, Mastery Paths, and book outlines | Supported by mainstream cloud models; check this switch if a small local model fails structured tasks. |

Capability defaults, published context-window capacities, and Top-3 recommended chat models are backed by a bundled `models.dev` metadata snapshot so new deployments work offline immediately. When vendors ship brand-new releases between DeepTutor updates, click **Refresh model catalog** at the bottom of **Settings → Language models** to sync the latest `models.dev` metadata in memory on demand.

## 5. Model configuration: defaults, fallbacks, context & limits

**Settings → Model configuration** (`/settings/model-config`) is the central control panel for how your models run across DeepTutor (absorbing the older Task models and Capabilities pages):

- **Default models**: Pick the active default model for every service (`LLM`, `Embedding`, `Search`, `TTS`, `STT`, `Image Gen`, `Video Gen`) in one view.
- **Background task model**: Defaults to **Follow the chat model**, or choose a faster, lower-cost model; expand the foldable section to override any of the **10 background tasks** individually.
- **Fallback models**: Configure up to **4 ordered fallback LLMs** that DeepTutor automatically tries in sequence if the primary model fails before producing output.
- **Global context window & chat budgets**: Sets the shared context window (default **`131,072` tokens**, with automatic compression across models), temperature, max rounds, and exploring/responding token budgets.
- **Harness limits & per-feature settings**: Configure chat/task retries, stream idle timeout, web search max results, and image/video generation timeouts, plus foldable per-feature overrides for Solve, Question, Research, Math Animator, Visualize, and Co-writer.

## 6. How Settings protects your working setup

**Quick setup** (`/settings/quick-setup`) displays a one-row-per-service home view alongside your saved provider connections, checks keys before saving, and persists each step as you finish it. You can leave at any point and come back later.

The other model pages use a **draft-and-apply** workflow, so a broken edit never overwrites a working setup:

1. **Add or change a model**: Open **Language models**, add a model or edit its connection, and click **Test model**.
2. **Choose the default**: Click **Set as default**, or pick the default of every service in **Model configuration**.
3. **Apply changes**: Click **Apply changes** in the bottom bar and wait for **Applied**.

All model settings are stored in `data/user/settings/model_catalog.json`. Project-root `.env` files are not loaded.

:::caution[Switching embedding models after building a Knowledge Base]
If you already built a Knowledge Base and later switch to a different **Embedding model** or vector dimension, the existing index will no longer match. DeepTutor detects the mismatch and prompts you to **Re-index** affected Knowledge Bases—your original files stay intact.
:::

## 7. Common beginner issues

| Symptom | Usual cause | Fix |
| --- | --- | --- |
| `No active LLM model is configured` | No model is set as default, or you clicked **Save draft** instead of **Apply changes** | Open **Language models**, confirm the **Default model** badge, and click **Apply changes**. |
| **Quick setup** finds models, but **Test model** fails | The provider is reachable, but your account lacks access to that model, has no credit, or the Model ID has a typo | Pick a model your account can call, verify the exact **Model ID** in provider docs, and check your API balance. |
| Requests time out or fail to connect | The provider's marketing homepage or placeholder `https://api.example.com/v1` was entered as the URL | Leave **Provider URL** blank for official defaults, or paste the exact API endpoint from your provider's integration guide. |
| Docker cannot reach local Ollama | Inside Docker, `localhost` points to the container itself, not your host computer | Replace `localhost` with `host.docker.internal`; see the [Docker guide](/docs/self-hosting/docker/). |
| Changing the default model did not change an old chat | Existing conversations retain their previous session model | Switch the model using the selector beside the chat composer, or start a new chat. |

## 8. Tip: update settings from chat later

Once one language model is working, you can ask DeepTutor in plain language to adjust settings—for example, switching languages or checking readiness. DeepTutor probes candidate changes before saving them, and whenever an API key is needed, the UI opens a dedicated credential form directly to your local server so **keys never enter model chat context**.

## Next steps

- Look up default URLs, bindings, and local server templates → [Provider reference](/docs/get-started/providers/)
- Walk through installing Open DeepTutor and sending your first message → [Quickstart](/docs/get-started/desktop/)
- Inspect runtime health and readiness grades → [Settings](/docs/self-hosting/settings/)
