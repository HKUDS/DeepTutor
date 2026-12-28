---
title: Chat, Solve & Research
description: Run grounded conversations with the unified +/@ context card, flat Mode/Create tray, live Context Budget Chip, Vision Solver, Deep Research, and Ask Questions.
quadrant: how-to
---

Select your [workspace](/docs/learning-workspace/workspaces/) and open **Chat** (`/chat`) in the Focus sidebar. An empty chat view opens with pick-up and due-review cards above the streamlined composer. Every conversation runs on DeepTutor's unified agent loop—capable of reading attached files, querying Knowledge Bases, executing tools, solving photographed problems, drafting reusable creations, and writing cited research reports.

![Chat and the conversation composer](/screenshots/dev/overview.png)

## 1. Layout and composer controls

| Region | What it does |
| --- | --- |
| **Focus sidebar** | Top workspace switcher, primary **New conversation** + **Search** (`⌘K`) row, five fixed places (**Chat**, **Learning**, **Resources**, **Schedule**, **Partners**), **Recent Chats**, and the footer **Account Menu** (`Personalization` & `Apps and extensions`) + **Settings** gear. |
| **Unified `+` / `@` context card** | One compact picker for attaching files, mounting apps (**Skills** and **MCP Services**), and referencing items from the four sidebar places (learning items, resources, chat history, agents/memory). Slash commands have been removed in favor of this single context card. |
| **Flat bottom tray** | Clean single-row controls for **Mode** (`Auto`/`Chat`, `Solve`, `Ask Questions`, `Quiz`, `Research`, `Visualize`, `Video Lesson`), **Create** (draft reusable Skills or interactive HTML pages in [Create Mode & Visual Studio](/docs/multimodal-studio/)), and **AnswerMode**, alongside Persona, Model, and microphone controls. |
| **Context Budget Chip** | Live token-usage chip directly on the composer showing the exact breakdown by segment (system/prompt blocks, tool schemas, mounted context, and message history) against your global context window. |
| **Activity panel** (top-right) | Live trace of tool calls (`Done · 21s`), cited sources, generated files, and uploads, plus an **Open** box to view a URL or local file inline. Adjacent icons save content to **Favorites** or export the thread as Markdown. |

### Sticky session context vs. one-turn references

- **Sticky context** persists across turns in the session until you change it: selected **Mode**, workspace binding, enabled tools, **Knowledge Bases** (`rag` for LlamaIndex / GraphRAG / LightRAG / IMA / MCP, or agentic tree walking for PageIndex, Obsidian, and MarginNote 4), **Persona** (`Default`, `peer`, `research-assistant`, `teacher`, or custom presets), **Model** (switchable mid-session), and mounted Skills, MCP services, or connected Subagents (configured defaults live in **Settings → Conversation**).
- **One-turn references (`+` / `@` card)** attach to the current message unless you toggle reuse:
  - **Files**: PDF, image, Office doc, Markdown, or data file.
  - **Apps**: Skills and MCP Services.
  - **Sidebar places**: Items from **Chat** (past threads / imported agent transcripts), **Learning** (Books, Reading, Question Bank), **Resources** (Knowledge Bases, Notebook pages, Favorites), and **Memory** documents.

### Replying to an earlier answer & Little Tutor

- **Quote reply**: Click **Reply to this answer** (bent arrow) below any finished message to quote it above your draft without regenerating earlier turns.
- **Little Tutor**: Highlight any passage in a reply and open **Little Tutor** to branch an independent, source-grounded sidebar thread without global memory or general tools derailing your main conversation.

![A follow-up about the first formula with the earlier answer quoted above the draft](/screenshots/dev/chat-reply.png)

## 2. Built-in turn modes: Solve, Research & Ask Questions

Beyond default `Chat` (and editable starting prompts), selecting **Mode** in the flat bottom tray hands the turn to a specialized capability—while **Create** adds inline drafting for Skills and interactive HTML pages (see [Create Mode & Visual Studio](/docs/multimodal-studio/)).

### Vision Solver (`Solve`)

Use **Solve** (`deep_solve`) when working from a photographed worksheet, textbook problem, or math derivation:

1. In **Chat**, open **Mode** in the bottom tray and choose **Solve**.
2. Click **`+`** to attach a photo cropped to the single problem (keep all labels, units, and boundary conditions visible).
3. Ask for step-by-step verification: `"Solve this. Show each step, then the final answer. Stop and ask if the figure is ambiguous."`
4. **Geometric figures**: For geometry constructions, enable `geogebra_analysis` under **Settings → Tools** before sending so Solve can translate the figure into GeoGebra commands (leave it off for pure algebra).
5. Worth revisiting later? Save the problem into [Questions & Practice](/docs/learning-workspace/questions/).

### Deep Research (`Research`)

Use **Research** (`deep_research`) when a quick chat reply is too thin and you need a structured report backed by verifiable citations:

1. Choose **Research** in the **Mode** menu.
2. Attach a Knowledge Base to restrict or ground research in your own paper library, or leave it off to use the workspace's permitted web and arXiv preprint search.
3. Ask one bounded research question (for example: `"What changed in retrieval-augmented generation after 2023? Cite the papers you use, and stop at six."`).
4. Inspect the cited sources before relying on any claim, save key passages to **Favorites** ([Resources & Favorites](/docs/learning-workspace/resources/#favorites)), and synthesize your draft in the [Learning Notebook](/docs/learning-workspace/notebook/).

### Ask Questions (`Ask Questions`)

Use **Ask Questions** (`ask_questions`) when your goal or study scope is still open-ended:

1. Choose **Ask Questions** in the **Mode** menu and describe your rough topic or goal.
2. The loop routes through `ask_user` to ask structured clarifying questions (such as your current background, target depth, or deadline) before committing to a long explanation or plan.
3. Answer the inline prompt cards and let DeepTutor tailor the follow-up directly to your responses.

## 3. How the agent loop & tools work

A chat turn is an iterative loop rather than a single text completion:

1. The model reads your prompt and mounted context, then either answers or plans tool calls.
2. DeepTutor executes the tools and streams observations into the **Activity** panel.
3. With `ask_user`, the agent can **pause mid-turn** to ask you a structured clarifying question and resume once you answer.
4. The live **Context Budget Chip** measures the exact assembled prompt (prompt blocks, tool schemas, attached items, message history) against your global context window (configurable in **Settings → Model configuration**) so you know when to trim context, switch models, or start a fresh thread. Long threads also show a left-gutter tick rail to jump between questions.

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

- [Create Mode & Visual Studio](/docs/multimodal-studio/) — `Create` mode (Skills & Interactive HTML Pages), `Visualize`, `Math Animator`, `Video Lesson`, and `Audio Overview`
- [Immersive Reading](/docs/learning-workspace/reading/) — side-by-side PDF and media reading loop
- [Knowledge Center](/docs/learning-workspace/knowledge/) · [Memory](/docs/learning-workspace/memory/) · [Partners & IM Channels](/docs/channels/)
