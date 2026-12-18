import { act, render, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { beforeEach, expect, it, vi } from "vitest";

import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn(),
  send: vi.fn(),
}));

vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  getSession: mocks.getSession,
}));

vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    connected = true;
    replyCommand: unknown;
    connect() {}
    disconnect() {}
    setResumeState() {}
    send(command: unknown) {
      mocks.send(command);
    }
    sendAwaitingAck() {
      return Promise.resolve(true);
    }
    cancelCurrentTurn() {
      return Promise.resolve(true);
    }
  },
}));

const legacySession = {
  id: "legacy-1",
  session_id: "legacy-1",
  title: "Imported",
  created_at: 1,
  updated_at: 1,
  status: "completed" as const,
  // A legacy row in a workspace store whose preference was never written.
  preferences: {},
  messages: [
    { id: 1, session_id: "legacy-1", role: "user" as const, content: "old", events: [] },
    { id: 2, session_id: "legacy-1", role: "assistant" as const, content: "reply", events: [] },
  ],
};

let chat: ReturnType<typeof useChatStateAdapter> | null = null;

function Harness() {
  const adapter = useChatStateAdapter();
  useEffect(() => {
    chat = adapter;
  }, [adapter]);
  return null;
}

beforeEach(() => {
  window.history.replaceState(null, "", "/chat?dt_workspace=ws_a");
  mocks.getSession.mockReset().mockResolvedValue(legacySession);
  mocks.send.mockReset();
  chat = null;
});

it("keeps a workspace-store legacy session in its active workspace", async () => {
  render(
    <ChatStateAdapterProvider>
      <Harness />
    </ChatStateAdapterProvider>,
  );
  await waitFor(() => expect(chat).not.toBeNull());

  await act(async () => {
    await chat!.loadSession("legacy-1");
  });
  await waitFor(() => expect(chat!.selectedSessionId).toBe("legacy-1"));

  // The active URL scope wins over the missing legacy preference.
  expect(chat!.state.workspaceId).toBe("ws_a");

  act(() => {
    // What ChatWorkspace.startNewChat / handleSessionDeleted do.
    chat!.newSession({ workspaceId: chat!.state.workspaceId });
  });
  await act(async () => {
    await chat!.sendMessage("first message");
  });

  const start = mocks.send.mock.calls
    .map(([command]) => command)
    .find((command) => (command as { type?: string }).type === "start_turn");
  expect(start).toMatchObject({ workspace_id: "ws_a" });
});
