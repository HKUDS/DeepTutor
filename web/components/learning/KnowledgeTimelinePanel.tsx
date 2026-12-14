"use client";

import React, { useState } from "react";

export interface TimelineCommitItem {
  commit_id: string;
  parent_id?: string | null;
  timestamp: number;
  subject: string;
  kp_id: string;
  action: string;
  summary: string;
  changed_paths: string[];
  reverts_commit_id?: string | null;
}

export interface TimelineDiffHunk {
  path: string;
  status: "added" | "modified" | "deleted";
  added_lines: number;
  removed_lines: number;
  unified_diff: string;
}

export interface TimelineRetentionBadge {
  kp_id: string;
  stability_days: number;
  retrievability: number;
  forgetting_risk: number;
  is_due: boolean;
}

export interface KnowledgeTimelineLabels {
  heading: string;
  emptyState: string;
  diffButton: string;
  revertButton: string;
  retentionPrefix: string;
  stabilityUnit: string;
}

export interface KnowledgeTimelinePanelProps {
  commits: TimelineCommitItem[];
  retention?: TimelineRetentionBadge | null;
  labels: KnowledgeTimelineLabels;
  onInspectDiff?: (commitId: string) => Promise<TimelineDiffHunk[]>;
  onRevertCommit?: (commitId: string) => Promise<void>;
}

export function KnowledgeTimelinePanel({
  commits,
  retention,
  labels,
  onInspectDiff,
  onRevertCommit,
}: KnowledgeTimelinePanelProps) {
  const [selectedCommitId, setSelectedCommitId] = useState<string | null>(null);
  const [hunks, setHunks] = useState<TimelineDiffHunk[]>([]);
  const [busyId, setBusyId] = useState<string | null>(null);

  const handleInspect = async (commitId: string) => {
    setSelectedCommitId(commitId);
    if (!onInspectDiff) {
      setHunks([]);
      return;
    }
    setBusyId(commitId);
    try {
      const nextHunks = await onInspectDiff(commitId);
      setHunks(nextHunks);
    } finally {
      setBusyId(null);
    }
  };

  const handleRevert = async (commitId: string) => {
    if (!onRevertCommit) return;
    setBusyId(commitId);
    try {
      await onRevertCommit(commitId);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-4 space-y-4">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
          {labels.heading}
        </h3>
        {retention && (
          <div className="text-xs px-2.5 py-1 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200">
            {`${labels.retentionPrefix} ${Math.round(retention.retrievability * 100)}% · S=${retention.stability_days.toFixed(1)}${labels.stabilityUnit}`}
          </div>
        )}
      </div>

      {commits.length === 0 ? (
        <p className="text-xs text-slate-500 dark:text-slate-400">{labels.emptyState}</p>
      ) : (
        <ol className="space-y-2.5">
          {commits.map((commit) => {
            const isSelected = selectedCommitId === commit.commit_id;
            const isBusy = busyId === commit.commit_id;
            return (
              <li
                key={commit.commit_id}
                className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 space-y-2"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
                      <code className="font-mono text-[11px]">{commit.commit_id.slice(0, 8)}</code>
                      <span>{commit.subject}</span>
                      <span>{commit.action}</span>
                    </div>
                    <p className="text-sm text-slate-900 dark:text-slate-100 mt-0.5 break-words">
                      {commit.summary}
                    </p>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {onInspectDiff && (
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={() => void handleInspect(commit.commit_id)}
                        className="text-xs px-2 py-1 rounded border border-slate-300 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
                      >
                        {labels.diffButton}
                      </button>
                    )}
                    {onRevertCommit && commit.action !== "revert" && (
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={() => void handleRevert(commit.commit_id)}
                        className="text-xs px-2 py-1 rounded border border-amber-300 text-amber-800 dark:border-amber-700 dark:text-amber-200 hover:bg-amber-50 dark:hover:bg-amber-950"
                      >
                        {labels.revertButton}
                      </button>
                    )}
                  </div>
                </div>

                {isSelected && hunks.length > 0 && (
                  <div className="space-y-2 pt-2 border-t border-slate-100 dark:border-slate-800">
                    {hunks.map((hunk) => (
                      <div key={hunk.path} className="space-y-1">
                        <div className="text-[11px] font-mono text-slate-600 dark:text-slate-300">
                          {`${hunk.path} (+${hunk.added_lines} / -${hunk.removed_lines})`}
                        </div>
                        <pre className="text-[11px] font-mono overflow-x-auto rounded bg-slate-50 dark:bg-slate-950 p-2 leading-relaxed">
                          {hunk.unified_diff.split("\n").map((line, idx) => {
                            const tone = line.startsWith("+")
                              ? "text-emerald-700 dark:text-emerald-400"
                              : line.startsWith("-")
                                ? "text-rose-700 dark:text-rose-400"
                                : "text-slate-700 dark:text-slate-300";
                            return (
                              <span key={`${hunk.path}-${idx}`} className={`block ${tone}`}>
                                {line}
                              </span>
                            );
                          })}
                        </pre>
                      </div>
                    ))}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
