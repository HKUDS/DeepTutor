---
title: 伙伴与 IM 渠道
description: 创建拥有独立灵魂、资料库与记忆的持久 AI 学习伙伴，并接入微信、飞书、钉钉、企微、QQ、Telegram、Discord、Slack 或邮件。
quadrant: how-to
---

**伙伴（Partner）**位于侧栏第五个固定入口**伙伴**（`/partners`），是运行在与[对话](/zh-cn/docs/learning-workspace/chat/)同一套智能体循环上的账号级持久同伴。每个伙伴拥有自己的人格设定（**Soul**）、独立资料库（或绑定的工作区）以及按用户隔离的关系记忆；你还可以把多位伙伴拉入**伙伴群组（Partner Groups）**共同讨论，并通过**渠道（Channels）**把这段对话无缝投递到日常聊天软件或邮箱（包含 Slack 与 Mattermost 的话题线程回复）。

:::note[统一伙伴运行时]
新版伙伴体系已取代早期的独立 TutorBot 引擎（旧的 `deeptutor bot` 命令与 YAML 渠道配置已移除）。现在所有伙伴均在主运行时内以受控会话轮次执行，直接在 **伙伴** 界面的渠道卡片或 `deeptutor partner` CLI 中管理。
:::

## 1. 创建第一个伙伴并接通渠道

1. 在左侧栏打开**伙伴**（`/partners`），点击 **New partner**（创建多位伙伴后，也可新建**伙伴群组**在同一对话中协作讨论）。
2. 填写 **Identity**（名称与默认回复语言）和 **Soul**（角色立场与教学语气）。
3. 在 **Mind** 中选定语言模型——首次跑通前建议先不开启额外工具。
4. 在 **Library** 中将知识库或技能复制到伙伴私有库，或绑定一个现有工作区，完成创建向导。
5. 先在伙伴的 **Chat** 标签页内发一条测试问题，确认它按你设定的灵魂正常回答。
6. 打开 **Channels** 标签页，先只启用**一个**渠道并保存：**Allow From** 填入你自己的发送者 ID，测试期间保持 **Send Progress** 与 **Send Tool Hints** 开启。
7. 从该聊天软件发送一条消息，回复会同步出现在聊天软件与伙伴的 **Chat** 标签同一条线程中。

你创建的伙伴归你所有；管理员也可将伙伴分配给其他成员使用（每人拥有独立的对话与关系记忆，且无法查看底层渠道密钥）。所有卡片的共享开关与字段定义详见[渠道 schema 参考](/zh-cn/docs/channels/schema/)。

## 2. 国内 IM 渠道选型

| 渠道 | 连接方式 | 适用场景 |
| --- | --- | --- |
| [个人微信（WeChat）](/zh-cn/docs/channels/domestic/weixin/) | 扫码登录 + HTTP 长轮询 | 个人微信随身学习助手（需人工扫码授权） |
| [企业微信（WeCom）](/zh-cn/docs/channels/domestic/wecom/) | 企业微信智能机器人 WebSocket | 企业微信内部团队与教研助手 |
| [QQ / NapCat](/zh-cn/docs/channels/domestic/qq/) | 官方机器人 WebSocket，或经 NapCat 桥接个人号 | 官方 QQ 频道/群机器人，或可控的自用 QQ 桥接 |
| [飞书 / Lark](/zh-cn/docs/channels/domestic/feishu/) | 开放平台长连接 WebSocket + CardKit 流式卡片 | 飞书或 Lark 组织会话（无需公网回调地址） |
| [钉钉（DingTalk）](/zh-cn/docs/channels/domestic/dingtalk/) | Stream Mode 长连接 | 钉钉团队与班级群助手（无需公网回调地址） |
| [Mochat](/zh-cn/docs/channels/domestic/mochat/) | Socket.IO（自动回退 HTTP 轮询） | 网页客服与在线答疑面板 |

## 3. 海外 IM 与邮件渠道选型

| 渠道 | 连接方式 | 适用场景 |
| --- | --- | --- |
| [Telegram](/zh-cn/docs/channels/international/telegram/) | Bot API 长轮询 | 配置最短：仅需 `@BotFather` Token，无需公网地址 |
| [Discord](/zh-cn/docs/channels/international/discord/) | Gateway WebSocket | Discord 学习服务器频道或私信 |
| [Slack](/zh-cn/docs/channels/international/slack/) | Socket Mode | Slack 工作区与话题线程（Threads） |
| [Microsoft Teams](/zh-cn/docs/channels/international/msteams/) | Bot Framework Webhook（`:3978`） | Teams 组织协作（需公网 HTTPS 消息端点） |
| [WhatsApp](/zh-cn/docs/channels/international/whatsapp/) | 外部本地 Bridge 运行时 | 通过配套桥接服务接入 WhatsApp |
| [Matrix](/zh-cn/docs/channels/international/matrix/) | Homeserver `/sync` 同步 | 自建或联邦 Matrix 房间（可选端到端加密） |
| [Zulip](/zh-cn/docs/channels/international/zulip/) | 事件队列长轮询 | 按 Stream 与 Topic 严谨分流的学术社区 |
| [Mattermost](/zh-cn/docs/channels/international/mattermost/) | 原生 v4 API WebSocket | 自托管 Mattermost 团队服务器与话题线程回复 |
| [邮件（Email）](/zh-cn/docs/channels/international/email/) | IMAP 轮询收信 + SMTP 回信 | 适合长文批改、文献综述等异步收件箱场景 |

## 另见

- [渠道 schema 参考](/zh-cn/docs/channels/schema/) —— 共享投递开关与全部渠道字段字典
- [子智能体](/zh-cn/docs/customize/agents/) —— 在普通工作区对话里直接咨询某个伙伴
- [长期记忆](/zh-cn/docs/learning-workspace/memory/) —— 伙伴可读写记忆的权限边界
