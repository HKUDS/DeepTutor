"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { useTranslation } from "react-i18next";

import {
  backgroundStageLabel,
  backgroundStatusLabel,
  localizeBackgroundSummary,
} from "@/components/chat/home/background-task-labels";
import { getModeBadgeLabel } from "@/features/chat/messages/mode-badge";
import type { ParallelTaskOverview } from "@/lib/session-api";
import { browserStorage } from "@/shared/storage";
import { Tooltip } from "@/shared/ui/Tooltip";

const RUNNING = new Set(["queued", "running", "waiting_input"]);

function collapseStorageKey(parentSessionId: string): string {
  return `deeptutor.parallelDrawer.collapsed.${parentSessionId}`;
}

function readStoredCollapsed(parentSessionId: string): boolean | null {
  const raw = browserStorage.readRaw("local", collapseStorageKey(parentSessionId));
  if (raw === "1") return true;
  if (raw === "0") return false;
  return null;
}

function writeStoredCollapsed(parentSessionId: string, collapsed: boolean): void {
  browserStorage.writeRaw(
    "local",
    collapseStorageKey(parentSessionId),
    collapsed ? "1" : "0",
  );
}

function hideFinishedKey(parentSessionId: string): string {
  return `deeptutor.parallelDrawer.hideFinished.${parentSessionId}`;
}

function readHideFinished(parentSessionId: string): boolean {
  return browserStorage.readRaw("local", hideFinishedKey(parentSessionId)) === "1";
}

function writeHideFinished(parentSessionId: string, hidden: boolean): void {
  browserStorage.writeRaw(
    "local",
    hideFinishedKey(parentSessionId),
    hidden ? "1" : "0",
  );
}

export default function ParallelTaskDrawer({
  overview,
  defaultCollapsed,
  onInspect,
  onCancel,
  onRetry,
  onOpenArtifact,
  onReference,
}: {
  overview: ParallelTaskOverview;
  defaultCollapsed?: boolean;
  onInspect: (sessionId: string) => void;
  onCancel: (sessionId: string) => void | Promise<void>;
  onRetry: (sessionId: string) => void | Promise<void>;
  onOpenArtifact: (sessionId: string) => void;
  onReference: (summary: string) => void;
}) {
  const { t } = useTranslation();
  const [collapsedOverrides, setCollapsedOverrides] = useState<
    Record<string, boolean>
  >({});
  const [hideFinishedOverrides, setHideFinishedOverrides] = useState<
    Record<string, boolean>
  >({});
  const [highlighted, setHighlighted] = useState<boolean>(false);
  const [pendingTaskIds, setPendingTaskIds] = useState<Set<string>>(new Set());
  const drawerRef = useRef<HTMLElement>(null);

  const collapsed =
    collapsedOverrides[overview.parent_session_id] ??
    readStoredCollapsed(overview.parent_session_id) ??
    (defaultCollapsed ?? overview.active_count === 0);
  const hideFinished =
    hideFinishedOverrides[overview.parent_session_id] ??
    readHideFinished(overview.parent_session_id);

  useEffect(() => {
    const onExpand = (event: Event) => {
      const detail = (event as CustomEvent<{ parentSessionId?: string }>).detail;
      if (!detail?.parentSessionId || detail.parentSessionId === overview.parent_session_id) {
        writeStoredCollapsed(overview.parent_session_id, false);
        setCollapsedOverrides((prev) => ({
          ...prev,
          [overview.parent_session_id]: false,
        }));
        setHighlighted(true);
        window.setTimeout(() => setHighlighted(false), 1200);
        window.requestAnimationFrame(() => {
          drawerRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        });
      }
    };
    window.addEventListener("deeptutor:expand-parallel-drawer", onExpand);
    return () => window.removeEventListener("deeptutor:expand-parallel-drawer", onExpand);
  }, [overview.parent_session_id]);

  const toggleCollapsed = () => {
    const next = !collapsed;
    writeStoredCollapsed(overview.parent_session_id, next);
    setCollapsedOverrides((prev) => ({
      ...prev,
      [overview.parent_session_id]: next,
    }));
  };

  if (!overview.tasks.length) return null;
  const limitReached = overview.active_count >= overview.limit;
  const finishedCount = overview.tasks.filter((task) => !RUNNING.has(task.status)).length;
  const canToggleFinished = finishedCount > 0;
  const visibleTasks =
    canToggleFinished && hideFinished
      ? overview.tasks.filter((task) => RUNNING.has(task.status))
      : overview.tasks;

  const runTaskAction = (sessionId: string, fn: (id: string) => void | Promise<void>) => {
    if (pendingTaskIds.has(sessionId)) return;
    const result = fn(sessionId);
    if (result && typeof (result as Promise<void>).finally === "function") {
      setPendingTaskIds((prev) => new Set(prev).add(sessionId));
      void (result as Promise<void>).finally(() => {
        setPendingTaskIds((prev) => {
          const next = new Set(prev);
          next.delete(sessionId);
          return next;
        });
      });
    }
  };
  return (
    <aside
      ref={drawerRef}
      aria-label={t("Parallel tasks")}
      className={`mx-auto mb-2 flex max-h-[min(46vh,380px)] w-full max-w-[960px] flex-col overflow-hidden rounded-xl border bg-[var(--card)] text-[13px] text-[var(--foreground)] transition-shadow duration-300 ${
        highlighted
          ? "border-[var(--primary)] shadow-[0_0_0_2px_color-mix(in_srgb,var(--primary)_22%,transparent)]"
          : "border-[var(--border)]"
      }`}
    >
      <button
        type="button"
        aria-expanded={!collapsed}
        onClick={toggleCollapsed}
        className={`flex w-full shrink-0 items-center justify-between gap-2 bg-[color-mix(in_srgb,var(--secondary)_60%,var(--card))] px-4 py-2 text-left transition-colors hover:bg-[color-mix(in_srgb,var(--secondary)_85%,var(--card))] ${
          collapsed
            ? ""
            : "border-b border-[color-mix(in_srgb,var(--border)_65%,transparent)]"
        }`}
      >
        <span className="inline-flex items-center gap-2 font-medium">
          {collapsed && overview.active_count > 0 ? (
            <span className="h-[6px] w-[6px] shrink-0 animate-pulse rounded-full bg-[var(--primary)]" />
          ) : null}
          <span>{t("Parallel tasks")}</span>
          <ChevronDown
            size={14}
            strokeWidth={2}
            className={`shrink-0 text-[var(--muted-foreground)] transition-transform duration-150 ${
              collapsed ? "-rotate-90" : ""
            }`}
          />
        </span>
        <span className="text-[11.5px] tabular-nums text-[var(--muted-foreground)]">
          {t("Background task {{current}}/{{limit}}", {
            current: overview.active_count,
            limit: overview.limit,
          })}
        </span>
      </button>
      {collapsed ? null : (
        <>
          {canToggleFinished ? (
            <div className="flex shrink-0 items-center justify-end border-b border-[color-mix(in_srgb,var(--border)_45%,transparent)] px-4 py-1">
              <button
                type="button"
                onClick={() => {
                  const next = !hideFinished;
                  writeHideFinished(overview.parent_session_id, next);
                  setHideFinishedOverrides((prev) => ({
                    ...prev,
                    [overview.parent_session_id]: next,
                  }));
                }}
                className="text-[11px] font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              >
                {hideFinished
                  ? t("Show finished ({{count}})", { count: finishedCount })
                  : t("Hide finished")}
              </button>
            </div>
          ) : null}
          {visibleTasks.length === 0 && canToggleFinished ? (
            <div className="px-4 py-2.5 text-[12px] text-[var(--muted-foreground)]">
              {t("All finished tasks are hidden.")}
            </div>
          ) : null}
          <ul className="min-h-0 flex-1 divide-y divide-[color-mix(in_srgb,var(--border)_65%,transparent)] overflow-y-auto overscroll-contain">
            {visibleTasks.map((task) => {
              const isPending = pendingTaskIds.has(task.session_id);
            const running = RUNNING.has(task.status);
            const failed = task.status === "failed";
            const cancelled = task.status === "cancelled";
            const mode = t(getModeBadgeLabel(task.capability));
            const promptText = task.prompt?.trim() || "";
            const showPrompt =
              Boolean(promptText) &&
              promptText !== (task.summary?.trim() || "");
            return (
              <li key={task.session_id} className="px-4 py-2.5">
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
                  {task.stage && running ? (
                    <span className="text-[11.5px] text-[var(--muted-foreground)]">
                      {t("Live stage")}: {t(backgroundStageLabel(task.stage))}
                    </span>
                  ) : null}
                </div>
                {showPrompt ? (
                  <p
                    title={promptText}
                    className="mt-1.5 truncate text-[12.5px] font-medium text-[var(--foreground)]"
                  >
                    {promptText}
                  </p>
                ) : null}
                {failed && task.error ? (
                  <p className="mt-1.5 text-[12.5px] text-[var(--destructive)]">
                    {task.error}
                  </p>
                ) : null}
                {task.summary ? (
                  <p className="mt-1.5 line-clamp-2 text-[12.5px] text-[var(--muted-foreground)]">
                    {localizeBackgroundSummary(task.summary, mode, task.status, t)}
                  </p>
                ) : null}
                <div className="mt-2 flex flex-wrap gap-2">
                  {running || failed || cancelled ? (
                    <button
                      type="button"
                      className="inline-flex h-[30px] items-center rounded-full px-2 text-[12px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      onClick={() => onInspect(task.session_id)}
                    >
                      {running ? t("View progress") : t("Inspect")}
                    </button>
                  ) : null}
                  {running ? (
                    <button
                      type="button"
                      disabled={isPending}
                      className="inline-flex h-[30px] items-center rounded-full px-2 text-[12px] text-[var(--muted-foreground)] hover:text-[var(--destructive)] disabled:opacity-45"
                      onClick={() => runTaskAction(task.session_id, onCancel)}
                    >
                      {t("Cancel task")}
                    </button>
                  ) : null}
                  {failed || cancelled ? (
                    (() => {
                      const retryBtn = (
                        <button
                          type="button"
                          className="inline-flex h-[30px] items-center rounded-full border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium hover:bg-[var(--secondary)] disabled:cursor-not-allowed disabled:opacity-45"
                          onClick={() => runTaskAction(task.session_id, onRetry)}
                          disabled={limitReached || isPending}
                        >
                          {t("Retry")}
                        </button>
                      );
                      return limitReached ? (
                        <Tooltip
                          label={t(
                            "Background task limit reached ({{limit}}/{{limit}})",
                            { limit: overview.limit },
                          )}
                        >
                          {retryBtn}
                        </Tooltip>
                      ) : (
                        retryBtn
                      );
                    })()
                  ) : null}
                  {!running && !failed && !cancelled ? (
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
                        onClick={() =>
                          onReference(
                            localizeBackgroundSummary(
                              task.summary,
                              mode,
                              task.status,
                              t,
                            ) ||
                              task.prompt ||
                              "",
                          )
                        }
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
        </>
      )}
    </aside>
  );
}
