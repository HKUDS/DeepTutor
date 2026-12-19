"use client";

import { Loader2, Mic, RotateCcw, VolumeX } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { isApiError } from "@/lib/api";
import {
  fetchVideoLessonNarration,
  recordVideoLessonNarration,
  type NarrationScope,
  type VideoLessonNarration,
} from "@/lib/video-lesson-api";
import type { VideoLessonNarrationSummary } from "@/lib/video-lesson-types";

/** How often a lesson recorded from another tab or before a reload is checked again. */
const POLL_MS = 5000;

/** Voiced scenes when some are silent; ``total`` is unknown for results that only said "none". */
type Silence = { voiced: number; total: number | null } | null;

/** Scenes without audio: from the saved lesson when it was read, else from the result. */
function silenceOf(
  live: VideoLessonNarration | null,
  summary: VideoLessonNarrationSummary | null,
): Silence {
  if (live)
    return live.missing.length ? { voiced: live.scenes - live.missing.length, total: live.scenes } : null;
  if (!summary || summary.scenes === 0) return null;
  if (summary.scenes !== null && summary.voiced >= summary.scenes) return null;
  return { voiced: summary.voiced, total: summary.scenes };
}

export default function VideoLessonNarrationPanel({
  lessonId,
  summary,
  onRecorded,
}: {
  /** The saved lesson this viewer can act on; null for pages it cannot change. */
  lessonId: string | null;
  summary: VideoLessonNarrationSummary | null;
  onRecorded: (narration: VideoLessonNarration) => void;
}) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<VideoLessonNarration | null>(null);
  const [confirming, setConfirming] = useState<NarrationScope | null>(null);
  const [posting, setPosting] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(
    async (signal?: AbortSignal) => {
      if (!lessonId) return;
      try {
        setStatus(await fetchVideoLessonNarration(lessonId, signal));
      } catch {
        // The lesson stays playable; only the narration actions stay hidden.
      }
    },
    [lessonId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  // Poll while another request records this lesson; a failed check keeps polling.
  const pollRecording = Boolean(status?.recording) && !posting;
  useEffect(() => {
    if (!pollRecording) return;
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [pollRecording, refresh]);

  // A recording that finished elsewhere changed the page too: reload it here.
  const wasRecording = useRef(false);
  useEffect(() => {
    const recordingNow = Boolean(status?.recording);
    if (wasRecording.current && !recordingNow && status) onRecorded(status);
    wasRecording.current = recordingNow;
  }, [status, onRecorded]);

  // Lessons saved without their narration script cannot be recorded again.
  const live = status?.available ? status : null;
  const silence = silenceOf(live, summary);
  if (!live && !silence) return null;

  const recording = posting || Boolean(live?.recording);
  const allSilent = silence?.voiced === 0;
  const labels: Record<NarrationScope, string> = {
    missing: allSilent ? t("Generate narration") : t("Retry missing narration"),
    all: t("Re-record narration"),
  };

  const record = async (scope: NarrationScope) => {
    if (!lessonId) return;
    setConfirming(null);
    setError("");
    setPosting(true);
    try {
      const next = await recordVideoLessonNarration(lessonId, scope);
      setStatus(next);
      onRecorded(next);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : t("Narration could not be recorded."));
      // Another recording of this lesson is running: show it instead of a stale state.
      if (isApiError(err) && err.status === 409) void refresh();
    } finally {
      setPosting(false);
    }
  };

  const buttonClass =
    "inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2 py-1 text-[11px] text-[var(--foreground)] transition-colors hover:bg-[var(--muted)] disabled:cursor-not-allowed disabled:opacity-50";
  const voice = live?.voice
    ? [live.voice.label, live.voice.model, live.voice.voice].filter(Boolean).join(" · ")
    : "";

  return (
    <div
      className={
        silence
          ? "space-y-2 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2"
          : "space-y-2"
      }
    >
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        {silence ? (
          <span className="inline-flex min-w-0 items-center gap-1.5 text-[var(--foreground)]">
            <VolumeX size={14} className="shrink-0" />
            {allSilent
              ? t("This lesson has no narration.")
              : t("Some scenes have no narration ({{missing}} of {{total}}).", {
                  missing: (silence.total ?? 0) - silence.voiced,
                  total: silence.total,
                })}
          </span>
        ) : null}
        {live ? (
          <span className="ml-auto inline-flex flex-wrap items-center gap-2">
            {recording ? (
              <span role="status" className="inline-flex items-center gap-1 text-[11px] text-[var(--muted-foreground)]">
                <Loader2 size={12} className="animate-spin" />
                {t("Recording narration…")}
              </span>
            ) : null}
            {silence ? (
              <button
                type="button"
                className={buttonClass}
                disabled={recording}
                onClick={() => setConfirming("missing")}
              >
                <Mic size={12} />
                {labels.missing}
              </button>
            ) : null}
            {!allSilent ? (
              <button
                type="button"
                className={buttonClass}
                disabled={recording}
                onClick={() => setConfirming("all")}
              >
                <RotateCcw size={12} />
                {labels.all}
              </button>
            ) : null}
          </span>
        ) : null}
      </div>
      {error ? (
        <p role="alert" className="text-xs text-[var(--destructive)]">
          {error}
        </p>
      ) : null}
      {live && confirming ? (
        <ConfirmDialog
          open
          title={labels[confirming]}
          confirmLabel={t("Record")}
          onConfirm={() => void record(confirming)}
          onCancel={() => setConfirming(null)}
        >
          <div className="space-y-2">
            <p>
              {t("{{scenes}} scenes will be recorded with {{voice}}.", {
                scenes: confirming === "all" ? live.scenes : live.missing.length,
                voice,
              })}
            </p>
            {live.voice?.billed ? <p>{t("Your speech provider may charge for every scene recorded.")}</p> : null}
            {confirming === "all" ? (
              <p>{t("The current narration is replaced only if every scene records successfully.")}</p>
            ) : !allSilent ? (
              <p>{t("Scenes that already have narration keep their audio.")}</p>
            ) : null}
          </div>
        </ConfirmDialog>
      ) : null}
    </div>
  );
}
