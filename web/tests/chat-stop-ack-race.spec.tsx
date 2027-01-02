import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";

const notify = vi.hoisted(() => vi.fn());
vi.mock("@/lib/notifications", () => ({ notify }));
const api = vi.hoisted(() => ({ getSession: vi.fn() }));
vi.mock("@/lib/session-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/session-api")>();
  return { ...actual, getSession: api.getSession };
});

initI18n("en");

/** Keep the real adapter and transport runtime: only the socket is fake so
 *  ACK/frame ordering matches the server contract. */
class TestSocket extends EventTarget {
  static instances: TestSocket[] = [];
  readyState = 0;
  sent: Record<string, unknown>[] = [];

  constructor() {
    super();
    TestSocket.instances.push(this);
  }

  open() {
    this.readyState = 1;
    this.dispatchEvent(new Event("open"));
  }

  send(data: string) {
    this.sent.push(JSON.parse(data));
  }

  close() {
    this.readyState = 3;
    this.dispatchEvent(new Event("close"));
  }

  frame(
    turnId: string,
    seq: number,
    type: string,
    metadata: Record<string, unknown> = {},
    content = "",
  ) {
    this.dispatchEvent(
      new MessageEvent("message", {
        data: JSON.stringify({
          protocol_version: "2.0",
          type,
          turn_id: turnId,
          session_id: "session-stop",
          seq,
          timestamp: Date.now() / 1000,
          metadata,
          content,
        }),
      }),
    );
  }
}

function Harness() {
  const { state, sendMessage, cancelStreamingTurn } = useChatStateAdapter();
  const message = state.messages.at(-1);
  return (
    <>
      <button onClick={() => sendMessage("Hello")}>Send</button>
      <button onClick={cancelStreamingTurn}>Stop</button>
      <div data-testid="streaming">{String(state.isStreaming)}</div>
      <div data-testid="status">{state.status}</div>
      <div data-testid="last-message">{message?.content ?? ""}</div>
      <div data-testid="events">{JSON.stringify(message?.events ?? [])}</div>
    </>
  );
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  TestSocket.instances = [];
  notify.mockClear();
  api.getSession.mockReset();
});

async function startTurn() {
  vi.stubGlobal("WebSocket", TestSocket);
  render(
    <ChatStateAdapterProvider>
      <Harness />
    </ChatStateAdapterProvider>,
  );
  fireEvent.click(screen.getByText("Send"));
  const socket = TestSocket.instances.at(-1)!;
  act(() => socket.open());
  await waitFor(() =>
    expect(socket.sent.some((item) => item.type === "start_turn")).toBe(true),
  );
  act(() => socket.frame("turn-stop", 1, "session"));
  await waitFor(() =>
    expect(screen.getByTestId("streaming")).toHaveTextContent("true"),
  );
  return socket;
}

function acknowledge(socket: TestSocket, commandId: unknown, accepted: boolean) {
  act(() =>
    socket.dispatchEvent(
      new MessageEvent("message", {
        data: JSON.stringify({
          protocol_version: "2.0",
          type: "command_ack",
          command_type: "cancel_turn",
          command_id: commandId,
          accepted,
          turn_id: "turn-stop",
          error_code: accepted ? "" : "turn_not_active",
          message: accepted ? "" : "Turn is not active or recoverable",
        }),
      }),
    ),
  );
}

it("keeps the socket and final content after an accepted Stop ACK", async () => {
  const socket = await startTurn();
  fireEvent.click(screen.getByText("Stop"));
  await waitFor(() =>
    expect(socket.sent.some((item) => item.type === "cancel_turn")).toBe(true),
  );
  const cancel = socket.sent.find((item) => item.type === "cancel_turn")!;

  // Accepted ACK arrives before the delayed final content and DONE.
  acknowledge(socket, cancel.command_id, true);
  expect(socket.readyState).toBe(1);
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");
  expect(notify).not.toHaveBeenCalledWith("This turn has already finished.", {
    tone: "info",
  });

  act(() => {
    socket.frame("turn-stop", 2, "content", {}, "Delayed final content");
    socket.frame("turn-stop", 3, "done", {
      status: "completed",
      user_message_id: 1,
      assistant_message_id: 2,
    });
  });
  await waitFor(() =>
    expect(screen.getByTestId("streaming")).toHaveTextContent("false"),
  );
  expect(screen.getByTestId("last-message")).toHaveTextContent(
    "Delayed final content",
  );
  expect(screen.getByTestId("status")).toHaveTextContent("completed");
  expect(screen.getByTestId("events")).not.toHaveTextContent("cancelled");
  expect(notify).toHaveBeenCalledWith("This turn has already finished.", {
    tone: "info",
  });
});

it("does not call a refused Stop finished while more live content arrives", async () => {
  api.getSession.mockResolvedValue({
    session_id: "session-stop",
    id: "session-stop",
    status: "running",
    active_turns: [{ turn_id: "turn-stop", id: "turn-stop" }],
    messages: [],
    preferences: {},
  } as never);
  const socket = await startTurn();
  fireEvent.click(screen.getByText("Stop"));
  await waitFor(() =>
    expect(socket.sent.some((item) => item.type === "cancel_turn")).toBe(true),
  );
  const cancel = socket.sent.find((item) => item.type === "cancel_turn")!;

  acknowledge(socket, cancel.command_id, false);
  await waitFor(() =>
    expect(notify).toHaveBeenCalledWith(
      "Stop wasn't confirmed. The turn is still running.",
      { tone: "info" },
    ),
  );
  expect(notify).not.toHaveBeenCalledWith("This turn has already finished.", {
    tone: "info",
  });
  expect(socket.readyState).toBe(1);
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");

  act(() => socket.frame("turn-stop", 2, "content", {}, "More live content"));
  await waitFor(() =>
    expect(screen.getByTestId("last-message")).toHaveTextContent(
      "More live content",
    ),
  );
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");
  expect(screen.getByTestId("events")).not.toHaveTextContent("cancelled");
});
