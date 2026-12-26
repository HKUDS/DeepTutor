---
title: Extensions & personalization
description: How account-level Personas, Skills, EduHub, MCP services, CLI Apps, connected Agents, and RAG engines extend every workspace.
quadrant: explanation
---

**Personalization** is your account-level extension shelf. While each workspace isolates a single subject's chats, notes, and files, your account shelf holds reusable capabilities and connections that travel with you across every workspace—each workspace simply chooses which items from the shelf it allows, and nothing on your shelf is visible to other accounts.

| Extension | What it adds | Trust & execution boundary |
| --- | --- | --- |
| **[Personas](/docs/customize/personas/)** | Reusable tone, stance, and teaching policy presets (can also seed a [Partner's](/docs/channels/) starting soul) | Prompt-level Markdown instructions |
| **[Skills & EduHub](/docs/customize/skills/)** | Open `SKILL.md` playbooks read on demand—authored locally or imported through the [EduHub](/eduhub/) safety gate | Plain Markdown procedures & static support files (no binaries) |
| **[MCP Services](/docs/customize/mcp/)** | External tool servers connected over Model Context Protocol | Remote tool boundary with per-account authorization |
| **[CLI Apps](/docs/customize/cli-apps/)** | Local command-line programs exposed as structured agent tools | Administrator-installed host binaries run inside a sandbox |
| **[My Agents](/docs/customize/agents/)** | Live external harnesses (Claude Code, Codex, Grok CLI, Partners) or imported transcripts you can consult with `@` | Delegated subagent connector or read-only transcript |
| **[RAG Integrations](/docs/customize/rag/)** | Pluggable retrieval engines (LlamaIndex, GraphRAG, LightRAG, PageIndex, Obsidian, MarginNote 4, Tencent IMA) | Attached per [Knowledge Base](/docs/learning-workspace/knowledge/) |
| **[Memory](/docs/learning-workspace/memory/)** | Inspectable preferences and study summaries the agent learns over time | Account- and workspace-scoped Markdown records you can edit |

Workspace resource assignments reference your account catalog without copying credentials or bypassing per-user OAuth grants.
