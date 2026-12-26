---
title: Chat, Solve & Research
description: Run grounded conversations, solve photographed problems, generate cited research reports, and understand how the DeepTutor agent loop dispatches tools.
quadrant: how-to
---

Select your [workspace](/docs/learning-workspace/workspaces/) and open **Home → Chat** (`/chat`). Every conversation runs on DeepTutor's unified agent loop—capable of reading attached files, querying Knowledge Bases, executing tools, solving photographed problems, and writing cited research reports.

![Home and the conversation composer](/screenshots/dev/overview.png)

## 1. Layout and composer controls

| Region | What it does |
| --- | --- |
| **Left sidebar** | Workspace switcher at the top, above workspace-scoped **Home**, **Learning**, and **Resources**, plus account-level **Partners** and **Personalization** (and **My profile** when authentication is enabled). |
| **Composer** | **Bottom-left** selects the turn's capability (`Chat`, `Solve`, `Quiz`, `Research`, `Visualize`, etc.) and adds one-turn references (`+`). **Bottom-right** sets sticky session context: connected agent (`@`), Knowledge Bases, Persona, and Model. The microphone transcribes only the current draft. |
| **Activity panel** (top-right) | Live trace of tool calls (`Done · 21s`), cited sources, generated files, and uploads, plus an **Open** box to view a URL or local file inline. Icons beside it save content to **Favorites** or export the thread as Markdown. |

### Sticky session context vs. `+` one-turn references

- **Sticky context** persists across turns in the session until you change it: selected capability, workspace binding, enabled tools, **Knowledge Bases** (database icon—served by `rag` for LlamaIndex / GraphRAG / LightRAG / IMA, or agentic tree walking for PageIndex, Obsidian, and MarginNote 4), **Persona** (person icon—`Default`, `peer`, `research-assistant`, `teacher`, or custom presets), **Model** (switchable mid-session), and `@` connected agents (configured defaults live in **Settings → Conversation**).
- **One-turn references (`+` button)** attach to the current message only unless you toggle reuse:
  - **Attach files**: PDF, image, Office doc, Markdown, or data file.
  - **Chat History** / **My Agents**: past conversations or imported Claude Code / Codex / ChatGPT transcripts ([My Agents](/docs/customize/agents/)).
  - **Books / Reading / Notebooks / Question Bank**: items from [Resources & Favorites](/docs/learning-workspace/resources/).
  - **Memory**: a specific memory document you want cited explicitly.

### Replying to an earlier answer & Little Tutor

- **Quote reply**: Click **Reply to this answer** (bent arrow) below any finished message to quote it above your draft without regenerating earlier turns.
- **Little Tutor**: Highlight any passage in a reply and open **Little Tutor** to branch an independent, source-grounded sidebar thread without global memory or general tools derailing your main conversation.

![A follow-up about the first formula with the earlier answer quoted above the draft](/screenshots/dev/chat-reply.png)

## 2. Built-in turn modes: Vision Solver & Deep Research

Beyond default `Chat` (and editable starting prompts under an empty composer), switching **Mode** hands the turn to a specialized multi-stage capability:

### Vision Solver (`Solve`)

Use **Solve** (`deep_solve`) when working from a photographed worksheet, textbook problem, or math derivation:

1. In **Chat**, open the capability menu (**More Capabilities**) and choose **Solve**.
2. Click **`+`** to attach a photo cropped to the single problem (keep all labels, units, and boundary conditions visible).
3. Ask for step-by-step verification: `"Solve this. Show each step, then the final answer. Stop and ask if the figure is ambiguous."`
4. **Geometric figures**: For geometry constructions, enable `geogebra_analysis` under **Settings → Tools** before sending so Solve can translate the figure into GeoGebra commands (leave it off for pure algebra).
5. Worth revisiting later? Save the problem into [Questions & Practice](/docs/learning-workspace/questions/).

### Deep Research (`Research`)

Use **Research** (`deep_research`) when a quick chat reply is too thin and you need a structured report backed by verifiable citations:

1. Choose **Research** in the capability menu.
2. Attach a Knowledge Base to restrict or ground research in your own paper library, or leave it off to use the workspace's permitted web and arXiv preprint search.
3. Ask one bounded research question (for example: `"What changed in retrieval-augmented generation after 2023? Cite the papers you use, and stop at six."`).
4. Inspect the cited sources before relying on any claim, save key passages to **Favorites** ([Resources & Favorites](/docs/learning-workspace/resources/#favorites)), and synthesize your draft in the [Learning Notebook](/docs/learning-workspace/notebook/).

## 3. How the agent loop & tools work

A chat turn is an iterative loop rather than a single text completion:

1. The model reads your prompt and mounted context, then either answers or plans tool calls.
2. DeepTutor executes the tools and streams observations into the **Activity** panel.
3. With `ask_user`, the agent can **pause mid-turn** to ask you a structured clarifying question and resume once you answer.
4. A context-window gauge chip on the composer measures the exact assembled prompt (prompt blocks, tool schemas, message history) so you know when to switch to a long-context model or start a fresh thread. Long threads also show a left-gutter tick rail to jump between questions.

![Conversation and its activity controls](/screenshots/dev/chat.png)

### Three tool tiers & `cron` scheduling

- **User-toggled tools (`Settings → Tools`)**: `brainstorm`, `web_search`, `paper_search`, `zotero_search`, `reason`, `geogebra_analysis`, plus `imagegen` and `videogen` once multimodal models are configured.
- **Context-mounted tools**: Mounted automatically when relevant—`rag`, `kb_files`, `read_source`, `read_memory`, `write_memory`, `read_skill`, `list_favorites`, `save_favorite`, `question_bank`, `web_fetch`, `github`, `preprint`, `ask_user`, `cron`, mastery/reading tools, and `exec` (Python, C, C++, or shell).
- **Scheduled turns (`cron`)**: Ask in plain language (for example, `"Quiz me on chapter 4 every weekday at 9am"`) and `cron` schedules a one-shot, interval, or cron-expression job that runs back inside the same conversation—or delivers out through an IM channel for a [Partner](/docs/channels/).

## 4. Content workspace files & CLI examples

Each workspace binds to a local folder (`<runtime-home>/data/user/workspaces` by default, managed in **Settings → Workspace** or via `deeptutor workspace show | set | reset`; constrained to `/workspace` on [Docker](/docs/self-hosting/docker/)).

- **Read-only inputs, isolated outputs**: The agent can read files in the workspace folder, while every generated file lands under `outputs/<capability>/<session>/<turn>/` (exposed via relative paths like `outputs/report.docx`). Moving a file out of `outputs/` into your source folders requires an explicit **Allow once** confirmation.

```bash
deeptutor run chat "Explain the Fourier transform" --kb signals
deeptutor chat --capability deep_research --kb papers
```

## See also

- [Visuals, Math Animations & Video Lessons](/docs/multimodal-studio/) — `Visualize`, `Math Animator`, and `Video Lesson` modes in Chat
- [Immersive Reading](/docs/learning-workspace/reading/) — side-by-side PDF and media reading loop
- [Knowledge Center](/docs/learning-workspace/knowledge/) · [Memory](/docs/learning-workspace/memory/) · [Partners & IM Channels](/docs/channels/)
