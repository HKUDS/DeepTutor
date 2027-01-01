---
title: 对话、解题与深度研究
description: 使用统一的 +/@ 上下文卡片、扁平模式与创建托盘、实时上下文预算胶囊，完成视觉解题、深度研究、澄清追问与定时任务。
quadrant: how-to
---

先在侧栏顶部选择当前学科的[工作区](/zh-cn/docs/learning-workspace/workspaces/)，再进入**聊天**（`/chat`）。空白对话页会在精简输入框上方展示续学与到期复习卡片。DeepTutor 的所有对话都运行在同一套智能体循环之上——既能挂载讲义核对原文，也能切换模式完成拍照解题、澄清需求、文献深度研究、起草可复用作品与定时复习。

![聊天与对话输入框](/screenshots/dev/overview.png)

## 1. 界面分区与新版输入框控件

| 区域 | 作用 |
| --- | --- |
| **Focus 侧栏** | 顶部工作区切换器、**新对话** + 全局**搜索**（`⌘K`）、五个固定入口（**聊天、学习、资料、日程、伙伴**）、**最近对话**列表，以及左下角的**账号菜单**（`个性化` 与 `应用与扩展`）和**设置**齿轮。 |
| **统一 `+` / `@` 上下文卡片** | 一个紧凑弹窗统一收纳文件上传、应用扩展（**技能**与 **MCP 服务**）以及侧栏四大入口的站内内容（学习条目、资料、历史对话、外部智能体与记忆）。原有斜杠命令已移除，全部收敛到这张上下文卡片中。 |
| **扁平底部托盘** | 单行整合 **模式（Mode）**（`自动/对话`、`解题`、`先问清需求`、`测验`、`研究`、`可视化`、`视频课`）、**创建（Create）**（起草技能或交互式 HTML 网页，见[创建模式与多模态工作室](/zh-cn/docs/multimodal-studio/)）与 **回答模式（AnswerMode）**，同排控制人设、模型与语音麦克风。 |
| **上下文预算胶囊（Context Budget Chip）** | 输入框上的实时 token 占用胶囊，按分段精确展示提示词块、工具 schema、挂载上下文与历史消息相对于全局上下文窗口的占比。 |
| **活动面板**（右上角） | 实时记录本会话的工具调用（如 `Done · 21s`）、引用来源、生成文件与上传附件，并支持用 **Open** 直接内联预览 URL 或本地文件。同排图标支持一键存入**收藏夹**或导出整段 Markdown。 |

### 会留下来的会话设置 vs. 单轮引用

- **跨轮保留的选择**：所选**模式**、工作区绑定、已启用工具、**知识库**（LlamaIndex / GraphRAG / LightRAG / 腾讯 IMA / MCP 走 `rag` 检索；PageIndex、Obsidian 与 MarginNote 4 走智能体目录树精读）、**人设**（`Default`、`peer`、`research-assistant`、`teacher` 或自定义预设）、**模型**（支持中途无缝切换），以及挂载的技能、MCP 服务或外部子智能体（账号默认项在**设置 → 对话**中配置）。
- **单轮引用（`+` / `@` 上下文卡片）**：默认仅作用于当前消息（需要每轮携带可开启复用）：
  - **文件**：PDF、图片、Office 文档、Markdown 或数据文件。
  - **应用**：技能（Skills）与 MCP 服务。
  - **侧栏四大入口内容**：来自**聊天**（历史对话 / 导入的智能体记录）、**学习**（书籍、沉浸式阅读、题库）、**资料**（知识库、笔记本、收藏夹）以及**记忆**文档。

### 引用追问与 Little Tutor 划词支线

- **引用追问**：点击任意已完成回复下方的**回复该回答**（弯箭头），即可在草稿上方引用前文继续追问，不会覆盖旧回复。
- **Little Tutor**：划选对话中的任意段落打开 **Little Tutor**，可在侧栏拉起一条仅围绕该选区的独立精读支线，不加载全局记忆与通用工具，避免把主对话带偏。

![追问第一个公式时，输入框里显示了之前的回答和追问草稿](/screenshots/dev/chat-reply.png)

## 2. 内置专精模式：视觉解题、深度研究与澄清追问

除了默认对话（以及可编辑的起始提示），在扁平底部托盘切换**模式（Mode）**即可把当前回合交给专精能力；点击**创建（Create）**则会叠加技能与交互式 HTML 网页的起草流程（详见[创建模式与多模态工作室](/zh-cn/docs/multimodal-studio/)）。

### 视觉解题（`Solve`）

处理书页、试卷或手写草稿照片时，在底部托盘的**模式**中选择 **Solve**（`deep_solve`）：

1. 用 **`+`** 附上裁到单道题目的清晰照片，保留所有标注、单位与条件。
2. 发送具体要求，例如：“解这道题。先写出每一步，再给最终答案。图看不清就停下来问我。”
3. **几何作图**：若照片包含几何构造，发送前在**设置 → 工具**中开启 `geogebra_analysis`，Solve 可将图形解析为 GeoGebra 命令（纯代数题保持关闭即可）。
4. 值得反复巩固的题目可一键收进[出题与练习](/zh-cn/docs/learning-workspace/questions/)。

### 深度研究（`Research`）

普通问答太浅、需要生成带可查证出处的研究报告时，选择 **Research**（`deep_research`）：

1. 需要围绕自有文献做综述时挂载对应知识库；不挂则使用工作区允许的网页与 arXiv 预印本检索。
2. 提出边界明确的研究问题，例如：“2023 年之后，检索增强生成有哪些变化？引用你用到的论文，最多六篇。”
3. 报告返回后，先点开引用核对原文方法与数据，将关键证据存入**收藏夹**（[资料与收藏夹](/zh-cn/docs/learning-workspace/resources/#收藏夹)），再进入[学习笔记本](/zh-cn/docs/learning-workspace/notebook/)撰写自己的草稿。

### 澄清追问（`Ask Questions`）

当你的学习目标或范围还不明确时，在**模式**中选择 **Ask Questions**（`ask_questions`）：

1. 输入大致想学或想解决的主题。
2. 智能体会先通过 `ask_user` 提出结构化的澄清问题（例如现有基础、目标深度、可用时间），再进入正式讲解或方案规划。
3. 直接在交互卡片上勾选或补充回复，DeepTutor 会围绕你的条件给出贴合的回答。

## 3. 智能体循环、工具分层与定时任务

一轮对话并非单次文本补全，而是一次多步智能体循环：

1. 模型读取消息与上下文，自主决定直接作答或规划工具调用。
2. DeepTutor 执行工具并将观测结果流式写入**活动面板**。
3. 遇到信息不足时，智能体可通过 `ask_user` **中途暂停**向你发起结构化澄清提问，待你回答后继续。
4. 实时**上下文预算胶囊**直接从拼装完毕的真实提示词按分段统计窗口占用（提示词块、工具 schema、挂载资料、历史消息），对照**设置 → 模型配置**中的全局上下文窗口，方便你判断何时精简上下文、切换长上下文模型或新开会话；长对话左侧还会生成问题刻度轨以便快速跳转。

![对话与活动控制](/screenshots/dev/chat.png)

### 三类工具与 `cron` 定时排期

- **用户开关工具（`设置 → 工具`）**：`brainstorm`、`web_search`、`paper_search`、`zotero_search`、`reason`、`geogebra_analysis`，以及配好生成模型后解锁的 `imagegen` 与 `videogen`。
- **上下文自动挂载工具**：按场景自动生效——`rag`、`kb_files`、`read_source`、`read_memory`、`write_memory`、`read_skill`、`list_favorites`、`save_favorite`、`question_bank`、`web_fetch`、`github`、`preprint`、`ask_user`、`cron`、阅读/精通教学工具，以及代码沙箱 `exec`（Python / C / C++ / Shell）。
- **对话内定时任务（`cron`）**：直接用自然语言说“工作日每天早上 9 点就第 4 章考我”，`cron` 即可排定单次、固定间隔或带时区的 Cron 任务；到点后在同一对话内自动运行（若绑定了 [IM 伙伴](/zh-cn/docs/channels/)，结果会直接推送到对应聊天软件）。

## 4. 内容工作区文件安全与 CLI 调用

每个工作区对应一个本地内容目录（默认位于 `<runtime-home>/data/user/workspaces`，可在**设置 → 工作区**或通过 `deeptutor workspace show | set | reset` 管理；[Docker 部署](/zh-cn/docs/self-hosting/docker/)下受 `/workspace` 挂载约束）。

- **读自由、写隔离**：智能体可读取工作区内的参考资料，但所有下载、生成文档与代码产物都严格写入按回合隔离的 `outputs/<capability>/<session>/<turn>/` 目录（模型仅见 `outputs/report.docx` 等相对路径）。将产物移出 `outputs/` 写入你的源资料目录前，必须经你点击 **Allow once** 明确授权。

```bash
deeptutor run chat "讲讲傅里叶变换" --kb signals
deeptutor chat --capability deep_research --kb papers
```

## 另见

- [创建模式与多模态工作室](/zh-cn/docs/multimodal-studio/) —— `创建`模式（技能与交互式 HTML 网页）、`Visualize`、`Math Animator`、`Video Lesson` 与 `Audio Overview`
- [沉浸式阅读](/zh-cn/docs/learning-workspace/reading/) —— 原文或音视频并排的精读对话循环
- [知识库](/zh-cn/docs/learning-workspace/knowledge/) · [长期记忆](/zh-cn/docs/learning-workspace/memory/) · [伙伴与 IM 渠道](/zh-cn/docs/channels/)
