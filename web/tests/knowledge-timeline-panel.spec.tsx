import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  KnowledgeTimelinePanel,
  type KnowledgeTimelineLabels,
  type TimelineCommitItem,
} from "../components/learning/KnowledgeTimelinePanel";
import { MasteryTimelineSection } from "../components/learning/MasteryTimelineSection";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(() => {
  vi.restoreAllMocks();
});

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

  it("loads commits, inspects diff, and reloads after revert in MasteryTimelineSection", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/construct/timeline")) {
        return new Response(JSON.stringify({ commits: COMMITS }), { status: 200 });
      }
      if (url.includes("/construct/retention/")) {
        return new Response(
          JSON.stringify({
            retention: {
              kp_id: "physics/em/lenz-law",
              stability_days: 3.0,
              retrievability: 0.72,
              forgetting_risk: 0.28,
              is_due: false,
            },
          }),
          { status: 200 },
        );
      }
      if (url.includes("/construct/diff")) {
        return new Response(
          JSON.stringify({
            hunks: [
              {
                path: "subjects/physics/knowledge-gaps/gap-lenz.md",
                status: "modified",
                added_lines: 1,
                removed_lines: 0,
                unified_diff: "+ recorded via mastery",
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/construct/revert") && init?.method === "POST") {
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<MasteryTimelineSection subject="physics" />);

    await waitFor(() => {
      expect(
        screen.getByText("Discriminated dual-stage flux reversal blocker"),
      ).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Diff"));
    await waitFor(() => {
      expect(screen.getByText("+ recorded via mastery")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Revert"));
    await waitFor(() => {
      const revertCalls = fetchMock.mock.calls.filter(([url]) =>
        String(url).includes("/construct/revert"),
      );
      expect(revertCalls).toHaveLength(1);
    });
  });
});
