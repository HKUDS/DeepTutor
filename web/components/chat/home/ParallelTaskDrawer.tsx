"use client";

import { useTranslation } from "react-i18next";

import {
  backgroundStageLabel,
  backgroundStatusLabel,
} from "@/components/chat/home/background-task-labels";
import { getModeBadgeLabel } from "@/features/chat/messages/mode-badge";
import type { ParallelTaskOverview } from "@/lib/session-api";

const RUNNING = new Set(["queued", "running", "waiting_input"]);

export default function ParallelTaskDrawer({
  overview,
  onInspect,
  onCancel,
  onRetry,
  onOpenArtifact,
  onReference,
}: {
  overview: ParallelTaskOverview;
  onInspect: (sessionId: string) => void;
  onCancel: (sessionId: string) => void;
  onRetry: (sessionId: string) => void;
  onOpenArtifact: (sessionId: string) => void;
  onReference: (summary: string) => void;
}) {
  const { t } = useTranslation();
  if (!overview.tasks.length) return null;
  return (
    <aside
      aria-label={t("Parallel tasks")}
      className="mx-auto mb-3 w-full max-w-[960px] overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)] text-[13px] text-[var(--foreground)]"
    >
      <div className="flex items-center justify-between border-b border-[color-mix(in_srgb,var(--border)_65%,transparent)] bg-[color-mix(in_srgb,var(--secondary)_60%,var(--card))] px-4 py-2.5">
        <p className="font-medium">{t("Parallel tasks")}</p>
        <span className="text-[11.5px] text-[var(--muted-foreground)]">
          {t("Background task {{current}}/{{limit}}", {
            current: overview.active_count,
            limit: overview.limit,
          })}
        </span>
      </div>
      <ul className="divide-y divide-[color-mix(in_srgb,var(--border)_65%,transparent)]">
        {overview.tasks.map((task) => {
          const running = RUNNING.has(task.status);
          const failed = task.status === "failed";
          const cancelled = task.status === "cancelled";
          const mode = t(getModeBadgeLabel(task.capability));
          return (
            <li key={task.session_id} className="px-4 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11.5px] font-medium ${
                    failed
                      ? "border-[color-mix(in_srgb,var(--destructive)_30%,var(--border))] text-[var(--destructive)]"
                      : cancelled
                        ? "border-[var(--border)] text-[var(--muted-foreground)]"
                        : running
                          ? "border-[color-mix(in_srgb,var(--primary)_28%,var(--border))] text-[var(--primary)]"
                          : "border-[color-mix(in_srgb,var(--success)_30%,var(--border))] text-[var(--success)]"
                  }`}
                >
                  <span
                    className={`h-[7px] w-[7px] shrink-0 rounded-full ${
                      failed
                        ? "bg-[var(--destructive)]"
                        : cancelled
                          ? "bg-[var(--muted-foreground)]"
                          : running
                            ? "animate-pulse bg-[var(--primary)]"
                            : "bg-[var(--success)]"
                    }`}
                  />
                  {mode} · {t(backgroundStatusLabel(task.status))}
                </span>
                {task.stage ? (
                  <span className="text-[11.5px] text-[var(--muted-foreground)]">
                    {t("Live stage")}: {t(backgroundStageLabel(task.stage))}
                  </span>
                ) : null}
              </div>
              {failed && task.error ? (
                <p className="mt-2 text-[12.5px] text-[var(--destructive)]">{task.error}</p>
              ) : null}
              {task.summary ? (
                <p className="mt-2 line-clamp-2 text-[12.5px]">{task.summary}</p>
              ) : null}
              <div className="mt-2 flex flex-wrap gap-2">
                <button
                  type="button"
                  className="inline-flex h-[30px] items-center rounded-full px-2 text-[12px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                  onClick={() => onInspect(task.session_id)}
                >
                  {t("Inspect")}
                </button>
                {running ? (
                  <button
                    type="button"
                    className="inline-flex h-[30px] items-center rounded-full px-2 text-[12px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                    onClick={() => onCancel(task.session_id)}
                  >
                    {t("Cancel task")}
                  </button>
                ) : null}
                {failed || cancelled ? (
                  <button
                    type="button"
                    className="inline-flex h-[30px] items-center rounded-full border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium hover:bg-[var(--secondary)]"
                    onClick={() => onRetry(task.session_id)}
                    disabled={overview.active_count >= overview.limit}
                  >
                    {t("Retry")}
                  </button>
                ) : null}
                {!running ? (
                  <>
                    <button
                      type="button"
                      className="inline-flex h-[30px] items-center rounded-full border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium hover:bg-[var(--secondary)]"
                      onClick={() => onOpenArtifact(task.session_id)}
                    >
                      {t("Open artifact")}
                    </button>
                    <button
                      type="button"
                      className="inline-flex h-[30px] items-center rounded-full px-2 text-[12px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      onClick={() => onReference(task.summary || task.prompt || "")}
                    >
                      {t("Reference in chat")}
                    </button>
                  </>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
    </aside>
  );
}
