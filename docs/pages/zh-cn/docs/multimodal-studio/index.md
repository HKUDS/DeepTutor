---
title: 创建模式与多模态工作室
description: 在创建模式中起草可复用技能与离线交互式 HTML 网页（支持一键分享至 EduHub），并使用 Visualize、Math Animator、Video Lesson 与 Audio Overview。
quadrant: how-to
---

在[聊天](/zh-cn/docs/learning-workspace/chat/)的同一套智能体循环上，DeepTutor 既提供用于沉淀账号级资产的**创建模式（Create Mode）**，也内置了四种视觉与音频多模态生成器：

| 入口 / 能力 | 什么时候选它 | 输出结果与环境要求 |
| --- | --- | --- |
| **[创建模式](#创建模式)**（输入框 `创建` 菜单） | 想沉淀可复用的**技能（Skill）**或自包含的**交互式 HTML 网页**（仿真实验、互动课件、可视化小工具） | 对话内弹出 **`CreationDraftCard`** 审核并实时预览，确认后保存到 `/space/skills` 或 `/space/html`（支持一键 **贡献到 EduHub**） |
| **[可视化 Visualize](#可视化)**（`visualize`） | 需要一张一眼看清关系的图：函数曲线、流程图、思维导图或数据图表 | 对话内直接渲染 **SVG**、**Mermaid**、**Chart.js** 或可交互 **HTML**（无需额外系统依赖；也可路由至 Manim 模式） |
| **[数学动画 Math Animator](#数学动画)**（`math_animator`） | 推导过程或几何作图必须“动起来”逐步展开才好理解 | **Manim** 视频或分镜（渲染机器需安装 `latex` 与 `ffmpeg`；源码/PyPI 安装还需 `math-animator` extra） |
| **[视频课 Video Lesson](#视频课)**（`video_lesson`） | 需要一节带字幕、可选语音旁白、直接在浏览器里播放的完整短课 | 浏览器内可播放的 **Remotion** 互动短课（桌面端已内置 Node；源码运行需 Node.js 22+ 与 npm） |
| **[音频概览 Audio Overview](#音频概览)**（`audio_overview`） | 想把知识库资料转成带逐字稿的双人对话音频（播客式导览） | 基于知识库原文的双音色音频与同步文字稿（也可在[学习笔记本](/zh-cn/docs/learning-workspace/notebook/)通过 **播客** 学习块直接生成） |

<a id="创建模式"></a>

## 1. 创建模式（Create Mode）：起草技能与交互式 HTML 网页

聊天输入框底部托盘里的**创建（Create）**采用**叠加式能力**（`CreatorCapability` + `propose_creation` 工具）：开启后不会关闭普通聊天工具、知识库或附件读取，智能体可以先查阅你的讲义和资料，再在同一段对话中起草完整作品。

### 支持创建的类型

- **技能（`/space/skills`）**：可复用的指令工作流与可选参考文件，保存在**账号菜单 → 应用与扩展 → 技能**中，可跨工作区挂载调用。
- **交互式 HTML 网页（`/space/html`）**：保存在**账号菜单 → 个性化 → HTML 网页**中的自包含、**离线沙箱化**互动课件与可视化实验。保存前都会经过 `check_page()` 校验，禁止外部联网脚本、iframe 或不受支持的标签，确保网页在沙箱内离线稳定运行。
- *（`/space/personas` 中的人格创建页也复用同一套草稿与审批后端。）*

### 预览、确认保存与分享

1. 打开[聊天](/zh-cn/docs/learning-workspace/chat/)，在底部托盘点击**创建（Create）**，选择 **Skill（技能）** 或 **HTML（HTML 网页）**。
2. 如需依据课程资料创作，先用 `+` / `@` 挂载知识库或文件，再描述目标（例如：“做一个交互式 HTML 网页，让学生拖动极零点并实时观察频率响应曲线变化。”）。
3. DeepTutor 会在对话内渲染 **`CreationDraftCard`** 草稿卡片：你可以直接修改字段、检查参考文件，并对 HTML 网页进行**实时沙箱预览交互**。
4. 在你点击**确认并保存（Approve and save）**之前，不会向账号写入任何文件。保存后可随时再次打开，也能带到社区目录：技能点击**分享到 EduHub**直接提交审核，HTML 网页点击**贡献到 EduHub**按步骤提交。

<a id="可视化"></a>

## 2. 可视化（Visualize）：图表与交互示意图

**Visualize** 把一段文字描述转化为线程内可直接阅读和交互的图形（支持 SVG、Mermaid 流程图与思维导图、Chart.js 图表和 HTML；GeoGebra 属于可选工具集成）。

1. 打开[聊天](/zh-cn/docs/learning-workspace/chat/)，在**模式**菜单中选择 **Visualize**。
2. 明确写出这张图要表达的核心判断，例如：“用 Chart.js 画采样率与混叠的折线图，标出奈奎斯特率，不要 3D。”
3. 等待图形在对话中渲染完成。若想更换呈现形式，直接追问指定格式（如 `SVG`、`Mermaid` 或 `Chart.js`）重画即可。

<a id="数学动画"></a>

## 3. 数学动画（Math Animator）：Manim 推导演示

**Math Animator**（`math_animator`）为数学推导或几何变换编写 Manim 场景，并渲染成视频或分镜。

:::note[Manim 渲染环境前提]
执行渲染的电脑必须在终端具备可用的 `latex` 和 `ffmpeg`（桌面端安装包不附带这两个大型系统工具）。若从源码或 PyPI 运行，还需安装 `math-animator` 扩展包，详见[从源码运行](/zh-cn/docs/self-hosting/source/#可选的安装-extras)。
:::

1. 先在终端确认 `latex` 与 `ffmpeg` 命令可正常运行。
2. 在[聊天](/zh-cn/docs/learning-workspace/chat/)中选择 **Math Animator**（或在 **Visualize** 中切换至 Manim 渲染）。
3. 每次聚焦一个变换过程，例如：“把 sin(x²) 的导数按链式法则逐步做成动画，最后停在化简结果上。”
4. 视频或分镜生成后播放核对每一步代数变换（若因缺少可执行程序报错，装齐对应工具后重发同一请求即可，无需改用其他生成器凑合）。

<a id="视频课"></a>

## 4. 视频课（Video Lesson）：带字幕与旁白的短课

**Video Lesson**（`video_lesson`）自动编排多幕短课脚本、校验渲染并在浏览器播放器中连同字幕一起播放。旁白默认调用**设置 → 语音**（`/settings/voice`）中配置的语音合成（TTS）服务，未配置时回退至 Edge 语音。

1. 打开[聊天](/zh-cn/docs/learning-workspace/chat/)，在**模式**菜单中选择 **Video Lesson**。
2. 写明单个知识点、受众与时长，例如：“给大一学生讲三分钟采样定理，打开字幕，带一个具体数字例题。”
3. 播放器出现在对话中后完整观看一遍；若希望带配音但当前为静音，到[模型配置](/zh-cn/docs/get-started/models/)中配好语音合成（TTS）后再生成一次即可。

如果视频课已编译成功，但后续调整布局时超时或断线，DeepTutor 会保留上一次可播放的版本。画面中仍可能有元素重叠。

<a id="音频概览"></a>

## 5. 音频概览（Audio Overview）：基于知识库的双人播客与文字稿

**Audio Overview**（`audio_overview`）将知识库中的材料转化为有原文依据的**双人对话音频概览**（主持人与专家）及同步文字稿。整个流水线分为四个阶段：从知识库检索片段 → 撰写双人脚本 → 调用**设置 → 语音**（`/settings/voice`）配置的 TTS 合成双音色语音 → 发布可播放的音频与文字稿。

- **在学习笔记本中使用**：在**资料 → 笔记本**（`/co-writer`）的任意页面插入**播客（Podcast）**学习块，即可直接在笔记旁生成并保存音频概览。
- **通过 CLI 生成**：运行 `deeptutor run audio_overview "梳理第 4 章核心结论" --kb signals`，直接从指定知识库生成一期音频概览。
