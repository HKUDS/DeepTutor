"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchLessonJob, type LessonJob } from "./lessonApi";

export const POLL_MS = 1000;
/** Consecutive failed polls (about this many seconds) before giving up. */
export const MAX_POLL_FAILURES = 30;

/** Follows one running step: appends its new output lines until it ends. */
export function useLessonJob(onFinished: () => void) {
  const [job, setJob] = useState<LessonJob | null>(null);
  const [lines, setLines] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const failuresRef = useRef(0);
  const finishedRef = useRef(onFinished);
  useEffect(() => {
    finishedRef.current = onFinished;
  });

  const follow = useCallback((started: LessonJob) => {
    failuresRef.current = 0;
    setError(null);
    setJob(started);
    setLines(started.lines);
  }, []);

  useEffect(() => {
    if (!job || job.state !== "running") return;
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const update = await fetchLessonJob(job.job_id, job.next);
        if (cancelled) return;
        failuresRef.current = 0;
        setError(null);
        setLines((previous) => [...previous, ...update.lines]);
        setJob(update);
        if (update.state !== "running") finishedRef.current();
      } catch (err) {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : String(err));
        // A blip (server reload) should not freeze the page: poll again, and
        // give up only after it keeps failing (e.g. the job is gone).
        failuresRef.current += 1;
        const givingUp = failuresRef.current >= MAX_POLL_FAILURES;
        setJob({ ...job, state: givingUp ? "failed" : job.state });
      }
    }, POLL_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [job]);

  return { job, lines, error, follow };
}
