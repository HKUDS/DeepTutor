import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import ParallelTaskDrawer from "@/components/chat/home/ParallelTaskDrawer";

initI18n("en");

const overview = {
  parent_session_id: "parent-1",
  active_count: 2,
  limit: 3,
  tasks: [
    {
      session_id: "child-run",
      capability: "visualize",
      status: "running",
      stage: "generating",
      turn_id: "turn-run",
    },
    {
      session_id: "child-fail",
      capability: "deep_question",
      status: "failed",
      error: "provider unavailable",
      prompt: "quiz me later",
    },
    {
      session_id: "child-done",
      capability: "deep_research",
      status: "completed",
      summary: "Research summary",
    },
  ],
};

describe("parallel task drawer", () => {
  it("shows count, live stage, and targeted actions", () => {
    const onCancel = vi.fn();
    const onRetry = vi.fn();
    const onOpenArtifact = vi.fn();
    const onReference = vi.fn();
    render(
      <ParallelTaskDrawer
        overview={overview}
        onInspect={vi.fn()}
        onCancel={onCancel}
        onRetry={onRetry}
        onOpenArtifact={onOpenArtifact}
        onReference={onReference}
      />,
    );
    expect(screen.getByText("Background task 2/3")).toBeVisible();
    expect(screen.getByText("Live stage: Generating")).toBeVisible();
    expect(screen.getByText("Visualize · Running")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Cancel task" }));
    expect(onCancel).toHaveBeenCalledWith("child-run");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledWith("child-fail");
    fireEvent.click(screen.getAllByRole("button", { name: "Open artifact" })[1]);
    expect(onOpenArtifact).toHaveBeenCalledWith("child-done");
    fireEvent.click(screen.getAllByRole("button", { name: "Reference in chat" })[1]);
    expect(onReference).toHaveBeenCalledWith("Research summary");
  });
});
