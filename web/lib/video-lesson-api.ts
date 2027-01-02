import type { components } from "@/contracts/generated/api";
import { requestJson } from "@/shared/api/client";

export type VideoLessonNarration = components["schemas"]["VideoLessonNarration"];
export type NarrationScope = components["schemas"]["RecordNarrationRequest"]["scope"];

function narrationPath(lessonId: string): string {
  return `/api/video-lessons/${encodeURIComponent(lessonId)}/narration`;
}

/** Which scenes of a saved lesson speak, and the voice a recording would use. */
export function fetchVideoLessonNarration(
  lessonId: string,
  signal?: AbortSignal,
): Promise<VideoLessonNarration> {
  return requestJson<VideoLessonNarration>(narrationPath(lessonId), {
    signal,
    cache: "no-store",
  });
}

/** Record the missing scenes (or all of them) again; resolves once the lesson is rebuilt. */
export function recordVideoLessonNarration(
  lessonId: string,
  scope: NarrationScope,
): Promise<VideoLessonNarration> {
  return requestJson<VideoLessonNarration>(narrationPath(lessonId), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scope }),
  });
}
