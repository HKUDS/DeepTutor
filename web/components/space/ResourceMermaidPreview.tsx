"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { subscribeToThemeChanges } from "@/lib/theme";

const MAX_TEXT_SIZE = 12_000;
const MAX_EDGES = 120;
const MAX_STATEMENTS = 160;
const MAX_SOURCE_SIZE = 250_000;

// Validate the entire input before Mermaid can create live DOM for measurements.
// Only static flowcharts: node labels, simple shapes, and optionally labeled
// edges. No directives/frontmatter, HTML/entities, Markdown, styles, callbacks,
// or resource-bearing nodes fit this grammar.
const labelChar = String.raw`[\p{L}\p{M}\p{N}\p{Zs}.,:;!?/+=_'’…→←↔·，。！？、：；（）《》「」–—-]`;
const label = `${labelChar}{1,240}`;
const nodeLabel = `(?:${label}|"(?:${labelChar}|[()]){1,240}")`;
const node = new RegExp(String.raw`[A-Za-z_][A-Za-z_0-9]{0,63}(?:\[${nodeLabel}\]|\(\(${nodeLabel}\)\)|\(${nodeLabel}\)|\{${nodeLabel}\})?`, "uy");
const edge = new RegExp(String.raw`[ \t]*(?:-->|---|-\.->|==>)(?:[ \t]*\|${label}\|)?[ \t]*`, "uy");
const statementEnd = /[ \t]*;[ \t]*/y;

// Both diagram IDs are registered for the flowchart renderer in 11.17.2.
const FLOWCHART_TYPES = new Set(["flowchart", "flowchart-v2"]);

function staticFlowchart(content: string): string | null {
  if (content.length > MAX_TEXT_SIZE) return null;
  const chart = content.trim();
  const header = /^(?:graph|flowchart)[ \t]+(?:TD|TB|BT|LR|RL)[ \t]*(?:;|\r?\n)/.exec(chart);
  if (!header) return null;
  let statements = 0;
  let edges = 0;
  for (const raw of chart.slice(header[0].length).split(/\r?\n/)) {
    const line = raw.trim();
    if (line.length > 768) return null;
    let position = 0;
    while (position < line.length) {
      if (++statements > MAX_STATEMENTS) return null;
      while (true) {
        node.lastIndex = position;
        if (!node.test(line)) return null;
        position = node.lastIndex;
        if (position === line.length) break;
        statementEnd.lastIndex = position;
        if (statementEnd.test(line)) {
          position = statementEnd.lastIndex;
          break;
        }
        edge.lastIndex = position;
        if (!edge.test(line) || ++edges > MAX_EDGES) return null;
        position = edge.lastIndex;
      }
    }
  }
  return statements ? chart : null;
}

// In 11.17.2 this entry uses its own config/chunks, separate from the default
// Mermaid entry used by chat. The preview must never share initialize() state.
function loadPreviewMermaid() {
  return import("mermaid/dist/mermaid.esm.mjs");
}

// Mermaid queues renders, but not initialize(). Keep each palette and its
// render together even when a theme change or another preview starts mid-render.
let renderQueue = Promise.resolve();

type Result = { chart: string; dark: boolean; image: { src: string; width: number } | null };

export default function ResourceMermaidPreview({ content, title }: { content: string; title: string }) {
  const { t } = useTranslation();
  const scratchRef = useRef<HTMLDivElement>(null);
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const [dark, setDark] = useState(() => typeof document !== "undefined" && document.documentElement.classList.contains("dark"));
  const [result, setResult] = useState<Result | null>(null);
  const chart = staticFlowchart(content);

  useEffect(() => subscribeToThemeChanges(theme => setDark(theme === "dark" || theme === "glass")), []);

  useEffect(() => {
    if (!chart || !scratchRef.current) return;
    let active = true;
    const host = scratchRef.current;
    const scratch = document.createElement("div");
    const renderId = `resource-diagram-${id}`;
    renderQueue = renderQueue.then(async () => {
      try {
        if (!active) return;
        const { default: mermaid } = await loadPreviewMermaid();
        if (!active) return;
        mermaid.startOnLoad = false;
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          secure: ["secure", "securityLevel", "startOnLoad", "suppressErrorRendering", "maxTextSize", "maxEdges", "htmlLabels", "flowchart", "theme", "themeCSS", "themeVariables", "fontFamily", "arrowMarkerAbsolute", "layout", "look"],
          suppressErrorRendering: true,
          maxTextSize: MAX_TEXT_SIZE,
          maxEdges: MAX_EDGES,
          htmlLabels: false,
          arrowMarkerAbsolute: false,
          theme: dark ? "dark" : "default",
          fontFamily: "ui-sans-serif, system-ui, sans-serif",
        });
        // Check the library's actual dispatch, not just the source header,
        // before attaching the measurement node or invoking any renderer.
        if (!FLOWCHART_TYPES.has(mermaid.detectType(chart, mermaid.mermaidAPI.getConfig()))) {
          setResult({ chart, dark, image: null });
          return;
        }
        host.append(scratch);
        const { svg } = await mermaid.render(renderId, chart, scratch);
        if (!active) return;
        const viewBox = /^<svg\b[^>]*\bviewBox="([^"]+)"/.exec(svg)?.[1]?.trim().split(/[\s,]+/).map(Number);
        const width = Math.ceil(viewBox?.[2] ?? 0);
        const height = Math.ceil(viewBox?.[3] ?? 0);
        const image = width > 0 && width <= 16_384 && height > 0 && height <= 16_384 && svg.length <= 750_000
          ? { width, src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}` }
          : null;
        setResult({ chart, dark, image });
      } catch {
        if (active) setResult({ chart, dark, image: null });
      } finally {
        scratch.remove();
      }
    });
    return () => { active = false; scratch.remove(); };
  }, [chart, dark, id]);

  const current = result?.chart === chart && result.dark === dark ? result : null;
  return (
    <>
      <div ref={scratchRef} aria-hidden="true" className="pointer-events-none fixed invisible" />
      {!chart || (current && !current.image) ? (
        <p role="status" className="text-sm text-[var(--muted-foreground)]">{t("resources.mermaidError")}</p>
      ) : current?.image ? (
        <div role="region" aria-label={title} tabIndex={0} className="overflow-auto focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ring)]">
          {/* eslint-disable-next-line @next/next/no-img-element -- SVG is display-only, never mounted as markup. */}
          <img alt={title} className="mx-auto block h-auto max-w-none" width={current.image.width} src={current.image.src} onError={() => setResult({ chart, dark, image: null })} />
        </div>
      ) : <p role="status">{t("Rendering diagram...")}</p>}
      {content.length <= MAX_SOURCE_SIZE && content.trim() && (
        <details className="mt-2 text-sm text-[var(--muted-foreground)]">
          <summary className="cursor-pointer">{t("Show source")}</summary>
          <pre className="mt-2 whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{content}</pre>
        </details>
      )}
    </>
  );
}
