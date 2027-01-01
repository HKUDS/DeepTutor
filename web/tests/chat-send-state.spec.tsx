import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import QueuedMessages from "@/features/chat/components/QueuedMessages";
import { toOutgoingAttachment } from "@/features/chat/controllers/pending-attachments";
import { initI18n } from "@/i18n/init";
import { quoteAttachment, quoteText } from "@/lib/quote-attachments";
import { updateRecoveryPrincipal } from "@/lib/recovery-principal";
import {
  SUBMIT_CONNECT_RETRY_INTERVAL_MS,
  SUBMIT_CONNECT_RETRY_LIMIT,
} from "@/lib/send-retry";
import { browserStorage } from "@/shared/storage";

initI18n("en");

/** Between Send and the server's first word: a slow accept, a failure, a queue. */

const GIVE_UP_MS =
  SUBMIT_CONNECT_RETRY_LIMIT * SUBMIT_CONNECT_RETRY_INTERVAL_MS + 400;

const wire = vi.hoisted(() => ({
  connected: false,
  sent: [] as Array<Record<string, unknown>>,
  emit: undefined as undefined | ((event: Record<string, unknown>) => void),
}));

vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    constructor(emit: (event: Record<string, unknown>) => void) {
      wire.emit = emit;
    }
    get connected() {
      return wire.connected;
    }
    connect() {}
    disconnect() {}
    setResumeState() {}
    send(command: Record<string, unknown>) {
      wire.sent.push(command);
    }
    sendAwaitingAck(command: Record<string, unknown>) {
      wire.sent.push(command);
      return Promise.resolve(true);
    }
    cancelCurrentTurn() {
      return Promise.resolve(true);
    }
  },
}));

let chat: ReturnType<typeof useChatStateAdapter>;

function Harness() {
  const adapter = useChatStateAdapter();
  useEffect(() => {
    chat = adapter;
  });
  return (
    <QueuedMessages
      messages={adapter.state.queuedMessages}
      isStreaming={adapter.state.isStreaming}
      onWithdraw={adapter.withdrawQueuedMessage}
    />
  );
}

const open = () =>
  render(
    <ChatStateAdapterProvider>
      <Harness />
    </ChatStateAdapterProvider>,
  );

const starts = () => wire.sent.filter((command) => command.type === "start_turn");
const advance = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
const event = (type: string, turn: string, metadata: Record<string, unknown> = {}) =>
  act(async () => {
    wire.emit?.({
      type, source: "chat", stage: "", content: "", turn_id: turn, session_id: "s1",
      seq: 1, timestamp: Date.now() / 1000, metadata,
    });
  });
const accept = (turn: string) => event("session", turn, { session_id: "s1", turn_id: turn });
const finish = (turn: string, status = "completed") =>
  event("done", turn, { status, user_message_id: 11, assistant_message_id: 12 });

/** Send, and report whether the composer was told it may clear. */
async function send(text: string, attachments: ReturnType<typeof toOutgoingAttachment>[] = []) {
  const admitted = { value: undefined as boolean | undefined };
  await act(async () => {
    void Promise.resolve(chat.sendMessage(text, attachments)).then((result) => {
      admitted.value = result as boolean;
    });
  });
  return admitted;
}

async function queue(text: string, steerable = false) {
  await act(async () => {
    chat.queueMessage(text, [text, []], steerable);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  updateRecoveryPrincipal({ enabled: false, authenticated: true });
  localStorage.clear();
  sessionStorage.clear();
  wire.connected = false;
  wire.sent = [];
  wire.emit = undefined;
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const quote = () => toOutgoingAttachment(quoteAttachment("A derivative is a limit.")!);

it("hands a slow send from the composer to the transcript at once, and starts it once", async () => {
  open();
  const admitted = await send("Why a limit?", [quote()]);

  // The question and its quote stand in the transcript with a reply under way.
  // The composer lets go of them now: held until the socket opened, the same
  // words sat in both places and read as not sent yet.
  expect(chat.state.isStreaming).toBe(true);
  expect(chat.state.messages.map((message) => message.role)).toEqual(["user", "assistant"]);
  expect(quoteText(chat.state.messages[0].attachments![0])).toBe("A derivative is a limit.");
  expect(admitted.value).toBe(true);
  expect(starts()).toHaveLength(0);

  wire.connected = true;
  await advance(SUBMIT_CONNECT_RETRY_INTERVAL_MS * 3);
  expect(starts()).toHaveLength(1);
});

it("leaves one recoverable copy after a failed send, and retries it as the same submission", async () => {
  open();
  const admitted = await send("Why a limit?", [quote()]);
  await advance(GIVE_UP_MS);

  expect(chat.state.submissionFailed).toBe(true);
  expect(chat.state.messages).toHaveLength(1);
  const unsent = chat.state.messages[0];
  expect(unsent).toMatchObject({ content: "Why a limit?", failedSubmission: true });
  // A second copy left in the composer would go out as another question.
  expect(admitted.value).toBe(true);

  wire.connected = true;
  await act(async () => {
    await chat.retryFailedSubmission(unsent.id as number);
  });
  await advance(GIVE_UP_MS);
  expect(starts()).toHaveLength(1);
  expect(starts()[0]).toMatchObject({
    content: "Why a limit?",
    client_submission_id: unsent.failedSubmissionId,
  });
  expect(quoteText((starts()[0].attachments as never[])[0])).toBe("A derivative is a limit.");
});

it("never sends a stopped submission behind the one that replaced it", async () => {
  open();
  await send("First try");
  await act(async () => {
    chat.cancelStreamingTurn();
  });
  // Sent before the stopped attempt's next connection check comes round.
  await send("Second try");
  wire.connected = true;
  await advance(GIVE_UP_MS);
  expect(starts().map((command) => command.content)).toEqual(["Second try"]);
});

it("retries a stopped submission once when Retry beats its last connection check", async () => {
  open();
  await send("Only once");
  await act(async () => {
    chat.cancelStreamingTurn();
  });
  const unsent = chat.state.messages[0];
  expect(unsent).toMatchObject({ content: "Only once", failedSubmission: true });
  await act(async () => {
    void chat.retryFailedSubmission(unsent.id as number);
  });
  wire.connected = true;
  await advance(GIVE_UP_MS);
  expect(starts()).toHaveLength(1);
  expect(starts()[0].client_submission_id).toBe(unsent.failedSubmissionId);
});

it("submits once when Send fires twice before the page updates", async () => {
  wire.connected = true;
  open();
  const results: unknown[] = [];
  await act(async () => {
    results.push(...await Promise.all([
      chat.sendMessage("Once"), chat.sendMessage("Once"),
    ]));
  });
  expect(results).toEqual([true, false]);
  expect(starts()).toHaveLength(1);
  // The guard covers that one gap, not the conversation's next question.
  await accept("t1");
  await finish("t1");
  await send("Next");
  expect(starts().map((command) => command.content)).toEqual(["Once", "Next"]);
});

it("keeps the composer waiting when the browser could not store the message", async () => {
  vi.spyOn(browserStorage, "writeRaw").mockReturnValue(false);
  open();
  const admitted = await send("Only copy");
  expect(admitted.value).toBeUndefined();
  await advance(GIVE_UP_MS);
  expect(admitted.value).toBe(false);
  expect(starts()).toHaveLength(0);
});

it("stopping one conversation's waiting send leaves another's alone", async () => {
  open();
  await send("Kept");
  await act(async () => {
    chat.newSession();
  });
  await send("Stopped");
  await act(async () => {
    chat.cancelStreamingTurn();
  });
  wire.connected = true;
  await advance(GIVE_UP_MS);
  expect(starts().map((command) => command.content)).toEqual(["Kept"]);
});

it("holds the queue behind a stopped send, then resumes it in order after Retry", async () => {
  open();
  await send("First");
  await queue("Second");
  await queue("Third");
  await act(async () => {
    chat.cancelStreamingTurn();
  });
  wire.connected = true;
  await advance(GIVE_UP_MS);
  expect(starts()).toHaveLength(0);
  await act(async () => {
    await chat.retryFailedSubmission(chat.state.messages[0].id as number);
  });
  await accept("t1");
  await finish("t1");
  await accept("t2");
  await finish("t2");
  expect(starts().map((command) => command.content)).toEqual(["First", "Second", "Third"]);
});

it("shows what waits behind a slow reply, lets it be taken back, and sends the rest in order", async () => {
  wire.connected = true;
  open();
  await send("First");
  await accept("t1");
  await queue("Second");
  await queue("Taken back");
  await queue("Third");

  const list = screen.getByRole("list", { name: "Queued messages" });
  expect(within(list).getAllByText("Sent after this reply")).toHaveLength(3);
  fireEvent.click(within(within(list).getByText("Taken back").closest("li")!)
    .getByRole("button", { name: "Remove from queue" }));
  expect(within(list).queryByText("Taken back")).toBeNull();
  await advance(60_000);
  expect(starts()).toHaveLength(1);

  await finish("t1");
  expect(starts().map((command) => command.content)).toEqual(["First", "Second"]);
  expect(screen.getByText("Third")).toBeVisible();
  await accept("t2");
  await finish("t2");
  expect(starts().map((command) => command.content)).toEqual(["First", "Second", "Third"]);
  expect(screen.queryByRole("list", { name: "Queued messages" })).toBeNull();
});

it("holds the queue behind a send the server never received", async () => {
  open();
  await send("First");
  await queue("Second");
  await advance(GIVE_UP_MS);
  expect(chat.state.submissionFailed).toBe(true);
  wire.connected = true;
  await advance(GIVE_UP_MS);
  expect(starts()).toHaveLength(0);
  expect(screen.getByText("Second")).toBeVisible();
});

it("keeps a queue with its own conversation while another is open", async () => {
  wire.connected = true;
  open();
  await send("First");
  await accept("t1");
  await queue("Second");
  await act(async () => {
    chat.newSession();
  });
  expect(screen.queryByText("Second")).toBeNull();
  expect(starts()).toHaveLength(1);
  await act(async () => {
    chat.showCachedSession("s1");
  });
  expect(screen.getByText("Second")).toBeVisible();
  await finish("t1");
  expect(starts().at(-1)).toMatchObject({ content: "Second", session_id: "s1" });
});
