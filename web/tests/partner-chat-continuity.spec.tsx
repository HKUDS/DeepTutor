import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import MotionProvider from "@/components/common/MotionProvider";
import PartnerChat from "@/components/partners/PartnerChat";
import StudyCompanion from "@/components/partners/StudyCompanion";

interface MockComposerProps {
  onSend: (content: string, attachments: []) => boolean | "handled";
  restoreDraft?: { id: number; content: string; attachments: unknown[] };
  disabled?: boolean;
  canSteer?: boolean;
  streaming?: boolean;
}

const api = vi.hoisted(() => ({
  historyPage: vi.fn(),
  sessions: vi.fn(),
  commands: vi.fn(),
  getTask: vi.fn(),
  saveTask: vi.fn(),
  markRead: vi.fn(),
  open: vi.fn(),
  state: vi.fn(),
  read: vi.fn(),
}));
const translate = vi.hoisted(() => (key: string, vars?: { task?: string }) => key.replace("{{task}}", vars?.task ?? ""));
const composer = vi.hoisted(() => ({ current: null as MockComposerProps | null }));
const sockets = vi.hoisted(() => ({
  instances: [] as Array<{
    emit: (frame: Record<string, unknown>) => void;
    messages: string[];
  }>,
}));

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: translate, i18n: { language: "en" } }) }));
vi.mock("@/lib/companion-api", () => ({ companionApi: api }));
vi.mock("@/lib/partners-api", () => ({
  markCompanionRead: api.markRead,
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

it("shows channel badges in StudyCompanion and acknowledges only the matching live delivery", async () => {
  const state = {
    companion_id: "study", name: "Buddy", main_session_key: "companion:main",
    agreements: [], latest_unread: "cmp-live", unread_count: 1,
    settings: { daily_cap: 5, timezone: "UTC", quiet_start: "22:00", quiet_end: "07:00", paused: false },
  };
  api.open.mockResolvedValue(state);
  api.state.mockResolvedValue(state);
  api.read.mockResolvedValue({ latest_unread: null, unread_count: 0 });
  api.historyPage.mockResolvedValue({
    ...initialPage, total: 2, messages: [
      { role: "user", content: "First question", channel: "feishu" },
      { role: "assistant", content: "First reply", channel: "weixin" },
    ],
  });
  render(<StudyCompanion />);
  const socket = await ready();
  expect(screen.getByText("companion.channels.feishu")).toBeInTheDocument();
  expect(screen.getByText("companion.channels.weixin")).toBeInTheDocument();
  const frame = { type: "proactive", session_key: "companion:main", content: "Live question" };
  act(() => {
    socket.emit({ ...frame, message_id: "cmp-old" });
    socket.emit({ ...frame, session_key: "companion:other", message_id: "cmp-live" });
  });
  expect(api.read).not.toHaveBeenCalled();
  expect(api.markRead).not.toHaveBeenCalled();
  await act(async () => socket.emit({ ...frame, message_id: "cmp-live" }));
  expect(api.read).toHaveBeenCalledWith("cmp-live");
  expect(api.markRead).not.toHaveBeenCalled();
});

it("waits for a visible conversation before acknowledging a live delivery", async () => {
  const onRead = vi.fn();
  const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  try {
    render(<PartnerChat partnerId="study" partnerName="Study" sessionKey="companion:main"
      isCompanion unreadMessageId="cmp-live" onDeliveryRead={onRead} />);
    const socket = await ready();
    act(() => socket.emit({ type: "proactive", message_id: "cmp-live", content: "Practice" }));
    expect(onRead).not.toHaveBeenCalled();
    visibility.mockReturnValue("visible");
    fireEvent(document, new Event("visibilitychange"));
    expect(onRead).toHaveBeenCalledWith("cmp-live");
    expect(api.markRead).not.toHaveBeenCalled();
  } finally {
    visibility.mockRestore();
  }
});

it("retains the legacy read acknowledgement without a delivery callback", async () => {
  render(<PartnerChat partnerId="study" partnerName="Study" sessionKey="companion:main" isCompanion />);
  const socket = await ready();
  expect(api.markRead).toHaveBeenCalledWith("study", "web");
  api.markRead.mockClear();
  act(() => socket.emit({ type: "proactive", message_id: "cmp-live", content: "Practice" }));
  expect(api.markRead).toHaveBeenCalledWith("study", "web");
});

it("keeps the companion stream open for followups and reconciles the final order", async () => {
  render(<PartnerChat partnerId="ada" partnerName="Ada" sessionKey="web-current" />);
  const socket = await ready();
  act(() => socket.emit({ type: "ready", supports_steering: true }));
  act(() => { expect(composer.current?.onSend("What is rank?", [])).toBe(true); });
  act(() => socket.emit({ type: "accepted", session_key: "web-current" }));
  expect(composer.current?.canSteer).toBe(true);
  expect(composer.current?.streaming).toBe(true);
  act(() => { expect(composer.current?.onSend("Show me an example", [])).toBe(true); });
  const inputs = socket.messages.map((m) => JSON.parse(m)).filter((m) => m.content);
  expect(inputs).toHaveLength(2);
  expect(inputs[0].client_submission_id).toBeTruthy();
  expect(inputs[1].client_submission_id).toBeTruthy();
  expect(inputs[1].client_submission_id).not.toBe(inputs[0].client_submission_id);
  expect(composer.current?.streaming).toBe(true);
  api.historyPage.mockResolvedValue({
    ...initialPage,
    total: 5,
    messages: [
      ...initialPage.messages,
      { role: "user", content: "What is rank?" },
      { role: "assistant", content: "Definition" },
      { role: "user", content: "Show me an example" },
      { role: "assistant", content: "Example" },
    ],
  });
  act(() => {
    socket.emit({ type: "accepted", session_key: "web-current" });
    socket.emit({ type: "content", content: "Definition" });
    socket.emit({ type: "content", content: "Example" });
    socket.emit({ type: "done" });
  });
  await waitFor(() => expect(screen.getByText("Definition").compareDocumentPosition(
    screen.getByText("Show me an example"),
  ) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy());
  expect(screen.getAllByText("Example")).toHaveLength(1);
});

it("keeps ordinary partner turns exclusive", async () => {
  render(<PartnerChat partnerId="ada" partnerName="Ada" sessionKey="web-current" />);
  await ready();
  act(() => { expect(composer.current?.onSend("First", [])).toBe(true); });
  act(() => { expect(composer.current?.onSend("Second", [])).toBe(false); });
});

it("lets a learner type, send and stop from the companion composer during an answer", async () => {
  const { PartnerComposer } = await vi.importActual<typeof import("@/components/partners/PartnerComposer")>(
    "@/components/partners/PartnerComposer",
  );
  const send = vi.fn(() => true);
  const stop = vi.fn();
  const view = render(<PartnerComposer onSend={send} onStop={stop} streaming canSteer />);
  await act(async () => {});
  const input = screen.getByRole("textbox");
  expect(input).toBeEnabled();
  fireEvent.change(input, { target: { value: "Use a geometric example" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(send).toHaveBeenCalledWith("Use a geometric example", []);
  expect(input).toHaveValue("");
  fireEvent.change(input, { target: { value: "Only one" } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(send).toHaveBeenLastCalledWith("Only one", []);
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(stop).toHaveBeenCalledTimes(1);
  view.rerender(<PartnerComposer onSend={send} streaming />);
  expect(input).toBeDisabled();
});

it("acknowledges only the proactive message loaded in the visible conversation", async () => {
  api.historyPage.mockResolvedValue({ ...initialPage, messages: [
    { role: "assistant", content: "Question", metadata: { proactive: true, message_id: "cmp-visible" } },
  ] });
  const onRead = vi.fn();
  const props = { partnerId: "study", partnerName: "Study", sessionKey: "companion:main", onDeliveryRead: onRead };
  const view = render(<PartnerChat {...props} unreadMessageId="cmp-newer" />);
  await ready();
  expect(onRead).not.toHaveBeenCalled();
  view.rerender(<PartnerChat {...props} unreadMessageId="cmp-visible" />);
  await waitFor(() => expect(onRead).toHaveBeenCalledWith("cmp-visible"));
});

it("only mirrors external channel activity into the selected companion channel",async()=>{
  render(<PartnerChat partnerId="study" partnerName="Buddy" sessionKey="companion:math" />)
  const socket=await ready()
  act(()=>{
    socket.emit({external:true,activity_id:"thesis",session_key:"companion:thesis",type:"user_echo",content:"Other channel"})
    socket.emit({external:true,activity_id:"math",session_key:"companion:math",type:"user_echo",content:"Current channel"})
  })
  expect(screen.queryByText("Other channel")).not.toBeInTheDocument()
  expect(await screen.findByText("Current channel")).toBeInTheDocument()
})

it("shows the completed task file in its channel before reloading history", async () => {
  const onRead = vi.fn();
  render(<PartnerChat partnerId="study" partnerName="Study" sessionKey="companion:math" unreadMessageId="cmp-task" onDeliveryRead={onRead} />);
  const socket = await ready();
  const frame = {
    type: "proactive", external: true, session_key: "companion:math",
    activity_id: "cmp-task", message_id: "cmp-task", content: "Ready",
    attachments: [{
      type: "file", filename: "report.txt", relative_path: "report.txt",
      url: "/files/report.txt", generated: true, origin: "workspace",
      workspace_id: "study", workspace_item_id: "report",
    }],
  };
  act(() => {
    socket.emit(frame);
    socket.emit(frame);
  });
  await waitFor(() => expect(onRead).toHaveBeenCalledWith("cmp-task"));
  expect(screen.getAllByText("report.txt")).toHaveLength(1);
});
