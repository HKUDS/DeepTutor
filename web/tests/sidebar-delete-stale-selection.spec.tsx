import { act, render, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  listAllSessions: vi.fn(),
  deleteSession: vi.fn(),
  cancelStreamingTurn: vi.fn(),
  newSession: vi.fn(),
  navigateTask: vi.fn(),
  selectedSessionId: { value: "A" as string | null },
  shellProps: null as null | {
    sessions?: Array<{ title: string }>;
    onDeleteSession?: (sessionId: string) => void | Promise<void>;
  },
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/lib/workspace-scope", () => ({
  activeWorkspaceId: () => "",
  navigateTask: mocks.navigateTask,
}));
vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  listAllSessions: mocks.listAllSessions,
  deleteSession: mocks.deleteSession,
  updateSessionTitle: vi.fn(),
  updateSessionOrganization: vi.fn(),
}));
vi.mock("@/lib/reading-workspace-api", () => ({ fetchReadingCollectionIndex: () => Promise.resolve([]) }));
vi.mock("@/lib/learning-api", () => ({ fetchMasteryTopicIndex: () => Promise.resolve([]) }));
vi.mock("@/lib/session-events", () => ({ subscribeSessionChanges: () => () => {} }));
vi.mock("@/lib/session-unread", () => ({ reconcileUnread: () => {} }));
vi.mock("@/lib/mastery-session", () => ({
  readingWorkspaceIdOf: () => "",
  sessionRoute: (session: { session_id: string }) => `/chat/${session.session_id}`,
}));
vi.mock("@/lib/learning-routes", () => ({ readingCollectionRoute: () => "/reading" }));
vi.mock("@/features/chat/ChatStateAdapter", () => ({
  useChatStateAdapter: () => ({
    newSession: mocks.newSession,
    configureSession: vi.fn(),
    cancelStreamingTurn: mocks.cancelStreamingTurn,
    selectedSessionId: mocks.selectedSessionId.value,
    sessionStatuses: {},
    sidebarRefreshToken: 0,
  }),
}));
vi.mock("@/components/auth/LogoutButton", () => ({ LogoutButton: () => null }));
vi.mock("@/components/auth/AdminLink", () => ({ AdminLink: () => null }));
vi.mock("@/components/auth/ProfileLink", () => ({ ProfileLink: () => null }));
vi.mock("@/features/ui-layout/slots", () => ({
  LayoutSidebarShell: (props: typeof mocks.shellProps) => {
    mocks.shellProps = props;
    return null;
  },
}));

import WorkspaceSidebar from "@/components/sidebar/WorkspaceSidebar";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

const rowA = {
  session_id: "A",
  title: "Chat A",
  updated_at: 1,
  created_at: 1,
  status: "completed" as const,
  preferences: {},
  content_workspace_id: "",
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.selectedSessionId.value = "A";
  mocks.shellProps = null;
  mocks.listAllSessions.mockResolvedValue([rowA]);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

it("deleting an old selection does not cancel the conversation opened meanwhile", async () => {
  const deletion = deferred<void>();
  mocks.deleteSession.mockReturnValue(deletion.promise);

  const { rerender } = render(<WorkspaceSidebar />);
  await waitFor(() => expect(mocks.shellProps?.sessions?.[0]?.title).toBe("Chat A"));

  // The reader asks to delete A (selected at that moment) and immediately
  // opens a different conversation B before the server answers.
  let deleting!: Promise<void>;
  act(() => {
    deleting = Promise.resolve(mocks.shellProps!.onDeleteSession!("A"));
  });
  mocks.selectedSessionId.value = "B";
  rerender(<WorkspaceSidebar />);

  await act(async () => {
    deletion.resolve();
    await deleting;
  });

  // B is now selected; deleting A must not cancel B or eject the reader.
  expect(mocks.cancelStreamingTurn).not.toHaveBeenCalled();
  expect(mocks.newSession).not.toHaveBeenCalled();
  expect(mocks.navigateTask).not.toHaveBeenCalled();
});
