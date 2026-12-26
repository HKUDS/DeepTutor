"use client";

import Link from "next/link";
import { createElement, useEffect, useRef, useState, type ReactNode } from "react";
import { parseFragment } from "parse5";
import { useTranslation } from "react-i18next";
import { requestJson, apiUrl } from "@/shared/api/client";
import ResourceMermaidPreview from "./ResourceMermaidPreview";

const kinds = ["all", "visualization", "video", "document", "audio", "other"] as const;
type Kind = (typeof kinds)[number];
type Resource = {
  resource_id: string;
  kind: Exclude<Kind, "all">;
  subtype: string;
  title: string;
  session_id: string;
  session_title: string;
  message_id: string | null;
  created_at: string | null;
  preview_descriptor: { type: string };
  availability: string;
};
type ResourcePage = { items: Resource[]; total: number; counts: Record<Kind, number>; limit: number; offset: number; history_coverage?: string };
type Preview = { type: "text" | "html" | "svg" | "mermaid"; content: string } | { type: "video" | "audio"; url: string } | { type: "unavailable"; reason: "missing" | "unsupported" | "invalid" } | { type: "source"; reason: "video_lesson" };

const buttonClass = "rounded-lg border border-[var(--border)] px-3 py-1.5 text-sm hover:bg-[var(--muted)] disabled:opacity-40";

// A deliberately small static SVG subset: no references, styles, scripting,
// foreign namespaces or resource-bearing elements. Unsupported SVG stays text;
// inputs exceeding size or node limits are not rendered.
function staticSvg(content: string): "safe" | "unsupported" | "too-large" {
  if (content.length > 250_000) return "too-large";
  if (!/^\s*<svg(?:\s|>)/.test(content) || /<!|<\?/.test(content)) return "unsupported";
  const document = new DOMParser().parseFromString(content, "image/svg+xml");
  const root = document.documentElement;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ALL);
  let nodeCount = 1;
  while (walker.nextNode()) {
    if (++nodeCount > 10_000) return "too-large";
  }
  const elements = new Set(["svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan", "title", "desc"]);
  const attributes = new Set(["viewBox", "width", "height", "x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry", "d", "points", "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity", "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "opacity", "transform", "font-size", "font-family", "font-weight", "text-anchor", "dominant-baseline", "preserveAspectRatio"]);
  if (root.localName !== "svg" || root.namespaceURI !== "http://www.w3.org/2000/svg") return "unsupported";
  for (const element of [root, ...Array.from(root.querySelectorAll("*"))]) {
    if (element.namespaceURI !== root.namespaceURI || !elements.has(element.localName)) return "unsupported";
    for (const attr of Array.from(element.attributes)) {
      if (attr.name === "xmlns" && attr.value === root.namespaceURI) continue;
      if (attr.namespaceURI || !attributes.has(attr.name) || !/^[\w\s.,#%()+-]*$/.test(attr.value) || /url\s*\(/i.test(attr.value)) return "unsupported";
    }
    for (const child of Array.from(element.childNodes)) {
      if (child.nodeType !== Node.ELEMENT_NODE && child.nodeType !== Node.TEXT_NODE) return "unsupported";
    }
  }
  return "safe";
}

// Parse without a browser DOM, then recreate only inert text and semantic tags.
// Attributes and active/resource-bearing subtrees are never copied.
function staticHtml(content: string): ReactNode[] | null {
  if (content.length > 250_000) return null;
  const allowed = new Set(["div", "section", "article", "p", "span", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "strong", "em", "b", "i", "s", "blockquote", "pre", "code", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "br", "hr"]);
  const discarded = new Set(["script", "style", "template", "iframe", "object", "embed", "img", "picture", "video", "audio", "source", "track", "link", "meta", "svg", "math", "form", "input", "button", "select", "textarea"]);
  try {
    const fragment = parseFragment(content);
    type HtmlNode = (typeof fragment.childNodes)[number];
    let count = 0;
    let hasReadableContent = false;
    const project = (node: HtmlNode, key: string, depth: number): ReactNode => {
      if (++count > 10_000 || depth > 64) throw new Error("HTML preview limit");
      if (node.nodeName === "#text" && "value" in node) {
        if (node.value.trim()) hasReadableContent = true;
        return node.value;
      }
      if (!("tagName" in node) || discarded.has(node.tagName)) return null;
      const children = node.childNodes.map((child, index) => project(child, `${key}-${index}`, depth + 1));
      return allowed.has(node.tagName) ? createElement(node.tagName, { key }, ...children) : children;
    };
    const nodes = fragment.childNodes.map((node, index) => project(node, String(index), 0));
    return hasReadableContent ? nodes : null;
  } catch {
    return null;
  }
}

function sessionHref(item: Resource) {
  const base = `/chat/${encodeURIComponent(item.session_id)}`;
  return item.message_id ? `${base}?message_id=${encodeURIComponent(item.message_id)}` : base;
}

function ResourcePreview({ item, close }: { item: Resource; close: () => void }) {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    requestJson<Preview>(apiUrl(`/api/sessions/resources/${encodeURIComponent(item.resource_id)}`), { signal: controller.signal, cache: "no-store" })
      .then(value => { if (active) { setPreview(value); setError(false); } })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; controller.abort(); };
  }, [item.resource_id, retry]);

  const svg = preview?.type === "svg" && typeof preview.content === "string" ? staticSvg(preview.content) : null;
  const html = preview?.type === "html" && typeof preview.content === "string" ? staticHtml(preview.content) : null;

  return (
    <dialog ref={dialog} onClose={close} aria-labelledby="resource-preview-title" className="max-h-[85vh] w-[min(48rem,90vw)] rounded-2xl border border-[var(--border)] bg-[var(--card)] p-0 text-[var(--foreground)] shadow-xl backdrop:bg-black/40">
      <div className="flex items-start justify-between gap-4 border-b border-[var(--border)] p-5">
        <div><h2 id="resource-preview-title" className="text-lg font-semibold">{item.title}</h2><Link className="text-sm text-[var(--muted-foreground)] underline" href={sessionHref(item)}>{item.session_title}</Link></div>
        <button type="button" className={buttonClass} onClick={() => dialog.current?.close()}>{t("resources.close")}</button>
      </div>
      <div className="max-h-[65vh] overflow-auto p-5">
        {error ? <div role="alert"><p>{t("resources.previewError")}</p><button type="button" className={buttonClass} onClick={() => { setError(false); setPreview(null); setRetry(value => value + 1); }}>{t("resources.retry")}</button></div>
          : !preview ? <p role="status">{t("resources.loading")}</p>
          : preview.type === "unavailable" ? <p>{t(`resources.${["missing", "unsupported", "invalid"].includes(preview.reason) ? preview.reason : "unsupported"}`)}</p>
          : preview.type === "mermaid" && typeof preview.content === "string" ? <ResourceMermaidPreview content={preview.content} title={item.title} />
          : preview.type === "source" && preview.reason === "video_lesson" && Object.keys(preview).length === 2 && item.message_id ? (
            <div className="space-y-3 text-sm">
              <p className="text-[var(--muted-foreground)]">{t("resources.videoLessonSource")}</p>
              <Link href={sessionHref(item)} className={`${buttonClass} inline-block font-medium`}>{t("resources.playInSourceSession")}</Link>
            </div>
          )
          : preview.type === "svg" && svg === "too-large" ? <p>{t("resources.unsupported")}</p>
          : preview.type === "svg" && svg === "safe" ? (
            // This data image contains only the validated static SVG subset, never host DOM.
            // eslint-disable-next-line @next/next/no-img-element
            <img alt={item.title} className="mx-auto max-w-full" src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(preview.content)}`} />
          )
          : preview.type === "html" && html ? <div>{html}</div>
          : preview.type === "text" || preview.type === "html" || preview.type === "svg" ? <>{preview.type !== "text" && <p className="mb-3 text-sm text-[var(--muted-foreground)]">{t("resources.inertMarkup")}</p>}<pre className="whitespace-pre-wrap break-words text-sm">{preview.content}</pre></>
          : (preview.type === "video" || preview.type === "audio") && item.resource_id !== "." && item.resource_id !== ".." && preview.url === `/api/sessions/resources/${encodeURIComponent(item.resource_id)}/content` ? (
            preview.type === "video" ? <video aria-label={item.title} controls controlsList="nodownload noremoteplayback" disablePictureInPicture disableRemotePlayback className="w-full" src={apiUrl(preview.url)} /> : <audio aria-label={item.title} controls controlsList="nodownload noremoteplayback" ref={element => { if (element) element.disableRemotePlayback = true; }} className="w-full" src={apiUrl(preview.url)} />
          ) : <p>{t("resources.unsupported")}</p>}
      </div>
    </dialog>
  );
}

export default function ResourceCatalog() {
  const { t, i18n } = useTranslation();
  const [kind, setKind] = useState<Kind>("all");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<ResourcePage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const [selected, setSelected] = useState<Resource | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    const params = new URLSearchParams({ kind, limit: "30", offset: String(offset), q: query.trim() });
    const load = () => requestJson<ResourcePage>(apiUrl(`/api/sessions/resources?${params}`), { signal: controller.signal, cache: "no-store" })
      .then(value => { if (active) setPage(value); })
      .catch(() => { if (active) setError(true); })
      .finally(() => { if (active) setLoading(false); });
    const timer = query.trim() && !offset ? window.setTimeout(load, 250) : undefined;
    if (timer === undefined) void load();
    return () => {
      active = false;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [kind, query, offset, retry]);

  return (
    <main className="mx-auto w-full max-w-4xl space-y-6 px-4 py-6">
      <header><h1 className="text-2xl font-semibold">{t("resources.title")}</h1><p className="mt-2 text-sm text-[var(--muted-foreground)]">{t("resources.description")}</p></header>
      <section aria-label={t("resources.title")} className="rounded-2xl border border-[var(--border)] bg-[var(--card)]">
        <div className="space-y-4 border-b border-[var(--border)] p-4">
          <label className="block"><span className="sr-only">{t("resources.search")}</span><input value={query} onChange={event => { setLoading(true); setError(false); setQuery(event.target.value); setOffset(0); }} placeholder={t("resources.search")} maxLength={200} className="w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-sm outline-none focus:border-[var(--ring)]" /></label>
          <div className="flex flex-wrap gap-2" aria-label={t("resources.categories")}>
            {kinds.map(value => <button key={value} type="button" aria-pressed={kind === value} onClick={() => { if (kind !== value) { setLoading(true); setError(false); setKind(value); setOffset(0); } }} className={`${buttonClass} ${kind === value ? "bg-[var(--muted)] font-semibold" : "text-[var(--muted-foreground)]"}`}>{t(`resources.kinds.${value}`)} <span>{page?.counts[value] ?? 0}</span></button>)}
          </div>
        </div>
        {!loading && !error && page?.history_coverage === "verified_only" && <p className="px-5 pt-5 text-sm text-[var(--muted-foreground)]">{t("resources.verifiedOnlyCoverage")}</p>}
        {loading ? <p role="status" className="p-5 text-sm text-[var(--muted-foreground)]">{t("resources.loading")}</p>
          : error ? <div role="alert" className="flex items-center justify-between gap-4 p-5 text-sm"><p>{t("resources.loadError")}</p><button type="button" className={buttonClass} onClick={() => { setLoading(true); setError(false); setRetry(value => value + 1); }}>{t("resources.retry")}</button></div>
          : !page?.items.length ? <p className="p-5 text-sm text-[var(--muted-foreground)]">{query.trim() || kind !== "all" ? t("resources.noMatches") : page?.history_coverage === "verified_only" ? t("resources.emptyVerified") : t("resources.empty")}</p>
          : <ul className="divide-y divide-[var(--border)]">{page.items.map(item => {
            const date = item.created_at ? new Date(item.created_at) : null;
            return <li key={item.resource_id} className="flex items-center gap-3 px-4 py-4">
              <div className="min-w-0 flex-1 space-y-1 [overflow-wrap:anywhere]"><div className="font-medium">{item.title}</div><div className="flex flex-wrap items-center gap-x-2 text-sm text-[var(--muted-foreground)]"><Link href={sessionHref(item)} className="underline underline-offset-2 hover:text-[var(--foreground)]">{item.session_title}</Link><span>·</span><span>{item.kind === "video" && item.preview_descriptor.type === "source" ? t("Video Lesson") : t(`resources.kinds.${item.kind}`)}{item.subtype ? ` / ${item.subtype}` : ""}</span><span>·</span><span>{date && !Number.isNaN(date.getTime()) ? date.toLocaleString(i18n.language) : t("resources.unknownTime")}</span></div></div>
              <button type="button" className={`${buttonClass} shrink-0 whitespace-nowrap`} onClick={() => setSelected(item)}>{t("resources.preview")}</button>
            </li>;
          })}</ul>}
        {!loading && !error && page && page.total > 30 && <div className="flex items-center justify-between gap-3 border-t border-[var(--border)] p-4 text-sm"><button type="button" className={buttonClass} disabled={offset === 0} onClick={() => { setLoading(true); setError(false); setOffset(value => Math.max(0, value - 30)); }}>{t("resources.previous")}</button><span>{offset + 1}–{Math.min(offset + 30, page.total)} / {page.total}</span><button type="button" className={buttonClass} disabled={offset + 30 >= page.total} onClick={() => { setLoading(true); setError(false); setOffset(value => value + 30); }}>{t("resources.next")}</button></div>}
      </section>
      {selected && <ResourcePreview key={selected.resource_id} item={selected} close={() => setSelected(null)} />}
    </main>
  );
}
