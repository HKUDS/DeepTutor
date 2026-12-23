"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TaskState } from "@/hooks/useKnowledgeProgress";
import { progressMessage, type ProgressInfo } from "@/lib/knowledge-helpers";

export type SourceSyncKind = "github" | "web" | "zotero";

export interface SourceSyncProps {
  kbName: string;
  task?: TaskState;
  progress?: ProgressInfo;
  onSyncSources?: (kbName: string, kind: SourceSyncKind) => Promise<void>;
}

export function useSourceSync(
  kind: SourceSyncKind,
  { kbName, task, progress, onSyncSources }: SourceSyncProps,
  refresh: () => Promise<void>,
  setError: (error: string | null) => void,
) {
  const [submitting, setSubmitting] = useState(false);
  const matches = task?.taskId.startsWith(`kb_sync_${kind}_`);
  const syncing = submitting || !!(matches && task?.executing);
  const settled = matches && !task?.executing ? task?.taskId : undefined;

  useEffect(() => {
    if (settled) void refresh();
  }, [settled, refresh]);

  const handleSync = async () => {
    if (!onSyncSources || submitting || task?.executing) return;
    setSubmitting(true);
    setError(null);
    try {
      await onSyncSources(kbName, kind);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return {
    syncing,
    blocked: !onSyncSources || submitting || !!task?.executing,
    handleSync,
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
