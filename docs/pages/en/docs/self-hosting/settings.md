---
title: Settings
description: The control plane for DeepTutor — appearance, network, workspace, models, parsing, video learning, agents, memory, and updates.
quadrant: how-to
---

Settings is the operational control plane for DeepTutor. Most sections use a **draft-and-apply** model: you edit a draft, test it, then **Apply** — so a bad provider change never takes down a working setup. Values persist to `data/user/settings/*.json` (and a couple of YAML files) in your account. The file names and the setup-agent keys are listed in [Runtime home & configuration](/docs/self-hosting/).

## Where it is

Open **Settings** from the gear icon at the bottom of the left sidebar (or from the **Account Menu**). Each section opens as an independent `/settings/<section>` page with a searchable navigator and a shared staged-draft **Apply** bar, organized into **six groups**:

![Settings and its section navigator](/screenshots/dev/settings.png)

| Group | Sections | What it controls |
| --- | --- | --- |
| **Personal** | **General**, **Workspace**, **Data migration**, **Appearance**, **Usage statistics** | UI and linked model output language, subject workspaces and storage migration, interface layout (`New` / `Previous` / `Classic`), themes, reading typography, math/code display, and model usage activity. |
| **Models & services** | **Quick setup**, **Model configuration**, **Language models**, **Embedding models**, **Search**, **Voice**, **Multimodal generation** | 3-stage setup wizard and saved provider connections (with **DeepTutor** first), default/background/fallback models, global context window, harness limits, vendor search and web fetch, unified TTS + STT, and unified image + video generation. |
| **Learning & conversation** | **Conversation**, **Attachments**, **Video Learning**, **Learner profile**, **Learning progress**, **Guardian**, **Memory** | Empty-chat starting points, upload caps (admin), YouTube/Invidious playback (admin), learner profile and guardian controls, reading & learning progress overview (`/settings/progress`), and memory consolidator tuning. |
| **Features & integrations** | **Tools**, **Partners & agents**, **Knowledge & documents** | Eight user-toggleable built-in tools, 11 subagent connectors, and eight document parsing engines plus the image description model. |
| **System** | **Network**, **Runtime status**, **About** | Frontend-to-backend API base, ports and CORS, backend health and Readiness matrix, version, install type, and update path. |
| **Archived** | **Archived chats** | Search, restore, or permanently delete archived conversations. |

## Choose the right scope

Use **Settings** to configure the application, model providers, document parsing, and workspace policies. Use the **Account Menu** at the bottom of the sidebar for account-scoped reusable assets: **Personalization** (`Personas`, `HTML pages`, `Memory`) and **Apps and extensions** (`Skills`, `MCP Services`, `CLI Apps`, `Subagents`)—see [Extensions & personalization](/docs/customize/). Use the active workspace's **Chat**, **Learning**, **Resources**, and **Schedule** for daily study; **Partners** stays account-scoped across workspaces.

Personal preferences accompany the account across workspace switches. Deployment settings such as provider infrastructure, attachments, Video Learning, local subagent execution, and application installation may require an administrator. Changing a workspace's resource selection does not change either type of ownership.

## Workspace resources and instructions

Open **Settings → Workspace** to create or manage a workspace. Give it a useful name, configure its root folder when needed, and add instructions that describe the project or course. Those instructions accompany work in that workspace; a reusable persona remains a separate account preset.

For an existing workspace, open **Assigned resources**. Skills, MCP services, and knowledge bases each have an independent choice:

| Mode | Effect |
| --- | --- |
| **Inherit available resources** | Preserve the account's existing access rules and include newly available resources automatically |
| **Only selected resources** | Allow the checked entries only; checking none allows none of that category |

Save the selection, return to **Chat**, and check its resource picker (`+`). Assignments are references: removing an assignment preserves the original library resource. The **Manage library** link opens the relevant catalog for editing the resource itself. If an item is marked unavailable, repair the connection, installation, or source; leaving a stale reference selected does not restore it.

The workspace policy is an upper bound. Selecting skills or MCP services in a conversation can narrow it further; clearing a conversation selection restores inheritance from the workspace. On a shared deployment, per-user grants are applied as well. The policy never reveals another account's files or credentials.

A Partner can bind an owner workspace to share its current materials. Manage those materials in the workspace's Resources; configure the Partner's identity, channels, and model from Partners. See [Partners](/docs/channels/).

## Move data to another computer

**Settings → Personal → Data migration** exports selected workspace data as a ZIP. To bring that ZIP to another computer, open the same page there and use **Import from ZIP**: pick the file, wait for the upload and check, review what it contains, name the new workspace, and select **Import**. The import always creates a new workspace owned by the signed-in account; existing workspaces are never changed.

The ZIP is checked before anything is written: every file must match the export manifest, unsafe paths and damaged databases are rejected, and files the manifest does not list are ignored. Archives up to 1 GiB (4 GiB unpacked) are accepted.

This version imports conversations with their attachments, generated outputs, and presented files. Other exported data, such as notebooks, mastery, books, and knowledge bases, is listed as **not imported**. The whole import is refused when a conversation uses a knowledge base, has an unfinished answer, or references a missing attachment, when the ZIP comes from a newer DeepTutor or uses PocketBase, or when this server stores conversations in PocketBase. If an import is interrupted, **Recover migration** under **Recent operations** removes the partially created workspace.

## Appearance and General

**Settings → Appearance** (`/settings/appearance`) controls the **Interface layout** switcher (**New** Focus layout by default, **Previous**, or **Classic**—also accessible from **Account Menu → Help and documentation**), five built-in themes (**System**, **Default**, **Cream**, **Dark**, and **Glass**, each with a live preview tile), learning text scale and spacing, math rendering in user messages, and **Code blocks** (syntax theme, line numbers, and wrapping).

The two language toggles live on **Settings → General** (`/settings/general`) alongside guided setup shortcuts: **Interface language** covers navigation, settings, and status text; **Model output language** sets the default language of chat and capability responses. When both match, changing the interface language also updates the output language after confirming; when they already differ, only the interface changes.

![Appearance settings](/screenshots/dev/appearance.png)

## Models & services

The **Models & services** group covers every model provider and media capability across seven pages:

- **Quick setup** (`/settings/quick-setup`) — absorbs the previous Connections view. Run the 3-stage wizard (**Provider → Connect → Models**) or manage saved provider connections from the service summary row (**DeepTutor** is listed first alongside ModelGo, Modelflare, and SiliconFlow). Enter a vendor key once and reuse it across every service that vendor serves.
- **Model configuration** (`/settings/model-config`) — consolidates default selections, background task overrides, fallback chains, chat context limits, harness limits, and per-feature settings (see below).
- **Language models** (`/settings/llm`) and **Embedding models** (`/settings/embedding`) — master–detail profiles and model catalogs; credential edits trigger model discovery for bulk import, with automatic detection or manual overrides for tools, images, JSON, and reasoning.
- **Search** (`/settings/search`) — selects the active web search engine, reuses vendor search endpoints from saved chat connections, supports DeepSeek V4 native search, and configures the web fetch backend.
- **Voice** (`/settings/voice`) — unifies **Text-to-Speech** (read-aloud) and **Speech-to-Text** (composer microphone) with live voice discovery and an inline audio test.
- **Multimodal generation** (`/settings/multimodal`) — unifies **Image Generation** and **Video Generation** (which expose `imagegen` and `videogen` as chat tools) with a live preview test.

Use **Test** before **Apply**—a green test confirms the profile can complete a minimal call, not that the model fits every capability.

### Model configuration

**Settings → Model configuration** (`/settings/model-config`) absorbs the former Task models and Capabilities views. Changes take effect on the next request after you **Apply**, with no restart required:

- **Default models & Background task model** — pick defaults for chat, embeddings, search, voice, images, and video, set a shared background task model (`Follow the chat model` or a lighter model), and expand the foldable override list for 10 individual background tasks.
- **Fallback models** — order up to **4 fallback LLMs** tried in sequence when the primary chat model fails before producing any text, before retries run.
- **Chat global context window & feature settings** — configure the shared **131,072-token** context window, temperature, max rounds, exploring/responding budgets, and foldable **Settings for each feature** (Solve, Question, Research, Math animator including `repair_timeout`, Visualize, and Co-writer).
- **Harness limits** — tune reliability and wait bounds:

| Setting | Default | Range |
| --- | --- | --- |
| Chat retries | 2 | 0–10 |
| Background task retries | 8 | 0–10 |
| No-response limit | 90 seconds | 30–1800 seconds |
| Results per search | 5 | 1–10 |
| Image wait | 300 seconds | 30–3600 seconds |
| Video wait | 600 seconds | 60–7200 seconds |

See [Chat Workspace](/docs/learning-workspace/chat/) for how Chat uses these models in context, and [Providers](/docs/get-started/providers/) for setup recipes.

### Try keyless web search and fetch with WebRouter

DeepTutor 1.7.6 includes [WebRouter](https://github.com/Nimbleway/webrouter) for both tools when the providers module is installed. The two settings are independent and need no WebRouter API key.

1. In **Settings → Quick setup** (or directly in **Settings → Search**), add **WebRouter (no proxy support)** if it is not already configured.
2. In **Settings → Search**, choose **Add search configuration**, select the WebRouter provider, and click **Continue**. Choose **Set as default** for the new configuration. WebRouter search requires a blank search proxy.
3. On the same page, under **Web fetch backend**, choose **WebRouter** in **Backend** and click **Apply** to save your changes. If the page shows a `DEEPTUTOR_FETCH_BACKEND` override, the deployment setting takes precedence.
4. In a chat that has access to the web tools, ask: “Search the web for the Python `pathlib` documentation, then fetch `https://docs.python.org/3/library/pathlib.html` and show me the section on `Path.read_text`.” Look for search results with source links and Markdown from the fetched page. The chat still uses your configured language model.

Both adapters ignore backend credentials from the server environment in this setup. Web Fetch is for public URLs and still applies DeepTutor’s URL safety checks. See the [WebRouter documentation](https://docs.webrouter.net/) for details on backend routing.

## Knowledge & documents

**Settings → Knowledge & documents** (`/settings/knowledge`) selects the **document parsing** engine that converts uploads into text for knowledge bases and question generation—**Text-only** (`text_only`), **MinerU** (`mineru`), **Docling** (`docling`, local or remote Docling Serve with layout/enrichment options), **markitdown** (`markitdown`), **PyMuPDF4LLM** (`pymupdf4llm`), **LiteParse** (`liteparse`), **PaddleOCR** (`paddle`), or **Apache Tika** (`tika`)—plus the optional **Image description model** for describing embedded figures. Local model downloads are **off by default**. See [Knowledge Center → Document parsing](/docs/learning-workspace/knowledge/#document-parsing).

## Learning, conversation, and tools

Pages under **Learning & conversation** and **Features & integrations** tune daily study and chat behavior:

- **Conversation** (`/settings/starters`) — how much recent activity shapes the starting suggestions under an empty composer, plus the default consult agent or Partner and round limit for new chats.
- **Attachments** (`/settings/attachments`, admin-gated) — upload size caps and extracted-text budgets for chat attachments.
- **Video Learning** (`/settings/video-learning`, admin-gated) — choose the caption provider and configure a self-hosted Invidious browsing/API origin with a connection test. Immersive Reading uses native YouTube playback; changing these settings preserves materials and progress.
- **Learning progress** (`/settings/progress`) — review reading progress and recent learning activity across workspaces; **Learner profile** (`/settings/learner-profile`) and **Guardian** (`/settings/guardian`) appear automatically for learner or guardian accounts.
- **Tools** (`/settings/tools`) — the eight user-toggleable built-in tools (`brainstorm`, `web_search`, `paper_search`, `zotero_search`, `reason`, `geogebra_analysis`, and—once configured—`imagegen` / `videogen`). Retrieval, memory, notebook, and workspace execution tools remain context-gated or capability-owned and mount only when the turn permits them.

MCP servers are **not** here: each account manages its own from **Account Menu → Apps and extensions → MCP Services** (`/space/mcp`), or adds a remote server by URL. See [MCP Services](/docs/customize/mcp/).

![Video Learning settings](/screenshots/dev/settings-video.png)

### Set one context window for Chat

Open **Settings → Model configuration → Chat → Agent context window**. The default is **131,072 tokens**. The value applies to the next turn, across providers and model switches. You can connect a model without entering its context length. When provider metadata or the built-in model list gives a smaller capacity, Chat uses the smaller limit for that request and keeps your setting. For an unknown deployment with no metadata, choose a window your server can accept.

The window covers input **and** output. Chat targets about 35% for earlier conversation (up to 131,072 tokens). It summarizes older exchanges and keeps recent messages in full when possible. Before each model call, the agent accounts for instructions, tools, history, attachments and the current request. It keeps a 10% safety margin, reserves room for the reply, and shortens older tool results under pressure. If the required input cannot fit, shorten it or remove attachments.

Open **Context window** by the composer to check estimated input, reserved output and free space. Estimates can change after the provider reports usage. In an idle, ordinary chat, **View summary** shows the summary for the selected branch. **Compact history** asks the selected model to summarize older messages, which can incur model charges. It keeps the latest exchange and the original conversation. Editing or deleting an earlier message can invalidate a summary.

## Configure it from Chat

Most of this page can also be reached by asking. *"Switch the interface to Chinese and use a better PDF parser"* is a sentence, and the assistant will inspect the install, apply the change, and tell you what it costs you — instantly, after a restart, or after a re-index.

This is a normal chat turn with four tools added, so a configuration question in the middle of other work does not throw away your knowledge bases or your search tool. It activates on objective signals — you picked it, your message pairs an action word with a configuration object, or this is your first conversation on an install that still has a real gap — rather than on the model's sense that configuration might be relevant.

Three rules keep it from being reckless:

- **A new model or provider is probed before it is committed.** The probe runs against a candidate configuration that never reaches disk. Without that ordering, a bad value would be written first and verified second — and the very next turn, including the one that would undo the mistake, would run on a model that cannot be reached.
- **API keys never enter the model's context.** When a change needs a credential, the assistant opens the matching form in the composer and your browser posts the key straight to the server. No setting in the writable table can even represent a secret.
- **Every knob carries its scope and its effect.** Personal settings live in your own profile; deployment-wide ones are administrator-only. That is data, not prompt etiquette, which is why the answer reliably says whether you need to restart.

It can also do the slow jobs: installing a parsing engine or fetching its model weights, following the install log inside the single call rather than leaving you to poll. Only allow-listed engine ids — never an arbitrary package name or command.

## Partners & agents

**Settings → Partners & agents** (`/settings/agent-*`, admin-gated) configures the **11 subagent connectors you can call on in chat** — **Claude Code**, **Codex**, **Grok CLI**, **Antigravity CLI**, **Kimi CLI**, **opencode**, **MiMo Code**, **Hermes Agent**, **Hermes Agent (remote)**, **OpenClaw**, and **DeepSeek Harness**. Each local tab reports whether the command exists on this machine, offers model-list sync where supported, and exposes that harness's unattended-run parameters. See [Subagents](/docs/customize/agents/).

![Partners and agents settings](/screenshots/dev/settings-agents.png)

## Memory

**Settings → Memory** (`/settings/memory`) tunes the chunk-based consolidator: LLM-round budgets per L2 surface and L3 slot for **Update** and **Audit**, plus **Dedup** iterations. See [Memory](/docs/learning-workspace/memory/).

## System: Network, Runtime status, and About

- **Network** (`/settings/network`) — frontend proxy API base, ports, and CORS rules.
- **Runtime status** (`/settings/status`) — backend health, resident memory, and the **Readiness** matrix grading capabilities as blocker, warning, or suggestion (optional unconfigured capabilities are not faults).
- **About** (`/settings/about`) — linked from the sidebar version badge with an update-state dot; identifies the running version, install type, stable release channel, latest published release, release notes, and **Send feedback** (also in the **Account Menu**) to report issues or suggest ideas to GitHub. Checks are cached for 24 hours and can be disabled for offline or controlled deployments; DeepTutor never starts an install without confirmation.

Automatic **Update and restart** is offered only for a regular PyPI install inside the active virtual environment and when DeepTutor owns the launcher process. Active conversations must finish before the updater can start; it then hands off to a worker, upgrades the package, and reconnects to the same data directory. Source checkouts stay in Git, Docker deployments update their image, and unknown or direct-artifact installs receive a manual path instead.

![About and installation information](/screenshots/dev/settings-about.png)

## Deployment notes

- Project-root `.env` is intentionally ignored as application config.
- Runtime settings live under `data/user/settings/` unless you set `DEEPTUTOR_HOME` or `deeptutor start --home`.
- Docker browsers use the frontend origin; its proxy reaches the backend. Split deployments set that backend target in **Network**.

## See also

- [Providers](/docs/get-started/providers/) — model and search setup recipes
- [Extensions & personalization](/docs/customize/) — Personalization (`Personas`, `HTML pages`, `Memory`) and Apps & extensions (`Skills`, `MCP Services`, `CLI Apps`, `Subagents`)
- [Docker](/docs/self-hosting/docker/) — port and reverse-proxy notes
- [Memory](/docs/learning-workspace/memory/) · [Knowledge Center](/docs/learning-workspace/knowledge/) · [Subagents](/docs/customize/agents/)
