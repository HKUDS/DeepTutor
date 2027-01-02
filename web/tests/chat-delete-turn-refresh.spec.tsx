import { act, render, screen, waitFor, within } from "@testing-library/react";
import { useEffect, useState } from "react";
import { beforeEach, expect, it, vi } from "vitest";

import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { ChatMessageList } from "@/features/chat/messages";
import { initI18n } from "@/i18n/init";

initI18n("en");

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
  id: "session-1",
  session_id: "session-1",
  title: "Why fork?",
  created_at: 1,
  updated_at: 1,
  status: "completed" as const,
  preferences: { language: "en" },
  messages: [
    { id: 1, session_id: "session-1", role: "user" as const, content: "Why?", events: [] },
    {
      id: 2,
      session_id: "session-1",
      role: "assistant" as const,
      content: "Because both processes continue.",
      events: [],
    },
  ],
};

function Harness({ deleteId = 1 }: { deleteId?: number }) {
  const chat = useChatStateAdapter();
  const [detached, setDetached] = useState<string | null>(null);
  const [deletedIds, setDeletedIds] = useState<string | null>(null);

  useEffect(() => {
    void chat.loadSession("session-1");
    // The adapter owns the rest of the lifecycle.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div>
      <button
        type="button"
        onClick={async () => {
          const result = await chat.deleteTurn(deleteId);
          setDetached(result.detachedThreadIds.join(","));
          setDeletedIds(result.deletedMessageIds.join(","));
        }}
      >
        Delete turn
      </button>
      <output data-testid="remaining">{JSON.stringify(
        chat.state.messages.map(({ id, parentMessageId }) => [id, parentMessageId]),
      )}</output>
      <output data-testid="detached">{detached ?? "none"}</output>
      <output data-testid="deleted-ids">{deletedIds ?? "none"}</output>
      <ChatMessageList
        messages={chat.state.messages}
        selectedBranches={chat.state.selectedBranches}
        isStreaming={false}
        onCopyAssistantMessage={vi.fn()}
        onRegenerateMessage={vi.fn()}
        onRetryTurn={vi.fn()}
        onDeleteTurn={chat.deleteTurn}
      />
    </div>
  );
}

beforeEach(() => {
  mocks.getSession.mockReset().mockResolvedValue(session);
  mocks.deleteMessage.mockReset().mockResolvedValue({
    detachedThreadIds: ["thread-1", "thread-2"],
    deletedMessageIds: [1, 2],
  });
  mocks.notifySessionsChanged.mockReset();
});

it("returns detached thread ids and notifies every session-list subscriber", async () => {
  render(
    <ChatStateAdapterProvider>
      <Harness />
    </ChatStateAdapterProvider>,
  );

  await waitFor(() => expect(mocks.getSession.mock.calls[0]?.[0]).toBe("session-1"));
  await act(async () => {
    screen.getByRole("button", { name: "Delete turn" }).click();
  });

  await waitFor(() =>
    expect(screen.getByTestId("detached")).toHaveTextContent("thread-1,thread-2"),
  );
  expect(screen.getByTestId("deleted-ids")).toHaveTextContent("1,2");
  expect(mocks.deleteMessage).toHaveBeenCalledWith("session-1", 1);
  // useSessionThreads and the open side-chat panel both listen to this bus.
  expect(mocks.notifySessionsChanged).toHaveBeenCalledTimes(1);
});

it("uses the server's deletion receipt when the paired rows are not adjacent", async () => {
  mocks.getSession.mockResolvedValue({
    ...session,
    messages: [
      session.messages[0],
      { ...session.messages[1], id: 2, parent_message_id: null },
      { ...session.messages[1], id: 3, parent_message_id: 1 },
      { ...session.messages[0], id: 4, parent_message_id: 3 },
    ],
  });
  mocks.deleteMessage.mockResolvedValue({ detachedThreadIds: [], deletedMessageIds: [1, 3] });
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(screen.getByTestId("remaining").textContent).toContain("[4,3]"));
  await act(async () => { screen.getByRole("button", { name: "Delete turn" }).click(); });
  expect(JSON.parse(screen.getByTestId("remaining").textContent!)).toEqual([[2, null], [4, null]]);
});

it("guards A2 deletion after API hydration prunes an older blank reply to its question", async () => {
  const apiMessage = (id: number, role: "user" | "assistant", content: string, parent: number | null) => ({
    id, session_id: session.id, role, content, parent_message_id: parent, events: [],
  });
  mocks.getSession.mockResolvedValue({
    ...session,
    preferences: { ...session.preferences, selected_branches: { 3: 5 } },
    messages: [
      apiMessage(1, "user", "Q1", null),
      apiMessage(2, "assistant", "A1", 1),
      apiMessage(3, "user", "", 2),
      apiMessage(4, "assistant", "", 3),
      apiMessage(5, "assistant", "A2", 3),
    ],
  });
  const { container } = render(<ChatStateAdapterProvider><Harness deleteId={3} /></ChatStateAdapterProvider>);
  await screen.findByText("A2");
  expect(JSON.parse(screen.getByTestId("remaining").textContent!)).toEqual([[1, null], [2, 1], [3, 2], [5, 3]]);
  const reply = within(container.querySelector('[data-chat-message-id="5"]') as HTMLElement);
  expect(reply.queryByRole("button", { name: "Delete" })).toBeNull();
  expect(reply.queryByRole("button", { name: "Retry" })).toBeNull();
  await act(async () => { screen.getByRole("button", { name: "Delete turn" }).click(); });
  expect(mocks.deleteMessage).not.toHaveBeenCalled();
  expect(JSON.parse(screen.getByTestId("remaining").textContent!)).toEqual([[1, null], [2, 1], [3, 2], [5, 3]]);
});
