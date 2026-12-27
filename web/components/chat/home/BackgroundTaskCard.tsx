"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Tooltip } from "@/shared/ui/Tooltip";

import { getModeBadgeLabel } from "@/features/chat/messages/mode-badge";
import {
  backgroundStageLabel,
  backgroundStatusLabel,
  localizeBackgroundSummary,
  mergeBackgroundTask,
  readBackgroundTasks,
  type BackgroundTaskCardData,
  type BackgroundTaskStatus,
} from "@/components/chat/home/background-task-labels";

export {
  mergeBackgroundTask,
  readBackgroundTasks,
  type BackgroundTaskCardData,
  type BackgroundTaskStatus,
};

export default function BackgroundTaskCard({
  task,
  runningCount = 1,
  limit = 3,
  onViewProgress,
  onOpenArtifact,
  onCancel,
  onRetry,
  onAskFollowUp,
}: {
  task: BackgroundTaskCardData;
  runningCount?: number;
  limit?: number;
  onViewProgress?: () => void;
  onOpenArtifact?: () => void;
  onCancel?: () => void | Promise<void>;
  onRetry?: () => void | Promise<void>;
  onAskFollowUp?: () => void;
}) {
  const { t } = useTranslation();
  const [pendingAction, setPendingAction] = useState(false);
  const runAction = (fn?: () => void | Promise<void>) => {
    if (!fn || pendingAction) return;
    const result = fn();
    if (result && typeof (result as Promise<void>).finally === "function") {
      setPendingAction(true);
      void (result as Promise<void>).finally(() => setPendingAction(false));
    }
  };
  const mode = t(getModeBadgeLabel(task.capability));
  const running = ["queued", "running", "waiting_input"].includes(task.status);
  const failed = task.status === "failed";
  const cancelled = task.status === "cancelled";
  const limitReached = runningCount >= limit;
  const promptText = task.prompt?.trim() || "";
  const showPrompt =
    Boolean(promptText) && promptText !== (task.summary?.trim() || "");
  return (
    <article
      role="status"
      className="mx-auto mt-3 w-full max-w-[960px] overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)] text-[13px] text-[var(--foreground)]"
    >
      <div className="px-4 py-3.5">
        <div className="flex items-center justify-between gap-2">
          {running ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[color-mix(in_srgb,var(--primary)_28%,var(--border))] bg-[color-mix(in_srgb,var(--primary)_8%,var(--card))] px-2 py-0.5 text-[11.5px] font-medium text-[var(--primary)]">
              <span className="h-[7px] w-[7px] shrink-0 animate-pulse rounded-full bg-[var(--primary)]" />
              {mode} · {t("Running in background")}
            </span>
          ) : failed ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[color-mix(in_srgb,var(--destructive)_30%,var(--border))] px-2 py-0.5 text-[11.5px] font-medium text-[var(--destructive)]">
              <span className="h-[7px] w-[7px] shrink-0 rounded-full bg-[var(--destructive)]" />
              {mode} · {t("Background task failed")}
            </span>
          ) : cancelled ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] px-2 py-0.5 text-[11.5px] font-medium text-[var(--muted-foreground)]">
              <span className="h-[7px] w-[7px] shrink-0 rounded-full bg-[var(--muted-foreground)]" />
              {mode} · {t("Background task cancelled")}
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[color-mix(in_srgb,var(--success)_30%,var(--border))] bg-[color-mix(in_srgb,var(--success)_9%,var(--card))] px-2 py-0.5 text-[11.5px] font-medium text-[var(--success)]">
              <span className="h-[7px] w-[7px] shrink-0 rounded-full bg-[var(--success)]" />
              {mode} · {t("Background task finished")}
            </span>
          )}
          {running ? (
            <span className="text-[11.5px] text-[var(--muted-foreground)]">
              {t("Background task {{current}}/{{limit}}", {
                current: runningCount,
                limit,
              })}
            </span>
          ) : null}
        </div>
        {showPrompt ? (
          <p
            title={promptText}
            className="mt-2 truncate text-[12.5px] font-medium text-[var(--foreground)]"
          >
            {promptText}
          </p>
        ) : null}
        {running && task.stage ? (
          <p className="mt-1.5 text-[12.5px] text-[var(--muted-foreground)]">
            {t("Live stage")}: {t(backgroundStageLabel(task.stage))}
          </p>
        ) : null}
        {failed && task.error ? (
          <p className="mt-1.5 text-[12.5px] text-[var(--destructive)]">{task.error}</p>
        ) : null}
        {task.summary ? (
          <p className="mt-1.5 line-clamp-2 text-[12.5px] text-[var(--foreground)]">
            {localizeBackgroundSummary(task.summary, mode, task.status, t)}
          </p>
        ) : null}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[color-mix(in_srgb,var(--border)_65%,transparent)] bg-[color-mix(in_srgb,var(--secondary)_60%,var(--card))] px-4 py-2.5">
        <span className="text-[11.5px] text-[var(--muted-foreground)]">
          {running
            ? t("Inherited the current workspace and knowledge bases")
            : t("Hidden child · not in sidebar")}
        </span>
        <div className="flex flex-wrap gap-2">
          {running ? (
            <>
              <button
                type="button"
                className="inline-flex h-[30px] items-center rounded-full px-2 text-[12px] font-medium text-[var(--muted-foreground)] hover:bg-[color-mix(in_srgb,var(--foreground)_5%,transparent)] hover:text-[var(--foreground)]"
                onClick={onViewProgress}
              >
                {t("View progress")}
              </button>
              <button
                type="button"
                disabled={pendingAction}
                className="inline-flex h-[30px] items-center rounded-full px-2 text-[12px] font-medium text-[var(--muted-foreground)] hover:text-[var(--destructive)] disabled:opacity-45"
                onClick={() => runAction(onCancel)}
              >
                {t("Cancel task")}
              </button>
            </>
          ) : failed || cancelled ? (
            (() => {
              const retryBtn = (
                <button
                  type="button"
                  disabled={limitReached || pendingAction}
                  className="inline-flex h-[30px] items-center rounded-full border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)] disabled:cursor-not-allowed disabled:opacity-45"
                  onClick={() => runAction(onRetry)}
                >
                  {t("Retry")}
                </button>
              );
              return limitReached ? (
                <Tooltip
                  label={t("Background task limit reached ({{limit}}/{{limit}})", {
                    limit,
                  })}
                >
                  {retryBtn}
                </Tooltip>
              ) : (
                retryBtn
              );
            })()
          ) : (
            <>
              <button
                type="button"
                className="inline-flex h-[30px] items-center rounded-full border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]"
                onClick={onOpenArtifact}
              >
                {t("Open artifact")}
              </button>
              <button
                type="button"
                className="inline-flex h-[30px] items-center rounded-full px-2 text-[12px] font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                onClick={onAskFollowUp}
              >
                {t("Reference in chat")}
              </button>
            </>
          )}
        </div>
      </div>
    </article>
  );
}
