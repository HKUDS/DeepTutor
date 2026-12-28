---
title: 扩展与个性化定制
description: 了解账号级人格、互动 HTML 网页、长期记忆、技能、MCP 服务、CLI 应用、子智能体与 RAG 检索引擎如何跨工作区复用。
quadrant: explanation
---

左侧栏底部的**账号菜单**将你的**账号级可复用资产**收拢在两个子菜单下：**个性化**（`人格`、`HTML 网页`、`记忆`）与**应用与扩展**（`技能`、`MCP 服务`、`CLI 应用`、`子智能体`）。每个学科工作区负责隔离该科目的对话、笔记与资料；而这些账号级资产跟随账号跨工作区复用——只需为各工作区勾选允许调用的子集，且不同账号之间完全隔离。

| 入口与扩展能力 | 它为 DeepTutor 增加什么 | 信任与运行边界 |
| --- | --- | --- |
| **个性化 → [人格（Personas）](/zh-cn/docs/customize/personas/)** | 可复用的语气、立场与苏格拉底式引导策略（也可作为创建 [IM 伙伴](/zh-cn/docs/channels/)时的初始灵魂模板） | 提示词级 Markdown 说明文本 |
| **个性化 → [HTML 网页](/zh-cn/docs/customize/skills/#在对话里创建技能或-html-网页)** | 归属账号的离线互动 HTML 课件与演示（`/space/html`），可在对话创建模式生成或通过 [EduHub](/zh-cn/eduhub/) 分享 | 自包含离线 HTML，在无网络隔离沙盒中运行 |
| **个性化 → [长期记忆](/zh-cn/docs/learning-workspace/memory/)** | 智能体持续沉淀、你随时可打开核查与修改的偏好和学习摘要 | 透明可编辑的账号级与工作区级 Markdown 记录 |
| **应用与扩展 → [技能与 EduHub](/zh-cn/docs/customize/skills/)** | 模型按需读取的 `SKILL.md` 标准工作手册，支持本地编写、创建模式起草或经安全闸门从 [EduHub](/zh-cn/eduhub/) 导入 | 纯文本流程规范与配套文档（拦截二进制文件） |
| **应用与扩展 → [MCP 服务](/zh-cn/docs/customize/mcp/)** | 通过 Model Context Protocol 接入的外部工具服务 | 远程工具调用边界，授权绑定在个人账号上 |
| **应用与扩展 → [CLI 应用](/zh-cn/docs/customize/cli-apps/)** | 将本地命令行工具封装为智能体可调用的结构化工具 | 由管理员安装宿主机程序并在受限沙箱中执行 |
| **应用与扩展 → [子智能体](/zh-cn/docs/customize/agents/)** | 用 `@` 在对话中协同咨询 11 种外部连接器（Claude Code、Codex、Grok CLI、Antigravity CLI、Kimi CLI、opencode、MiMo Code、Hermes 本地/远程、OpenClaw、DeepSeek Harness）、伙伴或导入的历史对话 | 外部子智能体连接器或只读对话快照 |
| **按知识库配置 → [RAG 检索集成](/zh-cn/docs/customize/rag/)** | 多引擎文档检索架构（LlamaIndex、GraphRAG、LightRAG、PageIndex、WeKnora、MCP Notion/GitHub/DeepWiki、Zotero PDF 同步、Obsidian、MarginNote 4、腾讯 IMA） | 在知识中心绑定到具体的[知识库](/zh-cn/docs/learning-workspace/knowledge/) |

工作区的资源分配仅引用账号目录，不会复制底层密钥，也不会绕过按用户隔离的授权边界。
