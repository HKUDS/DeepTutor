---
title: 核心学习空间总览
description: 一文看懂 DeepTutor 的“工作区级 + 账号级”双层结构，快速定位对话、精读、精通之路、可视化、笔记与知识库。
quadrant: explanation
---

DeepTutor 用**两层清晰的作用域**组织你的全部学习活动，让你同时推进多门课程或科研课题时互不串味：

- **工作区级（`主页`、`学习`、`资料`）**：随侧栏顶部选中的学科工作区同步切换。每个工作区独立保存自己的对话、互动书籍、精通之路、阅读合集、练习题库、学习笔记、本地文件与知识库。
- **账号级（`日历`、`伙伴`、`个性化`）**：跨所有工作区全局保留。日历会在个人日程之上叠加当前工作区的任务与到期复习；人格、技能、外部智能体、MCP 服务与 IM 伙伴配置一次即可在任意学科中复用。

![Open DeepTutor 学习工作台总览](/screenshots/dev/overview.png)

## 核心能力地图

| 模块分区 | 文档入口 | 解决什么问题 |
| --- | --- | --- |
| **项目容器** | [工作区管理](/zh-cn/docs/learning-workspace/workspaces/) | 按学科隔离资料与记录，配置工作区专属指令、资源分配与本地文件夹。 |
| **对话与智能体循环** | [对话、解题与深度研究](/zh-cn/docs/learning-workspace/chat/) | 挂载材料提问、拍照视觉解题（`Solve`）、带引用的深度研究（`Research`）、Little Tutor 划词追问与 `cron` 定时任务。 |
| **多模态生成** | [可视化、数学动画与视频课](/zh-cn/docs/multimodal-studio/) | 在对话中生成交互图表（`Visualize`）、Manim 数学推导动画（`Math Animator`）与带字幕旁白的短课（`Video Lesson`）。 |
| **深度精学模式** | [沉浸式阅读](/zh-cn/docs/learning-workspace/reading/) | 对照 PDF 原文或音视频时间点边读边问，支持高亮批注与导出。 |
| | [互动书籍](/zh-cn/docs/learning-workspace/books/) | 把知识库编译成带交互块与页旁问答（Page Chat）的结构化章节。 |
| | [精通之路](/zh-cn/docs/learning-workspace/mastery/) | 与导师共同拆解学习路线，按路标检验并记录掌握证据。 |
| | [出题与练习](/zh-cn/docs/learning-workspace/questions/) | 生成针对性测验、管理错题本，并按遗忘节奏完成每日回忆复习。 |
| **写作与资料沉淀** | [学习笔记本](/zh-cn/docs/learning-workspace/notebook/) | 撰写自己的理解与推导，插入收藏夹原文快照并请 Dito 协助审校。 |
| | [知识库](/zh-cn/docs/learning-workspace/knowledge/) | 配置文档解析引擎，构建向量知识库、PageIndex 文档树或外部笔记库连接。 |
| | [资料与收藏夹](/zh-cn/docs/learning-workspace/resources/) | 检索历史对话、按集合整理收藏夹快照、查看学习日志与题库。 |
| **规划与长期记忆** | [日程与任务看板](/zh-cn/docs/learning-workspace/calendar/) | 将账号级日程与当前工作区的看板卡片、截止日期及到期复习联动规划。 |
| | [长期记忆](/zh-cn/docs/learning-workspace/memory/) | 查看、修订与管理智能体自动沉淀的个人学习偏好和阶段摘要。 |

:::tip[想看带 GIF 动图的分场景实操步骤？]
如果你想按“读懂课件、拍照解题、单元突破、考前刷题、研究写报告”等真实场景跟着一步步操作，请前往顶栏的[使用手册（Cookbook）](/zh-cn/manual/)。
:::
