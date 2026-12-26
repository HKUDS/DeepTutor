---
title: Visuals, Math Animations & Video Lessons
description: Choose and run Visualize, Math Animator, or Video Lesson in Chat to produce inline diagrams, Manim proofs, and captioned browser lessons.
quadrant: how-to
---

DeepTutor includes three visual generators that run directly inside [Chat](/docs/learning-workspace/chat/) on the same agent loop and model, each built for a distinct study outcome:

| Capability | Choose it when you want | Output & runtime requirements |
| --- | --- | --- |
| **[Visualize](#visualize)** (`visualize`) | A readable still or interactive figure: plot, architecture diagram, mind map, or chart | Inline **SVG**, **Mermaid**, **Chart.js**, or **HTML** (no extra system tools required; can also route to Manim) |
| **[Math Animator](#math-animator)** (`math_animator`) | A step-by-step mathematical derivation or geometric construction that must move | **Manim** video or storyboard (requires system `latex` + `ffmpeg`, and the `math-animator` extra on source/PyPI installs) |
| **[Video Lesson](#video-lesson)** (`video_lesson`) | A short, self-contained lesson someone can play in the browser with captions and voice | Interactive **Remotion** browser lesson with subtitles + TTS narration (Node.js 22+ bundled in Desktop; required on source installs) |

<a id="visualize"></a>

## 1. Visualize: diagrams, plots & interactive figures

**Visualize** turns a prompt into a figure rendered directly in the thread (SVG, Mermaid diagrams and mind maps, Chart.js, or interactive HTML; GeoGebra is an optional tool integration).

1. Open [Chat](/docs/learning-workspace/chat/) and select **Visualize** in the capability menu.
2. State the exact relationship or claim the figure must make clear—for example: `"A Chart.js line chart of sampling rate against aliasing, with the Nyquist rate marked. No 3D."`
3. Wait for the figure to render inline. If you prefer a different format, reply naming the format (`SVG`, `Mermaid`, or `Chart.js`) to regenerate it.

<a id="math-animator"></a>

## 2. Math Animator: Manim derivations & geometry

**Math Animator** (`math_animator`) writes and renders a Manim scene into an inline video or storyboard.

:::note[System prerequisites for Manim]
The machine running DeepTutor needs working `latex` and `ffmpeg` binaries on `PATH` (not bundled inside the desktop installer). On source or PyPI installations, install the Python renderer extra as well—see [Install from Source](/docs/self-hosting/source/#optional-install-extras).
:::

1. Verify `latex` and `ffmpeg` run in a terminal on your machine.
2. In [Chat](/docs/learning-workspace/chat/), choose **Math Animator**.
3. Focus on one mathematical transformation at a time—for example: `"Animate the derivative of sin(x²) using the chain rule step by step, then hold on the final expression."`
4. Play the rendered animation in the thread and pause at each step to verify it against your own algebra. (If a render stops due to a missing binary, install the tool and retry rather than switching generators.)

<a id="video-lesson"></a>

## 3. Video Lesson: narrated browser lessons

**Video Lesson** (`video_lesson`) scripts a multi-scene short lesson, verifies rendering, and plays it live in the browser with synchronized captions. Narration uses your configured Text-to-Speech provider in **Settings → Models & services** (falling back to Edge TTS when unset).

1. Open [Chat](/docs/learning-workspace/chat/) and choose **Video Lesson**.
2. Specify one concept, target audience, and duration—for example: `"A three-minute lesson on the sampling theorem for a first-year class. Captions on. Include one worked numeric example."`
3. Watch the lesson inside the thread player and verify captions match the visuals. If you want spoken audio and the lesson rendered silent, configure a Voice (TTS) provider in [Model setup](/docs/get-started/models/) and generate again.
