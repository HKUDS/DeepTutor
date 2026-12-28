---
title: Partners & IM channels
description: Create a persistent AI study companion with its own soul, library, and memory—and connect it to WeChat, Feishu, Telegram, Discord, Slack, or Email.
quadrant: how-to
---

A **Partner** is a persistent, account-scoped study companion in **Partners** (`/partners`)—the fifth fixed place in the sidebar—running on the same agent loop as [Chat](/docs/learning-workspace/chat/). It maintains its own identity (**Soul**), private library or bound workspace, and per-user relationship memory. You can also bring multiple companions together in **Partner Groups** for multi-partner discussions, while **Channels** deliver that loop into your everyday messaging apps (including threaded replies on Slack and Mattermost).

:::note[Unified Partner runtime]
Partners replace the legacy standalone TutorBot (`deeptutor bot` + YAML channel files). Each companion now runs as a scoped turn inside the main runtime, configured directly through channel cards in the **Partners** UI or `deeptutor partner` CLI.
:::

## 1. Create a Partner and connect your first channel

1. Open **Partners** (`/partners`) in the sidebar and choose **New partner** (or create a **Partner Group** once you have two or more partners to collaborate in one thread).
2. Set **Identity** (name and default reply language) and **Soul** (role, stance, and tone).
3. In **Mind**, choose a language model—leave extra tools off until you verify the first reply.
4. In **Library**, copy a knowledge base or skill into the partner's private library, or bind an existing workspace, then finish the wizard.
5. Test in the partner's **Chat** tab first to confirm it replies in character.
6. Open **Channels**, enable **one** channel card, put your own sender ID in **Allow From**, keep **Send Progress** and **Send Tool Hints** enabled for testing, and save.
7. Send a message from that IM app—the exchange appears in the same thread under the partner's Chat tab.

You own the partners you create. Administrators can assign a partner to other users (who each get isolated conversations and relationship memory without seeing channel credentials). All per-channel configuration fields are documented in the [Channel schema reference](/docs/channels/schema/).

## 2. Domestic IM channels

| Channel | Connection method | Best fit |
| --- | --- | --- |
| [WeChat](/docs/channels/domestic/weixin/) | QR login + HTTP long-poll | Personal WeChat assistant (requires a human QR scan) |
| [WeCom](/docs/channels/domestic/wecom/) | WeCom AI Bot WebSocket | Enterprise WeChat / WeChat Work teams |
| [QQ / NapCat](/docs/channels/domestic/qq/) | Official bot WebSocket, or personal QQ via NapCat | Official QQ bots or an intentionally bridged personal account |
| [Feishu / Lark](/docs/channels/domestic/feishu/) | Open Platform WebSocket + CardKit streaming cards | Feishu or Lark workspaces (no public webhook required) |
| [DingTalk](/docs/channels/domestic/dingtalk/) | Stream Mode | DingTalk org chat without exposing a public callback URL |
| [Mochat](/docs/channels/domestic/mochat/) | Socket.IO with HTTP polling fallback | Web customer-support and study helpdesk panels |

## 3. International IM & Email channels

| Channel | Connection method | Best fit |
| --- | --- | --- |
| [Telegram](/docs/channels/international/telegram/) | Bot API long-poll | Fastest setup—just a `@BotFather` token, no public URL |
| [Discord](/docs/channels/international/discord/) | Gateway WebSocket | Discord study servers and direct messages |
| [Slack](/docs/channels/international/slack/) | Socket Mode | Slack workspaces and threaded discussions |
| [Microsoft Teams](/docs/channels/international/msteams/) | Bot Framework webhook (`:3978`) | Microsoft Teams (requires a public messaging endpoint) |
| [WhatsApp](/docs/channels/international/whatsapp/) | External bridge runtime | Personal or dedicated WhatsApp via local bridge |
| [Matrix](/docs/channels/international/matrix/) | Homeserver `/sync` loop | Self-hosted or federated Matrix rooms (optional E2EE) |
| [Zulip](/docs/channels/international/zulip/) | Event queue long-poll | Stream- and topic-organized communities |
| [Mattermost](/docs/channels/international/mattermost/) | Native v4 WebSocket | Self-hosted Mattermost instances and threaded replies |
| [Email](/docs/channels/international/email/) | IMAP polling + SMTP reply | Asynchronous study inbox where delayed replies fit |

## See also

- [Channel schema reference](/docs/channels/schema/) — shared delivery switches and every channel's exact config fields
- [Subagents](/docs/customize/agents/) — consult a Partner directly from a regular Chat turn
- [Memory](/docs/learning-workspace/memory/) — what a Partner can read and write
