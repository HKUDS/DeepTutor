"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { apiFetch, apiUrl } from "@/lib/api";
import {
  KnowledgeTimelinePanel,
  type TimelineCommitItem,
  type TimelineDiffHunk,
  type TimelineRetentionBadge,
} from "@/components/learning/KnowledgeTimelinePanel";

export interface MasteryTimelineSectionProps {
  subject?: string;
  limit?: number;
}

async function fetchTimelineSnapshot(
  subject: string | undefined,
  limit: number,
): Promise<{
  commits: TimelineCommitItem[];
  retention: TimelineRetentionBadge | null;
}> {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (subject) qs.set("subject", subject);
  const res = await apiFetch(
    apiUrl(`/api/mastery-paths/construct/timeline?${qs.toString()}`),
  );
  if (!res.ok) {
    throw new Error("timeline_load_failed");
  }
  const data = (await res.json()) as { commits?: TimelineCommitItem[] };
  const commits = Array.isArray(data.commits) ? data.commits : [];

  const firstKp = commits.find((item) => item.kp_id)?.kp_id;
  let retention: TimelineRetentionBadge | null = null;
  if (firstKp) {
    const retRes = await apiFetch(
      apiUrl(
        `/api/mastery-paths/construct/retention/${encodeURIComponent(firstKp)}`,
      ),
    );
    if (retRes.ok) {
      const retData = (await retRes.json()) as {
        retention?: TimelineRetentionBadge;
      };
      retention = retData.retention ?? null;
    }
  }
  return { commits, retention };
}

export function MasteryTimelineSection({
  subject,
  limit = 20,
}: MasteryTimelineSectionProps) {
  const { t } = useTranslation();
  const [commits, setCommits] = useState<TimelineCommitItem[]>([]);
  const [retention, setRetention] = useState<TimelineRetentionBadge | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    async function run() {
      try {
        const snapshot = await fetchTimelineSnapshot(subject, limit);
        if (cancelled) return;
        setCommits(snapshot.commits);
        setRetention(snapshot.retention);
        setError(null);
      } catch {
        if (!cancelled) {
          setError(t("Failed to load learning timeline."));
        }
      }
    }
    void run();
    return () => {
      cancelled = true;
    };
  }, [limit, reloadNonce, subject, t]);

  const handleInspectDiff = useCallback(
    async (commitId: string): Promise<TimelineDiffHunk[]> => {
      const qs = new URLSearchParams({ commit_id: commitId });
      const res = await apiFetch(
        apiUrl(`/api/mastery-paths/construct/diff?${qs.toString()}`),
      );
      if (!res.ok) return [];
      const data = (await res.json()) as { hunks?: TimelineDiffHunk[] };
      return Array.isArray(data.hunks) ? data.hunks : [];
    },
    [],
  );

  const handleRevertCommit = useCallback(
    async (commitId: string): Promise<void> => {
      const res = await apiFetch(apiUrl("/api/mastery-paths/construct/revert"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          commit_id: commitId,
          reason: "Reverted from mastery timeline panel",
        }),
      });
      if (res.ok) {
        setReloadNonce((n) => n + 1);
      }
    },
    [],
  );

  return (
    <div className="space-y-2">
      {error && (
        <p className="text-xs text-rose-600 dark:text-rose-400">{error}</p>
      )}
      <KnowledgeTimelinePanel
        commits={commits}
        retention={retention}
        labels={{
          heading: t("Learning timeline"),
          emptyState: t("No learning timeline commits yet."),
          diffButton: t("Diff"),
          revertButton: t("Revert"),
          retentionPrefix: t("Retention"),
          stabilityUnit: t("d"),
        }}
        onInspectDiff={handleInspectDiff}
        onRevertCommit={handleRevertCommit}
      />
    </div>
  );
}
