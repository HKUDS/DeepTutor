# Chat UI performance and layout stability

**Branch:** `perf/chat-ui-audit` · **Base:** `76dc7e2e2` · **Date:** 2026-12-01
**Scope:** `/chat` (home + composer), `/chat/[sessionId]` (transcript), `/chat/perf-budget`.

This document is the reproducible record for the chat UI pass: what was measured,
what changed, and the before/after evidence. It is a lab report, not field data.

## Result

| Metric | Before | After | Notes |
| --- | --- | --- | --- |
| Session CLS, 1440×900 | **0.899** | **0.045** | Playwright, 3-run median |
| Session CLS, 390×844 | **1.421** | **0.020** | Playwright, 3-run median |
| Lighthouse session CLS, desktop / mobile | 0.528 / 1.076 | 0.027 / 0.020 | Chrome 143, 3-run median |
| Lighthouse session perf, desktop / mobile | 49 / 18 | **89 / 46** | 3-run median |
| Lighthouse a11y, desktop / mobile | 92 / 96 | **100 / 100** | Home and session |
| Lighthouse best-practices / SEO | 100 / 100 | 100 / 100 | |
| Chat initial JS budget | 1 098 KB / 1 100 KB | **832 KB / 1 100 KB** | `npm run perf:check`, raw JS |
| Session transfer (compressed) | 1 254 KB | 1 051 KB | Playwright Resource Timing |
| Session long tasks | 8 / 852 ms | 4 / 316 ms | Desktop |
| Session long tasks, mobile | 7 / 771 ms | 4 / 296 ms | |
| Session DOM nodes | 2 379 | 2 386 | Effectively unchanged |

The session LCP rises from 1 024 ms to 1 364 ms on desktop and from 964 ms to
1 292 ms on mobile. That is deliberate: the transcript now waits for its chunks,
KaTeX, code, and font metrics before the first full paint, so it no longer grows
after paint. Both remain below the 2.5 s budget. Mobile Lighthouse LCP is still
above 2.5 s under simulated Slow 4G; it improved from 11.2 s to 9.6 s but is not
at budget yet.

## Protocol

- Production build: `NEXT_TELEMETRY_DISABLED=1 npm run build`, served with
  `next start` on `http://127.0.0.1:3100`.
- Browser: Chromium 143.0.7499.4 (Playwright 1.57, headless), DPR 1.
- Viewports: 1440×900 and 390×844; modern layout, light theme, `en`.
- Fresh browser context per run, CDP cache disabled + browser cache cleared.
- 3 runs, medians. 13 s idle window for polling/CPU.
- LCP/CLS/long tasks via `PerformanceObserver`; DOM/heap/listeners via CDP
  `Performance.getMetrics`; network via Resource Timing.
- Lighthouse 12.8.2, same Chrome binary, 3 runs, desktop preset and default
  mobile emulation (412×823, simulated Slow 4G + 4× CPU). Lighthouse mobile is
  not the 390×844 Playwright viewport; do not mix the two.
- Accessibility: axe-core 4.11.1 WCAG A/AA plus Lighthouse a11y.
- Node 24.21 was used for the full Vitest suite because the repository's
  `Map.groupBy` usage is not available in the default Node 20 on this host.
  `npm run typecheck`, `test:node`, `lint`, `build`, `perf:check` and the targeted
  Playwright audits also pass.

### Limitation: mocked backend

No authenticated FastAPI backend was available. All measurements use a
deterministic local mock on `127.0.0.1:8001`, reached through the real Next
proxy, following `web/tests/e2e/*.audit.ts` patterns:

- one session `perf-budget` with 13 turns / 26 messages;
- prose, lists, a table, Python code fences, inline/display LaTeX, and one
  external image;
- `/api/task-board/events` and `/api/calendar/stream` held open as real
  `text/event-stream` responses;
- auth disabled.

The live chat WebSocket/SSE turn was **not** exercised. There is no field or
live-turn metric in this report. That is the main remaining verification gap.

## Baseline (before)

Playwright, unthrottled, 3-run median:

| Page | VP | LCP | CLS | Long tasks | Transfer | Requests | DOM |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `/chat` | 1440×900 | 660 ms | 0.000 | 3 / 178 ms | 881 KB | 104 | 472 |
| `/chat/perf-budget` | 1440×900 | 1 024 ms | **0.899** | 8 / 852 ms | 1 254 KB | 122 | 2 379 |
| `/chat` | 390×844 | 528 ms | 0.000 | 2 / 135 ms | 952 KB | 108 | 460 |
| `/chat/perf-budget` | 390×844 | 964 ms | **1.421** | 7 / 771 ms | 1 325 KB | 127 | 2 371 |

Lighthouse, 3-run median:

| Page | Preset | Perf | A11y | BP | SEO | LCP | CLS | TBT |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `/chat` | desktop | 93 | 92 | 100 | 100 | 1 679 ms | 0.000 | 36 ms |
| `/chat/perf-budget` | desktop | 49 | 90 | 100 | 100 | 2 362 ms | 0.528 | 377 ms |
| `/chat` | mobile | 55 | 96 | 100 | 100 | 7 638 ms | 0.000 | 810 ms |
| `/chat/perf-budget` | mobile | 18 | 96 | 100 | 100 | 11 225 ms | 1.076 | 2 925 ms |

Root CLS source: the first client render of a session URL was the empty-chat
screen; the transcript then mounted, the composer moved/widened 768→960 px, and
the spacer animated. The transcript's rich content also arrived after first
paint (markdown, code, KaTeX), growing rows under the auto-scroll pin.

Accessibility failures: critical `aria-required-children` from `role="tooltip"`
description spans inside the sidebar tablist; contrast 3.25:1 (session time),
2.44:1 (composer value), 4.21:1 (snow headings); `target-size` 13×11 px turn
navigator ticks; `nested-interactive` session row.

Bundle: Prism default shipped every language — one 602 KB raw / 213 KB gzip
chunk for a single Python block. The empty `/chat` route also preloaded the
transcript + markdown stack (211 KB raw / 63 KB gzip).

## After

Playwright, same protocol:

| Page | VP | LCP | CLS | Long tasks | Transfer | Requests | DOM |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `/chat` | 1440×900 | 596 ms | 0.000 | 2 / 158 ms | 832 KB | 105 | 472 |
| `/chat/perf-budget` | 1440×900 | 1 364 ms | **0.045** | 4 / 316 ms | 1 051 KB | 124 | 2 386 |
| `/chat` | 390×844 | 624 ms | **0.005** | 3 / 189 ms | 841 KB | 109 | 460 |
| `/chat/perf-budget` | 390×844 | 1 292 ms | **0.020** | 4 / 296 ms | 1 060 KB | 129 | 2 378 |

Lighthouse, same Chrome, 3-run median:

| Page | Preset | Perf | A11y | BP | SEO | LCP | CLS | TBT |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `/chat` | desktop | 95 | 100 | 100 | 100 | 1 451 ms | 0.000 | 34 ms |
| `/chat/perf-budget` | desktop | 89 | 100 | 100 | 100 | 2 076 ms | 0.027 | 78 ms |
| `/chat` | mobile | 56 | 100 | 100 | 100 | 6 799 ms | 0.005 | 875 ms |
| `/chat/perf-budget` | mobile | 46 | 100 | 100 | 100 | 9 608 ms | 0.020 | 1 641 ms |

Axe reports 0 violations on both measured pages at both viewports; console is
clean.

`npm run perf:check`:

```
/chat                                            832KB / budget 1100KB
/chat/[sessionId]                                832KB / budget 1100KB
/learning/reading/...                            1238KB / budget 1370KB
/learning/mastery/...                             532KB / budget 1090KB
root-app-shell                                   344KB / budget 390KB
```

`/chat` improves by 266 KB raw. The reading route also improves (1 365→1 238 KB)
because its transcript is now lazy; this was needed to keep the shared-chunk
accounting under budget after the chat transcript left the common shell.

## What changed, file by file

### 1. Stable session shell (CLS)

- `features/chat/components/ChatWorkspace.tsx`
  - starts a session URL in the loading state instead of the empty-chat state;
  - preloads the transcript + rich markdown + math chunks with the session fetch;
  - waits for fonts and the transcript chunks before mounting the message list;
  - gates starter suggestions/spacer during load and failure;
  - passes route-stable composer geometry;
  - uses `React.lazy`/`Suspense` for `ChatMessageList` with a static fallback.
- `components/chat/home/ChatComposer.tsx`
  - new `conversationShell` prop for session width/min-height/tray placement;
  - removes the 650 ms `max-width` transition;
  - focus ring is armed only after keyboard/pointer interaction (autofocus no
    longer paints an orange ring on load).
- `components/chat/home/SessionLoadingView.tsx`
  - drops the opacity-0 entrance; uses the optimized logo.
- `hooks/useChatAutoScroll.ts`
  - pins a settled transcript in the same frame as its size change instead of
    waiting for rAF; streaming still coalesces.
- `components/common/rich-markdown-loader.ts`,
  `components/common/markdown-math-loader.ts`
  - dependency-free preloaders shared by chat and `MarkdownRenderer`, avoiding a
    duplicated module graph.
- `components/common/MarkdownRenderer.tsx`
  - rich renderer is loaded through the preloader; falls back to the simple
    renderer so non-chat surfaces never render an empty markdown block.

### 2. Prism-light code highlighting

- `components/common/RichCodeBlock.tsx`: `PrismLight` instead of default Prism.
- `components/common/rich-code-languages.ts`: 25 common languages + aliases;
  unknown fences remain readable plain code via the highlighter's catch path.
- `components/common/RichMarkdownRenderer.tsx`: code remains a lazy chunk with
  a height-matched plain-code fallback. The default all-language chunk is gone.

### 3. Transcript out of the home route

- `features/chat/messages/mode-badge.ts`: `getModeBadgeLabel` moved out of the
  transcript module so `TurnNavigator` cannot pull the whole markdown stack.
- `components/chat/home/TurnNavigator.tsx`: imports the small module directly.
- `features/chat/messages/index.ts`, `ChatMessageList.tsx`: updated export/import.
- `features/chat/messages/ChatMessageListSkeleton.tsx`: static chunk fallback.
- `features/chat/components/ChatWorkspace.tsx`: lazy transcript.
- `components/reading/workspace/ReadingCompanion.tsx`: also lazy-loads the
  transcript, keeping the shared-chunk budget accurate.

### 4. Accessibility

- `shared/ui/Tooltip.tsx`: hidden description span is a plain
  `aria-describedby` target; only the portal layer owns `role="tooltip"`.
- `components/chat/home/TurnNavigator.tsx`: 24×24 hit boxes, focus-visible ring.
- `features/chat/messages/ChatMessageList.tsx`: 24×24 transcript action targets.
- `components/sessions/OrganizedSessionList.tsx`: row selection is a real
  `<button>`; menu/toggle controls are siblings, not nested interactive controls.
- `features/ui-layout/modern/modern.css`: muted token #6b6965 (same value as the
  KB/reading PRs), removed 0.75 time opacity, tray value alpha 0.70, visible
  composer focus ring.
- `tests/architecture-contracts.test.ts`: tooltip role ownership updated to the
  portal layer.

### 5. External image consent

- `components/common/MarkdownImage.tsx`: http(s) images outside this origin show
  a click-to-load placeholder with a reserved 16:9 box; the loaded image uses
  `referrerPolicy="no-referrer"`, `loading="lazy"`, `decoding="async"`. Local,
  relative, data and workspace images keep the normal inline path.
- `components/common/RichMarkdownRenderer.tsx`: uses `MarkdownImage`.

### 6. Mobile polish

- `components/layout/AppShell.tsx`: `sizes="120px"` for the mobile wordmark.
- `features/chat/components/ChatWorkspace.tsx`,
  `components/chat/home/SessionLoadingView.tsx`: brand logos via `next/image`
  with `sizes`.
- `features/ui-layout/modern/modern.css`: 390 px suggestion wraps to two lines
  instead of a 56vw ellipsis.

### 7. Small supporting fixes

- `public/favicon.ico`: removes the `/favicon.ico` 404 that dropped Lighthouse
  best-practices to 96 in one run.
- `tests/e2e/chat-perf-a11y.audit.ts`: CLS/composer stability, error state,
  tooltip/tablist contract, 24 px targets, Prism/unknown languages, image
  consent, mobile suggestion/wordmark.
- `tests/rich-code-block.spec.tsx`: unknown-language fallback.
- `tests/chat/ChatWorkspace.smoke.spec.tsx`: awaits the lazy transcript.
- `tests/integration/ui-primitives.spec.tsx`: asserts the new aria-describedby
  contract instead of a hidden `role="tooltip"`.

## Dropped: `content-visibility` (change 7)

Not implemented. After changes 1–6 the session is already at CLS 0.045/0.020 and
4 long tasks / 316 ms; adding `content-visibility: auto` would risk scroll-height
and anchor jumps for a marginal gain. It remains a possible follow-up only with
the mandated <3 % scroll-height gate.

## Risks and rollback

- The session now shows the loading shell until the transcript, math and code
  chunks are resident. A slow chunk delays first transcript paint; LCP is ~340 ms
  higher in exchange for stable layout. If that trade proves wrong in the field,
  remove the `transcriptReady`/`transcriptSettled` gates (the previous behavior
  returns with the previous CLS).
- Prism-light covers common languages only; unknown fences render as plain code.
  Restore the default Prism entry if a language gap is reported (bundle cost
  returns).
- External images now require a click. This is an intentional privacy change per
  the mission rules.
- Reading companion now lazy-loads its transcript. If its first paint regresses in
  the reading audit, revert that one import; the chat split remains.
- All changes are additive except the reading import and the tooltip role move;
  each file is independently revertible.

## Reproduction

```bash
cd /home/odin/Documents/code/dt-ui-chat/web
NEXT_TELEMETRY_DISABLED=1 npm run build
NEXT_TELEMETRY_DISABLED=1 node node_modules/next/dist/bin/next start \
  --hostname 127.0.0.1 --port 3100
```

Mock backend: `127.0.0.1:8001` with the 26-message `perf-budget` fixture,
auth disabled, two open EventSource streams, and `/api/dashboard/suggestions`.
The exact temporary harness lived at `/tmp/opencode/dt-mock-backend.mjs` and
`/tmp/opencode/perf-baseline.mjs`; recreate from this document or move it to
`web/tests/perf/` for the next pass.

```bash
# 3 runs, 13 s idle, fresh context, cache cleared
PERF_RUNS=3 PERF_IDLE_MS=13000 node /tmp/opencode/perf-baseline.mjs

# Targeted behavior/a11y audits
WEB_BASE_URL=http://127.0.0.1:3100 npx playwright test \
  --project=ui-audit tests/e2e/chat-perf-a11y.audit.ts

# Lighthouse, Chrome 143 from Playwright
npx --yes lighthouse@12.8.2 http://127.0.0.1:3100/chat/perf-budget \
  --chrome-path=/home/odin/.cache/ms-playwright/chromium-1200/chrome-linux64/chrome \
  --preset=desktop --only-categories=performance,accessibility,best-practices,seo \
  --output=json --output-path=/tmp/lh-session.json \
  --chrome-flags="--headless=new --no-sandbox --disable-gpu" --quiet
```

Verification run for this branch:

```bash
cd web
npm run typecheck
npm run test:node
npm run lint
NEXT_TELEMETRY_DISABLED=1 npm run build
npm run perf:check
PATH="$HOME/.nvm/versions/node/v24.21.0/bin:$PATH" npm run test:unit
WEB_BASE_URL=http://127.0.0.1:3100 npx playwright test \
  --project=ui-audit tests/e2e/chat-perf-a11y.audit.ts
```

## Screenshots

- `before-home-mobile.png` / `after-home-mobile.png` — the personal suggestion
  moves from a 56vw ellipsis to two readable lines; the composer no longer shows
  an autofocus ring.
- `before-session-desktop.png` / `after-session-desktop.png` — same transcript,
  stable shell.
- `before-session-mobile.png` / `after-session-mobile.png` — mobile transcript.

The visual delta is intentionally small: this pass is layout stability,
accessibility and bundle weight, not a redesign.

## Limits

- Live SSE/WebSocket turn not measured (no backend/auth); mocked static session.
- Lighthouse mobile uses its own 412×823 simulated device, not 390×844.
- No field data, no FPS, no full heap snapshot; values are lab medians.
- `next start` warns about `output: "standalone"` but serves correctly and is
  consistent with `route_budgets.mjs`.
