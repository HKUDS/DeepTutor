---
title: Quickstart
description: Learn what DeepTutor is, install the Open DeepTutor desktop app, connect one language model, and finish your first study exchange.
quadrant: tutorial
---

## What is DeepTutor?

DeepTutor is an **AI learning workspace** that runs on your computer.

If a standard AI web chat is a blank Q&A box, DeepTutor is a **personal study desk**:

- **Study with your own materials**: Attach lecture notes, PDFs, papers, or web pages. Replies point back to the exact passage so you can verify what you read.
- **Separate subjects into workspaces**: Keep calculus, English, and research projects in separate workspaces so chats, notes, practice questions, and knowledge bases stay organized.
- **More than chat**: Alongside conversation, you get photo problem-solving, practice quizzes, guided Mastery Paths, Immersive Reading, and a Learning Notebook.
- **Your data stays local**: Notes, chats, and settings live on your computer. Switching AI models does not erase your study history.

:::note[Why can DeepTutor not reply right after install?]
DeepTutor provides the learning workspace and tools, while an external **AI model** acts as the brain that writes replies. You do not need to configure every model up front—**connecting one language model is enough to start chatting and studying**.
:::

## 1. Download and install Open DeepTutor

**Open DeepTutor** is the double-click desktop app for macOS, Windows, and x64 Linux. It bundles Python and Node.js inside the installer, starts services on loopback automatically, and opens the workspace UI with no terminal required.

| Computer & target | Download | Install |
| --- | --- | --- |
| Mac with Apple silicon (`macos-arm64`) | [Open DeepTutor for macOS (Apple silicon)](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-MacOS-Apple-Silicon.dmg) | Open the DMG and drag **Open DeepTutor** into **Applications**. |
| Mac with Intel (`macos-x64`) | [Open DeepTutor for macOS (Intel)](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-MacOS-Intel.dmg) | Open the DMG and drag **Open DeepTutor** into **Applications**. |
| Windows 64-bit (`windows-x64`) | [Open DeepTutor for Windows](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-Windows-Setup.exe) | Run the installer wizard (a portable `-Portable.zip` is also on the [latest release](https://github.com/HKUDS/DeepTutor/releases/latest)). |
| Linux x64 (`linux-x64`) | [AppImage](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-Linux.AppImage) · [Debian](https://github.com/HKUDS/DeepTutor/releases/latest/download/Open-DeepTutor-Linux.deb) | Run the AppImage or install the `.deb` package. |

Each GitHub Release publishes both unversioned links above and versioned packages (`Open-DeepTutor-*-v<version>.*`). For Docker, PyPI, source, or CLI-only deployments, see [Install choices](/docs/get-started/).

:::caution[Windows security prompt]
Windows builds are currently unsigned, so SmartScreen may ask you to confirm. Choose **More info → Run anyway** to continue.
:::

Launch **Open DeepTutor**. The first start unpacks the bundled runtime, then opens the workspace window. You can continue when **Home** appears in the sidebar. If the startup screen stays up for several minutes, quit and reopen the app.

![First-launch DeepTutor workspace with the upper-left workspace menu open to Settings](/screenshots/dev/quickstart-workspace.png)

## 2. Connect your first language model

Before a model is configured, sending a message shows:

> No active LLM model is configured. Please set it in Settings > Language models.

Follow the built-in three-step checklist in Settings:

1. Click the workspace name in the upper-left corner (for example, **General workspace**) and choose **Settings**.
2. On **General**, find **Set up chat first** and complete the three steps in order.

![Settings → General showing the Set up chat first three-step checklist](/screenshots/dev/quickstart-setup-checklist.png)

### Step 1: Connect a provider

A **provider** is the platform or local server that supplies your AI model. Click **1. Connect a provider** → **Add provider**, then choose the option that matches what you have:

- **Option A: Sign in with an existing account (no API key needed)**
  If you have an eligible ChatGPT account with Codex access, a GitHub Copilot account, or a CodeBuddy account, select **OpenAI Codex**, **GitHub Copilot**, or **CodeBuddy/WorkBuddy** and complete browser sign-in. Return to DeepTutor when you see **Authentication received. You can return to DeepTutor.** and confirm the page shows a connected status with available models.
- **Option B: Enter an API key (works with DeepSeek, OpenAI, Qwen, and more)**
  1. Select the platform that issued your key (such as **OpenAI**, **DeepSeek**, **DashScope (Qwen)**, or **SiliconFlow**) and click **Continue**.
  2. Leave **Provider URL** blank when using the official platform default; enter a custom API address only for gateways or private deployments.
  3. Paste your **API key** (an access credential for programs, not your account password; never share it in screenshots or chats).
  4. Keep **Language-model API protocol** on **Auto** if shown, and confirm **Language models** is listed under available service types.
  5. Scroll to **Provider connection** and click **Test provider**. Once you see **Model list retrieved**, click **Language models →** at the bottom.

:::tip[No API key yet, or unsure which platform to pick?]
Read [Model setup guide](/docs/get-started/models/) first—it explains the three ways to get a model and clears up common beginner pitfalls such as web subscriptions vs. API credits.
:::

![Settings → Providers → Add provider showing API key input and the Test provider button](/screenshots/dev/quickstart-add-provider.png)

### Step 2: Choose a model and test it

Open **Settings → Models & services → Language models** (or return to **General** and click **2. Choose a chat model**):

1. Pick a specific model from your connected provider (or enter the exact **Model ID** from your provider's docs).
2. Click **Test model** to verify that your account can actually call this model.
3. If **Reasoning effort** appears, leave the default or select **low** for your first trial.
4. Click **Set as default**.

### Step 3: Apply changes

Click **Apply changes** on the bottom bar.

Confirm that the model shows **Default model** and the status changes to **Applied**. **Save draft** stores edits without activating them; **Apply changes** makes them live.

![Settings → Language models showing the Default model badge, Test model button, and the bottom Apply changes bar](/screenshots/dev/quickstart-apply-model.png)

## 3. Finish your first study exchange

Return to **Home → Chat** and check that your model name appears beside the composer. Existing conversations can keep an earlier selection; use the model selector if you need to switch.

Send this prompt:

> Help me practice English writing. Give me a familiar topic and ask me to write four to six sentences. Wait for my answer, then explain the two most important problems and give me hints so I can revise it myself.

Write your short answer and send it. Revise it using the hints, then reply:

> Here is my revised answer. Did I fix those two problems?

When DeepTutor responds to your revision, you have completed your first study loop: **receive a task → answer → get feedback → revise**.

If you still see the unconfigured-model message, verify that your model is marked **Default model**, click **Apply changes**, check the composer's model selector, and click **Retry**.

## Where data, runtimes, and logs live

Notes, chats, and settings stay inside the app's local workspace folder, which is preserved across upgrades. Quitting the desktop app stops the services it started (without stopping a separate terminal `deeptutor start`):

| Path | macOS | Windows | Linux |
| --- | --- | --- | --- |
| **Workspace data** | `~/Library/Application Support/Open DeepTutor/workspace/data` | `%LOCALAPPDATA%\Open DeepTutor\workspace\data` | `~/.config/Open DeepTutor/workspace/data` |
| **Bundled runtimes** | `~/Library/Application Support/Open DeepTutor/runtimes/<runtime-id>` | `%LOCALAPPDATA%\Open DeepTutor\runtimes\<runtime-id>` | `~/.config/Open DeepTutor/runtimes/<runtime-id>` |
| **Runtime logs** | `~/Library/Application Support/Open DeepTutor/logs/runtime.log` | `%LOCALAPPDATA%\Open DeepTutor\logs\runtime.log` | `~/.config/Open DeepTutor/logs/runtime.log` |

## Next steps

You do not need embedding, voice, image, or video models for everyday chat—add them later only when you need those features.

- [Model setup guide](/docs/get-started/models/) — Understand all seven model categories and Codex account sign-in.
- [Core learning workspace](/docs/learning-workspace/) — Explore Workspaces, Chat, Immersive Reading, Books, Mastery Path, and Practice.
- [Cookbook / User Manual](/manual/) — Follow step-by-step study scenarios by learning stage (lecture PDFs, homework photos, exam prep, research writing).
- [Changelog](/docs/get-started/changelog/) — Check before upgrading an older desktop build.
