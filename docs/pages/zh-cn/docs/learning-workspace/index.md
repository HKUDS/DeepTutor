---
title: 核心学习空间总览
description: 一文看懂 DeepTutor 的 Focus 聚焦布局、侧栏五个固定入口与三层资产模型，快速定位聊天、学习、资料、日程、伙伴与创作能力。
quadrant: explanation
---

DeepTutor 默认采用 **Focus 聚焦布局（新版布局）**，以顶部的**工作区切换器**、**五个固定侧栏入口**和左下角的**账号菜单**组织全部学习流程。每个入口内的页面都排成清晰的**顶部一行标签**，既能让多门课程和科研课题彼此隔离，又不隐藏跨工作区复用的个人能力。

![Open DeepTutor 学习工作台总览](/screenshots/dev/overview.png)

## 1. Focus 聚焦布局与导航结构

- **侧栏顶部 —— 工作区切换器**：切换当前学科工作区（默认工作区、自定义工作区或 `/settings/workspace`）。切换工作区时，所有工作区级数据随之切换，账号级界面保持不变。
- **高频操作行**：**新对话**（`/chat`）与全局**搜索**（`⌘K`），按名称直达历史对话、学习内容、资料与入口。
- **五个固定侧栏入口**：
  1. **聊天**（`/chat`）*（工作区级）* —— 智能体对话、模式切换、创建模式，以及侧栏内的**最近对话**列表（点击**全部**进入 `/space/chat-history`）。
  2. **学习**（`/learning`）*（工作区级）* —— 7 个顶部标签：**概览**、**精通之路**、**书籍**、**沉浸式阅读**、**练习**、**题库**与**学习日志**。
  3. **资料**（`/space`）*（工作区级）* —— 4 个顶部标签：**全部**、**知识中心**（`/knowledge-bases`）、**笔记本**（`/co-writer`）与**收藏夹**（`/notebooks`）。
  4. **日程**（`/calendar`） —— 2 个顶部标签：**日历**（账号级全局日程，动态叠加当前工作区的任务截止与到期复习）与**任务看板**（`/kanban`，工作区级）。
  5. **伙伴**（`/partners`）*（账号级）* —— 持久化 1 对 1 AI 伙伴、伙伴群组与多平台 IM 渠道。
- **侧栏底部 —— 账号菜单与设置齿轮（`/settings`）**：
  - 包含 **我的资料**、**个性化**（`人格`、`HTML 网页`、`记忆`）、**应用与扩展**（`技能`、`MCP 服务`、`CLI 应用`、`子智能体`）、快捷**外观/语言**切换，以及**界面布局切换器**（**新版 / 旧版 / 经典**，也可在**设置 → 外观**中调整）。

## 2. 三层资产模型

DeepTutor 将你收集、学习与创作的内容划分为三层清晰结构：

| 资产层级 | 入口位置 | 作用域 | 包含内容 |
| --- | --- | --- | --- |
| **工作区资料** | **资料**（`/space`） | 当前工作区 | 知识库（`/knowledge-bases`）、笔记本页面（`/co-writer`）与收藏夹集合（`/notebooks`）。 |
| **工作区学习资产** | **学习**（`/learning`） | 当前工作区 | 精通之路、互动书籍、沉浸式阅读合集（PDF、EPUB、网页、音视频）、练习与题库、学习日志。 |
| **账号级可复用资产** | **账号菜单**（`个性化` 与 `应用与扩展`） | 跨工作区共享 | 交互式 HTML 网页（`/space/html`）、技能（`/space/skills`）、人格（`/space/personas`）、记忆（`/memory`）、子智能体（`/agents`）、MCP 服务（`/space/mcp`）与 CLI 应用（`/space/cli-apps`）。 |

## 3. 核心能力地图

| 模块分区 | 文档入口 | 解决什么问题 |
| --- | --- | --- |
| **项目容器** | [工作区管理](/zh-cn/docs/learning-workspace/workspaces/) | 按学科隔离资料与记录，配置工作区专属指令、资源分配与本地文件夹。 |
| **对话与智能体循环** | [对话、解题与深度研究](/zh-cn/docs/learning-workspace/chat/) | 统一 `+` / `@` 上下文卡片、扁平底部模式/创建托盘、实时上下文预算胶囊、`Solve`、`Research`、`Ask Questions`、Little Tutor 与 `cron`。 |
| **创作与多模态** | [创建模式与多模态工作室](/zh-cn/docs/multimodal-studio/) | 在对话中起草可复用技能与离线交互式 HTML 网页（一键分享至 EduHub），以及 `Visualize`、`Math Animator`、`Video Lesson` 与 `Audio Overview`。 |
| **学习入口** | [沉浸式阅读](/zh-cn/docs/learning-workspace/reading/) | 统一的 PDF、EPUB、网页与音视频精读库，支持引用跳转、高亮批注与导出。 |
| | [互动书籍](/zh-cn/docs/learning-workspace/books/) | 把知识库编译成带交互块与页旁问答（Page Chat）的结构化章节。 |
| | [精通之路](/zh-cn/docs/learning-workspace/mastery/) | 与导师共同拆解学习路线，按路标检验并记录掌握证据。 |
| | [出题与练习](/zh-cn/docs/learning-workspace/questions/) | 手动出题或自动拆分试卷（最高 500 题）、导出 CSV/JSON/Anki、每日回忆复习与学习进度追踪。 |
| **资料入口** | [知识库](/zh-cn/docs/learning-workspace/knowledge/) | 本地 RAG 索引、零拷贝 MCP 知识库（Notion、GitHub、DeepWiki）、Zotero/GitHub/Web 同步与单库解析覆写。 |
| | [学习笔记本](/zh-cn/docs/learning-workspace/notebook/) | 位于资料入口下的块式笔记，内置 11 种 AI 可填充学习块、Dito 侧栏建议与收藏插入。 |
| | [资料与收藏夹](/zh-cn/docs/learning-workspace/resources/) | 统一检索工作区资料、整理收藏夹快照，并理清工作区资料与账号资产的边界。 |
| **日程与长期记忆** | [日程与任务看板](/zh-cn/docs/learning-workspace/calendar/) | 将账号级日历与当前工作区的任务看板卡片、截止日期及到期复习联动规划。 |
| | [长期记忆](/zh-cn/docs/learning-workspace/memory/) | 在**账号菜单 → 个性化 → 记忆**中查看、修订与审计三层个人学习记忆。 |

:::tip[想看带 GIF 动图的分场景实操步骤？]
如果你想按“读懂课件、拍照解题、单元突破、考前刷题、研究写报告”等真实场景跟着一步步操作，请前往顶栏的[使用手册（Cookbook）](/zh-cn/manual/)。
:::
