---
title: Chat
description: "Send one useful chat turn: pick the workspace, attach material, and read the result in Activity."
quadrant: how-to
---

Attach one source and open a citation in [Study with your materials](/docs/learn/ask-with-a-source/).

Home is where a turn runs. This page is how to send a useful one. For how a turn plans, calls tools, and stops, see [How the agent loop works](/docs/learning-workspace/agent-loop/).

## Where it is

Select your [workspace](/docs/learning-workspace/workspaces/), then open **Home → Chat** (`/chat`). Home also contains the [Task Board](/docs/learning-workspace/task-board/), [Learning notebook](/docs/learning-workspace/notebook/) and [Calendar](/docs/learning-workspace/calendar/). Chat, tasks and notebook pages follow the workspace; Calendar events are account level, with workspace study layers.

![Home and the conversation composer](/screenshots/dev/overview.png)

The window has three regions:

| Region | What it does |
| --- | --- |
| **Left sidebar** | The workspace menu sits above **Home**, **Learning** and **Resources**. **Partners** and **Personalization** are account-level areas. Conversations reopen with their learning context; Settings and workspace management are available from the workspace menu. Classic layout uses a different navigation arrangement. |
| **Composer** | The message box. Its **bottom-left** sets *what kind of turn* this is (capability) and adds references (`+`); its **bottom-right** exposes connected-agent, knowledge, persona, and model selectors. The microphone only transcribes the current message. |
| **Activity panel** (top-right toggle) | Tool calls, references, generated files, attachments, and previews for the current session, plus a quick way to open a URL or local file. |

With authentication enabled, signed-in users also see **My profile** in the sidebar. It shows the username (not editable here), role, and join date; use it to upload an avatar image or choose an icon and color, and to sign out.

The top-right icons above the thread let you **save useful content to Favorites**, **export the session as Markdown**, and **toggle the Activity panel**.

## Your first useful conversation

1. Select the workspace for your project and open a new Chat.
2. Add a PDF or a specific saved reference with the resource control; attach a knowledge base when you need retrieval across its library.
3. State the outcome and constraints: “Explain the sampling theorem using this lecture, then give me two questions. Let me try before showing answers.”
4. Follow tool progress in Activity and open cited sources or generated files when you need to inspect the evidence.
5. Save a useful result to [Favorites](/docs/learning-workspace/favorites/), or develop your own explanation in the [Learning notebook](/docs/learning-workspace/notebook/). Reopen the conversation from Resources → Chat History.

A connected agent stays selected for the session. An imported agent transcript is a reference for this message. An attached file supplies this turn. Workspace instructions and session preferences shape later turns. If a reply uses the wrong source or persona, check the chips on the composer before you send again.

## Reply to an earlier answer

Choose **Reply to this answer** (the bent arrow) below a finished answer. A quote appears above your draft. Choose a different answer to replace the quote, or select **×** to remove it without losing your text.

Send your follow-up when you're ready. It continues the current conversation rather than retrying the earlier question. If an answer is too long to quote in full, Chat tells you how much it included.

![A follow-up about the first formula with the earlier answer quoted above the draft](/screenshots/dev/chat-reply.png)

## Starting points

Under the empty composer, Explain, Solve, Practice, Plan, and Research offer editable starting prompts. A separate personalized suggestion draws on your memory and recent activities; **Suggest something else** replaces it. Choose either to fill the composer, then review before sending. **Customize page → Starting prompts** edits the reusable titles and requests.

**Settings → Conversation** sets how much history feeds them: raise the activity count for suggestions that range wider, lower it to keep them close to your latest work.


## Sticky context vs. one-time references

The composer keeps two kinds of context in two places.

In **Settings → Conversation**, choose a connected agent or Partner to consult in new chats and set the maximum number of rounds. You can change or clear the choice before sending. Changing the account default leaves existing chats alone. If a selected helper is unavailable, the composer warns you and never substitutes another.

**Sticky session context** persists across turns until you change it: capability, workspace or course binding, tools, **knowledge bases**, **persona**, **model**, and Reading / Mastery state. The right side exposes the relevant selectors; an agent selected with the Agent chip or `@` stays attached by default, while the microphone only fills the current draft.

**References** live behind the **`+` button** on the left. They default to *this* turn only; use the reuse control to reuse a supported reference on every turn.


| `+` reference | What it pulls in |
| --- | --- |
| **Attach files** | A PDF, image, Office doc, Markdown, or data file for the agent to read. |
| **Chat History** | A past session as grounding context. |
| **My Agents** | An imported Claude Code / Codex / ChatGPT transcript to explore — see [My Agents](/docs/customize/agents/). |
| **Books / Reading / Notebooks / Question Bank** | A compiled book, a reading section, a saved notebook, or practice questions from your [Resources](/docs/learning-workspace/resources/). Filter questions by material or category; **Select all** keeps earlier selections. |
| **Memory** | A specific memory document, when you want the agent to work from a fact you can point at rather than whatever recall surfaces. |

Typing **`@`** in the main Chat composer filters the same connected-agent list as the Agent chip and keeps the selection attached by default. Follow-up surfaces without live-agent selection use `@` for their Space reference menu instead.

### Knowledge — ground answers in your library

The **database icon** opens the knowledge picker. Untouched conversations inherit ready workspace assignments or the default KB; explicit selections, including none, persist until changed. The agent retrieves from these bases when grounding is needed.

How it retrieves depends on the base's engine. Most bases — LlamaIndex, GraphRAG, LightRAG, a linked index, a remote LightRAG Server, a Tencent IMA library — are served by the `rag` tool. **PageIndex OSS** and **PageIndex Cloud** are not: their retrieval is agentic, so a reading loop walks the local or hosted document tree instead, and those bases are deliberately absent from `rag`'s list. An **Obsidian** vault has no index at all and is routed to the Obsidian capability, which navigates the live files; a **MarginNote 4** library is the same shape, walked by its own tools.


### Persona — set the voice and stance

The **person icon** chooses a persona. `Default` is the plain assistant; built-ins like **peer**, **research-assistant**, and **teacher** change tone and pedagogy. Personas are managed under **Personalization → Personas** and can be reused by Partners.


### Model — switch per turn

The **model chip** picks which model runs this turn. Every model you configured in Settings appears here with its provider and context window, and the default is marked. A provider is the service that hosts the model. Switch to a long-context model for a large document, or a cheaper, faster model for a short exchange. You can switch during the session and keep your place.


## The Activity panel

The panel toggle (top-right) opens **Activity** — a live record of the tools, references, and files the current session has used — generated files listed above your uploads — plus an **Open** box to pull a URL or a local file into the in-app viewer.

![Conversation and its activity controls](/screenshots/dev/chat.png)

As a turn runs, each tool call collapses into a compact header (for example, `Done · 21s`). Expand a header to inspect inputs and outputs. The thread stays short, and the full trace stays available.

## The content workspace

The **content workspace** is the folder bound to a conversation. Unbound sessions use the General workspace; you can create custom workspaces for separate projects. The System workspace holds shared skills and sanitized configuration snapshots; private runtime settings, API keys, databases, and memory stay outside conversational file access.

Manage roots, workspaces, and **Workspace instructions** in **Settings → Workspace**. Instructions apply from the next turn for supported capabilities, excluding Deep Research, Quiz, and Manim; capability rules and permissions still apply. Built-in and managed custom folders live under `<runtime-home>/data/user/workspaces` by default. The CLI also manages the legacy content-folder binding:

```bash
deeptutor workspace show
deeptutor workspace set /absolute/path/to/my-folder
deeptutor workspace reset
```

Reading is free; writing is not. Everything a turn creates — downloads, generated files, code output, rendered assets — lands under a turn-scoped `outputs/<capability>/<session>/<turn>/` directory. Execution is read-only everywhere else in the folder, and copying a generated file out of `outputs/` into the rest of your material takes an explicit **Allow once** confirmation naming that exact source and destination.

The model never sees an absolute path — only relative ones such as `outputs/report.docx`. When it calls `workspace_present`, the UI renders an authenticated, openable snapshot; the same relative path also works in an ordinary Markdown link or image. Changing the source file later does not change a snapshot already presented.

On Docker and server deployments the deployment folder constrains managed workspace storage — see [Docker](/docs/get-started/docker/).

## Auto mode and parallel background tasks

The **Mode** selector in the composer combines **Auto (smart routing)**, **Chat-only**, and manual fixed modes in one menu. In **Auto**, Chat evaluates your request and can switch **the current turn only** without changing the conversation's saved default mode.

| Mode | Default Auto behavior | Background supported | Notes |
| --- | --- | --- | --- |
| **Chat** | Always-on fallback | No | Stays in Chat on ambiguous, near-miss, or conflicting requests |
| **Solve** | Direct switch | No | Explicit step-by-step solving requests |
| **Ask Questions** | Direct switch | No | Guided clarifying questions to fill missing context |
| **Quiz** | Direct switch | Yes | Explicit quiz / question-set generation (while “Quiz me” stays in Chat) |
| **Visualize** | Direct switch | Yes | Charts, diagrams, or interactive pages |
| **Research** | Confirm first | Yes | Multi-agent research report; waits for your choice before starting |
| **Video Lesson** | Confirm first | Yes | Animated explainer lesson |
| **Math Animator** | Confirm first | Yes | Requires the optional Manim renderer module |
| **Audio Overview** | Confirm first | Yes | Attach a knowledge base or note at run time |

**Mastery Path** and **Immersive Reading** are dedicated stateful workspaces and are not silently switched by Auto. In those workspaces, Auto may show a one-time suggestion bar; accepting it (or replying with a short confirmation such as “yes” / “switch”) runs that mode once for the prior prompt.

When Auto switches a turn, a compact notice appears immediately above the composer (`Auto → <Mode>`) showing the reason and **Return to Chat-only**, which locks the current conversation to Chat (and prompts to cancel first if a routed or confirmation-gated turn is active).

### Configure modes and confirmations

Open **Settings → Conversation** to customize Auto routing without restarting the server:

- **Automatically choose a specialized mode** (default on): global toggle inherited by conversations that have not locked a preference.
- **Recognize paraphrases** (default on): optional semantic matching with a short timeout that safely falls back to explicit rules when unsure or unavailable.
- **Per-mode Auto routing**: enable or disable Auto routing per mode (disabled modes stay manually selectable in the composer) and toggle **Confirm first** independently. Non-background modes (**Solve**, **Ask Questions**) show a two-choice confirmation card (foreground or stay in Chat) when confirmation is enabled. Click **Reset to defaults** to restore the table above.

Non-interactive CLI, SDK, and partner entries keep Auto off by default unless explicitly opted in.

### Run tasks in the background

Up to **3 background tasks** can run in parallel per parent conversation without blocking foreground chat—either from a confirmation card's **Run in background (recommended)** action or from the composer's explicit **Run in background** button on any of the six background-capable modes.

- **Left sidebar**: background children stay hidden from top-level chat rows and appear inside a collapsible **Subtasks** submenu under their parent conversation (separate from **Side chat** threads), with hover actions to **Cancel**, **Retry**, or **Reference**.
- **Parallel tasks drawer**: shows the active count (`N/3`), live stage, **Hide finished / Show finished** filter, and unified actions (**View progress**, **Cancel task**, **Retry**, **Open artifact**, **Reference in chat**).
- **Subtask view**: opening a child conversation displays a **Viewing a background subtask · Back to parent conversation** bar above the composer.
- **Isolation and retry**: cancelling or failing one child does not interrupt the foreground chat or sibling tasks; retrying refreshes the inherited context snapshot from the parent conversation.

## On a phone

Below tablet width the workspace collapses to a single column with a slide-over sidebar. The same thread fits a phone.

## Practical examples

```text
Attach a KB + ask: "Explain chapter 4 and quiz me on the weak spots."
```

```text
Attach a PDF + ask: "Extract the assumptions and save the final summary to my notebook."
```

```bash
deeptutor run chat "Explain the Fourier transform" --kb signals
deeptutor chat --capability deep_research --kb papers
```

## See also

- [Immersive Reading](/docs/learning-workspace/reading/) — the same loop, with documents or media open beside it
- [DeepTutor Ecosystem](/docs/customize/) — Skills, MCP Services, and CLI Apps the agent can call
- [Partners](/docs/channels/) — the same loop, running inside IM companions
- [My Agents](/docs/customize/agents/) — consult Claude Code, Codex, or a Partner from a chat turn
- [Knowledge Center](/docs/learning-workspace/knowledge/) — build the RAG libraries you attach here
- [Memory](/docs/learning-workspace/memory/) — the personalization the loop reads and writes
- [Settings](/docs/self-hosting/settings/) — models, tools, capabilities, and runtime control
- [How the agent loop works](/docs/learning-workspace/agent-loop/)
- [Vision Solver](/docs/learning-workspace/vision-solver/)
- [Research](/docs/learning-workspace/research/)
- [Multimodal studio](/docs/multimodal-studio/)
