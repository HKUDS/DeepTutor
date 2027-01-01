---
title: Learning workspace overview
description: Understand DeepTutor's Focus layout, five fixed sidebar places, three-layer asset model, and how Chat, Learning, Resources, Schedule, and Partners fit together.
quadrant: explanation
---

DeepTutor opens in the **Focus layout** (**New layout**), organizing your study environment around a top **Workspace switcher**, **five fixed sidebar places**, and a footer **Account Menu**. Every place uses a clean row of **top tabs** for the pages inside it, keeping multiple courses or research projects isolated without hiding account-wide tools.

![Open DeepTutor workspace overview](/screenshots/dev/overview.png)

## 1. Focus layout & navigation

- **Top of sidebar — Workspace switcher**: Switches the active subject workspace (Default workspace, custom workspaces, or `/settings/workspace`). Switching workspaces swaps all workspace-scoped data while account-scoped surfaces stay constant.
- **Primary actions**: **New conversation** (`/chat`) and global **Search** (`⌘K`) across chats, learning items, resources, and places.
- **Five fixed sidebar places**:
  1. **Chat** (`/chat`) *(Workspace-scoped)* — Agentic chat, composer modes, Create Mode, and your **Recent Chats** list in the sidebar (click **All** for `/space/chat-history`).
  2. **Learning** (`/learning`) *(Workspace-scoped)* — Seven top tabs: **Overview**, **Mastery Path**, **Books**, **Immersive Reading**, **Practice**, **Question Bank**, and **Learning journal**.
  3. **Resources** (`/space`) *(Workspace-scoped)* — Four top tabs: **All**, **Knowledge Center** (`/knowledge-bases`), **Notebook** (`/co-writer`), and **Favorites** (`/notebooks`).
  4. **Schedule** (`/calendar`) — Two top tabs: **Calendar** (account-wide schedule overlaying active workspace deadlines and due reviews) and **Task Board** (`/kanban`, workspace-scoped).
  5. **Partners** (`/partners`) *(Account-scoped)* — Persistent 1-on-1 AI partners, Partner Groups, and IM channels.
- **Sidebar footer — Account Menu & Settings gear (`/settings`)**:
  - **My profile**, **Personalization** (`Personas`, `HTML pages`, `Memory`), **Apps and extensions** (`Skills`, `MCP Services`, `CLI Apps`, `Subagents`), quick **Appearance** / **Language** toggles, and the **Interface layout** switcher (**New** / **Previous** / **Classic**, also under **Settings → Appearance**).

## 2. The three-layer asset model

DeepTutor separates everything you collect, study, and build into three clear layers:

| Layer | Where it lives | Scope | What belongs here |
| --- | --- | --- | --- |
| **Workspace Resources** | **Resources** (`/space`) | Active workspace | Knowledge Bases (`/knowledge-bases`), Notebook pages (`/co-writer`), and Favorites collections (`/notebooks`). |
| **Workspace Learning Assets** | **Learning** (`/learning`) | Active workspace | Mastery Paths, Books, Immersive Reading collections (PDF, EPUB, web, video & audio), Practice & Question Bank, and Learning journal. |
| **Account Reusable Assets** | **Account Menu** (`Personalization` & `Apps and extensions`) | Account-wide | Interactive HTML pages (`/space/html`), Skills (`/space/skills`), Personas (`/space/personas`), Memory (`/memory`), Subagents (`/agents`), MCP Services (`/space/mcp`), and CLI Apps (`/space/cli-apps`). |

## 3. Feature map

| Area | Page | What it does |
| --- | --- | --- |
| **Container** | [Workspaces](/docs/learning-workspace/workspaces/) | Isolate subjects, set workspace instructions, assign shared resources, and manage local folders. |
| **Chat & agent loop** | [Chat, Solve & Research](/docs/learning-workspace/chat/) | Unified `+` / `@` context card, flat Mode/Create tray, live Context Budget Chip, `Solve`, `Research`, `Ask Questions`, Little Tutor, and `cron`. |
| **Creation & studio** | [Create Mode & Visual Studio](/docs/multimodal-studio/) | Draft reusable Skills and offline Interactive HTML Pages (with EduHub sharing), plus `Visualize`, `Math Animator`, `Video Lesson`, and `Audio Overview`. |
| **Learning place** | [Immersive Reading](/docs/learning-workspace/reading/) | Unified library for PDFs, EPUBs, web pages, video & audio with citations, highlights, and annotated exports. |
| | [Books](/docs/learning-workspace/books/) | Compile your materials into interactive multi-chapter books with side-by-side Page Chat. |
| | [Mastery Path](/docs/learning-workspace/mastery/) | Break a learning goal into ordered waypoints and record demonstrated mastery. |
| | [Questions & Practice](/docs/learning-workspace/questions/) | Author or import exams (up to 500 Qs), export CSV/JSON/Anki, run spaced-recall reviews, and track progress. |
| **Resources place** | [Knowledge Center](/docs/learning-workspace/knowledge/) | Build local RAG libraries, zero-copy MCP KBs (Notion, GitHub, DeepWiki), Zotero/GitHub/Web sync, and per-KB parsing. |
| | [Learning Notebook](/docs/learning-workspace/notebook/) | Write block-based notes under Resources with 11 AI-fillable Learning Blocks, Dito suggestions, and Favorites insertion. |
| | [Resources & Favorites](/docs/learning-workspace/resources/) | Search across workspace resources, curate Favorites snapshots, and see how workspace assets relate to account assets. |
| **Schedule & Memory** | [Calendar & Task Board](/docs/learning-workspace/calendar/) | Coordinate account-wide Calendar events with per-workspace Task Board cards, deadlines, and due reviews. |
| | [Memory](/docs/learning-workspace/memory/) | Inspect, edit, and audit the three-layer personalization system under **Account Menu → Personalization → Memory**. |

:::tip[Looking for step-by-step study recipes?]
If you want guided, illustrated walkthroughs by learning stage—such as studying lecture slides, solving a homework photo, preparing for an exam, or drafting a cited report—open the [Cookbook / User Manual](/manual/).
:::
