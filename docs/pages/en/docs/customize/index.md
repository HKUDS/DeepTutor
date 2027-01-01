---
title: Extensions & personalization
description: How account-scoped Personas, Interactive HTML Pages, Memory, Skills, MCP Services, CLI Apps, Subagents, and RAG engines extend every workspace.
quadrant: explanation
---

The **Account Menu** at the bottom of the left sidebar organizes your **account-scoped reusable assets** into two submenus: **Personalization** (`Personas`, `HTML pages`, `Memory`) and **Apps and extensions** (`Skills`, `MCP Services`, `CLI Apps`, `Subagents`). While each subject workspace isolates its own chats, notes, and files, these account-scoped assets travel with you across every workspace—each workspace simply chooses which items it allows, and nothing on your account is visible to other accounts.

| Menu & Extension | What it adds | Trust & execution boundary |
| --- | --- | --- |
| **Personalization → [Personas](/docs/customize/personas/)** | Reusable tone, stance, and teaching policy presets (can also seed a [Partner's](/docs/channels/) starting soul) | Prompt-level Markdown instructions |
| **Personalization → [HTML pages](/docs/customize/skills/#create-a-skill-or-html-page-in-chat)** | Account-owned interactive HTML lessons & simulations (`/space/html`) authored in Chat Create mode or shared via [EduHub](/eduhub/) | Self-contained offline HTML in an isolated sandbox (no network access) |
| **Personalization → [Memory](/docs/learning-workspace/memory/)** | Inspectable preferences and study summaries the agent learns over time | Account- and workspace-scoped Markdown records you can edit |
| **Apps & extensions → [Skills & EduHub](/docs/customize/skills/)** | Open `SKILL.md` playbooks read on demand—authored locally, drafted in Create mode, or imported through the [EduHub](/eduhub/) safety gate | Plain Markdown procedures & static support files (no binaries) |
| **Apps & extensions → [MCP Services](/docs/customize/mcp/)** | External tool servers connected over Model Context Protocol | Remote tool boundary with per-account authorization |
| **Apps & extensions → [CLI Apps](/docs/customize/cli-apps/)** | Local command-line programs exposed as structured agent tools | Administrator-installed host binaries run inside a sandbox |
| **Apps & extensions → [Subagents](/docs/customize/agents/)** | Eleven external harnesses (Claude Code, Codex, Grok CLI, Antigravity CLI, Kimi CLI, opencode, MiMo Code, Hermes local/remote, OpenClaw, DeepSeek Harness), Partners, or imported transcripts you can consult with `@` | Delegated subagent connector or read-only transcript |
| **Per-KB → [RAG Integrations](/docs/customize/rag/)** | Pluggable retrieval engines (LlamaIndex, GraphRAG, LightRAG, PageIndex, WeKnora, MCP Notion/GitHub/DeepWiki, Zotero PDF sync, Obsidian, MarginNote 4, Tencent IMA) | Attached per [Knowledge Base](/docs/learning-workspace/knowledge/) in Knowledge Center |

Workspace resource assignments reference your account catalog without copying credentials or bypassing per-user OAuth grants.
