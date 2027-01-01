---
title: 快速入门
description: 了解 DeepTutor 是什么，安装 Open DeepTutor 桌面端，接上第一个语言模型，并完成你的第一次学习对话。
quadrant: tutorial
---

## DeepTutor 是什么？

DeepTutor 是安装在你电脑上的 **AI 学习工作台**。

如果把普通网页版 AI（如 ChatGPT、DeepSeek 网页版）比作“随时问答的聊天窗口”，DeepTutor 则更像你的 **私人学习书房**：

- **带着你的材料学**：上传讲义、PDF、论文或网页，回答会标注出处，点一下就能回到原文核对。
- **按学科分工作区**：高数、英语、科研项目各用独立工作区，对话、笔记、错题和知识库互不混杂。
- **不止能聊天**：除了对话，还内置拍照解题、出题练习、精通之路（拆解学习目标）、沉浸式阅读与学习笔记。
- **数据留在你自己手里**：笔记、对话和设置保存在本地电脑，换模型不会丢记录。

:::note[为什么安装后不能直接回复？]
DeepTutor 提供的是学习界面与工具，回答问题需要接上一个 **AI 模型**（可以理解为给工作台装上“大脑”）。你不需要一次配齐所有模型——**先接上 1 个语言模型，就能开始聊天和学习**。
:::

## 1. 下载并安装 Open DeepTutor

**Open DeepTutor** 是适用于 macOS、Windows 和 x64 Linux 的桌面应用，自带 Python 和 Node.js 运行环境，双击启动即可在本机自动拉起服务并打开界面，无需敲命令行。

| 你的电脑与架构 | 下载安装包 | 安装方式 |
| --- | --- | --- |
| Apple 芯片 Mac（`macos-arm64`） | [macOS（Apple 芯片）版 Open DeepTutor](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-MacOS-Apple-Silicon.dmg) | 打开 DMG，将 **Open DeepTutor** 拖入“应用程序”。 |
| Intel 芯片 Mac（`macos-x64`） | [macOS（Intel）版 Open DeepTutor](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-MacOS-Intel.dmg) | 打开 DMG，将 **Open DeepTutor** 拖入“应用程序”。 |
| Windows 64 位（`windows-x64`） | [Windows 版 Open DeepTutor](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-Windows-Setup.exe) | 双击完成安装向导（[同一 Release](https://github.com/HKUDS/DeepTutor/releases/latest) 也提供 `-Portable.zip` 便携版）。 |
| Linux x64（`linux-x64`） | [AppImage](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-Linux.AppImage) · [Debian](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-Linux.deb) | 运行 AppImage 或安装 `.deb` 软件包。 |

每个版本同时发布上述固定下载链接与带版本号的安装包（`Open-DeepTutor-*-v<version>.*`）。如果你使用 Docker、PyPI、源码或纯 CLI 部署，请看[其他安装方式](/zh-cn/docs/get-started/)。

:::caution[Windows 安全提示]
当前 Windows 安装包未签名，SmartScreen 可能会弹窗拦截。点击 **更多信息 → 仍要运行** 继续安装。
:::

启动 **Open DeepTutor**。第一次打开会先解压自带运行时，稍等片刻后以默认的 **Focus 聚焦布局（新版布局）** 打开工作区窗口。当左上角出现工作区切换器、侧栏显示五个固定入口（**聊天、学习、资料、日程、伙伴**）时，就可以继续。如果几分钟后仍停在启动画面，退出再重新打开一次。

![首次打开 DeepTutor 工作区，左上角工作区菜单中显示 Settings（设置）入口](/screenshots/dev/quickstart-workspace.png)

## 2. 接上你的第一个语言模型

还没有配置模型时，在对话框发消息会看到提示：

> No active LLM model is configured. Please set it in Settings > Language models.

意思是尚未配置正在使用的语言模型。设置里的 **快速配置**（`/settings/quick-setup`）按 **供应商 → 连接 → 模型（Provider → Connect → Models）** 三步带你完成配置，并保存可复用的供应商连接：

1. 点击左下角底栏的 **设置（Settings）** 齿轮图标（或点击左上角工作区名称并选择 **设置**）。
2. 打开 **模型与服务 → 快速配置**（也可以从 **常规（General）** 页的 **先配置对话（Set up chat first）** 快捷入口进入）。

![设置 → 常规页面，“先配置对话”下方的快速配置入口](/screenshots/dev/quickstart-setup-checklist.png)

### 第 1 步：选择供应商（Provider）

**供应商（提供方，Provider）** 是为你提供 AI 能力的平台或本地服务。按你手头的条件二选一：

- **方式 A：使用已有账号登录（不用找密钥）**
  如果你有带 Codex 权限的 ChatGPT 账号、GitHub Copilot 账号或 CodeBuddy 账号，选择 **OpenAI Codex**、**GitHub Copilot** 或 **CodeBuddy/WorkBuddy**，按提示在浏览器完成登录授权。看到 **Authentication received. You can return to DeepTutor.** 后返回应用。
- **方式 B：填写 API Key（支持 DeepTutor、ModelGo、Modelflare、SiliconFlow、DeepSeek、OpenAI、通义千问等）**
  1. 选择签发密钥的平台——**DeepTutor** 作为优先提供方与 **ModelGo**、**Modelflare**、**SiliconFlow** 一同列在最前，下方涵盖 **DeepSeek**、**OpenAI**、**DashScope (Qwen)** 等主流平台。列表里没有时，选择 **Custom（自定义）** 并填写接口地址。
  2. 粘贴 **API key**（这是给程序用的访问密钥，不是账号登录密码；不要在截图或群聊中泄露）。
  3. 点击 **Check and continue（检测并继续）**。DeepTutor 会检测密钥、保存可复用的供应商连接，并自动发现可用模型。如果检测没有通过，而你清楚原因，可以点击 **Save anyway（仍然保存）**。

:::tip[还没有 API Key，或者不确定选哪家平台？]
先看[模型配置指南](/zh-cn/docs/get-started/models/)，里面对比了三种获取模型的方式，并整理了“网页会员 ≠ API 额度”等新手常见避坑点。
:::

![快速配置中填写 API Key 的步骤和“检测并继续”按钮](/screenshots/dev/quickstart-add-provider.png)

### 第 2 步：选择模型

快速配置会依次列出这家供应商提供的服务，第一项是 **Chat（对话）**。只有对话模型是必需的：

1. 从列表中选择一个型号，也可以填写平台文档给出的准确 **Model ID**。
2. 点击 **Save and continue（保存并继续）**，选择立即生效。
3. 可以接着为知识库、语音、图像和视频选择模型，也可以点击 **Finish later（稍后再配）**，需要时再回来。

### 第 3 步：以后再细调

在 **设置 → 模型配置**（`/settings/model-config`）中，你可以统一指定各项服务的默认模型、后台任务模型、备用模型链，以及全局上下文窗口与运行上限。每类服务（**语言模型、嵌入模型、搜索、语音、多模态生成**）在 **设置 → 模型与服务** 下也都有独立页面，可复用已保存的连接或单独配置、点击 **Test model（测试模型）** 或调整高级选项。在这些页面的修改会先存为草稿，点击底部的 **Apply changes（应用更改）** 后才生效。

![设置 → 语言模型页面，显示默认模型和测试按钮](/screenshots/dev/quickstart-apply-model.png)

## 3. 完成你的第一次学习对话

返回侧栏的 **聊天（Chat）**（`/chat`），确认输入框旁已显示刚选好的模型名称。已有对话可能保留之前的选择，需要时点击模型选择按钮切换。

发送下面这段话：

> 我想练习英语写作，请用中文讲解。给我一个日常话题，让我用英文写四到六句话。等我回答后，指出最影响理解的两个问题，给我提示，让我自己修改。

收到题目后，自己作答并发送。根据反馈修改，再回复：

> 这是我修改后的答案。刚才那两个问题解决了吗？

当 DeepTutor 针对你的修改正常回复，你就完成了第一次学习循环：**收到任务 → 自己作答 → 获得反馈 → 修改巩固**。

如果仍提示未配置模型，检查提供方连接、**Default model** 标记、是否点了 **Apply changes** 以及当前对话的模型选择，然后点击 **Retry**。

## 数据、运行时与日志路径

笔记、对话和设置都保存在本机工作区目录里，升级桌面应用不会清空这些数据。在 Windows 上，点击标题栏的 **Minimize to System Tray**（或在 **Preferences** 中开启 **Minimize to System Tray on Close**）可将窗口隐藏到系统托盘并保持本地服务运行。退出桌面应用只会停掉它自己拉起的服务，不会影响你在终端单独运行的 `deeptutor start`：

| 目录类型 | macOS | Windows | Linux |
| --- | --- | --- | --- |
| **工作区数据** | `~/Library/Application Support/Open DeepTutor/workspace/data` | `%LOCALAPPDATA%\Open DeepTutor\workspace\data` | `~/.config/Open DeepTutor/workspace/data` |
| **自带运行时** | `~/Library/Application Support/Open DeepTutor/runtimes/<runtime-id>` | `%LOCALAPPDATA%\Open DeepTutor\runtimes\<runtime-id>` | `~/.config/Open DeepTutor/runtimes/<runtime-id>` |
| **运行日志** | `~/Library/Application Support/Open DeepTutor/logs/runtime.log` | `%LOCALAPPDATA%\Open DeepTutor\logs\runtime.log` | `~/.config/Open DeepTutor/logs/runtime.log` |

## 下一步

日常聊天不需要先配齐嵌入、语音、图片或视频模型，以后用到对应功能时再添加。

- [模型配置指南](/zh-cn/docs/get-started/models/) — 看懂七类模型的区别与 OpenAI Codex 账号登录机制。
- [核心学习空间](/zh-cn/docs/learning-workspace/) — 了解工作区、对话、沉浸式阅读、书籍、精通之路与题库练习。
- [使用手册（Cookbook）](/zh-cn/manual/) — 按学习阶段跟着动图跑通读课件、拍照解题、备考复习与研究写作。
- [更新日志](/zh-cn/docs/get-started/changelog/) — 升级旧版桌面应用前先看这里。
