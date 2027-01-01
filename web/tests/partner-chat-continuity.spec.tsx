import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import MotionProvider from "@/components/common/MotionProvider";
import PartnerChat from "@/components/partners/PartnerChat";

interface MockComposerProps {
  onSend: (content: string, attachments: []) => boolean | "handled";
  restoreDraft?: { id: number; content: string; attachments: unknown[] };
  disabled?: boolean;
}

const api = vi.hoisted(() => ({
  historyPage: vi.fn(),
  sessions: vi.fn(),
  commands: vi.fn(),
  getTask: vi.fn(),
  saveTask: vi.fn(),
}));
const translate = vi.hoisted(() => (key: string, vars?: { task?: string }) => key.replace("{{task}}", vars?.task ?? ""));
const composer = vi.hoisted(() => ({ current: null as MockComposerProps | null }));
const sockets = vi.hoisted(() => ({
  instances: [] as Array<{
    emit: (frame: Record<string, unknown>) => void;
    messages: string[];
  }>,
}));

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: translate }) }));
vi.mock("@/lib/partners-api", () => ({
  getPartnerHistoryPage: api.historyPage,
  getPartnerSessions: api.sessions,
  getPartnerCommands: api.commands,
  getPartnerTask: api.getTask,
  savePartnerTask: api.saveTask,
}));
vi.mock("@/lib/reconnecting-websocket", () => {
  class MockSocket {
    connected = true;
    messages: string[] = [];
    constructor(
      _url: string,
      private handlers: {
        onOpen: () => void;
        onMessage: (event: MessageEvent) => void;
        onDisconnect: () => void;
      },
    ) {
      sockets.instances.push(this);
    }
    start() {
      this.handlers.onOpen();
      this.emit({ type: "ready" });
    }
    send(payload: string) {
      this.messages.push(payload);
      return true;
    }
    stop() {}
    wake() {}
    emit(frame: Record<string, unknown>) {
      this.handlers.onMessage({ data: JSON.stringify(frame) } as MessageEvent);
    }
    disconnect() {
      this.handlers.onDisconnect();
    }
  }
  return { ReconnectingWebSocket: MockSocket };
});
vi.mock("@/components/partners/PartnerComposer", () => ({
  PartnerComposer: (props: MockComposerProps) => {
    composer.current = props;
    return <div data-testid="composer" />;
  },
}));
vi.mock("@/features/chat/trace", () => ({ AssistantActivity: () => null }));
vi.mock("next/dynamic", () => ({
  default: () => ({ content }: { content: string }) => <span>{content}</span>,
}));
vi.mock("@/hooks/useChatAutoScroll", async () => {
  const React = await import("react");
  return {
    useChatAutoScroll: () => ({
      containerRef: React.useRef<HTMLDivElement>(null),
      shouldAutoScrollRef: React.useRef(true),
      scrollToBottom: React.useCallback(() => {}, []),
      handleScroll: React.useCallback(() => {}, []),
    }),
  };
});

const initialPage = {
  messages: [{ role: "assistant", content: "Earlier answer" }],
  start: 0,
  total: 1,
  next_before: null,
};

beforeEach(() => {
  vi.clearAllMocks();
  // A failed test may leave an unconsumed one-shot history response.
  // Reset implementations as well as call counts before the next mount.
  api.historyPage.mockReset();
  api.sessions.mockReset();
  api.commands.mockReset();
  sockets.instances.length = 0;
  composer.current = null;
  api.historyPage.mockResolvedValue(initialPage);
  api.sessions.mockResolvedValue([]);
  api.commands.mockResolvedValue([]);
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    callback(0);
    return 1;
  });
});

async function ready() {
  await waitFor(() => expect(composer.current?.disabled).toBe(false));
  // The enabled composer commits before the history-key-dependent focus
  // listener is replaced. Flush that passive effect before dispatching focus.
  await act(async () => {});
  return sockets.instances[0];
}

it("uses the partner image for history, live replies and channel drafts", async () => {
  const props = { partnerId: "ada", partnerName: "Ada", sessionKey: "web-current", emoji: "🦉" };
  const avatar = "data:image/png;base64,YWRh";
  const { rerender } = render(<PartnerChat {...props} avatar={avatar} />);
  const socket = await ready();
  expect(screen.getByText("Earlier answer")).toBeInTheDocument();
  act(() => {
    composer.current?.onSend("Question", []);
    socket.emit({ type: "user_echo", external: true, activity_id: "a1", content: "From chat" });
  });

  const images = screen.getAllByAltText("");
  expect(images).toHaveLength(3);
  for (const image of images) expect(image).toHaveAttribute("src", avatar);

  rerender(<PartnerChat {...props} />);
  expect(screen.getAllByText(props.emoji)).toHaveLength(3);
});

it.each(["turn_busy", "stale_session"])(
  "restores the rejected draft after %s and removes its optimistic row",
  async (type) => {
    const onSelectionStale = vi.fn();
    render(
      <PartnerChat
        partnerId="ada"
        partnerName="Ada"
        sessionKey="web-current"
        onSelectionStale={onSelectionStale}
      />,
    );
    const socket = await ready();
    act(() => {
      expect(composer.current?.onSend("Keep this draft", [])).toBe(true);
    });
    expect(screen.getByText("Keep this draft")).toBeInTheDocument();
    act(() => socket.emit({ type }));
    await waitFor(() => {
      expect(composer.current?.restoreDraft?.content).toBe("Keep this draft");
      expect(screen.queryByText("Keep this draft")).not.toBeInTheDocument();
    });
    expect(onSelectionStale).toHaveBeenCalledTimes(type === "stale_session" ? 1 : 0);
  },
);

it("keeps an accepted question when the turn later errors", async () => {
  render(<PartnerChat partnerId="ada" partnerName="Ada" sessionKey="web-current" />);
  const socket = await ready();
  act(() => {
    expect(composer.current?.onSend("Submitted question", [])).toBe(true);
    socket.emit({ type: "accepted", session_key: "web-current" });
    socket.emit({ type: "error", content: "Provider unavailable" });
    socket.emit({ type: "done" });
  });
  expect(screen.getByText("Submitted question")).toBeInTheDocument();
  expect(screen.getByText("Provider unavailable")).toBeInTheDocument();
  expect(composer.current?.restoreDraft).toBeUndefined();
});

it("restores a question rejected before acceptance", async () => {
  render(<PartnerChat partnerId="ada" partnerName="Ada" sessionKey="web-current" />);
  const socket = await ready();
  act(() => {
    expect(composer.current?.onSend("Invalid attachment question", [])).toBe(true);
    socket.emit({ type: "error", content: "Invalid attachments" });
  });
  expect(screen.queryByText("Invalid attachment question")).not.toBeInTheDocument();
  expect(composer.current?.restoreDraft?.content).toBe("Invalid attachment question");
});

it("clears the pending send when a turn stops so shared history can refresh", async () => {
  api.historyPage
    .mockResolvedValueOnce(initialPage)
    .mockResolvedValueOnce({
      messages: [
        { role: "assistant", content: "Earlier answer" },
        { role: "assistant", content: "Other browser answer" },
      ],
      start: 0,
      total: 2,
      next_before: null,
    });
  render(
    <PartnerChat partnerId="ada" partnerName="Ada" sessionKey="web-current" sharedAcrossBrowsers />,
  );
  const socket = await ready();
  act(() => {
    expect(composer.current?.onSend("Cancelled question", [])).toBe(true);
    socket.emit({ type: "accepted", session_key: "web-current" });
    socket.emit({ type: "stopped" });
  });
  act(() => window.dispatchEvent(new Event("focus")));
  expect(await screen.findByText("Other browser answer")).toBeInTheDocument();
});

it("keeps an optimistic send while an earlier history poll resolves", async () => {
  let resolveRefresh: ((value: typeof initialPage) => void) | undefined;
  api.historyPage
    .mockResolvedValueOnce(initialPage)
    .mockImplementationOnce(() => new Promise((resolve) => { resolveRefresh = resolve; }));
  render(
    <PartnerChat
      partnerId="ada"
      partnerName="Ada"
      sessionKey="web-current"
      sharedAcrossBrowsers
    />,
  );
  await ready();
  await act(async () => { window.dispatchEvent(new Event("focus")); });
  expect(api.historyPage).toHaveBeenCalledTimes(2);
  act(() => {
    expect(composer.current?.onSend("Optimistic question", [])).toBe(true);
  });
  await act(async () => {
    resolveRefresh?.({
      messages: [
        { role: "assistant", content: "Earlier answer" },
        { role: "assistant", content: "Other browser answer" },
      ],
      start: 0,
      total: 2,
      next_before: null,
    });
  });
  expect(screen.getByText("Optimistic question")).toBeInTheDocument();
  expect(screen.queryByText("Other browser answer")).not.toBeInTheDocument();
});

it("does not recreate the socket for an ordinary parent rerender", async () => {
  const onSelectionStale = vi.fn();
  const { rerender } = render(
    <PartnerChat
      partnerId="ada"
      partnerName="Ada"
      sessionKey="web-current"
      onSelectionStale={onSelectionStale}
    />,
  );
  await ready();
  rerender(
    <PartnerChat
      partnerId="ada"
      partnerName="Ada renamed"
      sessionKey="web-current"
      onSelectionStale={onSelectionStale}
    />,
  );
  expect(sockets.instances).toHaveLength(1);
});

it("renders scheduled triggers as events in history and live chat", async () => {
  // jsdom has no layout. Give only the historical description three lines.
  const styles = window.getComputedStyle.bind(window);
  const lineHeight = vi.spyOn(window, "getComputedStyle").mockImplementation((node) => {
    const style = styles(node);
    if (node.tagName === "P") style.lineHeight = "24px";
    return style;
  });
  const height = vi.spyOn(Element.prototype, "scrollHeight", "get").mockImplementation(function (this: Element) {
    return this.textContent === "Practice arithmetic" ? 72 : 24;
  });
  api.historyPage.mockResolvedValue({
    ...initialPage,
    total: 2,
    messages: [
      { role: "user", sender_id: "cron", content: "The scheduled time has arrived. Internal scheduler prompt\n\nReminder: Practice arithmetic" },
      { role: "assistant", content: "First reminder" },
    ],
  });
  render(<PartnerChat partnerId="ada" partnerName="Ada" sessionKey="web-current" />);
  const socket = await ready();
  expect(await screen.findByText("First reminder")).toBeInTheDocument();
  expect(screen.queryByText(/Internal scheduler prompt/)).not.toBeInTheDocument();
  const preview = screen.getByText("Practice arithmetic");
  expect(preview).toHaveClass("line-clamp-2");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

  act(() => socket.emit({
    type: "proactive", scheduled_trigger: true, session_key: "web-current", scheduled_description: "Review vocabulary", content: "New reminder",
  }));
  expect(screen.getByText("Review vocabulary")).toHaveClass("line-clamp-2");
  fireEvent.click(screen.getByRole("button", { name: "Show more" }));
  expect(preview).not.toHaveClass("line-clamp-2");
  fireEvent.click(screen.getByRole("button", { name: "Show less" }));
  expect(preview).toHaveClass("line-clamp-2");
  height.mockRestore();
  lineHeight.mockRestore();
  expect(screen.getByText("New reminder")).toBeInTheDocument();

  act(() => socket.emit({
    type: "proactive", scheduled_trigger: true, session_key: "elsewhere", content: "Unrelated reminder",
  }));
  expect(screen.queryByText("Unrelated reminder")).not.toBeInTheDocument();
});

it("opens the editor from a scheduled message and saves the existing task", async () => {
  api.historyPage.mockResolvedValue({
    ...initialPage,
    messages: [{ role: "user", sender_id: "cron", metadata: { scheduled_job_id: "job1", scheduled_description: "Old description" } }],
  });
  api.getTask.mockResolvedValue({ name: "Quiz", message: "Current description", schedule: { kind: "every", every_seconds: 3600 } });
  api.saveTask.mockResolvedValue({ id: "job1" });
  render(<PartnerChat canEditTasks partnerId="ada" partnerName="Ada" sessionKey="web-current" />, { wrapper: MotionProvider });
  fireEvent.click(await screen.findByRole("button", { name: "Scheduled task triggered" }));
  const description = await screen.findByDisplayValue("Current description");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Seconds" }));
  const interval = screen.getByRole("spinbutton", { name: "Every" });
  expect(interval).toHaveAttribute("aria-valuenow", "30");
  fireEvent.click(screen.getByRole("button", { name: "Increase Every" }));
  expect(interval).toHaveAttribute("aria-valuenow", "31");
  fireEvent.click(screen.getByRole("button", { name: "Decrease Every" }));
  expect(interval).toHaveAttribute("aria-valuenow", "30");
  fireEvent.change(interval, { target: { value: "45" } });
  fireEvent.blur(interval);
  fireEvent.change(description, { target: { value: "New description" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(api.saveTask).toHaveBeenCalledWith("ada", "web-current", {
    name: "Quiz", message: "New description", schedule: { kind: "every", every_seconds: 45 },
  }, "job1");
  expect(screen.getByText("Old description")).toBeInTheDocument();
});
