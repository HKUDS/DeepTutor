import { act, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { beforeEach, expect, it, vi } from "vitest";

import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn(),
  clients: [] as Array<{
    onEvent: (event: Record<string, unknown>) => void;
    onClose: () => void;
    disconnect: ReturnType<typeof vi.fn>;
  }>,
}));

vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  getSession: mocks.getSession,
}));

vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    connected = true;
    disconnect = vi.fn();
    onEvent: (event: Record<string, unknown>) => void;
    onClose: () => void;

    constructor(
      onEvent: (event: Record<string, unknown>) => void,
      onClose: () => void,
    ) {
      this.onEvent = onEvent;
      this.onClose = onClose;
      mocks.clients.push(this);
    }
    connect() {}
    setResumeState() {}
    send() {}
  },
}));

const session = {
  id: "session-1",
  session_id: "session-1",
  title: "Stale runner",
  created_at: 1,
  updated_at: 1,
  status: "completed" as const,
  preferences: { language: "en" },
  messages: [
    { id: 1, session_id: "session-1", role: "user" as const, content: "q", events: [] },
    { id: 2, session_id: "session-1", role: "assistant" as const, content: "a", events: [] },
  ],
};

function done() {
  return {
    type: "done",
    source: "test",
    stage: "",
    content: "",
    metadata: { turn_terminal: true, status: "completed" },
    timestamp: 1,
  };
}

function Harness() {
  const chat = useChatStateAdapter();
  useEffect(() => {
    void chat.loadSession("session-1");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <button
      type="button"
      onClick={() => {
        (chat.sendMessage as unknown as (text: string) => void)("hello");
      }}
    >
      Send
    </button>
  );
}

beforeEach(() => {
  mocks.clients.length = 0;
  mocks.getSession.mockReset().mockResolvedValue(session);
});

it("ignores a late terminal event from a replaced runner", async () => {
  render(
    <ChatStateAdapterProvider>
      <Harness />
    </ChatStateAdapterProvider>,
  );

  await waitFor(() => expect(mocks.getSession).toHaveBeenCalled());

  await act(async () => {
    screen.getByRole("button", { name: "Send" }).click();
  });
  await waitFor(() => expect(mocks.clients.length).toBe(1));

  await act(async () => {
    mocks.clients[0].onEvent(done());
  });
  await waitFor(() => expect(mocks.clients.length).toBe(1));

  await act(async () => {
    screen.getByRole("button", { name: "Send" }).click();
  });
  await waitFor(() => expect(mocks.clients.length).toBe(2));

  await act(async () => {
    // A delayed DONE from the first socket must not terminate the second
    // runner or disconnect it.
    mocks.clients[0].onEvent(done());
  });

  expect(mocks.clients[1].disconnect).not.toHaveBeenCalled();
});
