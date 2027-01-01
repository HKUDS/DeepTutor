"use client";

import { useTranslation } from "react-i18next";
import { CheckCircle2, Info } from "lucide-react";
import ProcessLogs from "@/components/common/ProcessLogs";
import type { TaskState } from "@/hooks/useKnowledgeProgress";
import {
  kbHasLiveProgress,
  progressMessage,
  resolveProgressPercent,
  type KnowledgeBase,
  type ProgressInfo,
} from "@/lib/knowledge-helpers";

function phasePercent(progress?: ProgressInfo): number | undefined {
  if (!progress) return undefined;
  const reported = progress.progress_percent ?? progress.percent;
  // ProgressTracker sends a placeholder zero until it knows the total.
  if (reported === 0 && progress.total === 0) return undefined;
  if (
    reported === undefined &&
    (!progress.total || progress.current === undefined)
  ) {
    return undefined;
  }
  return Math.max(0, Math.min(100, resolveProgressPercent(progress)));
}

/**
 * What a settled task achieved. Only a task that reports a changed index gets
 * the success look: a run can also complete having found nothing new, and a
 * source sync can complete with some of its sources failed.
 */
function TaskOutcome({
  progress,
  onViewFiles,
}: {
  progress?: ProgressInfo;
  onViewFiles?: () => void;
}) {
  const { t } = useTranslation();
  const indexed =
    progress?.index_changed === true &&
    !progress.results?.some((result) => !result.ok);
  const detail = progress && progressMessage(progress, t);
  const Icon = indexed ? CheckCircle2 : Info;
  return (
    <div
      role="status"
      className={`flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border px-3 py-2 text-[13px] ${
        indexed
          ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/30 dark:text-emerald-200"
          : "border-[var(--border)] bg-[var(--muted)]/40 text-[var(--foreground)]"
      }`}
    >
      <Icon className="h-4 w-4 shrink-0" aria-hidden />
      <div className="min-w-0 flex-1 break-words">
        <span className="font-medium">
          {indexed ? t("Indexing complete") : t("Task finished")}
        </span>
        {detail && <span className="ml-2">{detail}</span>}
      </div>
      {indexed && onViewFiles && (
        <button
          type="button"
          onClick={onViewFiles}
          className="shrink-0 rounded-md border border-current px-2.5 py-1 text-[12px] font-medium transition-opacity hover:opacity-80"
        >
          {t("View files")}
        </button>
      )}
    </div>
  );
}

/** Shared by all detail tabs so processing logs are visible on arrival. */
export default function KbTaskLogs({
  kb,
  task,
  onViewFiles,
}: {
  kb: KnowledgeBase;
  task?: TaskState;
  /** Omitted when the file list is already on screen. */
  onViewFiles?: () => void;
}) {
  const { t } = useTranslation();
  const executing = task?.executing ?? kbHasLiveProgress(kb);
  const message = kb.progress ? progressMessage(kb.progress, t) : undefined;
  const logs = task?.logs.length ? task.logs : message ? [message] : [];
  if (!task && !executing) return null;
  if (!executing && !logs.length && !task?.error) return null;
  const percent = phasePercent(kb.progress);
  const succeeded = !!task && !executing && !task.error;
  // The progress snapshot can still belong to an earlier task.
  const outcome =
    kb.progress?.stage === "completed" &&
    kb.progress.task_id === task?.taskId
      ? kb.progress
      : undefined;

  return (
    <section
      aria-label={t("Process Logs")}
      className="shrink-0 space-y-2 border-b border-[var(--border)] px-6 py-3"
    >
      {succeeded && (
        <TaskOutcome progress={outcome} onViewFiles={onViewFiles} />
      )}
      <ProcessLogs
        // Remounts on success, folding the log away behind the outcome.
        key={succeeded ? "settled" : "live"}
        defaultOpen={!succeeded}
        logs={logs}
        executing={executing}
        title={t("Process Logs")}
        emptyMessage={t("Waiting for output...")}
      />
      {executing && (
        <div className="flex items-center gap-3">
          <div
            role="progressbar"
            aria-label={t("Processing live")}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent}
            className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--border)]/70"
          >
            {percent !== undefined && (
              <div
                className="h-full rounded-full bg-[var(--primary)] transition-all duration-300"
                style={{ width: `${percent}%` }}
              />
            )}
          </div>
          <span className="text-[11px] text-[var(--muted-foreground)]">
            {percent === undefined
              ? t("Phase progress is indeterminate.")
              : `${t("Current phase")}: ${percent}%`}
          </span>
        </div>
      )}
      {task?.error && (
        <p
          role="alert"
          className="whitespace-pre-wrap break-words text-xs text-red-600 dark:text-red-300"
        >
          {task.error}
        </p>
      )}
    </section>
  );
}
