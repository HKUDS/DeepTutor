---
title: EduHub
description: 发现社区 Skill，安装前检查内容，通过 DeepTutor 的安全闸门导入，并发布自己的版本。
quadrant: how-to
---

[EduHub](/zh-cn/eduhub/) 收录社区贡献的技能。你可以在网站上浏览目录，也可以直接从 DeepTutor 把技能和随附资料导入自己的技能库。

## 从 Web UI 发现 Skill

打开**个性化 → Skills → Import from EduHub**。应用内目录可以搜索社区 Skill，查看说明和版本，打开对应 EduHub 页面，并安装到技能页面当前选择的库：账号共享技能或指定工作区。导入前先确认范围。

![从技能库导入社区技能](/screenshots/dev/skills.png)

这个目录刻意只是导入流程，而不是第二套运行时。安装后，EduHub Skill 与其他本地 Skill 完全一样，由模型按需读取。

## 安装安全闸门

导入包可用之前，DeepTutor 会：

1. 检查 Hub 判定结果与软件包元数据；
2. 以防路径穿越的方式解压到受控目标；
3. 拒绝二进制文件和不安全归档内容；
4. 扫描提示词自注入模式；
5. 记录安装来源与版本，供后续更新。

这不代表所有社区指令都天然可信。在敏感工作流中启用 Skill 前，仍应像审阅脚本或依赖一样先读一遍。

## 向目录提交技能

EduHub 的每个技能都是一个标准的 [Agent Skills](https://agentskills.io/specification) 文件夹，Claude、Codex 等兼容的 Agent 也读取这种格式。把文件夹（`SKILL.md` 加可选的配套文件）连同目录卡片 `eduhub.json` 放到 `eduhub/skills/<GitHub 用户名>/<技能名>/`，然后向 `dev` 分支提交 Pull Request。为其他 Agent 写的技能，只要 frontmatter 符合规范即可原样提交；每个下载包解压后都是 `<技能名>/` 文件夹，其他 Agent 可以直接使用。更新已发布的技能时，请提高版本号。文件格式、作者身份和授权协作者的填写方式见[技能提交说明](https://github.com/HKUDS/DeepTutor/tree/dev/eduhub#how-to-submit-a-skill)。其他贡献方式见[参与共建](/zh-cn/contribute/)。

目录卡片用 `category` 把技能归入 EduHub 的四个一级分类之一：`academics`（学业辅导）、`skills-interests`（兴趣与技能）、`educators`（教育者工具）或 `companions`（成长陪伴），更细的主题写进 `tags`。分类只写在 `eduhub.json` 里，`SKILL.md` 保持标准 Agent Skills 格式。

## EduHub 与其他目录

EduHub 是 Web UI 内集成的社区体验。DeepTutor 也能通过显式目录前缀从其他受支持的 Skill 目录安装，例如 ClawHub：

```bash
deeptutor skill install clawhub:<slug>
```

## 另见

- [Skill 扩展](/zh-cn/docs/customize/skills/)——Skill 进入 DeepTutor 后如何工作
- [CLI 命令](/zh-cn/docs/developers/reference/cli/)——完整 Skill 命令参考
- [DeepTutor 生态](/zh-cn/docs/customize/)——比较 Skill、MCP 服务与 CLI App
