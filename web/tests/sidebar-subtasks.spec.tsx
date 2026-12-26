import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import OrganizedSessionList from "@/components/sessions/OrganizedSessionList";
import type { ParallelTaskOverview, SessionSummary } from "@/lib/session-api";

initI18n("en");

function makeSession(
  id: string,
  title: string,
  preferences: Record<string, unknown> = {},
): SessionSummary {
  const now = Math.floor(Date.now() / 1000);
  return {
    id,
    session_id: id,
    title,
    last_message: "",
    status: "idle",
    message_count: 2,
    created_at: now,
    updated_at: now,
    preferences,
  } as SessionSummary;
}

const sampleOverview: ParallelTaskOverview = {
  parent_session_id: "parent-1",
  active_count: 1,
  limit: 3,
  tasks: [
    {
      session_id: "child-run",
      parent_session_id: "parent-1",
      capability: "deep_research",
      turn_id: "t-1",
      prompt: "Solid-state battery supply chain",
      stage: "researching",
      error: null,
      status: "running",
      summary: null,
      artifact_ref: null,
      updated_at: Math.floor(Date.now() / 1000) - 120,
    },
    {
      session_id: "child-done",
      parent_session_id: "parent-1",
      capability: "deep_question",
      turn_id: "t-2",
      prompt: "5 quiz questions on EV concepts",
      stage: "completed",
      error: null,
      status: "completed",
      summary: "Generated 5 verified questions",
      artifact_ref: null,
    },
    {
      session_id: "child-fail",
      parent_session_id: "parent-1",
      capability: "visualize",
      turn_id: "t-3",
      prompt: "Cost curve interactive chart",
      stage: "failed",
      error: "Provider unavailable",
      status: "failed",
      summary: null,
      artifact_ref: null,
    },
  ],
};

describe("sidebar subtask submenu", () => {
  it("renders a collapsible Subtasks submenu distinct from Side chat and without top-level task rows", () => {
    const onSelect = vi.fn();
    const onCancel = vi.fn();
    const onRetry = vi.fn();
    const onRef = vi.fn();
    const onOpenAll = vi.fn();

    render(
      <OrganizedSessionList
        sessions={[
          makeSession("parent-1", "EV Industry Analysis"),
          makeSession("side-1", "What is LFP?", {
            parent_session_id: "parent-1",
            session_kind: "selection_tutor",
          }),
          makeSession("plain-1", "Dynamic programming notes"),
        ]}
        activeSessionId="parent-1"
        backgroundTasksBySession={{ "parent-1": sampleOverview }}
        onSelect={onSelect}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onOrganize={vi.fn()}
        onCancelBackgroundTask={onCancel}
        onRetryBackgroundTask={onRetry}
        onReferenceBackgroundTask={onRef}
        onOpenBackgroundTasks={onOpenAll}
      />,
    );

    // Side chat and Subtasks coexist cleanly inside parent-1
    expect(screen.getByText("Side chat")).toBeVisible();
    expect(screen.getByText("Subtasks")).toBeVisible();
    expect(screen.getByText("3 items · running 1/3")).toBeVisible();

    // Clicking subtask row navigates to it
    fireEvent.click(screen.getByText("Solid-state battery supply chain"));
    expect(onSelect).toHaveBeenCalledWith("child-run");

    // Quick actions
    fireEvent.click(screen.getByRole("button", { name: "Cancel task" }));
    expect(onCancel).toHaveBeenCalledWith("parent-1", "child-run");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledWith("parent-1", "child-fail");

    fireEvent.click(screen.getByRole("button", { name: "Reference" }));
    expect(onRef).toHaveBeenCalledWith("parent-1", "Generated 5 verified questions");

    // Footer link opens parent overview
    fireEvent.click(screen.getByRole("button", { name: /View all subtask details/ }));
    expect(onOpenAll).toHaveBeenCalledWith("parent-1");

    // Collapsing parent-1 shows quiet pulsing 1/3 badge
    fireEvent.click(screen.getByRole("button", { name: "Hide child threads" }));
    expect(screen.getByText("1/3")).toBeVisible();
    expect(screen.queryByText("Subtasks")).toBeNull();
  });

  it("shows a plain count badge when collapsed with all subtasks settled and hides submenu for ordinary chats", () => {
    render(
      <OrganizedSessionList
        sessions={[
          makeSession("parent-2", "Fourier transforms"),
          makeSession("plain-2", "Simple chat"),
        ]}
        activeSessionId={null}
        backgroundTasksBySession={{
          "parent-2": {
            parent_session_id: "parent-2",
            active_count: 0,
            limit: 3,
            tasks: [sampleOverview.tasks[1]],
          },
        }}
        onSelect={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onOrganize={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Hide child threads" }));
    expect(screen.getByText("1")).toBeVisible();
    expect(screen.queryByText("Subtasks")).toBeNull();
  });
});
