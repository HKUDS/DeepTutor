import { act, render, screen, waitFor } from "@testing-library/react";
import { useEffect, useState } from "react";
import { beforeEach, expect, it, vi } from "vitest";

import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn(),
  deleteMessage: vi.fn(),
  notifySessionsChanged: vi.fn(),
}));

vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  getSession: mocks.getSession,
  deleteMessage: mocks.deleteMessage,
}));

vi.mock("@/lib/session-events", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-events")>()),
  notifySessionsChanged: mocks.notifySessionsChanged,
}));

vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    connected = true;
    connect() {}
    disconnect() {}
    setResumeState() {}
    send() {}
  },
}));

const session = {
  id: "session-pb",
  session_id: "session-pb",
  title: "PocketBase",
  created_at: 1,
  updated_at: 1,
  status: "completed" as const,
  preferences: { language: "en" },
  messages: [
    {
      id: "pb_user",
      session_id: "session-pb",
      role: "user" as const,
      content: "Why?",
      events: [],
    },
    {
      id: "pb_assistant",
      session_id: "session-pb",
      role: "assistant" as const,
      content: "Because.",
      events: [],
    },
  ],
};

function Harness() {
  const chat = useChatStateAdapter();
  const [deletedIds, setDeletedIds] = useState<string | null>(null);

  useEffect(() => {
    void chat.loadSession("session-pb");
    // The adapter owns the rest of the lifecycle.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div>
      <button
        type="button"
        disabled={
          !chat.state.messages.some((message) => message.id === "pb_user")
        }
        onClick={async () => {
          const result = await chat.deleteTurn("pb_user");
          setDeletedIds(result.deletedMessageIds.join(","));
        }}
      >
        Delete turn
      </button>
      <output data-testid="deleted-ids">{deletedIds ?? "none"}</output>
    </div>
  );
}

beforeEach(() => {
  mocks.getSession.mockReset().mockResolvedValue(session);
  mocks.deleteMessage.mockReset().mockResolvedValue({
    detachedThreadIds: [],
    deletedMessageIds: ["pb_user", "pb_assistant"],
  });
  mocks.notifySessionsChanged.mockReset();
});

it("deletes a PocketBase turn by its opaque string id", async () => {
  render(
    <ChatStateAdapterProvider>
      <Harness />
    </ChatStateAdapterProvider>,
  );

  const deleteTurnButton = screen.getByRole("button", { name: "Delete turn" });
  await waitFor(() => expect(deleteTurnButton).toBeEnabled());
  expect(mocks.getSession.mock.calls[0]?.[0]).toBe("session-pb");
  await act(async () => {
    deleteTurnButton.click();
  });

  await waitFor(() =>
    expect(screen.getByTestId("deleted-ids")).toHaveTextContent(
      "pb_user,pb_assistant",
    ),
  );
  expect(mocks.deleteMessage).toHaveBeenCalledWith("session-pb", "pb_user");
});
