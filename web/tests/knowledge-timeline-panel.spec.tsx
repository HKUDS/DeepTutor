import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  KnowledgeTimelinePanel,
  type KnowledgeTimelineLabels,
  type TimelineCommitItem,
} from "../components/learning/KnowledgeTimelinePanel";

const LABELS: KnowledgeTimelineLabels = {
  heading: "Learning Timeline",
  emptyState: "No commits yet",
  diffButton: "Diff",
  revertButton: "Revert",
  retentionPrefix: "R(t)",
  stabilityUnit: "d",
};

const COMMITS: TimelineCommitItem[] = [
  {
    commit_id: "abcdef1234567890",
    parent_id: null,
    timestamp: 1700000000,
    subject: "physics",
    kp_id: "physics/em/lenz-law",
    action: "diagnose-gap",
    summary: "Discriminated dual-stage flux reversal blocker",
    changed_paths: ["subjects/physics/knowledge-gaps/gap-lenz.md"],
  },
];

describe("KnowledgeTimelinePanel", () => {
  it("renders commits, retention badge, diff hunks, and triggers revert", async () => {
    const onInspectDiff = vi.fn(async () => [
      {
        path: "subjects/physics/knowledge-gaps/gap-lenz.md",
        status: "modified" as const,
        added_lines: 2,
        removed_lines: 1,
        unified_diff: "- old\n+ new",
      },
    ]);
    const onRevertCommit = vi.fn(async () => {});

    render(
      <KnowledgeTimelinePanel
        commits={COMMITS}
        retention={{
          kp_id: "physics/em/lenz-law",
          stability_days: 4.5,
          retrievability: 0.86,
          forgetting_risk: 0.14,
          is_due: false,
        }}
        labels={LABELS}
        onInspectDiff={onInspectDiff}
        onRevertCommit={onRevertCommit}
      />,
    );

    expect(screen.getByText("Learning Timeline")).toBeInTheDocument();
    expect(screen.getByText("R(t) 86% · S=4.5d")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Diff"));
    await waitFor(() => {
      expect(onInspectDiff).toHaveBeenCalledWith("abcdef1234567890");
      expect(screen.getByText("+ new")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Revert"));
    await waitFor(() => {
      expect(onRevertCommit).toHaveBeenCalledWith("abcdef1234567890");
    });
  });
});
