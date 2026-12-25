"use client";

import React, { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useTranslation } from "react-i18next";
import "katex/dist/katex.min.css";
import {
  convertFlowFenceToMermaid,
  convertSequenceFenceToMermaid,
  processMarkdownContent,
} from "@/lib/latex";
import { findCitationAnchor } from "@/lib/markdown-anchors";
import {
  citationAnchorIdFor,
  escapeUnknownHtmlTagsForDisplay,
  markdownUrlTransform,
  normalizeMarkdownForDisplay,
  safeDecodeURIComponent,
} from "@/lib/markdown-display";
import {
  InlineFileCard,
  ChatFileReference,
  InlineWorkspaceImage,
  makeFileLinkRemarkPlugin,
  parseAttachmentHref,
  useInlineFileCardContext,
} from "@/components/common/InlineFileCard";
import MarkdownImage from "@/components/common/MarkdownImage";
import {
  getMarkdownMathPlugins,
  preloadMarkdownMath,
  resetMarkdownMathAfterFailure,
} from "@/components/common/markdown-math-loader";
import type { MarkdownRendererProps } from "./markdown-renderer-types";
import { rehypeDirAuto } from "@/lib/rehype-dir-auto";
import { rehypeMathVerify } from "@/lib/rehype-math-verify";
import {
  MathVerifyFormulaWrapper,
  MathVerifyProvider,
  useMathVerifyContext,
} from "@/components/common/MathVerifyBadge";
import {
  extractMarkdownText as extractText,
  hasRenderableDetailsBody,
  hasRenderableMarkdownChildren as hasRenderableChildren,
  markdownHeadingId as headingId,
  stripLeadingMarkdownHashes as stripLeadingHashes,
} from "./markdown-renderer-core";

function MermaidLoading() {
  const { t } = useTranslation();
  return (
    <div className="my-4 rounded-xl border border-[var(--border)] bg-[var(--muted)]/50 px-4 py-3 text-sm text-[var(--muted-foreground)]">
      {t("Rendering diagram...")}
    </div>
  );
}

const LazyMermaid = dynamic(() => import("@/components/Mermaid"), {
  ssr: false,
  loading: () => <MermaidLoading />,
});

const LazyCodeBlock = React.lazy(() => import("./RichCodeBlock"));

/**
 * The highlighter chunk arrives a frame or two after the prose. Match its
 * box (padding, font, line height) with plain code text while it loads so the
 * transcript does not grow when tokens arrive. Unknown languages keep this
 * same fallback permanently (the highlighter catches them internally).
 */
function CodeBlockFallback({
  raw,
  lang,
  className,
}: {
  raw: string;
  lang: string;
  className?: string;
}) {
  const plain = !lang || ["text", "txt", "plain", "plaintext", "none"].includes(lang);
  return (
    <div
      className={`md-code-block overflow-hidden rounded-xl border border-[var(--border)] ${
        className || ""
      }`}
      style={{ backgroundColor: "#1f2937", color: "#e5e7eb" }}
    >
      {plain ? null : (
        <div
          className="border-b border-[var(--border)] px-3 py-2 text-[11px] font-medium uppercase tracking-wider"
          style={{ color: "#e5e7eb", opacity: 0.8 }}
        >
          {lang}
        </div>
      )}
      <pre
        style={{
          margin: 0,
          background: "#1f2937",
          color: "#e5e7eb",
          padding: "1rem",
          fontSize: "0.875rem",
          lineHeight: 1.7,
          overflowX: "auto",
          whiteSpace: "pre",
        }}
      >
        <code
          style={{
            fontFamily:
              'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace',
          }}
        >
          {raw}
        </code>
      </pre>
    </div>
  );
}

const GeogebraOpenCTA = dynamic(
  () => import("@/components/common/GeogebraOpenCTA"),
  {
    ssr: false,
    loading: () => null,
  },
);

type PluginBundle = {
  remarkMath?: unknown;
  rehypeKatex?: unknown;
  rehypeRaw?: unknown;
};

function sourceLineAttr(node: any): { "data-source-line"?: number } {
  const line = node?.position?.start?.line;
  if (typeof line === "number" && Number.isFinite(line)) {
    return { "data-source-line": line };
  }
  return {};
}

// Scrolls only the nearest scrollable ancestor instead of every scrollable
// ancestor up to the viewport. Using `Element.scrollIntoView` here walks the
// ancestor chain and can shift outer panes that happen to be scrollable
// (e.g. when the preview container sits inside a flex layout that briefly
// gains scroll height), which manifests as the whole page jumping after a
// citation click.
function scrollAnchorIntoView(target: HTMLElement): void {
  let container: HTMLElement | null = target.parentElement;
  while (container) {
    const style = window.getComputedStyle(container);
    const overflowY = style.overflowY;
    if (
      (overflowY === "auto" || overflowY === "scroll") &&
      container.scrollHeight > container.clientHeight
    ) {
      break;
    }
    container = container.parentElement;
  }
  if (!container) {
    target.scrollIntoView({ block: "start", behavior: "smooth" });
    return;
  }
  const containerRect = container.getBoundingClientRect();
  const targetRect = target.getBoundingClientRect();
  const top = targetRect.top - containerRect.top + container.scrollTop;
  container.scrollTo({ top, behavior: "smooth" });
}

function MvBlockTag({ children, ...props }: any) {
  const ctx = useMathVerifyContext();
  const mvKey = props["data-mv-key"];
  if (typeof mvKey === "string" && mvKey && ctx) {
    return (
      <MathVerifyFormulaWrapper
        mvKey={mvKey}
        occurrence={Number(props["data-mv-occurrence"] ?? 0)}
        displayMode
        isRelationalCandidate={props["data-mv-rel"] === "1"}
        contextValue={ctx}
      >
        {children}
      </MathVerifyFormulaWrapper>
    );
  }
  return <div>{children}</div>;
}

function MvInlineTag({ children, ...props }: any) {
  const ctx = useMathVerifyContext();
  const mvKey = props["data-mv-key"];
  if (typeof mvKey === "string" && mvKey && ctx) {
    return (
      <MathVerifyFormulaWrapper
        mvKey={mvKey}
        occurrence={Number(props["data-mv-occurrence"] ?? 0)}
        displayMode={false}
        isRelationalCandidate={props["data-mv-rel"] === "1"}
        contextValue={ctx}
      >
        {children}
      </MathVerifyFormulaWrapper>
    );
  }
  return <span>{children}</span>;
}

export default function RichMarkdownRenderer({
  content,
  learningTextSize,
  className = "",
  variant = "default",
  enableMath = false,
  enableCode = false,
  enableMermaid = false,
  enableImages = true,
  allowHtml = false,
  trackSourceLines = false,
  mathVerify,
}: MarkdownRendererProps) {
  const mathVerifyCtx = useMathVerifyContext();
  // When `trackSourceLines` is on the consumer wants `data-source-line`
  // attributes that map back to the *original* markdown lines (e.g. for
  // editor/preview scroll sync). `normalizeMarkdownForDisplay` strips empty
  // blocks, collapses runs of blank lines, etc, all of which shift line
  // numbers and break that contract. In that mode we only escape unknown
  // pseudo-HTML tags (preserving line count) so AST positions stay faithful.
  const normalizedContent = useMemo(
    () =>
      trackSourceLines
        ? escapeUnknownHtmlTagsForDisplay(content)
        : normalizeMarkdownForDisplay(content),
    [content, trackSourceLines],
  );
  const [plugins, setPlugins] = useState<PluginBundle>(
    () => getMarkdownMathPlugins() ?? {},
  );
  const isTrace = variant === "trace";
  const activeMathVerify = !isTrace ? (mathVerify ?? mathVerifyCtx) : null;
  const hasMathVerify = Boolean(activeMathVerify);
  const gap = isTrace ? "my-1" : variant === "compact" ? "my-2" : "my-4";
  const cellPad = isTrace
    ? "px-1.5 py-1"
    : variant === "compact"
      ? "px-2 py-1.5"
      : "px-3 py-2";
  const headingSpacing = variant === "compact" ? "mt-4 mb-2" : "mt-6 mb-3";
  const textColor = "text-[var(--foreground)]";

  useEffect(() => {
    let cancelled = false;

    async function loadPlugins() {
      const nextPlugins: PluginBundle = {};

      if (enableMath) {
        let math = getMarkdownMathPlugins();
        if (!math) {
          try {
            await preloadMarkdownMath();
            math = getMarkdownMathPlugins();
          } catch {
            resetMarkdownMathAfterFailure();
          }
        }
        if (math) {
          nextPlugins.remarkMath = math.remarkMath;
          nextPlugins.rehypeKatex = math.rehypeKatex;
        }
      }

      if (allowHtml) {
        const rehypeRawModule = await import("rehype-raw");
        nextPlugins.rehypeRaw = rehypeRawModule.default;
      }

      if (!cancelled) {
        setPlugins(nextPlugins);
      }
    }

    void loadPlugins();

    return () => {
      cancelled = true;
    };
  }, [allowHtml, enableMath]);

  const processedContent = useMemo(() => {
    // `processMarkdownContent` aggressively rewrites the source: it expands
    // `[TOC]`, converts `flow`/`seq` fences into multi-line mermaid blocks,
    // turns `\(...\)` / `\[...\]` into multi-line `$$...$$`, and collapses
    // runs of blank lines. Every one of those transformations changes line
    // numbers, which would invalidate the source line attributes we expose
    // for scroll sync. So when `trackSourceLines` is on we render the raw
    // markdown verbatim and rely on standard fences (` ```mermaid `, `$$`).
    if (trackSourceLines) return normalizedContent;
    return enableMath || enableMermaid
      ? processMarkdownContent(normalizedContent)
      : normalizedContent;
  }, [enableMath, enableMermaid, normalizedContent, trackSourceLines]);

  const traceComponents: Record<string, React.ComponentType<any>> = {
    p: ({ node, ...props }: any) => (
      <p className="mb-1.5 last:mb-0" {...props} />
    ),
    h1: ({ node, children }: any) => (
      <p className="mb-1.5 font-semibold">{children}</p>
    ),
    h2: ({ node, children }: any) => (
      <p className="mb-1.5 font-semibold">{children}</p>
    ),
    h3: ({ node, children }: any) => (
      <p className="mb-1.5 font-semibold">{children}</p>
    ),
    h4: ({ node, children }: any) => (
      <p className="mb-1.5 font-semibold">{children}</p>
    ),
    h5: ({ node, children }: any) => (
      <p className="mb-1.5 font-semibold">{children}</p>
    ),
    h6: ({ node, children }: any) => (
      <p className="mb-1.5 font-semibold">{children}</p>
    ),
    strong: ({ node, children }: any) => (
      <strong className="font-semibold text-[var(--foreground)]">
        {children}
      </strong>
    ),
    em: ({ node, children }: any) => <em className="italic">{children}</em>,
    a: ({ node, children }: any) => (
      <span className="underline underline-offset-2">{children}</span>
    ),
    blockquote: ({ node, children }: any) => (
      <div className="border-l border-current/20 pl-3 opacity-80">
        {children}
      </div>
    ),
    pre: ({ children }: any) => <div dir="ltr">{children}</div>,
    code: ({ node, children }: any) => (
      <code className="rounded bg-[var(--muted)] px-1 py-0.5 font-mono text-[0.95em] text-[var(--foreground)]/90">
        {String(children).replace(/\n$/, "")}
      </code>
    ),
    img: () => null,
    hr: () => <div className="my-1 h-px bg-current opacity-10" />,
    ul: ({ node, ...props }: any) => (
      <ul className="my-1 ml-4 list-disc" {...props} />
    ),
    ol: ({ node, ...props }: any) => (
      <ol className="my-1 ml-4 list-decimal" {...props} />
    ),
    li: ({ node, ...props }: any) => <li className="my-0.5 pl-0" {...props} />,
    table: ({ node, children, ...props }: any) =>
      hasRenderableChildren(children) ? (
        <div className="my-1 overflow-x-auto rounded border border-[var(--border)]/50">
          <table className="min-w-full text-[inherit]" {...props}>
            {children}
          </table>
        </div>
      ) : null,
    thead: ({ node, ...props }: any) => (
      <thead className="bg-[var(--muted)]/50" {...props} />
    ),
    th: ({ node, ...props }: any) => (
      <th
        className="border-b border-[var(--border)]/50 px-1.5 py-0.5 text-left font-medium"
        {...props}
      />
    ),
    tbody: ({ node, ...props }: any) => <tbody {...props} />,
    td: ({ node, ...props }: any) => (
      <td
        className="border-b border-[var(--border)]/30 px-1.5 py-0.5"
        {...props}
      />
    ),
    tr: ({ node, ...props }: any) => <tr {...props} />,
    input: ({ node, type, ...props }: any) =>
      type === "checkbox" ? (
        <input
          type="checkbox"
          readOnly
          className="mr-1 align-middle"
          {...props}
        />
      ) : null,
    progress: () => null,
    meter: () => null,
    button: () => null,
    select: () => null,
    option: () => null,
    textarea: () => null,
    details: ({ node, children }: any) =>
      hasRenderableDetailsBody(children) ? <div>{children}</div> : null,
    summary: ({ node, children }: any) =>
      hasRenderableChildren(children) ? <span>{children}</span> : null,
  };

  const lineAttr = (node: any) =>
    trackSourceLines ? sourceLineAttr(node) : {};

  const headingComponents = {
    h1: ({ node, children, className: headingClassName, ...props }: any) => {
      const clean = stripLeadingHashes(children);
      return (
        <h1
          id={headingId(clean)}
          className={`scroll-mt-20 font-sans text-2xl font-bold tracking-tight ${textColor} ${
            variant === "compact" ? "mt-5 mb-2" : "mt-8 mb-4"
          } ${headingClassName || ""}`}
          {...lineAttr(node)}
          {...props}
        >
          {clean}
        </h1>
      );
    },
    h2: ({ node, children, className: headingClassName, ...props }: any) => {
      const clean = stripLeadingHashes(children);
      return (
        <h2
          id={headingId(clean)}
          className={`scroll-mt-20 font-sans text-xl font-semibold tracking-tight ${textColor} ${
            variant === "compact" ? "mt-4 mb-2" : "mt-7 mb-3"
          } ${headingClassName || ""}`}
          {...lineAttr(node)}
          {...props}
        >
          {clean}
        </h2>
      );
    },
    h3: ({ node, children, className: headingClassName, ...props }: any) => {
      const clean = stripLeadingHashes(children);
      return (
        <h3
          id={headingId(clean)}
          className={`scroll-mt-20 font-sans text-lg font-semibold tracking-tight ${textColor} ${
            variant === "compact" ? "mt-4 mb-1.5" : "mt-6 mb-2.5"
          } ${headingClassName || ""}`}
          {...lineAttr(node)}
          {...props}
        >
          {clean}
        </h3>
      );
    },
    h4: ({ node, children, className: headingClassName, ...props }: any) => {
      const clean = stripLeadingHashes(children);
      return (
        <h4
          id={headingId(clean)}
          className={`scroll-mt-20 font-sans text-base font-semibold ${textColor} ${
            variant === "compact" ? "mt-3 mb-1.5" : "mt-5 mb-2"
          } ${headingClassName || ""}`}
          {...lineAttr(node)}
          {...props}
        >
          {clean}
        </h4>
      );
    },
    h5: ({ node, children, className: headingClassName, ...props }: any) => {
      const clean = stripLeadingHashes(children);
      return (
        <h5
          id={headingId(clean)}
          className={`scroll-mt-20 font-sans text-sm font-semibold ${textColor} ${
            variant === "compact" ? "mt-3 mb-1.5" : "mt-4 mb-2"
          } ${headingClassName || ""}`}
          {...lineAttr(node)}
          {...props}
        >
          {clean}
        </h5>
      );
    },
    h6: ({ node, children, className: headingClassName, ...props }: any) => {
      const clean = stripLeadingHashes(children);
      return (
        <h6
          id={headingId(clean)}
          className={`scroll-mt-20 font-sans text-sm font-semibold uppercase tracking-wide text-[var(--muted-foreground)] ${
            variant === "compact" ? "mt-3 mb-1.5" : "mt-4 mb-2"
          } ${headingClassName || ""}`}
          {...lineAttr(node)}
          {...props}
        >
          {clean}
        </h6>
      );
    },
  };

  const normalComponents: Record<string, React.ComponentType<any>> = {
    ...headingComponents,
    p: ({ node, ...props }: any) => <p {...lineAttr(node)} {...props} />,
    ul: ({ node, ...props }: any) => <ul {...lineAttr(node)} {...props} />,
    ol: ({ node, ...props }: any) => <ol {...lineAttr(node)} {...props} />,
    table: ({ node, children, ...props }: any) =>
      hasRenderableChildren(children) ? (
        <div
          className={`overflow-x-auto rounded-lg border border-[var(--border)] shadow-sm ${gap}`}
          {...lineAttr(node)}
        >
          <table
            className="min-w-full divide-y divide-[var(--border)] text-sm"
            {...props}
          >
            {children}
          </table>
        </div>
      ) : null,
    thead: ({ node, ...props }: any) => (
      <thead className="bg-[var(--muted)]" {...props} />
    ),
    th: ({ node, ...props }: any) => (
      <th
        className={`border-b border-[var(--border)] text-start font-semibold text-[var(--foreground)] ${cellPad}`}
        {...props}
      />
    ),
    tbody: ({ node, ...props }: any) => (
      <tbody
        className="divide-y divide-[var(--border)] bg-[var(--card)]"
        {...props}
      />
    ),
    td: ({ node, ...props }: any) => (
      <td
        className={`border-b border-[var(--border)] text-[var(--muted-foreground)] ${cellPad}`}
        {...props}
      />
    ),
    tr: ({ node, ...props }: any) => (
      <tr className="transition-colors hover:bg-[var(--muted)]/60" {...props} />
    ),
    pre: ({ children }: any) => <div dir="ltr">{children}</div>,
    code: ({ node, className: blockClassName, children, ...props }: any) => {
      const raw = String(children).replace(/\n$/, "");
      const langMatch = /language-([A-Za-z0-9_+#.-]+)/.exec(
        blockClassName || "",
      );
      const lang = langMatch?.[1]?.toLowerCase() || "";
      const isMultiline = raw.includes("\n");
      const lineProps = isMultiline ? lineAttr(node) : {};

      if (lang === "mermaid" && enableMermaid) {
        return (
          <div className="learning-text-excluded" {...lineProps}>
            <LazyMermaid chart={raw} className={gap} />
          </div>
        );
      }

      // editor.md style fences. With `trackSourceLines` the preprocess
      // pipeline is bypassed (it would shift line numbers), so the raw
      // fence reaches us here and we convert at render time instead.
      if (
        (lang === "flow" || lang === "seq" || lang === "sequence") &&
        enableMermaid
      ) {
        const converted =
          lang === "flow"
            ? convertFlowFenceToMermaid(raw)
            : convertSequenceFenceToMermaid(raw);
        if (converted) {
          return (
            <div className="learning-text-excluded" {...lineProps}>
              <LazyMermaid chart={converted} className={gap} />
            </div>
          );
        }
      }

      if (lang === "ggbscript" && enableCode) {
        // Backend emits ```ggbscript[page_id;title]. We don't render the
        // applet inline anymore — the chat answer stays text-only and we
        // surface a CTA card. Clicking it opens (or focuses) a GeoGebra
        // tab inside the right-hand SessionViewerPanel where the user can
        // interact with the figure without the chat scroll fighting it.
        const metaMatch = /language-ggbscript\[([^;\]]*)(?:;([^\]]*))?\]/.exec(
          blockClassName || "",
        );
        const ggbPayloadId = metaMatch?.[1]?.trim() || undefined;
        const ggbTitle = metaMatch?.[2]?.trim() || undefined;
        return (
          <div className="learning-text-excluded" {...lineProps}>
            <GeogebraOpenCTA
              script={raw}
              payloadId={ggbPayloadId}
              title={ggbTitle}
              className={gap}
            />
          </div>
        );
      }

      // Route every multi-line block through the rich code block so the
      // indented (no-language) variant still gets a polished, consistent
      // theme instead of the washed-out fallback panel.
      if (isMultiline && enableCode) {
        return (
          <div className="learning-text-excluded" {...lineProps}>
            <React.Suspense
              fallback={<CodeBlockFallback raw={raw} lang={lang || "text"} className={gap} />}
            >
              <LazyCodeBlock raw={raw} lang={lang || "text"} className={gap} />
            </React.Suspense>
          </div>
        );
      }

      if (lang && enableCode) {
        return (
          <React.Suspense fallback={<CodeBlockFallback raw={raw} lang={lang} className={gap} />}>
            <LazyCodeBlock raw={raw} lang={lang} className={gap} />
          </React.Suspense>
        );
      }

      if (isMultiline) {
        // Code-block appearance settings apply only when rich code rendering is enabled.
        // This static fallback keeps disabled-code surfaces readable without
        // silently applying syntax theme, line-number, or wrapping preferences.
        return (
          <div
            className={`md-code-block ${gap} overflow-hidden rounded-xl border border-[var(--border)] bg-[#1f2937]`}
            {...lineProps}
          >
            <pre className="overflow-x-auto p-4 text-sm leading-relaxed text-[#e5e7eb]">
              <code className="md-code-block__code" {...props}>
                {raw}
              </code>
            </pre>
          </div>
        );
      }

      return (
        <code
          dir="ltr"
          className="md-inline-code rounded bg-[var(--muted)] px-1.5 py-0.5 font-mono text-[0.875em] text-[var(--foreground)]"
          {...props}
        >
          {children}
        </code>
      );
    },
    a: ({ node, href, children, title, ...props }: any) => {
      const attachmentName = parseAttachmentHref(href);
      if (attachmentName) {
        return <InlineFileCard name={attachmentName} fallback={children} />;
      }
      const isCitation = title === "citation";
      const isHashLink = href?.startsWith("#");
      const external =
        href?.startsWith("http://") || href?.startsWith("https://");

      if (isCitation) {
        const label = extractText(children);
        const ids = label.split(/\s*,\s*/);
        const scrollToRef = (event: React.MouseEvent, id?: string) => {
          event.preventDefault();
          const target = findCitationAnchor(href, id);
          if (target) scrollAnchorIntoView(target);
        };
        return (
          <span
            className="citation-group mx-0.5 text-[0.78em] leading-snug text-[var(--muted-foreground)]"
            {...props}
          >
            [
            {ids.map((id, idx) => {
              const prefixMatch = id.match(/^(web|rag|code|src)-/);
              const prefix = prefixMatch?.[1] ?? "";
              const num =
                prefix && prefixMatch ? id.slice(prefixMatch[0].length) : id;
              const citationAnchor = citationAnchorIdFor(id);
              return (
                <React.Fragment key={`${id}-${idx}`}>
                  {idx > 0 && ", "}
                  <a
                    href={citationAnchor ? `#${citationAnchor}` : href}
                    onClick={(event) => scrollToRef(event, id)}
                    className="cursor-pointer text-[var(--primary)] no-underline transition-colors hover:text-[var(--primary)]/70 hover:underline"
                  >
                    {prefix ? (
                      <>
                        <span className="text-[0.85em] font-semibold uppercase tracking-wide">
                          {prefix}
                        </span>
                        {num}
                      </>
                    ) : (
                      num
                    )}
                  </a>
                </React.Fragment>
              );
            })}
            ]
          </span>
        );
      }

      const link = (
        <a
          href={href}
          {...(external
            ? { target: "_blank", rel: "noopener noreferrer" }
            : {})}
          onClick={(event) => {
            if (!isHashLink || !href) return;

            event.preventDefault();
            const targetId = safeDecodeURIComponent(href.slice(1));
            const target = document.getElementById(targetId);
            if (target) scrollAnchorIntoView(target);
          }}
          className="text-[var(--primary)] underline decoration-[var(--primary)]/40 underline-offset-2 transition-colors hover:decoration-[var(--primary)]"
          {...props}
        >
          {children}
        </a>
      );
      return <ChatFileReference href={href} label={children} fallback={link} />;
    },
    img: ({ node, src, alt, ...props }: any) => {
      if (!enableImages) return null;
      const attachmentName = parseAttachmentHref(src);
      const className = `${gap} inline-block max-w-full rounded-lg border border-[var(--border)]`;
      if (attachmentName) {
        return (
          <InlineWorkspaceImage
            name={attachmentName}
            alt={alt || ""}
            className={className}
          />
        );
      }
      return (
        <MarkdownImage
          src={src}
          alt={alt || ""}
          className={className}
          {...lineAttr(node)}
          {...props}
        />
      );
    },
    blockquote: ({ node, ...props }: any) => (
      <blockquote
        className={`${gap} border-s-[3px] border-[var(--muted-foreground)] ps-4 italic text-[var(--muted-foreground)] [&>p]:mb-1`}
        {...lineAttr(node)}
        {...props}
      />
    ),
    hr: ({ node, ...props }: any) => (
      <hr
        className={`${gap} h-px border-none bg-[var(--border)]`}
        {...lineAttr(node)}
        {...props}
      />
    ),
    input: ({ node, type, checked, ...props }: any) =>
      type === "checkbox" ? (
        <input
          type="checkbox"
          checked={checked ?? false}
          readOnly
          className="mr-2 h-4 w-4 rounded border-[var(--border)] align-middle accent-[var(--primary)]"
          {...props}
        />
      ) : null,
    progress: () => null,
    meter: () => null,
    button: () => null,
    select: () => null,
    option: () => null,
    textarea: () => null,
    details: ({ node, children, ...props }: any) =>
      hasRenderableDetailsBody(children) ? (
        <details
          className={`${gap} rounded-lg border border-[var(--border)] bg-[var(--card)] px-4 py-2`}
          {...props}
        >
          {children}
        </details>
      ) : null,
    summary: ({ node, children, ...props }: any) =>
      hasRenderableChildren(children) ? (
        <summary
          className="cursor-pointer select-none font-medium text-[var(--foreground)]"
          {...props}
        >
          {children}
        </summary>
      ) : null,
    "mv-block": MvBlockTag,
    "mv-inline": MvInlineTag,
  };

  const components = useMemo(
    () => (isTrace ? traceComponents : normalComponents),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- components only change with variant/feature flags
    [
      isTrace,
      variant,
      enableMermaid,
      enableCode,
      enableImages,
      trackSourceLines,
    ],
  );

  const rootClasses = isTrace
    ? "md-renderer max-w-none font-sans text-[11px] leading-[1.55] text-[var(--muted-foreground)]"
    : variant === "prose"
      ? "md-renderer prose max-w-none font-serif"
      : "md-renderer prose prose-sm max-w-none font-serif";

  // Linkify exact generated-filename mentions in the assistant's prose into
  // clickable file links (no-op outside a chat message — fileCtx is null).
  const fileCtx = useInlineFileCardContext();
  const fileLinkPlugin = useMemo(
    () =>
      makeFileLinkRemarkPlugin(
        fileCtx?.files ?? [],
        fileCtx?.unresolvedRelativeLinksAsText,
      ),
    [fileCtx?.files, fileCtx?.unresolvedRelativeLinksAsText],
  );
  const remarkPlugins = useMemo(() => {
    const p: Array<any> = [remarkGfm];
    if (plugins.remarkMath) p.push(plugins.remarkMath as never);
    if (fileLinkPlugin) p.push(fileLinkPlugin as never);
    return p;
  }, [plugins.remarkMath, fileLinkPlugin]);

  const rehypePlugins = useMemo(() => {
    const p: Array<any> = [];
    if (allowHtml && plugins.rehypeRaw) p.push(plugins.rehypeRaw as never);
    if (enableMath && plugins.rehypeKatex) {
      if (hasMathVerify) p.push(rehypeMathVerify as never);
      p.push(plugins.rehypeKatex as never);
    }
    p.push(rehypeDirAuto);
    return p;
  }, [
    allowHtml,
    enableMath,
    plugins.rehypeRaw,
    plugins.rehypeKatex,
    hasMathVerify,
  ]);

  const markdownTree = (
    <ReactMarkdown
      remarkPlugins={remarkPlugins}
      rehypePlugins={rehypePlugins}
      components={components}
      urlTransform={markdownUrlTransform}
    >
      {processedContent}
    </ReactMarkdown>
  );

  return (
    <div
      className={`${rootClasses} ${className} ${learningTextSize && !isTrace ? "learning-text" : ""}`}
      style={
        learningTextSize && !isTrace
          ? ({
              "--learning-text-base": `${learningTextSize}px`,
            } as React.CSSProperties)
          : undefined
      }
    >
      {mathVerify !== undefined || isTrace ? (
        <MathVerifyProvider value={activeMathVerify}>
          {markdownTree}
        </MathVerifyProvider>
      ) : (
        markdownTree
      )}
    </div>
  );
}
