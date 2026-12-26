export interface VideoLessonArtifact {
  type: "html";
  url: string;
  filename: string;
  content_type?: string;
  label?: string;
}

/** How many scenes spoke when the lesson was generated, as its result reported it. */
export interface VideoLessonNarrationSummary {
  /** Null for results saved before the counts were reported. */
  scenes: number | null;
  voiced: number;
}

export interface VideoLessonResult {
  response: string;
  title: string;
  page: VideoLessonArtifact;
  code: string;
  durationSeconds: number | null;
  attempts: number;
  narration: VideoLessonNarrationSummary | null;
}

const LESSON_PAGE =
  /^\/files\/outputs\/workspace\/chat\/video_lesson\/([^/]+)\/artifacts\/lesson\.html$/;

/** The saved lesson behind a page URL served by this app, or null. */
export function videoLessonId(url: string): string | null {
  if (!url.startsWith("/") || url.startsWith("//")) return null;
  const match = LESSON_PAGE.exec(new URL(url, "http://local").pathname);
  if (!match) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return null;
  }
}

function narrationSummary(
  render: Record<string, unknown>,
): VideoLessonNarrationSummary | null {
  const counts =
    render.narration && typeof render.narration === "object"
      ? (render.narration as Record<string, unknown>)
      : null;
  const scenes = Number(counts?.scenes);
  const voiced = Number(counts?.voiced);
  if (counts && Number.isInteger(scenes) && Number.isInteger(voiced))
    return { scenes, voiced };
  // Older results only say whether any scene spoke.
  return render.narrated === false ? { scenes: null, voiced: 0 } : null;
}

/** The lesson page and its metadata from a ``video_lesson`` result event, or null. */
export function extractVideoLessonResult(
  resultMetadata: Record<string, unknown> | undefined,
): VideoLessonResult | null {
  if (!resultMetadata) return null;
  const artifacts = Array.isArray(resultMetadata.artifacts)
    ? resultMetadata.artifacts
    : [];
  const page = artifacts.find(
    (item): item is VideoLessonArtifact =>
      Boolean(item) &&
      typeof item === "object" &&
      (item as Record<string, unknown>).type === "html" &&
      typeof (item as Record<string, unknown>).url === "string" &&
      Boolean(((item as Record<string, unknown>).url as string).trim()),
  );
  if (!page) return null;
  const code =
    resultMetadata.code && typeof resultMetadata.code === "object"
      ? String((resultMetadata.code as Record<string, unknown>).content ?? "")
      : "";
  const render =
    resultMetadata.render && typeof resultMetadata.render === "object"
      ? (resultMetadata.render as Record<string, unknown>)
      : {};
  const duration = Number(render.duration_seconds);
  return {
    response: String(resultMetadata.response ?? ""),
    title: String(resultMetadata.title ?? page.label ?? ""),
    page,
    code,
    durationSeconds: Number.isFinite(duration) && duration > 0 ? duration : null,
    attempts: Array.isArray(render.attempts) ? render.attempts.length : 0,
    narration: narrationSummary(render),
  };
}
