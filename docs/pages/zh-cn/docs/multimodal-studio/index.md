---
title: 可视化、数学动画与视频课
description: 在对话中选用 Visualize、Math Animator 或 Video Lesson，生成交互图表、Manim 数学推导动画与带字幕旁白的微课。
quadrant: how-to
---

DeepTutor 在[对话](/zh-cn/docs/learning-workspace/chat/)的同一套智能体循环上内置了三种视觉与多模态生成器，分别对应三种不同的学习呈现需求：

| 生成能力 | 什么时候选它 | 输出结果与环境要求 |
| --- | --- | --- |
| **[可视化 Visualize](#可视化)**（`visualize`） | 需要一张一眼看清关系的图：函数曲线、流程图、思维导图或数据图表 | 对话内直接渲染 **SVG**、**Mermaid**、**Chart.js** 或可交互 **HTML**（无需额外系统依赖；也可路由至 Manim 模式） |
| **[数学动画 Math Animator](#数学动画)**（`math_animator`） | 推导过程或几何作图必须“动起来”逐步展开才好理解 | **Manim** 视频或分镜（渲染机器需安装 `latex` 与 `ffmpeg`；源码/PyPI 安装还需 `math-animator` extra） |
| **[视频课 Video Lesson](#视频课)**（`video_lesson`） | 需要一节带字幕、可选语音旁白、直接在浏览器里播放的完整短课 | 浏览器内可播放的 **Remotion** 互动短课（桌面端已内置 Node；源码运行需 Node.js 22+ 与 npm） |

<a id="可视化"></a>

## 1. 可视化（Visualize）：图表与交互示意图

**Visualize** 把一段文字描述转化为线程内可直接阅读和交互的图形（支持 SVG、Mermaid 流程图与思维导图、Chart.js 图表和 HTML；GeoGebra 属于可选工具集成）。

1. 打开[对话](/zh-cn/docs/learning-workspace/chat/)，在能力菜单中选择 **Visualize**。
2. 明确写出这张图要表达的核心判断，例如：“用 Chart.js 画采样率与混叠的折线图，标出奈奎斯特率，不要 3D。”
3. 等待图形在对话中渲染完成。若想更换呈现形式，直接追问指定格式（如 `SVG`、`Mermaid` 或 `Chart.js`）重画即可。

<a id="数学动画"></a>

## 2. 数学动画（Math Animator）：Manim 推导演示

**Math Animator**（`math_animator`）为数学推导或几何变换编写 Manim 场景，并渲染成视频或分镜。

:::note[Manim 渲染环境前提]
执行渲染的电脑必须在终端具备可用的 `latex` 和 `ffmpeg`（桌面端安装包不附带这两个大型系统工具）。若从源码或 PyPI 运行，还需安装 `math-animator` 扩展包，详见[从源码运行](/zh-cn/docs/self-hosting/source/#可选的安装-extras)。
:::

1. 先在终端确认 `latex` 与 `ffmpeg` 命令可正常运行。
2. 在[对话](/zh-cn/docs/learning-workspace/chat/)中选择 **Math Animator**。
3. 每次聚焦一个变换过程，例如：“把 sin(x²) 的导数按链式法则逐步做成动画，最后停在化简结果上。”
4. 视频或分镜生成后播放核对每一步代数变换（若因缺少可执行程序报错，装齐对应工具后重发同一请求即可，无需改用其他生成器凑合）。

<a id="视频课"></a>

## 3. 视频课（Video Lesson）：带字幕与旁白的短课

**Video Lesson**（`video_lesson`）自动编排多幕短课脚本、校验渲染并在浏览器播放器中连同字幕一起播放。旁白默认调用**设置 → 模型与服务**中配置的语音合成（TTS）服务，未配置时回退至 Edge 语音。

1. 打开[对话](/zh-cn/docs/learning-workspace/chat/)，选择 **Video Lesson**。
2. 写明单个知识点、受众与时长，例如：“给大一学生讲三分钟采样定理，打开字幕，带一个具体数字例题。”
3. 播放器出现在对话中后完整观看一遍；若希望带配音但当前为静音，到[模型配置](/zh-cn/docs/get-started/models/)中配好语音合成（TTS）后再生成一次即可。
