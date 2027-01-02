---
title: Create Mode & Visual Studio
description: Draft reusable Skills and offline Interactive HTML Pages in Create Mode (with EduHub sharing), and produce Visualize diagrams, Math Animator proofs, Video Lessons, and Audio Overviews.
quadrant: how-to
---

From [Chat](/docs/learning-workspace/chat/), DeepTutor lets you build reusable learning artifacts and rich multimodal outputs on the same agent loop—combining **Create Mode** for drafting account-level assets with four specialized visual and audio generators:

| Surface / Capability | Choose it when you want | Output & runtime requirements |
| --- | --- | --- |
| **[Create Mode](#create-mode)** (`Create` in composer) | A reusable **Skill** or a self-contained **Interactive HTML Page** (simulation, interactive lab, or visual explainer) saved to your account | Inline **`CreationDraftCard`** review + live sandboxed preview before saving to `/space/skills` or `/space/html` (1-click **Contribute to EduHub**) |
| **[Visualize](#visualize)** (`visualize`) | A readable still or interactive figure: plot, architecture diagram, mind map, or chart | Inline **SVG**, **Mermaid**, **Chart.js**, or **HTML** (no extra system tools required; can also route to Manim) |
| **[Math Animator](#math-animator)** (`math_animator`) | A step-by-step mathematical derivation or geometric construction that must move | **Manim** video or storyboard (requires system `latex` + `ffmpeg`, and the `math-animator` extra on source/PyPI installs) |
| **[Video Lesson](#video-lesson)** (`video_lesson`) | A short, self-contained lesson someone can play in the browser with captions and voice | Interactive **Remotion** browser lesson with subtitles + TTS narration (Node.js 22+ bundled in Desktop; required on source installs) |
| **[Audio Overview](#audio-overview)** (`audio_overview`) | A grounded two-voice audio overview (host & expert podcast) + transcript from your Knowledge Base | Two-voice audio track + synchronized transcript (also insertable via the **Podcast** block in [Learning Notebook](/docs/learning-workspace/notebook/)) |

<a id="create-mode"></a>

## 1. Create Mode: draft Skills & Interactive HTML Pages

**Create Mode** (`Create` in the Chat composer's flat bottom tray) runs as an **additive capability** (`CreatorCapability` with the `propose_creation` tool): it keeps all normal chat tools, Knowledge Bases, and attachments active so the agent can research, read your PDFs, and draft a finished artifact in the same conversation.

### What you can create

- **Skills (`/space/skills`)**: Reusable instruction packages and optional reference files that appear under **Account Menu → Apps and extensions → Skills** and can be mounted in any workspace.
- **Interactive HTML Pages (`/space/html`)**: Self-contained, **offline sandboxed** interactive lessons, simulations, and diagrams stored under **Account Menu → Personalization → HTML pages**. Every draft is validated by `check_page()` before saving so it uses no external network scripts, iframes, or unsupported tags and runs reliably offline inside DeepTutor's sandbox.
- *(Personas under `/space/personas` use the same draft-and-approve workflow from the Personas page.)*

### Review, preview, save & share

1. Open [Chat](/docs/learning-workspace/chat/), click **Create** in the bottom tray, and choose **Skill** or **HTML**.
2. Attach a Knowledge Base or files if you want the creation grounded in your course materials, then describe what you want (for example: `"Build an interactive HTML page where students drag a pole-zero pair and watch the frequency response update in real time."`).
3. DeepTutor proposes the draft inside an inline **`CreationDraftCard`** where you can edit metadata, inspect attached reference files, and interact with a **live sandboxed preview** of an HTML page.
4. Nothing is saved until you click **Approve and save**. Once saved, open the Skill or HTML page anytime—or bring it to the community catalog: **Share to EduHub** sends a Skill for review, and **Contribute to EduHub** helps you submit an HTML page.

<a id="visualize"></a>

## 2. Visualize: diagrams, plots & interactive figures

**Visualize** turns a prompt into a figure rendered directly in the thread (SVG, Mermaid diagrams and mind maps, Chart.js, or interactive HTML; GeoGebra is an optional tool integration).

1. Open [Chat](/docs/learning-workspace/chat/) and select **Visualize** in the **Mode** menu.
2. State the exact relationship or claim the figure must make clear—for example: `"A Chart.js line chart of sampling rate against aliasing, with the Nyquist rate marked. No 3D."`
3. Wait for the figure to render inline. If you prefer a different format, reply naming the format (`SVG`, `Mermaid`, or `Chart.js`) to regenerate it.

<a id="math-animator"></a>

## 3. Math Animator: Manim derivations & geometry

**Math Animator** (`math_animator`) writes and renders a Manim scene into an inline video or storyboard.

:::note[System prerequisites for Manim]
The machine running DeepTutor needs working `latex` and `ffmpeg` binaries on `PATH` (not bundled inside the desktop installer). On source or PyPI installations, install the Python renderer extra as well—see [Install from Source](/docs/self-hosting/source/#optional-install-extras).
:::

1. Verify `latex` and `ffmpeg` run in a terminal on your machine.
2. In [Chat](/docs/learning-workspace/chat/), choose **Math Animator** (or select Manim rendering inside **Visualize**).
3. Focus on one mathematical transformation at a time—for example: `"Animate the derivative of sin(x²) using the chain rule step by step, then hold on the final expression."`
4. Play the rendered animation in the thread and pause at each step to verify it against your own algebra. (If a render stops due to a missing binary, install the tool and retry rather than switching generators.)

<a id="video-lesson"></a>

## 4. Video Lesson: narrated browser lessons

**Video Lesson** (`video_lesson`) scripts a multi-scene short lesson, verifies rendering, and plays it live in the browser with synchronized captions. Narration uses your configured Text-to-Speech provider in **Settings → Voice** (`/settings/voice`, falling back to Edge TTS when unset).

1. Open [Chat](/docs/learning-workspace/chat/) and choose **Video Lesson** in the **Mode** menu.
2. Specify one concept, target audience, and duration—for example: `"A three-minute lesson on the sampling theorem for a first-year class. Captions on. Include one worked numeric example."`
3. Play the lesson and check the captions and volume.

**Captions but no sound?** A lesson can finish with estimated scene timings when speech synthesis fails. Check the player’s mute setting and verify your [speech provider](/docs/get-started/models/). If the saved lesson includes its narration script, use the controls in the player.

- **Generate narration** adds audio to a silent lesson.
- **Retry missing narration** keeps the audio that already works and retries only the missing scenes.
- **Re-record narration** uses your current speech settings for every scene. Choose this after changing voices.

These actions reuse the script and animation. Your speech provider may charge for synthesized audio. Older lessons saved without a script cannot use these controls.

**Why can a short follow-up use so many tokens?** The model receives context with your question, including earlier messages and tool results. Open **Context window** beside the chat composer to inspect the estimate. For an unrelated support question, start a new Chat and paste only the error and the details needed to reproduce it. You can compare model usage in **Settings → Personal → Usage statistics**.

If a layout repair times out or loses its connection after the lesson has compiled, DeepTutor keeps the last playable version. Some elements may still overlap.

<a id="audio-overview"></a>

## 5. Audio Overview: two-voice KB podcasts & transcripts

**Audio Overview** (`audio_overview`) turns material from a Knowledge Base into a grounded **two-voice audio discussion** (host and expert) paired with a synchronized transcript. The pipeline runs through four stages—retrieving passages from the KB, writing a conversational script, generating the two-voice audio via your configured **Settings → Voice** provider, and publishing the playable episode and transcript.

- **Inside Learning Notebook**: Insert a **Podcast** learning block on any page under **Resources → Notebook** (`/co-writer`) to generate and keep an audio overview right beside your notes.
- **From the CLI**: Run `deeptutor run audio_overview "Key takeaways from chapter 4" --kb signals` to generate a grounded episode directly from a Knowledge Base.
