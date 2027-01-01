import { act, render, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  listAllSessions: vi.fn(),
  token: { value: 0 },
  sessionStatuses: {} as Record<string, unknown>,
  shellProps: [] as Array<{
    sessions?: Array<{ title: string; status?: string }>;
    loadingSessions?: boolean;
    liveSessionIds?: ReadonlySet<string>;
  }>,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock("@/lib/workspace-scope", () => ({
  activeWorkspaceId: () => "",
  navigateTask: vi.fn(),
}));

vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  listAllSessions: mocks.listAllSessions,
  deleteSession: vi.fn(),
  updateSessionTitle: vi.fn(),
  updateSessionOrganization: vi.fn(),
}));

vi.mock("@/lib/reading-workspace-api", () => ({
  fetchReadingCollectionIndex: () => Promise.resolve([]),
}));

vi.mock("@/lib/learning-api", () => ({
  fetchMasteryTopicIndex: () => Promise.resolve([]),
}));

vi.mock("@/lib/session-events", () => ({
  subscribeSessionChanges: () => () => {},
}));

vi.mock("@/lib/session-unread", () => ({
  reconcileUnread: () => {},
}));

vi.mock("@/lib/mastery-session", () => ({
  readingWorkspaceIdOf: () => "",
  sessionRoute: (session: { session_id: string }) => `/chat/${session.session_id}`,
}));

vi.mock("@/lib/learning-routes", () => ({
  readingCollectionRoute: () => "/reading",
}));

vi.mock("@/features/chat/ChatStateAdapter", () => ({
  useChatStateAdapter: () => ({
    newSession: () => {},
    configureSession: () => {},
    cancelStreamingTurn: () => {},
    selectedSessionId: null,
    sessionStatuses: mocks.sessionStatuses,
    sidebarRefreshToken: mocks.token.value,
  }),
}));

vi.mock("@/components/auth/LogoutButton", () => ({ LogoutButton: () => null }));
vi.mock("@/components/auth/AdminLink", () => ({ AdminLink: () => null }));
vi.mock("@/components/auth/ProfileLink", () => ({ ProfileLink: () => null }));

vi.mock("@/features/ui-layout/slots", () => ({
  LayoutSidebarShell: (props: {
    sessions?: Array<{ title: string; status?: string }>;
    loadingSessions?: boolean;
    liveSessionIds?: ReadonlySet<string>;
  }) => {
    mocks.shellProps.push(props);
    return null;
  },
}));

import WorkspaceSidebar from "@/components/sidebar/WorkspaceSidebar";

const row = (title: string) => ({
  session_id: "s1",
  title,
  updated_at: 1,
  created_at: 1,
  status: "completed" as const,
  preferences: {},
  content_workspace_id: "",
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

beforeEach(() => {
  mocks.listAllSessions.mockReset();
  mocks.shellProps.length = 0;
  mocks.token.value = 0;
  mocks.sessionStatuses = {};
});

it("a stale full-list response cannot overwrite the newer one", async () => {
  const first = deferred<ReturnType<typeof row>[]>();
  const second = deferred<ReturnType<typeof row>[]>();
  mocks.listAllSessions
    .mockReturnValueOnce(first.promise)
    .mockReturnValueOnce(second.promise);

  const { rerender } = render(<WorkspaceSidebar />);
  await waitFor(() => expect(mocks.listAllSessions).toHaveBeenCalledTimes(1));

  mocks.token.value = 1;
  rerender(<WorkspaceSidebar />);
  await waitFor(() => expect(mocks.listAllSessions).toHaveBeenCalledTimes(2));

  await act(async () => {
    second.resolve([row("newer list")]);
  });
  await waitFor(() =>
    expect(mocks.shellProps.at(-1)?.sessions?.[0]?.title).toBe("newer list"),
  );

  // The request that started before the refresh lands last with older data;
  // the sidebar must ignore it and keep the newer response.
  await act(async () => {
    first.resolve([row("stale list")]);
  });
  expect(mocks.shellProps.at(-1)?.sessions?.[0]?.title).toBe("newer list");
});

it("does not treat a stale runtime running status as live after the server completed it", async () => {
  mocks.sessionStatuses = {
    s1: { sessionId: "s1", status: "running", activeTurnId: "turn-old", updatedAt: 1 },
  };
  mocks.listAllSessions.mockResolvedValue([row("finished")]);

  render(<WorkspaceSidebar />);
  await waitFor(() => expect(mocks.listAllSessions).toHaveBeenCalled());
  await waitFor(() => expect(mocks.shellProps.length).toBeGreaterThan(0));
  await waitFor(() => {
    const last = mocks.shellProps.at(-1)!;
    expect(last.sessions?.[0]?.status).toBe("completed");
    expect([...(last.liveSessionIds ?? [])]).toEqual([]);
  });
});
