---
title: 技能与 EduHub
description: 编写开放标准的 SKILL.md 工作手册，通过安全闸门从 EduHub 社区一键导入技能，或通过 Pull Request 发布你的原创技能。
quadrant: how-to
---

**技能（Skill）**是模型按需读取的 **`SKILL.md` 工作手册**，无需额外部署可执行服务即可教会 DeepTutor 一套评审标准、解题套路或学科工作流。DeepTutor 完整兼容开放的 [Agent Skills](https://agentskills.io/specification) 规范（可与 Claude Code、Codex 等智能体双向直接通用），并在应用内原生集成了 [EduHub](/zh-cn/eduhub/) 开源技能目录。

## 1. 浏览、创建与管理技能作用域

打开**个性化 → 技能（Skills）**，即可检索内置只读技能（`docx`、`pdf`、`pptx`、`xlsx` 及辅助编写技能的 `skill-creator`）与你自建的可编辑技能。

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

<a id="eduhub"></a>

## 2. 从 EduHub 与 CLI 导入社区技能

在**个性化 → 技能 → Import from EduHub**（或网页端 [EduHub](/zh-cn/eduhub/)）可按分类检索社区技能、查看版本说明并一键导入目标技能库；也可通过 CLI 从默认 EduHub 或外部目录安装：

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

## 3. 通过 Pull Request 向 EduHub 贡献技能

所有 EduHub 技能均以纯文件形式存放在主仓 `eduhub/skills/<你的 GitHub 用户名>/<技能名>/` 下，包含标准 `SKILL.md`（及可选附属文件）与一张 `eduhub.json` 目录卡片（将 `category` 归入 `academics` 学业辅导、`skills-interests` 兴趣技能、`educators` 教育者工具或 `companions` 成长陪伴，并填写 `tags` 与 `version`）。向 `dev` 分支提交 PR 即可由自动化脚本校验作者归属并上线，详见[技能提交说明](https://github.com/HKUDS/DeepTutor/tree/dev/eduhub#how-to-submit-a-skill)与 [CLI 命令参考](/zh-cn/docs/developers/reference/cli/)。
