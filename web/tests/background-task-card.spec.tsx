import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import BackgroundTaskCard, {
  readBackgroundTasks,
} from "@/components/chat/home/BackgroundTaskCard";
import { SidebarShell } from "@/components/sidebar/SidebarShell";

initI18n("en");

vi.mock("@/hooks/useAuthStatus", () => ({
  useAuthStatus: () => ({
    enabled: false,
    authenticated: false,
    isAdmin: false,
    userId: null,
    statusAvailable: true,
    loading: false,
    learningPolicy: null,
  }),
}));
vi.mock("@/hooks/useChatWorkspaces", () => ({
  useChatWorkspaces: () => ({ workspaces: [], error: "" }),
}));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/chat",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("next/image", () => ({ default: () => null }));
vi.mock("@/context/AppShellContext", () => ({
  useAppShell: () => ({
    sidebarCollapsed: false,
    setSidebarCollapsed: vi.fn(),
  }),
}));
vi.mock("@/components/layout/AppShell", () => ({
  useSidebarDrawer: () => ({ close: vi.fn() }),
}));
vi.mock("@/hooks/useDevice", () => ({
  useDevice: () => ({ isMobile: false }),
}));
vi.mock("@/components/sidebar/VersionBadge", () => ({
  VersionBadge: () => null,
}));

describe("background task cards", () => {
  it("reads running and completed cards from parent messages", () => {
    expect(
      readBackgroundTasks([
        {
          role: "assistant",
          metadata: {
            background_task: {
              session_id: "child-1",
              turn_id: "turn-child",
              capability: "deep_research",
              status: "running",
            },
          },
        },
        {
          role: "assistant",
          metadata: {
            background_task_result: {
              session_id: "child-1",
              capability: "deep_research",
              status: "completed",
              summary: "Research finished",
            },
          },
        },
      ]),
    ).toEqual([
      expect.objectContaining({
        session_id: "child-1",
        status: "completed",
        summary: "Research finished",
      }),
    ]);
  });

  it("shows progress on the parent task card", () => {
    render(
      <BackgroundTaskCard
        task={{
          session_id: "child-1",
          turn_id: "turn-child",
          capability: "visualize",
          status: "running",
        }}
      />,
    );
    expect(screen.getByText("Visualize · Running in background")).toBeVisible();
    expect(screen.getByText("Background task 1/3")).toBeVisible();
    expect(screen.getByRole("button", { name: "View progress" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Cancel task" })).toBeVisible();
  });

  it("shows a cancelled task with retry instead of a finished card", () => {
    render(
      <BackgroundTaskCard
        task={{
          session_id: "child-2",
          capability: "visualize",
          status: "cancelled",
        }}
      />,
    );
    expect(screen.getByText("Visualize · Background task cancelled")).toBeVisible();
    expect(screen.getByRole("button", { name: "Retry" })).toBeVisible();
  });

  it("keeps hidden children out of the ordinary sidebar list", async () => {
    render(
      <SidebarShell
        showSessions
        sessions={[
          {
            id: "parent-1",
            session_id: "parent-1",
            title: "Parent chat",
            created_at: 1,
            updated_at: 1,
            message_count: 1,
            last_message: "Hello",
          },
          {
            id: "child-1",
            session_id: "child-1",
            title: "Hidden research",
            created_at: 1,
            updated_at: 1,
            message_count: 1,
            last_message: "Research",
            preferences: {
              parent_session_id: "parent-1",
              session_kind: "background_task",
            },
          },
        ]}
        onSelectSession={vi.fn()}
        onRenameSession={vi.fn()}
        onDeleteSession={vi.fn()}
        onOrganizeSession={vi.fn()}
      />,
    );
    expect(await screen.findByText("Parent chat")).toBeVisible();
    expect(screen.queryByText("Hidden research")).toBeNull();
  });
});
