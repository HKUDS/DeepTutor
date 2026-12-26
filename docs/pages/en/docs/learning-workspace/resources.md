---
title: Resources & Favorites
description: Browse a workspace's reusable chat history, learning journal, questions, and knowledge bases—and curate Favorites collections to cite in your Notebook.
quadrant: how-to
---

**Resources** (`/space`, called **Learning Space** in Classic layout) is the active [workspace](/docs/learning-workspace/workspaces/)'s reusable material shelf—holding past conversations, saved **Favorites**, your learning journal, the Question Bank, and Knowledge Bases.

![Resources for the active workspace](/screenshots/dev/resources.png)

## 1. What lives on the Resources shelf

| Resource | What it keeps | Typical next step |
| --- | --- | --- |
| **Chat History** | Past conversations with their learning context (search, filter, rename, pin, archive, restore, or delete; Little Tutor threads stay nested) | Reopen in its original study surface or attach via `+` in a new turn |
| **Favorites** (`/notebooks`) | Curated collections of saved conversations, explanations, and research outputs | Insert source snapshots directly into a [Learning Notebook](/docs/learning-workspace/notebook/) page |
| **Learning journal** | Current mission, session handoffs, and confirmed study milestones | Check where you left off before starting a new session |
| **Question Bank** | Saved questions, reference answers, explanations, and recorded mistakes | Launch a recall round in [Questions & Practice](/docs/learning-workspace/questions/) |
| **[Knowledge Center](/docs/learning-workspace/knowledge/)** | Indexed document libraries and RAG / vault connections | Mount onto Chat, Books, Mastery Path, or Research |

<a id="favorites"></a>

## 2. Favorites: curate source records (`/notebooks`)

**Favorites** and the **Learning Notebook** (`/co-writer`) play distinct roles: Favorites preserves **original source records and AI outputs** unchanged, while the Learning Notebook is where you write **your own synthesis** alongside them. (Older controls and integrations sometimes refer to a Favorites collection as a *Notebook*.)

![Favorites preserve original source records](/screenshots/dev/favorites.png)

### Save and organize collections

1. Click the save/bookmark action on any supported chat reply, research report, or study output.
2. Pick a collection—or create topic collections such as `Sources`, `Worked examples`, and `Questions to revisit`.
3. Open **Resources → Favorites** to read saved items without triggering new AI calls (threads keep speaker turns, questions hide/reveal answers, long articles show a table of contents, and media plays inline).
4. Move or copy items across collections as your course evolves, or export an entire collection as Markdown.

### Insert Favorites into your Learning Notebook

1. Open a page in the [Learning Notebook](/docs/learning-workspace/notebook/) and choose **Insert favorite** from the page menu.
2. Search **All favorites** or filter by collection and content type, then preview and select one or more records.
3. Insert the raw snapshots (which keep stable back-links to the Favorites record even if moved later) or ask Dito to organize the selected sources into a cited draft.

## 3. Workspace resources vs. account personalization

Everything under **Resources** belongs to the active workspace—Favorites do not automatically enter a Knowledge Base index or global memory unless you attach or insert them. Account-wide assets (**Personas**, **Skills**, **MCP Services**, **CLI Apps**, **My Agents**, and **Memory**) live under [Extensions & Personalization](/docs/customize/) so they remain available across every workspace.
