---
title: 更新日志
description: DeepTutor 近期版本的更新摘要和发布说明。
quadrant: reference
---

## v1.8.0 — 2026-12-29

全新专注布局与顶部标签栏，围绕**快速配置**与**模型配置**重做模型设置，并扩充图像、视频、语音与搜索服务商。对话新增统一的 **Agent 上下文窗口**与按需**压缩历史**、更清晰的失败提示、回复指定回答、默认咨询对象、离线**交互式 HTML 网页**与对话内 **EduHub** 资源卡片。知识库新增 **MCP 知识库**（Notion、GitHub、DeepWiki）、**Zotero** PDF 同步、GitHub/网页来源后台同步、单个 LlamaIndex 知识库的切块与解析覆盖，以及保留目录结构的 ZIP 压缩包导入。题库支持单题编写与编辑、编号试卷导入与 CSV/JSON/Anki 导出；精通之路新增文件夹、先修检查、模块应用检查与撤回上次单题评分；日历事件可一键加入任务板。新增西班牙语和俄语界面、应用内 GitHub 意见反馈与 Windows 系统托盘。从 v1.7.7 升级时，现有设置、数据库与知识库索引自动沿用。[发布说明](https://github.com/HKUDS/DeepTutor/blob/v1.8.0/assets/releases/ver1-8-0.md) · [v1.8.0](https://github.com/HKUDS/DeepTutor/releases/tag/v1.8.0)

## v1.7.5 – v1.7.7

[v1.7.7](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.7) 笔记本可导入 Markdown 和 PDF 文字，聊天可排队发送。[v1.7.6](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.6) 聊天可显示知识库原图。[v1.7.5](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.5) 新增 Linux 桌面版和模型故障切换。

## v1.7.4 — 2026-11-20

macOS 和 Windows 的桌面安全更新。应用用一把新的公钥校验运行时更新。如果本机保存的运行时仍由已停用的密钥签名，应用会先备份工作区，再安装这个版本自带的、已通过校验的运行时。

请安装 v1.7.4 应用本身。更早的桌面版本仍信任已停用的密钥。[发布说明](https://github.com/HKUDS/DeepTutor/blob/v1.7.4/assets/releases/ver1-7-4.md) · [v1.7.4](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.4)

## v1.7.3 — 2026-11-16

阅读增加连续缩放，批注更稳定。书籍编辑可以在应用前先看 diff。搜索新增 DeepSeek、SpecStream 和 SearchApi。已配置的 Agent Client Protocol 进程可以作为本地子智能体被咨询。练习和精通之路保留更多上下文。安装更新的桌面应用时，会试用它自带的核心，并可以回滚。

[Release](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.3)

## v1.7.2 — 2026-11-06

GitHub Release 同时提供 Apple 芯片和 Intel 的 Mac 安装包，以及 Windows 安装包和便携 ZIP。可以朗读选中的文字。模型配置、精通之路、检索和更新更可靠。

[Release](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.2)

## v1.7.1 — 2026-11-01

Open DeepTutor 桌面预览首次覆盖 Apple 芯片、Intel 和 Windows。增加更多界面语言、密码修改、经过检查的视频课，以及更多提供方。已有运行时数据留在原地。

[Release](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.1)

## v1.7.0 — 2026-10-28

模块化安装：`deeptutor[full]` 是 Web 应用，`deeptutor` 是核心 CLI 和 SDK。这一版带来学习工作区、带 Dito 的块式笔记本，以及有旁白的视频课。完整应用升级时保留原来的运行时家目录。

[Release](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.0)

## 更早的版本

v1.7.0 之前的版本列在 [GitHub Releases](https://github.com/HKUDS/DeepTutor/releases)。仓库里的副本在 `assets/releases/past_releases/`。
