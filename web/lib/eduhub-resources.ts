import type { StreamEvent } from "@/features/chat/model/protocol";
import { apiFetch, apiUrl, asJsonOrThrow } from "@/lib/api";
import { toolResultMetadata } from "@/lib/tool-event";

/**
 * EduHub resources the assistant chose to show, read off the turn's stream.
 *
 * `eduhub_present` (see `deeptutor/tools/eduhub.py`) emits them on its tool
 * result; each becomes one card under the answer.
 */
export interface EduHubResource {
  id: string;
  kind: "interactive" | "skill";
  owner: string;
  ownerName: string;
  slug: string;
  name: string;
  nameZh: string;
  summary: string;
  summaryZh: string;
  tags: string[];
  version: string;
  webUrl: string;
  previewUrl: string;
}

export interface EduHubResources {
  items: EduHubResource[];
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/** Card links come from a settings-driven hub; only web addresses are usable. */
function webAddress(value: unknown): string {
  const url = text(value);
  return /^https?:\/\//i.test(url) ? url : "";
}

function asResource(raw: unknown): EduHubResource | null {
  if (!raw || typeof raw !== "object") return null;
  const row = raw as Record<string, unknown>;
  const id = text(row.id);
  const owner = text(row.owner);
  const slug = text(row.slug);
  if (!id || !owner || !slug) return null;
  if (row.kind !== "interactive" && row.kind !== "skill") return null;
  return {
    id,
    kind: row.kind,
    owner,
    ownerName: text(row.owner_name) || owner,
    slug,
    name: text(row.name) || slug,
    nameZh: text(row.name_zh),
    summary: text(row.summary),
    summaryZh: text(row.summary_zh),
    tags: Array.isArray(row.tags) ? row.tags.map(text).filter(Boolean) : [],
    version: text(row.version),
    webUrl: webAddress(row.web_url),
    previewUrl: webAddress(row.preview_url),
  };
}

/** Every resource shown in a message, once each, in the order it appeared. */
export function extractEduHubResources(
  events: StreamEvent[] | undefined,
): EduHubResources | null {
  const items = new Map<string, EduHubResource>();
  for (const event of events ?? []) {
    if (event.type !== "tool_result") continue;
    const raw = toolResultMetadata(event.metadata)?.eduhub_resources;
    if (!raw || typeof raw !== "object") continue;
    const payload = raw as Record<string, unknown>;
    for (const row of Array.isArray(payload.items) ? payload.items : []) {
      const item = asResource(row);
      if (item && !items.has(item.id)) items.set(item.id, item);
    }
  }
  return items.size ? { items: [...items.values()] } : null;
}

export async function fetchLessonHtml(
  owner: string,
  slug: string,
  signal?: AbortSignal,
): Promise<string> {
  const query = new URLSearchParams({ owner, slug });
  const response = await apiFetch(apiUrl(`/api/skills/hub/lesson?${query}`), {
    signal,
  });
  const data = await asJsonOrThrow(response);
  if (typeof data?.html !== "string") throw new Error("Lesson unavailable");
  return data.html;
}

const LESSON_POLICY =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
  "img-src data: blob:; media-src data: blob:; font-src data:; " +
  "base-uri 'none'; form-action 'none'";

/**
 * A community lesson, ready for a `sandbox="allow-scripts"` frame.
 *
 * EduHub lessons are self-contained, so the policy denies every network load:
 * the same rule the EduHub site applies. It goes first in the document, before
 * any lesson markup can run.
 */
export function lessonDocument(html: string): string {
  return (
    '<!doctype html><meta charset="utf-8">' +
    `<meta http-equiv="Content-Security-Policy" content="${LESSON_POLICY}">` +
    html.replace(/^\uFEFF?\s*<!doctype[^>]*>/i, "")
  );
}

const HEIGHT_MESSAGE = "deeptutor:lesson-height";

// `scrollHeight` never drops below the frame, so a short lesson is measured by
// its body instead.
const HEIGHT_REPORT = `<script>(() => {
  const root = document.documentElement;
  const report = () => {
    const end = document.body.getBoundingClientRect().bottom + scrollY +
      (parseFloat(getComputedStyle(document.body).marginBottom) || 0);
    const height = root.scrollHeight > innerHeight ? root.scrollHeight : end;
    parent.postMessage({ type: "${HEIGHT_MESSAGE}", height }, "*");
  };
  new ResizeObserver(report).observe(document.body);
  addEventListener("load", report);
})()</script>`;

/** The lesson plus a line of script telling the page how tall its content is. */
export function withHeightReport(html: string): string {
  return html + HEIGHT_REPORT;
}

/** A usable height from a lesson's message, or 0. Lessons are untrusted. */
export function reportedLessonHeight(data: unknown): number {
  if (!data || typeof data !== "object") return 0;
  const { type, height } = data as Record<string, unknown>;
  if (type !== HEIGHT_MESSAGE || typeof height !== "number") return 0;
  // Below this the lesson is probably laid out against the frame itself.
  if (!Number.isFinite(height) || height < 120) return 0;
  return Math.min(Math.ceil(height) + 1, 2000);
}
