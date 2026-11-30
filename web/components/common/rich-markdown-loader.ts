import type { ComponentType } from "react";

import type { MarkdownRendererProps } from "./markdown-renderer-types";

type RichRenderer = ComponentType<MarkdownRendererProps>;

let richRenderer: RichRenderer | null = null;
let richRendererPromise: Promise<void> | null = null;

/**
 * Load the rich markdown renderer ahead of the transcript.
 *
 * Kept in a dependency-free module so the empty `/chat` route can start the
 * chunk without pulling `MarkdownRenderer` (and `react-markdown`) into its
 * initial graph. `ChatWorkspace` waits for this before mounting the message
 * list, so the first assistant bubble paints with its body instead of an
 * empty row that grows a frame later.
 */
export function preloadRichMarkdownRenderer(): Promise<void> {
  if (richRenderer) return Promise.resolve();
  richRendererPromise ??= import("./RichMarkdownRenderer").then((module) => {
    richRenderer = module.default;
  });
  return richRendererPromise;
}

export function getRichMarkdownRenderer(): RichRenderer | null {
  return richRenderer;
}

export function resetRichMarkdownRendererAfterFailure(): void {
  richRendererPromise = null;
}
