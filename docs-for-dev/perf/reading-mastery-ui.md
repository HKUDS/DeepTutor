# Reading and mastery UI: layout, accessibility and bundle pass

Status: implemented on `perf/reading-mastery-ui-audit`.
Scope: `/learning/reading/[workspaceId]/sessions/[sessionId]`,
`/learning/mastery/[pathId]/sessions/[sessionId]`,
`/learning/books/[bookId]`.

## Problem

The three learning surfaces looked inconsistent at non-desktop widths and
missed the project's layout/a11y budgets:

- the book reader kept a 220–232 px chapter rail inline at 390 px, leaving a
  94 px article column; the title collapsed to 0 px and the floating Chat
  button covered the footer's next-chapter action;
- CLS exceeded 0.1 on books desktop/mobile, reading mobile and mastery mobile;
- the shared modern `--muted-foreground` token failed 4.5:1 (4.21:1 on the
  sidebar), leaving Lighthouse accessibility at 91–92 on desktop;
- the mastery mode switch disappeared below 640 px, was clipped at 820 px,
  and the path outline had no entry point below 1280 px;
- reading's route budget was 1365 KB of 1370 KB, with the activity drawer's
  chunks in the initial HTML;
- the mobile header downloaded a 1200 px wordmark for an 18 px logo.

## Changes

| Area | Files | What changed |
| --- | --- | --- |
| Book reader | `app/(shell)/(workspace)/learning/books/BooksRoute.tsx`, `components/BookSidebar.tsx`, `components/PageReader.tsx` | Below `lg` the chapter rail is a modal drawer (closed by default) opened from a `Chapters` button; focus moves to the close button, Escape restores the trigger, and selecting a chapter closes it. The inline rail is desktop-only, with a 232 px placeholder during `opening`. The reader header stacks below `md`; the article measure is 68ch; the next/prev footer keeps clear of the 87 px Chat FAB; mobile footer chrome drops the keyboard hint and page-title duplicate. |
| First-paint stability | `BooksRoute.tsx`, `ReadingWorkspace` layout, `components/reading/PdfDocumentView.tsx`, `PdfPage.tsx` | The book crumb row and sidebar column reserve their size before detail arrives. Fit-text PDF measures page 1's ink box before painting the page list and seeds `PdfPage` with it, so the page does not grow from an A4 placeholder to the cropped height after paint. |
| Reading bundle | `components/reading/workspace/ReadingCompanion.tsx` | `SessionViewerPanel` is now `LazySessionViewerPanel`; the activity drawer chunks are no longer in reading's initial route HTML. |
| Contrast | `features/ui-layout/modern/modern.css` | `--muted-foreground` `#787774` → `#6b6965` (5.15:1 on `#f8f8f7`, 5.48:1 on white). |
| Accessibility | `shared/ui/Tooltip.tsx`, `ReadingWorkspace.tsx`, `MasteryStudy.tsx`, `BooksRoute.tsx`, `PdfDocumentView.tsx`, `PdfZoomControls.tsx`, `SidebarShell.tsx`, `ClassicSidebarShell.tsx` | Removed the nested `<main>` landmarks; added a page `h1` where the page bar owns the visible title; made the PDF scrollport a focusable named region; made the zoom trigger's accessible name include its visible value; removed the invalid `role="tooltip"` from Tooltip's invisible description; gave both sidebars a landmark name. |
| Mastery navigation | `MasteryStudy.tsx`, `ModeSwitch.tsx` | The mode switch is present at every width (dots below `lg`, labels above), the breadcrumb waypoint is hidden below `lg`, progress moves out of the 390 px header, and `Show outline` opens `StudyOutline` as a modal sheet below `xl` with Escape/focus restore. |
| Brand image | `components/layout/AppShell.tsx`, `components/sidebar/SidebarShell.tsx`, `features/ui-layout/classic/ClassicSidebarShell.tsx` | Added `sizes="120px"` to the wordmark; the mobile browser now requests the 128w variant (2.3 KB) instead of 1200w (66.3 KB). |

The shared modern contrast token is also modified by the knowledge/settings
PR (`#6b6965`). This branch and that one will need a trivial rebase; the final
value is identical.

## Measurement protocol

- Production build: `cd web && NEXT_TELEMETRY_DISABLED=1 npm run build`.
- Server: `DEEPTUTOR_API_BASE_URL=http://127.0.0.1:8100 ./node_modules/.bin/next start --hostname 127.0.0.1 --port 3102`.
- Browser: Playwright Chromium 143.0.7499.4, headless, viewport 1440×900 and
  390×844, DPR 1, `en-US`.
- Each run: new context, service workers blocked, CDP `Network.clearBrowserCache`,
  `goto(..., waitUntil: "load")`, 4 s settle, then 4 s idle for polling/SSE.
- Network: CDP `Network.*`; encoded bytes from `loadingFinished`, decoded bytes
  from `dataReceived`.
- LCP/CLS/long tasks: buffered `PerformanceObserver`; CLS sums every non-input
  layout shift (stricter than session-window CLS).
- 3 independent runs per page/viewport; median reported.
- CPU/heap: separate run; `HeapProfiler.collectGarbage` before
  `Runtime.getHeapUsage`.
- Lighthouse 13.6.0: desktop preset and mobile 390×844, one run per page,
  accessibility/best-practices/SEO only.
- Axe-core 4.11.1 on the same fixture pages.
- INP is a lab proxy: one real click after 1.5 s, maximum Event Timing duration.
  It is not field INP. No FPS is reported.

Fixtures are synthetic and deterministic: a 6-page A4 PDF for reading, a
12-point/3-module mastery topic and a 3-page book with text blocks. The real
backend at `127.0.0.1:8001` was not reachable; auth is disabled in the mock.
No user data is used.

## Baseline (before, commit 76dc7e2e2)

| Page / viewport | LCP | CLS | Requests | Transferred | JS (gzip) | Lighthouse a11y |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reading desktop | 972 ms | 0.038 | 125 | 1101 KB | 926 KB | 92 |
| Mastery desktop | 968 ms | 0.091 | 115 | 1107 KB | 968 KB | 92 |
| Books desktop | 500 ms | 0.123 | 84 | 726 KB | 596 KB | 91 |
| Reading mobile | 832 ms¹ | 0.212 | 108 | 1169 KB | 927 KB | 96 |
| Mastery mobile | 1204 ms | 0.385 | 122 | 1216 KB | 1005 KB | 97 |
| Books mobile | 632 ms | 0.261 | 97 | 927 KB | 725 KB | 96 |

¹ Reading mobile's LCP element is the transient `Opening document…` loader,
not the PDF. The PDF content is present around 1.1 s. Reading desktop LCP is
the companion paragraph, not the page.

Baseline `npm run perf:check`: reading 1365 KB / 1370 KB, mastery 910 KB /
1090 KB, root shell 344 KB / 390 KB.

## After (same protocol, same fixtures)

| Page / viewport | LCP | CLS | Requests | Transferred | JS (gzip) | Lighthouse a11y |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reading desktop | 956 ms | **0.012** | 127 | 1106 KB | 930 KB | 100 |
| Mastery desktop | 992 ms | 0.091 | 116 | 1112 KB | 972 KB | 97 |
| Books desktop | 504 ms | **0.020** | 84 | 727 KB | 597 KB | 96 |
| Reading mobile | 872 ms¹ | **0.001** | 106 | **1067 KB** | **889 KB** | 100 |
| Mastery mobile | **1040 ms** | 0.385 | 123 | **1159 KB** | 1010 KB | 100 |
| Books mobile | 668 ms | **0.053** | 97 | **863 KB** | 726 KB | 96 |

Reading route budget after: **1230 KB / 1370 KB** (was 1365), a 135 KB raw
reduction and 140 KB of headroom. The wordmark fix removes ~64 KB from every
mobile page (68 KB of images → ~5 KB).

Best-practices and SEO remain 100, except best-practices 96 on reading
and mastery mobile because the browser requests `/favicon.ico` and gets a
404; that is pre-existing metadata plumbing, not this change. All six runs
are at or above the project's accessibility target of 95.

## What improved, and what did not

- **CLS**: books desktop 0.123 → 0.020, books mobile 0.261 → 0.053, reading
  mobile 0.212 → 0.001, reading desktop 0.038 → 0.012. Mastery mobile remains
  **0.385** and desktop 0.091.
- **LCP** remains 0.50–1.04 s in absolute terms (all far under 2.5 s). The
  mobile mastery page is 164 ms faster; the other moves are within run-to-run
  variance.
- **Requests/bytes**: mobile pages drop ~60–100 KB because the wordmark no
  longer requests 1200w. Reading desktop gains two requests from the lazy
  activity panel's idle warm; its **initial route** is 135 KB smaller.
- **Accessibility**: desktop 100/97/96 and mobile 100/100/96. The remaining
  contrast nodes are opacity-based chrome labels (composer tray value, book
  action hint) that were previously drowned out by the token failures; axe has
  no critical findings, and the `aria-required-children`/landmark failures are
  gone.

### Dropped attempt: mastery transcript CLS

The mastery mobile CLS comes from the shared rich-Markdown body: the
transcript's text appears first, then the code/Markdown body finishes mounting
and moves the messages. Preloading `RichMarkdownRenderer` (and its code block)
did not remove the shift; forcing the shared renderer synchronous would add
~150 KB to every chat/mastery/reading route and risk the other surfaces. That
change was reverted. The residual is recorded here rather than hidden. Reading
and books CLS were fixed with surface-owned layout changes.

## Verification

```bash
cd web
npm run typecheck
npm run test:node
npm run lint
NEXT_TELEMETRY_DISABLED=1 npm run build
npm run perf:check
```

Focused browser checks (production server on 3102, mock API on 8100):

```bash
WEB_BASE_URL=http://127.0.0.1:3102 npx playwright test --project=ui-audit --workers=1 \
  tests/e2e/learning-layout.audit.ts \
  tests/e2e/reading-pdf-zoom.audit.ts \
  tests/e2e/book-reader-sequential.audit.ts
```

`learning-layout.audit.ts` covers 390/820/1440, drawer/sheet focus and Escape,
the mobile header overlap, the FAB/footer separation, reduced motion, and the
one-`main`/`h1` contract. `architecture-contracts.test.ts` pins the lazy
activity-panel import.

Reproduction for the metrics is the same protocol as the first pass:

```bash
# mock backend (outside the repo)
node /tmp/opencode/dt-reading-perf/mock-api.mjs

# production server
cd web
DEEPTUTOR_API_BASE_URL=http://127.0.0.1:8100 \
  ./node_modules/.bin/next start --hostname 127.0.0.1 --port 3102

# 3-run medians, CPU, axe, Lighthouse
cd /tmp/opencode/dt-reading-perf
node baseline.mjs perf
node baseline.mjs cpu
node axe.mjs
```

The mock server and scripts are measurement tools, not shipped code.

## Risks / rollback

- The book drawer is the largest behavior change. Rollback: restore the inline
  `BookSidebar` render in `BooksRoute` and the `PageReader` measure/header
  changes; the drawer is isolated to one component and one render branch.
- The PDF pre-measure adds one page-1 ink measurement before the list paints.
  If a browser never resolves it, `measurePageInkBox` has its existing 1 s
  timeout and the page falls back to the uncropped layout. Rollback: remove
  `initialInkBox` and the `awaitingPageBox` gate.
- The lazy activity panel defers its chunk until idle/first open. Rollback:
  one import back to `SessionViewerPanel`.
- The contrast token is shared with the knowledge/settings work; rebase and
  keep the identical value.
- A11y label changes may affect tests that query exact names; the updated
  `pdf-zoom-controls` and reading-learning-mode tests cover the local cases.

## Limits

- Mock backend, synthetic fixtures, auth disabled; API latency and real
  payload size are not represented.
- Fixtures force English; the default French locale chunk is not counted.
- Lighthouse is one run per page, not a median.
- INP is a lab click proxy, not field p98.
- Reading mobile LCP is a loader; the PDF content is ~1.1 s.
- Mastery mobile CLS is still 0.385, as described above.

## Screenshots

Captured from the production build with the same fixture and viewport.

| Surface | Before | After |
| --- | --- | --- |
| Books, 390 px | ![Books before, 390](assets/reading-mastery/before-books-mobile.png) | ![Books after, 390](assets/reading-mastery/after-books-mobile.png) |
| Books, 1440 px | ![Books before, 1440](assets/reading-mastery/before-books-desktop.png) | ![Books after, 1440](assets/reading-mastery/after-books-desktop.png) |
| Mastery, 390 px | ![Mastery before, 390](assets/reading-mastery/before-mastery-mobile.png) | ![Mastery after, 390](assets/reading-mastery/after-mastery-mobile.png) |
| Reading, 390 px | ![Reading before, 390](assets/reading-mastery/before-reading-mobile.png) | ![Reading after, 390](assets/reading-mastery/after-reading-mobile.png) |
