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
  diffButton: "Inspect changes",
  revertButton: "Undo record",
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
  it("hides raw git hashes and inline red/green diffs, tucking inspect/undo into the overflow menu", async () => {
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
        labels={LABELS}
        onInspectDiff={onInspectDiff}
        onRevertCommit={onRevertCommit}
      />,
    );

    expect(screen.getByText("Learning Timeline")).toBeInTheDocument();
    expect(screen.getByText("错因纠偏")).toBeInTheDocument();
    // Never expose raw git commit hash or raw code diff lines
    expect(screen.queryByText("abcdef12")).not.toBeInTheDocument();
    expect(screen.queryByText("- old")).not.toBeInTheDocument();

    // Open overflow menu for inspect & undo
    fireEvent.click(screen.getByTestId("timeline-more-abcdef12"));
    fireEvent.click(screen.getByText("Inspect changes"));
    await waitFor(() => {
      expect(onInspectDiff).toHaveBeenCalledWith("abcdef1234567890");
      expect(screen.getByText("gap-lenz.md")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByTestId("timeline-more-abcdef12"));
    fireEvent.click(screen.getByText("Undo record"));
    await waitFor(() => {
      expect(onRevertCommit).toHaveBeenCalledWith("abcdef1234567890");
    });
  });

  it("surfaces subject-scoped model cards, gap cards, retell comparisons, and footprints in MasteryTimelineSection", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/construct/timeline")) {
        return new Response(JSON.stringify({ commits: COMMITS }), { status: 200 });
      }
      if (url.includes("/construct/cards?kind=models")) {
        return new Response(
          JSON.stringify({
            cards: [
              {
                model_id: "m-lenz",
                title: "楞次定律判方向四步模型",
                subject: "physics",
                one_sentence: "先看原磁场方向，再判磁通增减，确定感应磁场，最后用右手螺旋。",
                common_traps: ["把阻碍变化误解成阻止变化"],
              },
              {
                model_id: "m-chem",
                title: "化学平衡移动",
                subject: "chemistry",
                one_sentence: "不应泄露到物理路径中",
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/construct/cards?kind=gaps")) {
        return new Response(
          JSON.stringify({
            cards: [
              {
                gap_id: "g-lenz",
                subject: "physics",
                observable_problem: "感应电流方向总是反着判",
                hypotheses: [{ hypothesis: "混淆了原磁场方向与磁通变化方向" }],
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/vibe/artifacts")) {
        return new Response(
          JSON.stringify({
            artifacts: [
              {
                id: "art-retell-1",
                title: "楞次定律 · 费曼复述",
                subject: "physics",
                kp_id: "",
                layer: "L3_retell",
                kind: "retell-diff",
                terms: [],
                steps: [],
                branch_name: "main",
                parent_artifact_ids: [],
                created_at: 1700000000,
                content: JSON.stringify({
                    is_mastered: false,
                    learner_model: {
                      role: "learner",
                      title: "你的模型",
                      nodes: [
                        {
                          node_id: "n1",
                          slot_index: 0,
                          label: "直接反向",
                          status: "error",
                          color: "red",
                          border_style: "solid",
                          is_empty_box: false,
                          note: "",
                          expected_label: "增反减同",
                        },
                      ],
                    },
                    corrected_model: {
                      role: "corrected",
                      title: "修正模型",
                      nodes: [
                        {
                          node_id: "c1",
                          slot_index: 0,
                          label: "增反减同",
                          status: "corrected",
                          color: "yellow",
                          border_style: "solid",
                          is_empty_box: false,
                          note: "",
                          expected_label: "增反减同",
                        },
                      ],
                    },
                    error_count: 1,
                    missing_count: 0,
                    matched_count: 0,
                    summary: "",
                }),
                metadata: { is_mastered: false, error_count: 1 },
              },
            ],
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

    // Models tab: shows physics model card, hides chemistry leak, offers 3-min voice check
    await waitFor(() => {
      expect(screen.getByText("楞次定律判方向四步模型")).toBeInTheDocument();
    });
    expect(screen.queryByText("化学平衡移动")).not.toBeInTheDocument();
    expect(screen.getByTestId("ledger-voice-quiz-button")).toBeInTheDocument();

    // Gaps & Retell tab: surfaces differential diagnosis + retell dual-diagram card
    fireEvent.click(screen.getByTestId("ledger-tab-gaps"));
    expect(screen.getByText("感应电流方向总是反着判")).toBeInTheDocument();
    expect(screen.getByText("楞次定律 · 费曼复述")).toBeInTheDocument();
    expect(screen.getByText("增反减同")).toBeInTheDocument();

    // Footprints tab: subject-filtered timeline + overflow menu undo
    fireEvent.click(screen.getByTestId("ledger-tab-timeline"));
    expect(
      screen.getByText("Discriminated dual-stage flux reversal blocker"),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("timeline-more-abcdef12"));
    fireEvent.click(screen.getByText("Undo record"));
    await waitFor(() => {
      const revertCalls = fetchMock.mock.calls.filter(([url]) =>
        String(url).includes("/construct/revert"),
      );
      expect(revertCalls).toHaveLength(1);
    });
  });
});
