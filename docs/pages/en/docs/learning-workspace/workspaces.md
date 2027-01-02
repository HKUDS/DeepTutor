---
title: Workspaces
description: Organize conversations, learning records, resources, files, and instructions by subject or project.
quadrant: how-to
---

A workspace is the container for a subject or project. Choose it **before** opening **Chat**, **Learning**, or **Resources**: those sidebar places show the selected workspace's work. A workspace is larger than a single conversation or a reading collection.

![Switch workspaces from the sidebar](/screenshots/dev/workspace-switcher.png)

## Understand the hierarchy

| Level | What belongs here | Example |
| --- | --- | --- |
| **Workspace** | Top-of-sidebar container for conversations, learning activities, resources, working files, instructions, and assigned resources | Probability exam preparation |
| **Chat** | Conversations (`/chat`), Recent Chats in the sidebar, and Chat History (`/space/chat-history`) | Ask a question, solve a problem, draft an interactive lesson |
| **Learning** | Overview, Mastery Path, Books, Immersive Reading, Practice, Question Bank, and Learning journal | Read chapter 3 and review conditional probability |
| **Resources** | All resources, Knowledge Center, Learning Notebook (`/co-writer`), and Favorites (`/notebooks`) | Index slides, write synthesis notes, reuse saved explanations |
| **Schedule** | Calendar (account-wide with workspace overlays) and Task Board (`/kanban`, workspace-scoped) | Reserve study blocks and track next actions |
| **Account** | Partners (`/partners`), Account Menu (**Personalization** & **Apps and extensions**), and shared Settings | Reuse your persona, skills, HTML pages, subagents, or model configuration |

Switching workspaces changes **Chat**, **Learning**, **Resources**, and the **Task Board**. **Partners**, **Calendar**, and Account Menu assets (**Personas**, **HTML pages**, **Memory**, **Skills**, **MCP Services**, **CLI Apps**, **Subagents**) travel with your account. A persona or skill can be reused in several workspaces; a book or notebook page belongs to the workspace in which it was created. Resource assignments control which Skills, MCP services, and knowledge bases a workspace can use.

## Create your first workspace

1. Open the workspace name at the top of the sidebar and choose **Manage workspaces**, or open **Settings → Workspaces**.
2. Select **New workspace** and enter a meaningful name, such as `Probability — autumn exam`.
3. Optionally enter an existing folder path. Leave it empty to create storage under the configured workspace root. On a server, the path is a server folder.
4. Add **Workspace instructions** and choose **Assigned resources**. For example: “Explain in Chinese, keep mathematical notation, ask me to attempt a problem before showing the solution.”
5. Create the workspace, select it from the workspace menu, and start a chat or learning activity.

Instructions and resource changes apply to subsequent supported turns. They guide the assistant within the capability's own rules; they do not enable unavailable tools or bypass access permissions.

## Choose defaults for new chats

In **Settings → Workspaces**, open **New chat defaults** for a workspace. Each field can inherit its account setting independently. For example, choose **teacher** for a course, select **No agent or Partner** to skip the account’s usual consultant, and leave the round limit inherited. You can also set these choices when creating a workspace.

A manual choice in the composer takes priority. Changing workspace defaults leaves existing conversations alone. If the selected helper is unavailable, choose another or clear the selection. A workspace with restricted knowledge bases can only select an agent available to that workspace.

## Switch and resume

Use the workspace menu to select another workspace. A top-level page stays on the equivalent page in the destination. A record detail page returns to its feature's index because that record belongs to the previous workspace. Account-level pages stay available. Your browser remembers the workspace, and workspace links can explicitly name it.

If a list looks empty after switching, check the workspace name first. Creating another workspace does not copy your books, conversations or study progress into it.

## Files and generated work

Place source files in the workspace folder for the assistant to read. Generated files go into turn-specific directories beneath `outputs/`. The assistant presents files for opening or download; exporting one into another location in the content folder requires approval for that source and destination. This lets a report be generated without silently replacing your original materials.

**General** is the default content workspace for work without a custom selection. **System** contains shared Skills and sanitized configuration snapshots; private keys and tokens remain in private configuration.

## Manage an existing workspace

Settings lets you rename a custom workspace, edit its instructions and resource assignments, archive it, or restore it. **Archive** keeps existing conversations and files. **Move folder** copies and verifies the content before switching storage, keeps the workspace identity and conversation bindings, and retains the old folder as a backup. Finish running conversations before changing the storage root.

**Remove workspace** is available for archived custom workspaces after you switch away. Check the folder path and the conversation and file counts before confirming. DeepTutor keeps the folder and files on disk. The workspace disappears from the list and its conversations are no longer available in the app, including History and Archive.

## A practical study setup

Create `Signals and systems`, add lecture files, and assign the relevant knowledge base. Ask in [Chat](/docs/learning-workspace/chat/) for a short explanation, open the source in [Immersive Reading](/docs/learning-workspace/reading/), and create a [Mastery Path](/docs/learning-workspace/mastery/) for the skills you need. Save useful answers to [Favorites](/docs/learning-workspace/resources/#favorites) and build your own synthesis under **Resources → Notebook** ([Learning Notebook](/docs/learning-workspace/notebook/)). Return to **Learning → Practice** ([Questions & Practice](/docs/learning-workspace/questions/)) for daily recall. All of these remain organized under that workspace.
