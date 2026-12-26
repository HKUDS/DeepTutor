import { act, render, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { expect, it, vi } from "vitest";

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
    send = mocks.send;
    sendAwaitingAck() {
      return Promise.resolve(true);
    }
    cancelCurrentTurn() {
      return Promise.resolve(true);
    }
  },
}));

const failedSession = (id: string) => ({
  id,
  session_id: id,
  title: `Session ${id}`,
  created_at: 1,
  updated_at: 1,
  status: "failed" as const,
  preferences: {},
  messages: [
    {
      id: 1,
      session_id: id,
      role: "user" as const,
      content: "broken prompt",
      events: [],
      metadata: {
        request_snapshot: {
          content: "broken prompt",
          enabledTools: [],
          knowledgeBases: [],
          language: "en",
        },
      },
    },
    {
      id: 2,
      session_id: id,
      role: "assistant" as const,
      content: "",
      events: [
        {
          type: "error" as const,
          source: "transport",
          stage: "",
          content: "boom",
          timestamp: 0,
          metadata: { turn_terminal: true, status: "failed", retryable: true },
        },
      ],
    },
  ],
});

const healthySession = (id: string) => ({
  id,
  session_id: id,
  title: `Session ${id}`,
  created_at: 1,
  updated_at: 1,
  status: "completed" as const,
  preferences: {},
  messages: [
    { id: 1, session_id: id, role: "user" as const, content: "hello", events: [] },
    { id: 2, session_id: id, role: "assistant" as const, content: "hi", events: [] },
  ],
});

let chat: ReturnType<typeof useChatStateAdapter> | null = null;

function Harness() {
  const adapter = useChatStateAdapter();
  useEffect(() => {
    chat = adapter;
  }, [adapter]);
  return null;
}

it("the refresh inside resendLastMessage keeps the user-selected session", async () => {
  let resolveRefresh!: (value: unknown) => void;
  const refresh = new Promise((resolve) => {
    resolveRefresh = resolve;
  });
  let call = 0;
  mocks.getSession.mockImplementation(async (id: string) => {
    call += 1;
    if (call === 1) return failedSession("A");
    if (call === 2) return healthySession("B");
    if (call === 3) {
      return { ...failedSession("A"), active_turns: [{ id: "turn-x" }] };
    }
    return refresh;
  });

  render(
    <ChatStateAdapterProvider>
      <Harness />
    </ChatStateAdapterProvider>,
  );
  await waitFor(() => expect(chat).not.toBeNull());

  await act(async () => {
    await chat!.loadSession("A");
  });
  await act(async () => {
    await chat!.loadSession("B");
  });
  expect(chat!.selectedSessionId).toBe("B");
  await act(async () => {
    expect(chat!.showCachedSession("A")).toBe(true);
  });
  expect(chat!.selectedSessionId).toBe("A");

  // The user clicks Resend on the failed reply, then opens conversation B
  // while the background refresh of A is still in flight.
  await act(async () => {
    void chat!.resendLastMessage();
    await waitFor(() => expect(mocks.getSession).toHaveBeenCalledTimes(4));
  });
  await act(async () => {
    expect(chat!.showCachedSession("B")).toBe(true);
  });
  expect(chat!.selectedSessionId).toBe("B");

  await act(async () => {
    resolveRefresh(failedSession("A"));
  });

  await waitFor(() => expect(chat!.selectedSessionId).toBe("B"));
});

it("never sends an edit to the session opened during an optimistic id refresh", async () => {
  let resolveRefresh!: (value: unknown) => void;
  const refresh = new Promise((resolve) => { resolveRefresh = resolve; });
  const sessionA = (id: number) => ({
    ...healthySession("A"),
    messages: [{
      id,
      session_id: "A",
      role: "user",
      content: "draft",
      metadata: { client_submission_id: "submission-a" },
    }],
  });
  mocks.getSession.mockReset()
    .mockResolvedValueOnce(sessionA(-123))
    .mockResolvedValueOnce(healthySession("B"))
    .mockReturnValueOnce(refresh);
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await act(async () => { await chat!.loadSession("A"); });
  await act(async () => { await chat!.loadSession("B"); });
  act(() => { chat!.showCachedSession("A"); });
  let edit!: Promise<boolean>;
  act(() => { edit = chat!.editMessage(-123, "edited in A"); });
  expect(mocks.getSession).toHaveBeenCalledTimes(3);
  act(() => { chat!.showCachedSession("B"); });
  await act(async () => {
    resolveRefresh(sessionA(11));
    await edit;
  });
  expect(chat!.selectedSessionId).toBe("B");
  expect(mocks.send).not.toHaveBeenCalledWith(
    expect.objectContaining({ type: "start_turn", session_id: "B" }),
  );
});
