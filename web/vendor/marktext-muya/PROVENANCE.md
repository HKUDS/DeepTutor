# Provenance — `marktext-muya`

- Upstream project: [marktext/muya](https://github.com/marktext/muya) (`packages/core/src/**`, `LICENSE`)
- Source commit: `d0be21ce61c6e17fbccaa095e166ad6d09f4008b`
- License: MIT (see [LICENSE](./LICENSE))
- Copyright: Copyright (c) 2018-present Luo Ran

DeepTutor vendors `@marktext/muya` (`packages/core/src`) directly into `web/vendor/marktext-muya/` instead of consuming `@muyajs/core` from npm so we can fix upstream browser/CSS/lifecycle issues and integrate a native atomic custom block without prototype monkey-patching.

## Local Changes

- `src/block/base/content.ts` (`autoPair`): Fix modern Chromium trailing-`\n` code-block cursor placement so `start.offset` / `end.offset` never overshoot `text.length`, and normalize cleanly when Chromium inserts before `.mu-line-end`'s `\n`.
- `src/selection/index.ts` (`_select`, `_setFocus`): Clamp DOM offsets to `[0, textLength]` (for text nodes) or `[0, childNodes.length]` (for element nodes) to prevent `IndexSizeError`.
- `src/assets/styles/index.css`: Remove global `html, body` typography overrides and `:root` leakage; scope variables and selection rules cleanly to `.mu-editor`, `.mu-float-wrapper`, and `.mu-front-button-wrapper`.
- `src/assets/styles/blockSyntax.css` & `src/ui/codeBlockLanguageSelector/index.css`: Enforce `pre.mu-code-block > code.mu-code` block layout, `.mu-codeblock-content` right padding, `210px` language picker width with ellipsis on `.language`, and `.mu-deeptutor-block` container spacing.
- `src/block/extra/deeptutor/index.ts` (registered in `src/block/index.ts`, `src/block/scrollPage/index.ts`, `src/state/types.ts`, `src/state/markdownToState.ts`, `src/state/stateToMarkdown.ts`, with traversal/backspace guards in `src/block/base/parent.ts`, `src/block/base/treeNode.ts`, `src/block/content/paragraphContent/index.ts`): Add native atomic `deeptutor-block` parsing/serializing fenced ```` ```deeptutor-block ```` JSON blocks into `<figure class="mu-deeptutor-block" contenteditable="false" data-note-block-id="..." data-dt-portal-id="..."></figure>` and emitting `deeptutor-blocks-change` with live `{ portalId, blockId, payload, rawText, domNode }[]` slots.
- `src/muya.ts`, `src/ui/baseFloat/index.ts`, `src/ui/paragraphFrontButton/index.ts`, `src/ui/imageResizeBar/index.ts`: Destroy all `_uiPlugins` cleanly in `Muya.destroy()` so no `.mu-float-wrapper`, `.mu-front-button-wrapper`, or `.mu-transformer` leaks on `document.body`; deduplicate `Muya.use()` and support per-instance `plugins` option; guard `window` for SSR.
- `src/utils/asset.ts`, `src/assets/styles/exportStyle.ts`, `src/state/markdownToHtml.ts`, `src/utils/prism/index.ts`, `src/utils/prism/loadLanguage.ts`, `src/utils/dompurify.ts`, `src/types/index.d.ts`: Next.js Webpack/Turbopack & SSR compatibility (`StaticImageData` asset URL resolution, inline export CSS string without `?inline`, package-specifier Prism component loading, SSR guards).
- `index.ts` & `styles.css`: Clean barrel and CSS entry point for `@marktext/muya`.
