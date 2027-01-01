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
  clients: [] as Array<{ emit: (event: unknown) => void }>,
}));

vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  getSession: mocks.getSession,
}));

vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    connected = true;
    replyCommand: unknown;
    constructor(onEvent: (event: unknown) => void) {
      mocks.clients.push({ emit: onEvent });
    }
    connect() {}
    disconnect() {}
    setResumeState() {}
    send(command: unknown) {
      mocks.send(command);
    }
    sendAwaitingAck(command: unknown) {
      mocks.send(command);
      return Promise.resolve(true);
    }
    cancelCurrentTurn() {
      return Promise.resolve(true);
    }
  },
}));

const parkedSession = {
  id: "parked",
  session_id: "parked",
  title: "Waiting",
  created_at: 1,
  updated_at: 1,
  status: "waiting_input" as const,
  active_turns: [{ turn_id: "t1", id: "t1" }],
  preferences: {},
  messages: [
    {
      id: 1,
      session_id: "parked",
      role: "user" as const,
      content: "start",
      events: [],
    },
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
  window.history.replaceState(null, "", "/chat/parked");
  mocks.getSession.mockReset().mockResolvedValue(parkedSession);
  mocks.send.mockReset();
  mocks.clients.length = 0;
  chat = null;
});

it("keeps the ask_user card through a parked-session revalidation", async () => {
  render(
    <ChatStateAdapterProvider>
      <Harness />
    </ChatStateAdapterProvider>,
  );
  await waitFor(() => expect(chat).not.toBeNull());

  await act(async () => {
    await chat!.loadSession("parked");
  });
  expect(chat!.state.isStreaming).toBe(false);

  const client = mocks.clients[0];
  await act(async () => {
    client.emit({
      type: "tool_result",
      source: "ask_user",
      stage: "",
      content: "",
      turn_id: "t1",
      seq: 1,
      timestamp: 0,
      metadata: {
        tool_call_id: "call-1",
        ask_user: {
          questions: [{ id: "q1", prompt: "Continue?", options: [{ label: "Yes" }] }],
        },
      },
    });
  });
  const withCard = chat!.state.messages.at(-1);
  expect(withCard?.role).toBe("assistant");
  expect(
    (withCard?.events ?? []).some((event) => event.type === "tool_result"),
  ).toBe(true);

  await act(async () => {
    expect(chat!.showCachedSession("parked")).toBe(true);
    await chat!.loadSession("parked", { revalidate: true });
  });

  const revalidated = chat!.state.messages.at(-1);
  expect(revalidated?.role).toBe("assistant");
  expect(
    (revalidated?.events ?? []).some((event) => event.type === "tool_result"),
  ).toBe(true);

  await act(async () => {
    expect(await chat!.submitUserReply({ text: "Yes" })).toBe(true);
  });
  expect(
    mocks.send.mock.calls.some(
      ([command]) => (command as { type?: string }).type === "submit_user_reply",
    ),
  ).toBe(true);
});

it("refreshes a parked question answered from another tab", async () => {
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession("parked"); });
  mocks.getSession.mockResolvedValue({
    ...parkedSession,
    status: "completed",
    active_turns: [],
    messages: [
      ...parkedSession.messages,
      { id: 2, session_id: "parked", role: "assistant", parent_message_id: 1,
        content: "Answered elsewhere", events: [] },
    ],
  });
  await act(async () => { await chat!.loadSession("parked", { revalidate: true }); });
  expect(chat!.state.messages.at(-1)?.content).toBe("Answered elsewhere");
  expect(await chat!.submitUserReply({ text: "stale" })).toBe(false);
});
