---
title: 技能、HTML 网页与 EduHub
description: 通过对话创建模式编写开放标准 SKILL.md 工作手册与离线互动 HTML 网页，经安全闸门从 EduHub 导入资源，或一键向社区贡献。
quadrant: how-to
---

**技能（Skill）**是模型按需读取的 **`SKILL.md` 工作手册**，无需额外部署可执行服务即可教会 DeepTutor 一套评审标准、解题套路或学科工作流。DeepTutor 完整兼容开放的 [Agent Skills](https://agentskills.io/specification) 规范（可与 Claude Code、Codex 等智能体双向直接通用），配合归属账号的**互动 HTML 网页**（`/space/html`），并在应用内原生集成了 [EduHub](/zh-cn/eduhub/) 开源社区目录。

## 1. 浏览、创建与管理技能作用域

打开**账号菜单 → 应用与扩展 → 技能**（`/space/skills`），即可检索内置只读技能（`docx`、`pdf`、`pptx`、`xlsx` 及辅助编写技能的 `skill-creator`）与你自建的可编辑技能。

![技能库](/screenshots/dev/skills.png)

```markdown
---
name: my-skill              # 小写字母、数字与单连字符；与文件夹同名
description: 做什么、什么时候触发使用。
metadata:                   # 可选，键值均为字符串
  tags: study, recall       # DeepTutor 技能库标签
  deeptutor-always: "true"  # 每轮固定注入，而非按需读取
---
```

1. 在 **Skill library** 选择写入目标（通用流程放**账号共享技能**，特定课程变体放对应**工作区技能库**）。
2. 新建技能并写清触发时机、输入要素、关键约束与输出格式（配套参考文档可并排放在同一目录下）。
3. 在**设置 → 工作区**中勾选允许该工作区使用此技能，再回到对话中用真实小任务验证效果。

同名技能按 **工作区本地 → 账号自有 → 管理员分配 → 内置预设** 的优先级解析，方便针对单门课程微调而不影响全局共享版本。

### 在对话里创建技能或 HTML 网页

在输入框下方的**模式**旁边点击**创建**，选择**技能**或 **HTML**，再描述你想要的内容。创建模式是叠加运行的——普通对话的工具、知识库和附件都会保持可用，方便基于现有材料边聊边打磨。

DeepTutor 会输出一张内联**草稿卡片**（`CreationDraftCard`），支持直接编辑字段、查看参考材料，HTML 草稿还能在卡片里实时沙盒运行预览。点击**确认并保存**之前不会写入磁盘；想修改草稿，直接说哪里要改即可查看更新后的卡片。

保存后的技能会出现在**账号菜单 → 应用与扩展 → 技能**（`/space/skills`），保存后的互动网页会出现在**账号菜单 → 个性化 → HTML 网页**（`/space/html`），随时可以打开、下载、分享或删除。

#### 离线沙盒 HTML 校验

互动 HTML 网页属于你的账号，且始终在无网络、与 DeepTutor 数据隔离的沙盒中运行。在草稿允许保存之前，DeepTutor 的校验器（`check_page()`）会检查文档是否完全自包含：

- 必须以 `<!doctype html>` 开头、包含 `<html>` 根节点，并提供非空 `<title>`（用作网页显示名称）。
- 禁止无法在离线沙盒安全运行的标签（`<base>`、`<iframe>`、`<object>`、`<embed>`、`<form>` 与 `<meta http-equiv="refresh">`）。
- 脚本、样式和媒体资源必须全部内联——指向外部文件的 `src`/`href`/`srcset` 属性以及 CSS `@import`、`url(...)` 会被拒绝（仅允许页内 `#` 锚点与 `data:` URI）。

### 把技能拖进对话安装

把技能文件夹、ZIP 压缩包或单个 `SKILL.md` 拖进输入框，说一句“装上这个”，或者直接发送。DeepTutor 会先读内容，告诉你这个技能做什么、有什么要留意的，再给出一张安装卡片，写明文件数量、是否带脚本，以及哪些文件不会装进来。

- 只有你点击**安装**后才会写入账号技能库，而且是原样复制文件，不经过模型改写。
- 一个压缩包里有多个技能时，告诉 DeepTutor 要装哪几个，每个技能一张卡片。
- 已有同名技能时，按钮会变成**替换**，点击后才会覆盖。
- 如果当前工作区限定了可用技能，新技能会一并加进它的可用列表。从下一条消息起就能使用。
- 技能自带的脚本可以被读取，但不能直接运行；图片、PDF 等文件不会装进来。

只想了解一个技能是否可靠，也可以拖进来直接问，不必安装。伙伴的对话不支持这样安装，请在伙伴设置里选择技能；受限的学习账号也不能安装技能。

<a id="eduhub"></a>

## 2. 从 EduHub 与 CLI 导入社区技能与课件

在**账号菜单 → 应用与扩展 → 技能 → Import from EduHub**（或网页端 [EduHub](/zh-cn/eduhub/)）可按分类检索社区技能、查看版本说明并一键导入目标技能库；也可通过 CLI 从默认 EduHub 或外部目录安装：

```bash
deeptutor skill install <slug>            # 默认从 EduHub 安装
deeptutor skill install clawhub:<slug>    # 通过前缀从 ClawHub 安装
```

### 五步安装安全闸门

外部技能包正式启用前，DeepTutor 会自动执行五道安全校验：

1. 校验目录元数据与审核状态；
2. 防路径穿越解压至受控目录；
3. 拦截二进制程序与不安全归档内容；
4. 扫描提示词自注入风险模式；
5. 记录来源与版本号以便后续升级（在敏感工作流中启用前，仍建议亲自审阅一遍 `SKILL.md` 正文）。

### 在对话中使用 EduHub

告诉 DeepTutor 你想学什么，它可以搜索 EduHub，并在回答下方展示合适的资源卡片。点击课件卡片的**打开**，互动 HTML 就在对话里展开运行；技能卡片带有**安装**按钮，点击后才会装进你的技能库。课件在隔离的沙箱中运行，无法联网，也无法读取你的 DeepTutor 数据。搜索到某个资源时，DeepTutor 会把它的编号发给 EduHub，让它公开显示的搜索次数加一；你的问题不会发送。

## 3. 一键向 EduHub 贡献技能或互动 HTML 课件

### 在 DeepTutor 里分享技能

1. 打开你自己写的技能（`/space/skills`），点击**分享到 EduHub**。模型会读一遍技能，写好名称、英文介绍、分类和标签，你都可以修改。
2. 看一遍文件清单：第一份会公开；第二份不会带上，因为 EduHub 只收常见的文本文件。
3. 点击**关联 GitHub**，并在 GitHub 上授权。只需要做一次，和提交反馈用的是同一个关联。技能会以你的 GitHub 名义发布。
4. 选好许可证，确认自己有权分享，再点击**分享**。

DeepTutor 会以你的名义在主仓库提一个 issue。工作流检查通过后自动创建 PR，并在 issue 里回复链接。维护者合并后，技能会在 EduHub 网站下次更新时上架。

- **更新技能**：在 DeepTutor 里改好，再分享一次。版本号会自动增加，只有发布这个技能的账号能更新它。
- **不能从这里分享的**：内置技能、管理员分配的技能、导入的别人的技能，以及压缩后超过约 45 KB 的技能。发现看起来像密钥的内容时，也会先停下来提醒你。
- **等待审核**：同一个人最多同时有三个技能在等待审核。

技能较大，或者想让自己的 AI 编程助手来准备，可以在同一个窗口里点击**改用我的 AI 编程助手**。

### 贡献 HTML 网页

打开已保存的网页（`/space/html`），点击**贡献到 EduHub**，下载网页并复制提示词，交给你的 AI 编程助手，由它和你一起准备 Pull Request。也可以查看官网的[参与共建](https://deeptutor.info/zh-cn/contribute/)页面。

### 条目存放在哪里

所有 EduHub 条目均以纯文件形式存放在主仓中：

- **技能**位于 `eduhub/skills/<你的 GitHub 用户名>/<技能名>/` ——包含标准 `SKILL.md`（及可选附属文件）与一张 `eduhub.json` 目录卡片（将 `category` 归入 `academics`、`skills-interests`、`educators` 或 `companions`，并填写 `tags` 与 `version`）。
- **互动 HTML 课件**位于 `eduhub/interactives/<你的 GitHub 用户名>/<课件名>/` ——包含自包含的 `index.html` 与对应的 `eduhub.json` 目录卡片。

想自己提交 PR，请以 `dev` 为目标分支，自动化脚本会校验作者归属与离线 HTML 安全性，详见[技能提交说明](https://github.com/HKUDS/DeepTutor/tree/dev/eduhub#how-to-submit-a-skill)与 [CLI 命令参考](/zh-cn/docs/developers/reference/cli/)。
