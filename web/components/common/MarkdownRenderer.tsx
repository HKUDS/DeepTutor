"use client";

import { createElement, useEffect, useState } from "react";
import { hasMarkdownMath } from "@/lib/latex";
import SimpleMarkdownRenderer from "./SimpleMarkdownRenderer";
import {
  getRichMarkdownRenderer,
  preloadRichMarkdownRenderer,
  resetRichMarkdownRendererAfterFailure,
} from "./rich-markdown-loader";
import type { MarkdownRendererProps } from "./markdown-renderer-types";

export type { MarkdownRendererProps } from "./markdown-renderer-types";

function detectCodeContent(content: string): boolean {
  // Match any opening triple-backtick, even before the language identifier
  // arrives. Otherwise streaming flips Simple→Rich the moment the language
  // tag lands a few tokens after the fence.
  return /```/.test(content);
}

function detectMermaidContent(content: string): boolean {
  // editor.md style ```flow / ```seq / ```sequence fences are converted to
  // mermaid by processMarkdownContent, so they need to enable the mermaid path
  // as well. Otherwise the converted blocks fall through to the code renderer.
  // Sheet music fences (```musicxml, ```chords) are drawn on the same path.
  return /```(?:mermaid|flow|seq|sequence|musicxml|chords)\b/i.test(content);
}

function detectHtmlContent(content: string): boolean {
  return /<\/?[A-Za-z][\w:-]*(\s|>)/.test(content);
}

export default function MarkdownRenderer({
  content,
  learningTextSize,
  className = "",
  variant = "default",
  enableMath,
  enableCode,
  enableMermaid,
  enableImages,
  allowHtml,
  trackSourceLines,
}: MarkdownRendererProps) {
  const [, setRichReady] = useState(Boolean(getRichMarkdownRenderer()));
  const resolvedEnableMath = enableMath ?? hasMarkdownMath(content);
  const resolvedEnableCode = enableCode ?? detectCodeContent(content);
  const resolvedEnableMermaid = enableMermaid ?? detectMermaidContent(content);
  const resolvedAllowHtml = allowHtml ?? detectHtmlContent(content);
  // Detection above is intentionally monotonic — once any of the rich
  // triggers fire, more tokens never un-fire them. Combined with the
  // append-only nature of streaming content this gives us a stable
  // Simple→Rich one-way transition (the Rich subtree mounts once and
  // stays). No additional lock state is needed.
  //
  // `trace` is not excluded. It used to be, which pinned every trace bubble to
  // the Simple renderer and left `RichMarkdownRenderer`'s whole `trace` branch
  // unreachable — so a tutoring round that reasoned in formulas printed raw
  // `$y'' + 2y' + 5y = 0$` at the reader. The trigger is the content, not the
  // surface: a trace bubble with no math still takes the cheap path.
  const shouldUseRich =
    trackSourceLines ||
    resolvedEnableMath ||
    resolvedEnableCode ||
    resolvedEnableMermaid ||
    resolvedAllowHtml;

  useEffect(() => {
    if (!shouldUseRich || getRichMarkdownRenderer()) return;
    let alive = true;
    void preloadRichMarkdownRenderer()
      .then(() => {
        if (alive) setRichReady(true);
      })
      .catch(() => {
        // Keep the shell honest rather than throwing inside markdown; the
        // chunk is retried on a later mount.
        resetRichMarkdownRendererAfterFailure();
      });
    return () => {
      alive = false;
    };
  }, [shouldUseRich]);

  if (!shouldUseRich) {
    return (
      <SimpleMarkdownRenderer
        content={content}
        learningTextSize={learningTextSize}
        className={className}
        variant={variant}
      />
    );
  }

  const rich = getRichMarkdownRenderer();
  if (!rich) {
    // Render the cheap path while the rich chunk loads (or if it fails).
    // Chat preloads it before mounting the transcript, so this is only a
    // fallback for surfaces that discover rich content later.
    return (
      <SimpleMarkdownRenderer
        content={content}
        learningTextSize={learningTextSize}
        className={className}
        variant={variant}
      />
    );
  }

  return createElement(rich, {
    content,
    learningTextSize,
    className,
    variant,
    enableMath: resolvedEnableMath,
    enableCode: resolvedEnableCode,
    enableMermaid: resolvedEnableMermaid,
    enableImages,
    allowHtml: resolvedAllowHtml,
    trackSourceLines,
  });
}
