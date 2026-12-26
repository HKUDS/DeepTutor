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
  updateBranchSelection: vi.fn(async () => undefined),
  sent: [] as Array<Record<string, unknown>>,
}));

vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  getSession: mocks.getSession,
  updateBranchSelection: mocks.updateBranchSelection,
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
  mocks.updateBranchSelection.mockClear();
  mocks.getSession.mockReset().mockImplementation(async (id: string) => session(id));
  chat = null;
});

const forkedSession = () => ({
  ...session('A'),
  preferences: { language: 'en', selected_branches: { null: 3 } },
  messages: [
    { id: 1, session_id: 'A', role: 'user', content: 'old', parent_message_id: null, events: [], attachments: [], created_at: 1 },
    { id: 2, session_id: 'A', role: 'assistant', content: 'old answer', parent_message_id: 1, events: [], attachments: [], created_at: 2 },
    { id: 3, session_id: 'A', role: 'user', content: 'new', parent_message_id: null, events: [], attachments: [], created_at: 3 },
    { id: 4, session_id: 'A', role: 'assistant', content: 'new answer', parent_message_id: 3, events: [], attachments: [], created_at: 4 },
  ],
});

it.each([
  ['normal navigation', false, 4],
  ['temporary message navigation', true, 2],
])('sends on the visible branch during %s', async (_description, temporary, parent) => {
  mocks.getSession.mockResolvedValue(forkedSession());
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession('A'); });
  if (temporary) {
    act(() => chat!.setNavigationBranches('A', 'link-1', { null: 1 }));
    expect(chat!.state.selectedBranches.null).toBe(1);
  } else {
    expect(chat!.state.selectedBranches.null).toBe(3);
  }
  await act(async () => { await chat!.sendMessage('next'); });
  expect(mocks.sent.find(command => command.type === 'start_turn')).toMatchObject({ parent_message_id: parent });
});

it('restores saved branches when the owning message navigation ends', async () => {
  mocks.getSession.mockResolvedValue(forkedSession());
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession('A'); });
  act(() => chat!.setNavigationBranches('A', 'first', { null: 1 }));
  act(() => chat!.setNavigationBranches('A', 'second', { null: 1 }));
  act(() => chat!.setNavigationBranches('A', 'first', null));
  expect(chat!.state.selectedBranches.null).toBe(1);
  act(() => chat!.setNavigationBranches('A', 'second', null));
  expect(chat!.state.selectedBranches.null).toBe(3);
});

it('restores saved ancestors after sending from a temporary branch', async () => {
  mocks.getSession.mockResolvedValue(forkedSession());
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession('A'); });
  act(() => chat!.setNavigationBranches('A', 'link', { null: 1, '1': 2 }));
  await act(async () => { await chat!.sendMessage('next'); });
  const newUser = chat!.state.messages.find(message => message.content === 'next');
  expect(newUser?.parentMessageId).toBe(2);
  expect(chat!.state.selectedBranches.null).toBe(1);
  expect(chat!.state.selectedBranches['2']).toBe(newUser!.id);
  act(() => chat!.setNavigationBranches('A', 'link', null));
  expect(chat!.state.selectedBranches.null).toBe(3);
  expect(chat!.state.selectedBranches['2']).toBe(newUser!.id);
});

it('shows a newly created sibling even when its parent had a temporary selection', async () => {
  mocks.getSession.mockResolvedValue(forkedSession());
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession('A'); });
  act(() => chat!.setNavigationBranches('A', 'link', { null: 1 }));
  await act(async () => { await chat!.sendMessage('new sibling', undefined, undefined, undefined, undefined, { parentMessageId: null }); });
  const newUser = chat!.state.messages.find(message => message.content === 'new sibling');
  expect(chat!.state.selectedBranches.null).toBe(newUser!.id);
  act(() => chat!.setNavigationBranches('A', 'link', null));
  expect(chat!.state.selectedBranches.null).toBe(newUser!.id);
});

it('restores saved ancestors after a hidden user message starts streaming', async () => {
  mocks.getSession.mockResolvedValue(forkedSession());
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession('A'); });
  act(() => chat!.setNavigationBranches('A', 'link', { null: 1, '1': 2 }));
  await act(async () => { await chat!.sendMessage('continue', undefined, undefined, undefined, undefined, { displayUserMessage: false, persistUserMessage: false }); });
  expect(chat!.state.messages.at(-1)?.parentMessageId).toBe(2);
  expect(chat!.state.selectedBranches.null).toBe(1);
  act(() => chat!.setNavigationBranches('A', 'link', null));
  expect(chat!.state.selectedBranches.null).toBe(3);
});

it('persists only a manually chosen branch while keeping temporary ancestors temporary', async () => {
  const fork = forkedSession();
  fork.messages.push({ id: 5, session_id: 'A', role: 'assistant', content: 'other answer', parent_message_id: 1, events: [], attachments: [], created_at: 5 });
  mocks.getSession.mockResolvedValue(fork);
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession('A'); });
  act(() => chat!.setNavigationBranches('A', 'link', { null: 1, '1': 2 }));
  act(() => chat!.switchBranch(1, 5));
  expect(chat!.state.selectedBranches).toMatchObject({ null: 1, '1': 5 });
  expect(mocks.updateBranchSelection).toHaveBeenCalledWith('A', { null: 3, '1': 5 });
  act(() => chat!.setNavigationBranches('A', 'link', null));
  expect(chat!.state.selectedBranches).toMatchObject({ null: 3, '1': 5 });
});

it('lets an explicit manual choice override a temporary choice at the same parent', async () => {
  mocks.getSession.mockResolvedValue(forkedSession());
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession('A'); });
  act(() => chat!.setNavigationBranches('A', 'link', { null: 1 }));
  act(() => chat!.switchBranch(null, 3));
  expect(chat!.state.selectedBranches.null).toBe(3);
  expect(mocks.updateBranchSelection).toHaveBeenCalledWith('A', { null: 3 });
  act(() => chat!.setNavigationBranches('A', 'link', null));
  expect(chat!.state.selectedBranches.null).toBe(3);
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

const failedBranchSession = () => {
  const fork = forkedSession();
  return {
    ...fork,
    status: "failed" as const,
    preferences: { ...fork.preferences, selected_branches: { null: 1 } },
    messages: fork.messages.map(message => ({
      ...message,
      ...(message.role === "user" ? {
        metadata: { request_snapshot: { content: message.content, capability: message.id === 3 ? "visualize" : "chat", enabledTools: [], knowledgeBases: [], language: "en" } },
      } : {}),
    })),
  };
};

it("retries the resource-linked failed branch exactly once after fetching the session, without saving the temporary branch", async () => {
  mocks.getSession.mockResolvedValue(failedBranchSession());
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession("A"); });
  expect(chat!.state.selectedBranches.null).toBe(1);
  expect(chat!.state.lastTurnFailed).toBe(false);
  act(() => chat!.setNavigationBranches("A", "resource", { null: 3 }));
  expect(chat!.state.lastTurnFailed).toBe(true);
  let finish!: (value: ReturnType<typeof failedBranchSession>) => void;
  mocks.getSession.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  const before = mocks.getSession.mock.calls.length;
  let retry!: Promise<void>;
  act(() => { retry = Promise.resolve(chat!.resendLastMessage()); });
  await act(async () => { await chat!.resendLastMessage(); });
  expect(mocks.getSession).toHaveBeenCalledTimes(before + 1);
  await act(async () => { finish(failedBranchSession()); await retry; });
  expect(mocks.sent.filter(command => command.type === "regenerate")).toEqual([
    expect.objectContaining({ session_id: "A", overrides: expect.objectContaining({ replay_snapshot: true }) }),
  ]);
  expect(mocks.sent.filter(command => command.type === "start_turn")).toHaveLength(0);
  expect(chat!.state.messages.at(-1)).toMatchObject({ role: "assistant", parentMessageId: 3, capability: "visualize" });
  expect(mocks.updateBranchSelection).not.toHaveBeenCalled();
  act(() => chat!.setNavigationBranches("A", "resource", null));
  expect(chat!.state.selectedBranches.null).toBe(1);
});

it("does not regenerate a newer remote turn when the resource-linked branch changed during refresh", async () => {
  mocks.getSession.mockResolvedValue(failedBranchSession());
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await waitFor(() => expect(chat).not.toBeNull());
  await act(async () => { await chat!.loadSession("A"); });
  act(() => chat!.setNavigationBranches("A", "resource", { null: 3 }));
  const advanced = failedBranchSession();
  advanced.messages.push({ id: 5, session_id: "A", role: "user", content: "another tab", parent_message_id: 4, events: [], attachments: [], created_at: 5 });
  mocks.getSession.mockResolvedValue(advanced);
  await act(async () => { await chat!.resendLastMessage(); });
  expect(mocks.sent.filter(command => ["regenerate", "start_turn"].includes(String(command.type)))).toHaveLength(0);
  expect(mocks.updateBranchSelection).not.toHaveBeenCalled();
});
