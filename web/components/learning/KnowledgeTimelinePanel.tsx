"use client";

import React, { useEffect, useRef, useState } from "react";
import { MoreHorizontal, RotateCcw, FileDiff } from "lucide-react";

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
  retentionPrefix?: string;
  stabilityUnit?: string;
}

export interface KnowledgeTimelinePanelProps {
  commits: TimelineCommitItem[];
  retention?: TimelineRetentionBadge | null;
  labels: KnowledgeTimelineLabels;
  onInspectDiff?: (commitId: string) => Promise<TimelineDiffHunk[]>;
  onRevertCommit?: (commitId: string) => Promise<void>;
}

function humanActionLabel(action: string): string {
  const key = (action || "").toLowerCase();
  if (key.includes("diagnos") || key.includes("gap")) return "错因纠偏";
  if (key.includes("model") || key.includes("promote")) return "沉淀模型卡";
  if (key.includes("retell")) return "复述对比";
  if (key.includes("fork") || key.includes("branch")) return "侧枝探索";
  if (key.includes("merge")) return "合回主线";
  if (key.includes("revert")) return "已撤销";
  if (key.includes("artifact") || key.includes("card")) return "收藏卡片";
  return "学习里程碑";
}

function formatShortDate(ts: number): string {
  if (!ts || !Number.isFinite(ts)) return "";
  try {
    const d = new Date(ts > 1e12 ? ts : ts * 1000);
    return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(
      d.getMinutes(),
    ).padStart(2, "0")}`;
  } catch {
    return "";
  }
}

export function KnowledgeTimelinePanel({
  commits,
  labels,
  onInspectDiff,
  onRevertCommit,
}: KnowledgeTimelinePanelProps) {
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [selectedCommitId, setSelectedCommitId] = useState<string | null>(null);
  const [hunks, setHunks] = useState<TimelineDiffHunk[]>([]);
  const [busyId, setBusyId] = useState<string | null>(null);
  const containerRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!openMenuId) return undefined;
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (target && containerRef.current?.contains(target)) {
        const el = target instanceof Element ? target : target.parentElement;
        if (el?.closest('[data-testid="timeline-more-menu"], [data-testid^="timeline-more-"]')) {
          return;
        }
      }
      setOpenMenuId(null);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpenMenuId(null);
    };
    document.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [openMenuId]);

  const handleInspect = async (commitId: string) => {
    setOpenMenuId(null);
    if (selectedCommitId === commitId) {
      setSelectedCommitId(null);
      setHunks([]);
      return;
    }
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
    setOpenMenuId(null);
    if (!onRevertCommit) return;
    setBusyId(commitId);
    try {
      await onRevertCommit(commitId);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section
      ref={containerRef}
      data-testid="human-learning-timeline"
      className="space-y-3"
    >
      {labels.heading ? (
        <h3 className="text-[13px] font-semibold text-[var(--foreground)]">
          {labels.heading}
        </h3>
      ) : null}

      {commits.length === 0 ? (
        <p className="rounded-xl border border-dashed border-[var(--border)] px-3.5 py-4 text-center text-[12px] text-[var(--muted-foreground)]">
          {labels.emptyState}
        </p>
      ) : (
        <ol className="space-y-2">
          {commits.map((commit) => {
            const isSelected = selectedCommitId === commit.commit_id;
            const isBusy = busyId === commit.commit_id;
            const menuOpen = openMenuId === commit.commit_id;
            const timeLabel = formatShortDate(commit.timestamp);
            const hasOverflowActions =
              Boolean(onInspectDiff) || (Boolean(onRevertCommit) && commit.action !== "revert");

            return (
              <li
                key={commit.commit_id}
                className="relative rounded-xl border border-[var(--border)] bg-[var(--background)]/55 p-3 transition-colors"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--muted-foreground)]">
                      <span className="rounded-full bg-[var(--primary)]/10 px-2 py-0.5 font-medium text-[var(--primary)]">
                        {humanActionLabel(commit.action)}
                      </span>
                      {commit.subject && commit.subject !== "general" ? (
                        <span className="truncate">{commit.subject}</span>
                      ) : null}
                      {timeLabel ? (
                        <span className="tabular-nums opacity-75">{timeLabel}</span>
                      ) : null}
                    </div>
                    <p className="mt-1.5 break-words text-[13px] leading-snug text-[var(--foreground)]">
                      {commit.summary}
                    </p>
                  </div>

                  {hasOverflowActions ? (
                    <div className="relative shrink-0">
                      <button
                        type="button"
                        disabled={isBusy}
                        aria-label="更多操作"
                        aria-expanded={menuOpen}
                        data-testid={`timeline-more-${commit.commit_id.slice(0, 8)}`}
                        onClick={() =>
                          setOpenMenuId((cur) => (cur === commit.commit_id ? null : commit.commit_id))
                        }
                        className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-40"
                      >
                        <MoreHorizontal size={14} />
                      </button>

                      {menuOpen ? (
                        <div
                          role="menu"
                          data-testid="timeline-more-menu"
                          className="absolute right-0 top-8 z-20 w-36 rounded-xl border border-[var(--border)] bg-[var(--card)] p-1 shadow-lg"
                        >
                          {onInspectDiff ? (
                            <button
                              type="button"
                              role="menuitem"
                              onClick={() => void handleInspect(commit.commit_id)}
                              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[12px] text-[var(--foreground)] hover:bg-[var(--muted)]"
                            >
                              <FileDiff size={13} />
                              <span>{labels.diffButton}</span>
                            </button>
                          ) : null}
                          {onRevertCommit && commit.action !== "revert" ? (
                            <button
                              type="button"
                              role="menuitem"
                              onClick={() => void handleRevert(commit.commit_id)}
                              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[12px] text-amber-700 hover:bg-amber-500/10 dark:text-amber-300"
                            >
                              <RotateCcw size={13} />
                              <span>{labels.revertButton}</span>
                            </button>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>

                {isSelected && hunks.length > 0 ? (
                  <div className="mt-2.5 space-y-1.5 border-t border-[var(--border)] pt-2">
                    {hunks.map((hunk) => (
                      <div
                        key={hunk.path}
                        className="rounded-lg bg-[var(--muted)]/50 px-2.5 py-2 text-[11.5px] text-[var(--muted-foreground)]"
                      >
                        <div className="flex items-center justify-between gap-2 font-medium text-[var(--foreground)]">
                          <span className="truncate">{hunk.path.split("/").pop() || hunk.path}</span>
                          <span className="shrink-0 tabular-nums text-[11px] text-[var(--muted-foreground)]">
                            +{hunk.added_lines} / -{hunk.removed_lines}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : null}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
