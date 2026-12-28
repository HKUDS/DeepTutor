---
title: Resources & Favorites
description: Manage a workspace's Knowledge Center, Learning Notebook, and Favorites under Resources—and understand how workspace resources relate to Learning assets and Account reusable assets.
quadrant: how-to
---

**Resources** (`/space`, called **Learning Space** in Classic layout) is the active [workspace](/docs/learning-workspace/workspaces/)'s reusable material shelf. In the Focus layout, **Resources** organizes everything into **four top tabs**: **All**, **Knowledge Center**, **Notebook**, and **Favorites** (plus optional plugin-gated rooms if installed).

![Resources for the active workspace](/screenshots/dev/resources.png)

## 1. The four Resources top tabs

| Tab | Route | What it keeps | Typical next step |
| --- | --- | --- | --- |
| **All** | `/space` | Unified searchable index across Knowledge Bases, Notebook pages, and Favorites, plus a **New** creation menu | Jump straight to any workspace resource or create a new one |
| **[Knowledge Center](/docs/learning-workspace/knowledge/)** | `/knowledge-bases` | Local RAG libraries, zero-copy MCP KBs (Notion, GitHub, DeepWiki), Zotero/GitHub/Web syncs, and linked vaults | Mount onto Chat, Books, Mastery Path, or Deep Research |
| **[Notebook](/docs/learning-workspace/notebook/)** | `/co-writer` | Block-based study pages, subpages, 11 AI-fillable Learning Blocks, and Dito side-suggestions | Synthesize your own understanding alongside saved sources |
| **Favorites** | `/notebooks` | Curated collections of saved conversations, explanations, and research outputs | Insert source snapshots directly into a Notebook page |

:::note[Looking for Chat History, Question Bank, or Learning journal?]
In the Focus layout, **Chat History** (`/space/chat-history`) is opened from **All** in the sidebar's **Recent Chats** header, while **Question Bank** (`/space/questions`) and **Learning journal** (`/space/journal`) sit as top tabs inside **Learning** (`/learning`).
:::

<a id="favorites"></a>

## 2. Favorites: curate source records (`/notebooks`)

**Favorites** and **Notebook** (`/co-writer`) play distinct roles: Favorites preserves **original source records and AI outputs** unchanged, while Notebook is where you write **your own synthesis** alongside them. (Older controls and integrations sometimes refer to a Favorites collection as a *Notebook*.)

![Favorites preserve original source records](/screenshots/dev/favorites.png)

### Save and organize collections

1. Click the save/bookmark action on any supported chat reply, research report, or study output.
2. Pick a collection—or create topic collections such as `Sources`, `Worked examples`, and `Questions to revisit`.
3. Open **Resources → Favorites** to read saved items without triggering new AI calls (threads keep speaker turns, questions hide/reveal answers, long articles show a table of contents, and media plays inline).
4. Move or copy items across collections as your course evolves, or export an entire collection as Markdown.

### Insert Favorites into your Learning Notebook

1. Open a page under **Resources → Notebook** (`/co-writer`) and choose **Insert favorite** from the page menu.
2. Search **All favorites** or filter by collection and content type, then preview and select one or more records.
3. Insert the raw snapshots (which keep stable back-links to the Favorites record even if moved later) or ask Dito to organize the selected sources into a cited draft.

## 3. How Resources relate to Learning & Account assets

DeepTutor separates user assets into three layers so workspace materials stay isolated while personal tools follow you everywhere:

- **Workspace Resources (`Resources`, `/space`)**: Knowledge Bases, Notebook pages, and Favorites—scoped to the active workspace. Favorites do not automatically enter a Knowledge Base index or global memory unless you attach or insert them.
- **Workspace Learning Assets (`Learning`, `/learning`)**: Mastery Paths, Books, Immersive Reading collections, Practice & Question Bank, and Learning journal—also scoped to the active workspace.
- **Account Reusable Assets (Account Menu → `Personalization` & `Apps and extensions`)**: Interactive **HTML pages** (`/space/html`), **Skills** (`/space/skills`), **Personas** (`/space/personas`), **Memory** (`/memory`), **Subagents** (`/agents`), **MCP Services** (`/space/mcp`), and **CLI Apps** (`/space/cli-apps`)—available across every workspace (see [Extensions & Personalization](/docs/customize/)).
