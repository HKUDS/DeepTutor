---
title: 扩展与个性化定制
description: 了解账号级人格、Skill 与 EduHub、MCP 服务、CLI 应用、外部智能体与 RAG 检索引擎如何跨工作区复用。
quadrant: explanation
---

**个性化（Personalization）**是你的账号级能力扩展架。每个工作区负责隔离单门学科的对话、笔记与资料；而扩展架上配置好的教学风格、工作流手册与外部工具连接则跟随账号全局保留——切换科目无需重复配置，只需为各工作区勾选允许调用的子集，且不同账号之间完全隔离。

| 扩展能力 | 它为 DeepTutor 增加什么 | 信任与运行边界 |
| --- | --- | --- |
| **[人格（Personas）](/zh-cn/docs/customize/personas/)** | 可复用的语气、立场与苏格拉底式引导策略（也可作为创建 [IM 伙伴](/zh-cn/docs/channels/)时的初始灵魂模板） | 提示词级 Markdown 说明文本 |
| **[技能与 EduHub](/zh-cn/docs/customize/skills/)** | 模型按需读取的 `SKILL.md` 标准工作手册，支持本地编写或经安全闸门从 [EduHub](/zh-cn/eduhub/) 社区一键导入 | 纯文本流程规范与配套文档（拦截二进制文件） |
| **[MCP 服务](/zh-cn/docs/customize/mcp/)** | 通过 Model Context Protocol 接入的外部工具服务 | 远程工具调用边界，授权绑定在个人账号上 |
| **[CLI 应用](/zh-cn/docs/customize/cli-apps/)** | 将本地命令行工具封装为智能体可调用的结构化工具 | 由管理员安装宿主机程序并在受限沙箱中执行 |
| **[我的智能体](/zh-cn/docs/customize/agents/)** | 用 `@` 在对话中协同咨询 Claude Code、Codex、Grok CLI 或伙伴，或导入外部历史对话记录 | 外部 Agent 连接器或只读对话快照 |
| **[RAG 检索集成](/zh-cn/docs/customize/rag/)** | 多引擎文档检索架构（LlamaIndex、GraphRAG、LightRAG、PageIndex、Obsidian、MarginNote 4、腾讯 IMA） | 绑定在具体的[知识库](/zh-cn/docs/learning-workspace/knowledge/)及其索引文件上 |
| **[长期记忆](/zh-cn/docs/learning-workspace/memory/)** | 智能体持续沉淀、你随时可打开核查与修改的偏好和学习摘要 | 透明可编辑的个人记忆文档 |

工作区的资源分配仅引用账号目录，不会复制底层密钥，也不会绕过按用户隔离的授权边界。
