/** A failed partner turn looks failed, and its question can be recovered. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import PartnerArchives from "@/components/partners/PartnerArchives";
import PartnerChat from "@/components/partners/PartnerChat";

const api = vi.hoisted(() => ({ historyPage: vi.fn(), sessions: vi.fn() }));
const translate = vi.hoisted(() => (key: string) => key);
const socket = vi.hoisted(() => ({
  current: null as null | { emit: (frame: object) => void; sent: string[] },
}));

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: translate }) }));
vi.mock("@/lib/partners-api", () => ({
  getPartnerHistoryPage: api.historyPage,
  getPartnerSessions: api.sessions,
  getPartnerCommands: async () => [],
}));
vi.mock("@/lib/reconnecting-websocket", () => ({
  ReconnectingWebSocket: class {
    connected = true;
    sent: string[] = [];
    constructor(
      _url: string,
      private handlers: { onOpen: () => void; onMessage: (event: MessageEvent) => void },
    ) {
      socket.current = this;
    }
    start() {
      this.handlers.onOpen();
      this.emit({ type: "ready" });
    }
    send(payload: string) {
      this.sent.push(payload);
      return true;
    }
    stop() {}
    wake() {}
    emit(frame: object) {
      this.handlers.onMessage({ data: JSON.stringify(frame) } as MessageEvent);
    }
  },
}));
vi.mock("next/dynamic", () => ({
  default: () => ({ content }: { content: string }) => <span>{content}</span>,
}));
vi.mock("@/components/common/AssistantResponse", () => ({
  default: ({ content }: { content: string }) => <span>{content}</span>,
}));
vi.mock("@/shared/ui/Tooltip", () => ({
  default: ({ children }: { children: React.ReactNode }) => children,
}));

const FORBIDDEN = { kind: "forbidden", retryable: false };
// The activity header's key for a finished turn; English shows it as "Done".
const DONE = "DeepTutor responded.";
const QUESTION = "What is P(A)?";
const box = () => screen.getByRole("textbox") as HTMLTextAreaElement;
const questionsSent = () =>
  socket.current!.sent.map((raw) => JSON.parse(raw)).filter((frame) => frame.content);

beforeEach(() => {
  api.historyPage.mockReset().mockResolvedValue({
    messages: [],
    start: 0,
    total: 0,
    next_before: null,
  });
  api.sessions.mockReset().mockResolvedValue([]);
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    callback(0);
    return 1;
  });
  vi.stubGlobal("cancelAnimationFrame", () => {});
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function openChat(onChangeModel?: () => void) {
  render(
    <PartnerChat
      partnerId="ada"
      partnerName="Ada"
      sessionKey="web-x"
      onChangeModel={onChangeModel}
    />,
  );
  await waitFor(() => expect(box()).toBeEnabled());
  await act(async () => {});
}

function ask() {
  fireEvent.change(box(), { target: { value: QUESTION } });
  fireEvent.keyDown(box(), { key: "Enter" });
  act(() => socket.current!.emit({ type: "accepted", session_key: "web-x" }));
}

function end(frame: object) {
  act(() => {
    // Retrieval ran before the model was refused, as in the reported turn.
    for (const type of ["tool_call", "tool_result"]) {
      socket.current!.emit({
        type: "stream_event",
        event: {
          type,
          content: "rag",
          source: "chat",
          timestamp: 1,
          metadata: { call_id: "t1", trace_kind: type, tool_name: "rag" },
        },
      });
    }
    socket.current!.emit(frame);
    socket.current!.emit({ type: "done" });
  });
}

it("marks a refused turn failed, never resends it, and gives the question back", async () => {
  const onChangeModel = vi.fn();
  await openChat(onChangeModel);
  ask();
  end({ type: "content", content: "server copy", failure: FORBIDDEN });

  expect(screen.getByText("Failed")).toBeInTheDocument();
  expect(screen.queryByText(DONE)).not.toBeInTheDocument();
  expect(screen.getByText(/refused this request/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  expect(questionsSent()).toHaveLength(1);

  fireEvent.click(screen.getByRole("button", { name: "Change model" }));
  expect(onChangeModel).toHaveBeenCalledOnce();

  // Text typed meanwhile is kept behind the restored question.
  fireEvent.change(box(), { target: { value: "a new thought" } });
  fireEvent.click(screen.getByRole("button", { name: "Edit and resend" }));
  await waitFor(() => expect(box().value).toBe(`${QUESTION}\n\na new thought`));
  expect(questionsSent()).toHaveLength(1);
});

it("resends a retryable question once, when asked, and then shows success", async () => {
  await openChat();
  ask();
  end({
    type: "content",
    content: "server copy",
    failure: { kind: "unavailable", retryable: true },
  });
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(questionsSent().map((frame) => frame.content)).toEqual([QUESTION, QUESTION]);
  expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();

  end({ type: "content", content: "One half" });
  expect(screen.getByText("One half")).toBeInTheDocument();
  expect(screen.getByText(DONE)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Edit and resend" })).not.toBeInTheDocument();
});

it("labels a stopped turn as stopped, not done", async () => {
  await openChat();
  ask();
  end({ type: "stopped" });
  expect(screen.getByText("Stopped")).toBeInTheDocument();
  expect(screen.queryByText(DONE)).not.toBeInTheDocument();
});

const savedFailure = {
  messages: [
    { role: "user", content: QUESTION, channel: "web" },
    {
      role: "assistant",
      content: "server copy",
      channel: "web",
      metadata: { turn_failure: FORBIDDEN },
    },
  ],
  start: 0,
  total: 2,
  next_before: null,
};

it("restores the failure and its question after a reload", async () => {
  api.historyPage.mockResolvedValue(savedFailure);
  await openChat();
  expect(await screen.findByText("Failed")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Edit and resend" }));
  await waitFor(() => expect(box().value).toBe(QUESTION));
});

it("shows the failure in the history list and transcript", async () => {
  api.historyPage.mockResolvedValue(savedFailure);
  api.sessions.mockResolvedValue([
    {
      session_key: "web-x",
      title: QUESTION,
      message_count: 2,
      updated_at: "2026-12-27T02:00:00",
      last_message: "server copy",
      last_failure: FORBIDDEN,
    },
  ]);
  render(<PartnerArchives partnerId="ada" onToast={vi.fn()} />);
  expect(await screen.findByText(/^Failed · .*refused this request/)).toBeInTheDocument();
  expect(await screen.findByText("Failed")).toBeInTheDocument();
  expect(screen.queryByText("server copy")).not.toBeInTheDocument();
});
