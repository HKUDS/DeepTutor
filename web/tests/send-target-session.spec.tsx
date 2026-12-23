import { act, render, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { beforeEach, expect, it, vi } from "vitest";

import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { buildVisiblePath } from "@/lib/message-branches";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn(),
  sent: [] as Array<Record<string, unknown>>,
}));

vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  getSession: mocks.getSession,
}));

vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    connected = true;
    connect() {}
    disconnect() {}
    setResumeState() {}
    send(command: Record<string, unknown>) {
      mocks.sent.push(command);
    }
    sendAwaitingAck(command: Record<string, unknown>) {
      mocks.sent.push(command);
      return Promise.resolve(true);
    }
    cancelCurrentTurn() {
      return Promise.resolve(true);
    }
  },
}));

const session = (id: string) => ({
  id,
  session_id: id,
  title: id,
  created_at: 1,
  updated_at: 1,
  status: "completed" as const,
  active_turns: [],
  preferences: { language: "en" },
  messages: [],
});

let chat: ReturnType<typeof useChatStateAdapter> | null = null;

function Harness() {
  const adapter = useChatStateAdapter();
  useEffect(() => {
    chat = adapter;
  }, [adapter]);
  return null;
}

beforeEach(() => {
  mocks.sent.length = 0;
  mocks.getSession.mockReset().mockImplementation(async (id: string) => session(id));
  chat = null;
});

it("admits a delayed send into the session captured at click time", async () => {
  render(
    <ChatStateAdapterProvider>
      <Harness />
    </ChatStateAdapterProvider>,
  );
  await waitFor(() => expect(chat).not.toBeNull());

  await act(async () => {
    await chat!.loadSession("A");
    await chat!.loadSession("B");
  });
  expect(chat!.state.sessionId).toBe("B");

  await act(async () => {
    await (chat!.sendMessage as unknown as (...args: unknown[]) => Promise<unknown>)(
      "hello",
      [],
      undefined,
      undefined,
      undefined,
      { targetKey: "A" },
    );
  });

  const start = mocks.sent.find((command) => command.type === "start_turn");
  expect(start?.session_id).toBe("A");
});

it("pins an answer to the question's conversation across a delayed send", async () => {
  mocks.getSession.mockImplementation(async (id: string) => ({
    ...session(id),
    status: "running",
    updated_at: Date.now() / 1000,
    active_turns: [{ turn_id: "turn-" + id }],
  }));
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => {
    await chat!.loadSession("A");
    await chat!.loadSession("B");
  });
  expect(chat!.state.sessionId).toBe("B");
  await act(async () => { await chat!.submitUserReply({ text: "yes" }, "A"); });
  expect(mocks.sent.at(-1)).toMatchObject({ type: "submit_user_reply", turn_id: "turn-A" });
  expect(await chat!.submitUserReply({ text: "late" }, "missing")).toBe(false);
});

it("continues a saved transcript past an interrupted reply without rendering an empty bubble", async () => {
  const firstId = 237;
  const lastId = 992;
  const emptyReplyId = 250;
  mocks.getSession.mockImplementation(async (id: string) => ({
    ...session(id),
    messages: Array.from({ length: lastId - firstId + 1 }, (_, index) => {
      const messageId = firstId + index;
      return {
        id: messageId,
        role: index % 2 === 0 ? "user" : "assistant",
        content: messageId === emptyReplyId ? "" : `Message ${messageId}`,
        parent_message_id: index === 0 ? null : messageId - 1,
      };
    }),
  }));
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await act(async () => { await chat!.loadSession("long-session"); });

  const { messages, selectedBranches } = chat!.state;
  expect(buildVisiblePath(messages, selectedBranches).messages.map(({ id }) => id))
    .toEqual(Array.from({ length: lastId - firstId + 1 }, (_, index) => firstId + index)
      .filter((id) => id !== emptyReplyId));
  await act(async () => { await chat!.sendMessage("Continue", []); });
  expect(mocks.sent.find((command) => command.type === "start_turn"))
    .toMatchObject({ session_id: "long-session", parent_message_id: lastId });
});

it("keeps the empty state for a session with only an empty reply", async () => {
  mocks.getSession.mockResolvedValue({
    ...session("empty-session"),
    messages: [{ id: 1, role: "assistant", content: "", parent_message_id: null }],
  });
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await act(async () => { await chat!.loadSession("empty-session"); });
  expect(chat!.state.messages).toEqual([]);
});
