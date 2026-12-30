"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TaskState } from "@/hooks/useKnowledgeProgress";
import { OutcomeUnknownError } from "@/features/knowledge/model/outcome";
import {
  lastSyncTimes,
  type ListedSource,
  type SourceChange,
} from "@/features/knowledge/model/source-change";
import { progressMessage, type ProgressInfo } from "@/lib/knowledge-helpers";
import type { useSourceChanges } from "./SourceChanges";

export type SourceSyncKind = "github" | "web" | "zotero";

export interface SourceSyncProps {
  kbName: string;
  task?: TaskState;
  progress?: ProgressInfo;
  onSyncSources?: (kbName: string, kind: SourceSyncKind) => Promise<void>;
  /** Reload the knowledge base, so a sync the server did start shows up. */
  onReload?: () => Promise<void>;
}

export function useSourceSync<S extends ListedSource>(
  kind: SourceSyncKind,
  { kbName, task, progress, onSyncSources, onReload }: SourceSyncProps,
  sources: S[],
  refresh: () => Promise<unknown>,
  setError: (error: string | null) => void,
  {
    check,
    dismiss,
  }: Pick<ReturnType<typeof useSourceChanges<S>>, "check" | "dismiss">,
) {
  const [submitting, setSubmitting] = useState(false);
  const matches = task?.taskId.startsWith(`kb_sync_${kind}_`);
  const running = !!(matches && task?.executing);
  const syncing = submitting || running;
  const settled = matches && !task?.executing ? task?.taskId : undefined;

  useEffect(() => {
    if (settled) void refresh();
  }, [settled, refresh]);

  // Live progress answers whether the sync started.
  useEffect(() => {
    if (running) dismiss("");
  }, [running, dismiss]);

  const checkChange = async (change: SourceChange<S>) => {
    const state = await check(change);
    // Offline, a reload would raise the page's own error over this notice.
    if (change.action === "sync" && state !== "unreachable") void onReload?.();
    return state;
  };

  const handleSync = async () => {
    if (!onSyncSources || submitting || task?.executing) return;
    setSubmitting(true);
    setError(null);
    dismiss("");
    try {
      await onSyncSources(kbName, kind);
    } catch (err) {
      if (err instanceof OutcomeUnknownError) {
        void checkChange({
          action: "sync",
          name: "",
          syncedAt: lastSyncTimes(sources),
        });
      } else {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setSubmitting(false);
    }
  };

  return {
    syncing,
    blocked: !onSyncSources || submitting || !!task?.executing,
    handleSync,
    checkChange,
    snapshot: matches && progress?.task_id === task?.taskId ? progress : undefined,
  };
}

/** KbTaskLogs above the tabs owns the shared live bar and detailed log. */
export function SourceSyncSummary({ snapshot }: { snapshot?: ProgressInfo }) {
  const { t } = useTranslation();
  if (!snapshot) return null;
  const failed = snapshot.results?.filter((result) => !result.ok) ?? [];
  return (
    <div
      role="status"
      className="space-y-1 break-words text-xs text-[var(--muted-foreground)]"
    >
      <p>{progressMessage(snapshot, t)}</p>
      {failed.map((result) => (
        <p key={result.source_id} className="text-red-600 dark:text-red-400">
          {result.source}: {result.error}
        </p>
      ))}
    </div>
  );
}
