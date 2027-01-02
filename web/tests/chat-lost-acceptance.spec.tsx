import { act, fireEvent, render, screen } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { RESEARCH_CONFIRMATIONS } from "@/features/chat/controllers/research-runs";
import { initI18n } from "@/i18n/init";
import { invalidateClientCache } from "@/lib/client-cache";
import { openResearchMarkers, inquireResearch, researchHolds, resetResearchHolds, storeResearchMarker, withdrawableResearch } from "@/lib/research-submissions";
import { readFailedSubmissions } from "@/lib/failed-submissions";
import { updateRecoveryPrincipal } from "@/lib/recovery-principal";
import { deleteMessage, getSession } from "@/lib/session-api";

initI18n("en");

/**
 * The server took the request, and this tab never heard so: the socket dropped
 * or the page reloaded first. Runs the real transport against a socket whose
 * far end accepts commands and says nothing. A repeated submission id joins a
 * live or finished turn but runs a failed or stopped one again
 * (tests/app/test_turn_application_service.py), so the tab must never repeat a
 * start on its own: it looks the turn up, and leaves the rest to the reader.
 */

type Command = Record<string, unknown>;

class SilentSocket {
  static all: SilentSocket[] = [];
  static reachable = true;
  readyState = 0;
  sent: Command[] = [];
  private listeners = new Map<string, Array<(event: unknown) => void>>();
  constructor() {
    SilentSocket.all.push(this);
    queueMicrotask(() => {
      if (this.readyState !== 0) return;
      if (!SilentSocket.reachable) return this.close();
      this.readyState = 1;
      this.emit("open", {});
    });
  }
  addEventListener(type: string, listener: (event: unknown) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }
  static answer: ((command: Command, socket: SilentSocket) => void) | undefined;
  send(data: string) {
    const command = JSON.parse(data) as Command;
    this.sent.push(command);
    SilentSocket.answer?.(command, this);
  }
  receive(message: Command) {
    this.emit("message", { data: JSON.stringify({ protocol_version: "2.0", ...message }) });
  }
  close() {
    if (this.readyState === 3) return;
    this.readyState = 3;
    this.emit("close", {});
  }
  private emit(type: string, event: unknown) {
    for (const listener of this.listeners.get(type) ?? []) listener(event);
  }
}

vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  getSession: vi.fn(),
  deleteMessage: vi.fn(async (_session: string, id: number) => ({
    deletedMessageIds: [id, id + 1], detachedThreadIds: [],
  })),
  supportsSubmissionReplacement: async () => true,
}));

/** What the server knows about research starts, by submission id. */
type Receipt = { state: string; turn?: Command; execution_ended?: boolean | null };
const research = {
  recovery: true,
  guard: true,
  /** Admitted runs of the outline, newest first. */
  attempts: [] as Array<Receipt & { submission_id: string }>,
  reachable: true,
  receipts: new Map<string, Receipt>(),
  calls: [] as string[],
};
vi.mock("@/lib/api", async (importOriginal) => {
  const api = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...api,
    apiFetch: async (url: string, init?: RequestInit) => {
      const { pathname } = new URL(url, "http://localhost");
      if (pathname.endsWith("/submissions")) {
        if (!research.reachable) throw new Error("offline");
        return Response.json({ attempts: research.attempts });
      }
      const match = pathname.match(/submissions\/([^/]+)(\/retire)?$/);
      if (!match && !pathname.endsWith("/sessions/capabilities")) return api.apiFetch(url, init);
      if (!research.reachable) throw new Error("offline");
      if (!match) return Response.json({
        submission_recovery: research.recovery, research_outline_guard: research.guard,
      });
      const [, id, retire] = match;
      research.calls.push(retire ? "retire" : "read");
      const known = research.receipts.get(id) ?? { state: "unknown" };
      if (retire && known.state !== "bound") research.receipts.set(id, { state: "retired" });
      return Response.json({ turn: null, ...(retire ? research.receipts.get(id) : known) });
    },
  };
});

let chat: ReturnType<typeof useChatStateAdapter>;
function Harness() {
  const adapter = useChatStateAdapter();
  useEffect(() => {
    chat = adapter;
  });
  return null;
}
const open = () =>
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);

const sent = (type: string) =>
  SilentSocket.all.flatMap((socket) => socket.sent).filter((item) => item.type === type);
// In steps: React commits when an act ends, as a page does between round trips.
// Step finely through immediate/short transport timers and coarser over long
// backoff windows so 15s checks do not run 1,500 idle act() loops under load.
const STEP_MS = 10;
const advance = async (ms: number) => {
  let spent = 0;
  while (spent < ms) {
    const step = Math.min(
      ms - spent,
      spent < 200 ? STEP_MS : spent < 1_000 ? 50 : 250,
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(step);
    });
    spent += step;
  }
};
const drop = () =>
  act(async () => {
    SilentSocket.all.at(-1)!.close();
  });

const row = (id: number, role: string, content: string, metadata = {}) => ({
  id, session_id: "s1", role, content, events: [], attachments: [],
  created_at: id, parent_message_id: id > 1 ? id - 1 : null, metadata,
});
const firstRow = () => row(1, "user", "hi", { request_snapshot: {
  content: "hi", capability: "chat", language: "en", enabledTools: [], knowledgeBases: [],
} });
const history = () => [firstRow(), row(2, "assistant", "hello")];
function serverHas(status: string, messages: unknown[], activeTurn?: string) {
  vi.mocked(getSession).mockImplementation(async () => structuredClone({
    id: "s1", session_id: "s1", title: "Chat", created_at: 1,
    updated_at: Date.now() / 1000, status, messages, preferences: {},
    active_turns: activeTurn ? [{ turn_id: activeTurn }] : [],
  }) as never);
}

async function openAndSend() {
  serverHas("completed", history());
  const view = open();
  await act(async () => {
    await chat.loadSession("s1");
  });
  await act(async () => {
    void chat.sendMessage("Lost ack");
  });
  await advance(400);
  expect(sent("start_turn")).toHaveLength(1);
  return { view, original: sent("start_turn")[0] };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", SilentSocket);
  updateRecoveryPrincipal({ enabled: false, authenticated: true });
  localStorage.clear();
  sessionStorage.clear();
  SilentSocket.all = [];
  SilentSocket.reachable = true;
  SilentSocket.answer = undefined;
  Object.assign(research, {
    recovery: true, guard: true, attempts: [], reachable: true, calls: [],
  });
  research.receipts.clear();
  resetResearchHolds();
  invalidateClientCache("");
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const LOOKED_LONG_ENOUGH = 15_000;
const accepted = (original: Command, status: string, reply?: string) => serverHas(
  status,
  [
    ...history(),
    row(3, "user", "Lost ack", {
      client_submission_id: original.client_submission_id,
      request_snapshot: {
        content: "Lost ack", capability: "chat", language: "en", enabledTools: [], knowledgeBases: [],
      },
      // What the sessions API attaches to a question whose turn left no reply.
      ...(status === "failed" ? { orphaned_failed_turn: { turn_id: "t9", retryable: true } } : {}),
    }),
    ...(reply === undefined ? [] : [row(4, "assistant", reply)]),
  ],
  status === "running" ? "t9" : undefined,
);
const asked = () => chat.state.messages.filter((message) => message.content === "Lost ack");

// Every page renders inside this provider: a name it lacks takes them all down.
it("renders the page it wraps, and asks nothing by itself", async () => {
  render(<ChatStateAdapterProvider><p>Calendar</p></ChatStateAdapterProvider>);
  await advance(STEP_MS);
  expect(screen.getByText("Calendar")).toBeInTheDocument();
  expect(screen.queryByRole("alertdialog")).toBeNull();
});

it("says unconfirmed, not failed, when the server shows no sign of the message", async () => {
  const { original } = await openAndSend();
  await drop();
  expect(chat.state).toMatchObject({ isStreaming: false, submissionUnconfirmed: true });
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("start_turn")).toHaveLength(1);
  // The words are still there, with their stored copy, for the reader to retry.
  expect(asked()).toMatchObject([{ failedSubmission: true, failedSubmissionUnconfirmed: true }]);
  expect(readFailedSubmissions("s1")).toHaveLength(1);
  await act(async () => {
    await chat.resendLastMessage();
  });
  await advance(400);
  expect(sent("start_turn")).toEqual([original, original]);
  expect(asked()).toHaveLength(1);
});

it("joins the accepted turn by itself once the server shows it", async () => {
  const { original } = await openAndSend();
  await drop();
  // Admitted, its row not written yet: the first look finds nothing.
  serverHas("running", history(), "t9");
  await advance(1_500);
  expect(chat.state.submissionUnconfirmed).toBe(true);
  accepted(original, "running");
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("start_turn")).toHaveLength(1);
  expect(sent("subscribe_turn")).toMatchObject([{ turn_id: "t9" }]);
  expect(chat.state.isStreaming).toBe(true);
  expect(asked()).toHaveLength(1);
});

it("shows the answer of a turn that finished while the socket was down", async () => {
  const { original } = await openAndSend();
  accepted(original, "completed", "Here it is");
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("start_turn")).toHaveLength(1);
  expect(chat.state.messages.at(-1)?.content).toBe("Here it is");
  expect(chat.state).toMatchObject({ submissionFailed: false, submissionUnconfirmed: false });
  expect(readFailedSubmissions("s1")).toEqual([]);
});

it.each(["failed", "cancelled"])("never reruns a turn that %s while the socket was down until asked", async (status) => {
  const { original } = await openAndSend();
  accepted(original, status);
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect([...sent("start_turn"), ...sent("regenerate")]).toHaveLength(1);
  expect(asked()).toHaveLength(1);
  expect(chat.state.submissionUnconfirmed).toBe(false);
  if (status === "cancelled") return;
  await act(async () => {
    await chat.resendLastMessage();
  });
  await advance(400);
  expect(sent("start_turn")).toHaveLength(1);
  expect(sent("regenerate")).toHaveLength(1);
});

it("finishes a Stop the server never heard, instead of starting the turn again", async () => {
  const { original } = await openAndSend();
  await act(async () => {
    chat.cancelStreamingTurn();
  });
  accepted(original, "running");
  SilentSocket.answer = (command, socket) => {
    if (command.type !== "cancel_turn") return;
    setTimeout(() => {
      socket.receive({
        type: "command_ack", command_id: command.command_id, command_type: "cancel_turn",
        turn_id: command.turn_id, accepted: true, error_code: "", message: "",
      });
      // A confirmed Stop still ends on the turn's authoritative terminal frame.
      socket.receive({
        type: "done", source: "", stage: "", content: "", turn_id: "t9", session_id: "s1",
        seq: 1, timestamp: Date.now() / 1000, metadata: { status: "cancelled" },
      });
    }, 20);
  };
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("start_turn")).toHaveLength(1);
  expect(sent("cancel_turn")).toMatchObject([{ turn_id: "t9" }]);
  expect(chat.state.isStreaming).toBe(false);
});

it("leaves a stopped turn alone when it had already finished", async () => {
  const { original } = await openAndSend();
  await act(async () => {
    chat.cancelStreamingTurn();
  });
  accepted(original, "completed", "Too late to stop");
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("start_turn")).toHaveLength(1);
  expect(sent("cancel_turn")).toHaveLength(0);
  expect(chat.state.messages.at(-1)?.content).toBe("Too late to stop");
});

it("does not stop a turn another tab started since", async () => {
  const { original } = await openAndSend();
  await act(async () => {
    chat.cancelStreamingTurn();
  });
  serverHas("running", [
    ...history(),
    row(3, "user", "Lost ack", { client_submission_id: original.client_submission_id }),
    row(4, "assistant", "Too late to stop"),
    row(5, "user", "From another tab", { client_submission_id: "other" }),
  ], "t10");
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("start_turn")).toHaveLength(1);
  expect(sent("cancel_turn")).toHaveLength(0);
  expect(sent("subscribe_turn")).toMatchObject([{ turn_id: "t10" }]);
});

it("holds the queue while the message ahead of it is unconfirmed", async () => {
  await openAndSend();
  await act(async () => {
    chat.queueMessage("Next", ["Next", []], false);
  });
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("start_turn")).toHaveLength(1);
  expect(chat.state.queuedMessages).toMatchObject([{ content: "Next" }]);
});

it("keeps a message that never left apart from one that may have", async () => {
  SilentSocket.reachable = false;
  open();
  await act(async () => {
    void chat.sendMessage("Offline");
  });
  // The transport gives up before the send does; neither may call it unknown.
  await advance(20_000);
  expect(sent("start_turn")).toHaveLength(0);
  expect(chat.state).toMatchObject({ submissionFailed: true, submissionUnconfirmed: false });
});

it("still says unconfirmed when a retry of an unconfirmed message cannot connect", async () => {
  await openAndSend();
  SilentSocket.reachable = false;
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  await act(async () => {
    void chat.retryFailedSubmission(chat.state.messages.at(-1)!.id as number);
  });
  await advance(20_000);
  expect(sent("start_turn")).toHaveLength(1);
  expect(chat.state).toMatchObject({ isStreaming: false, submissionUnconfirmed: true });
});

it("leaves an unconfirmed first message to the reader: no conversation to look in", async () => {
  open();
  await act(async () => {
    void chat.sendMessage("First words");
  });
  await advance(400);
  const original = sent("start_turn")[0];
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(getSession).not.toHaveBeenCalled();
  expect(sent("start_turn")).toHaveLength(1);
  expect(chat.state.submissionUnconfirmed).toBe(true);
  await act(async () => {
    await chat.resendLastMessage();
  });
  await advance(400);
  expect(sent("start_turn")).toEqual([original, original]);
});

it("sends nothing after a reload while history is loading or cannot load", async () => {
  const { view, original } = await openAndSend();
  view.unmount();
  SilentSocket.all = [];
  let fail!: (error: Error) => void;
  vi.mocked(getSession).mockImplementation(
    () => new Promise((_, reject) => { fail = reject; }),
  );
  open();
  let load!: Promise<unknown>;
  await act(async () => {
    load = chat.loadSession("s1").catch(() => "failed");
  });
  await advance(15_000);
  expect(sent("start_turn")).toHaveLength(0);
  await act(async () => {
    fail(new Error("offline"));
    expect(await load).toBe("failed");
  });
  await advance(15_000);
  expect(sent("start_turn")).toHaveLength(0);
  // Still recoverable, under the id the server may already hold.
  expect(readFailedSubmissions("s1").map((record) => record.submissionId))
    .toEqual([original.client_submission_id]);
});

it("follows the accepted turn after a reload instead of starting another", async () => {
  const { view, original } = await openAndSend();
  view.unmount();
  SilentSocket.all = [];
  serverHas("running", [...history(), row(3, "user", "Lost ack", {
    client_submission_id: original.client_submission_id,
  })], "t9");
  open();
  await act(async () => {
    await chat.loadSession("s1");
  });
  await advance(5_000);
  expect(sent("start_turn")).toHaveLength(0);
  expect(sent("subscribe_turn")).toMatchObject([{ turn_id: "t9" }]);
  expect(chat.state.messages.filter((message) => message.content === "Lost ack")).toHaveLength(1);
  expect(readFailedSubmissions("s1")).toEqual([]);
});

it("waits for the reader after a reload when the transcript lacks the row, then keeps its id", async () => {
  // Accepted, but the user row is not written yet: indistinguishable here from
  // never received, so only an explicit Retry may send, and only as itself.
  const { view, original } = await openAndSend();
  view.unmount();
  SilentSocket.all = [];
  open();
  await act(async () => {
    await chat.loadSession("s1");
  });
  await advance(15_000);
  expect(sent("start_turn")).toHaveLength(0);
  const unsent = chat.state.messages.at(-1)!;
  expect(unsent).toMatchObject({ content: "Lost ack", failedSubmission: true });
  await act(async () => {
    void chat.retryFailedSubmission(unsent.id as number);
  });
  await advance(400);
  expect(sent("start_turn")).toEqual([original]);
});

it("retries a first message whose conversation id never arrived as itself", async () => {
  const view = open();
  await act(async () => {
    void chat.sendMessage("First words");
  });
  await advance(400);
  const original = sent("start_turn")[0];
  expect(original).toMatchObject({ session_id: null });
  view.unmount();
  SilentSocket.all = [];
  open();
  await advance(5_000);
  expect(sent("start_turn")).toHaveLength(0);
  const unsent = chat.state.messages.at(-1)!;
  await act(async () => {
    void chat.retryFailedSubmission(unsent.id as number);
  });
  await advance(400);
  expect(sent("start_turn")).toEqual([original]);
});

it("sends nothing, and loses nothing, while the server cannot be asked", async () => {
  await openAndSend();
  vi.mocked(getSession).mockRejectedValue(new Error("offline"));
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(chat.state.submissionUnconfirmed).toBe(true);
  expect(asked()).toHaveLength(1);
  SilentSocket.all = [];
  await act(async () => {
    await chat.resendLastMessage();
  });
  await advance(5_000);
  expect(sent("start_turn")).toHaveLength(0);
  expect(sent("regenerate")).toHaveLength(0);
});

it.each(["finished", "still running"])("does not repeat a regenerate the server took and has %s", async (outcome) => {
  // It carries no id the server could recognise: repeated after the first one
  // finished, it would generate, and replace the reply, a second time.
  serverHas("completed", history());
  open();
  await act(async () => {
    await chat.loadSession("s1");
  });
  await act(async () => {
    chat.regenerateLastMessage();
  });
  await advance(400);
  expect(sent("regenerate")).toHaveLength(1);
  if (outcome === "finished") {
    serverHas("completed", [firstRow(), { ...row(3, "assistant", "second answer"), parent_message_id: 1 }]);
  } else serverHas("running", [firstRow()], "t9");
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("regenerate")).toHaveLength(1);
  if (outcome === "finished") {
    expect(chat.state.messages.at(-1)?.content).toBe("second answer");
  } else expect(sent("subscribe_turn")).toMatchObject([{ turn_id: "t9" }]);
});

// ── What "Not confirmed" can and cannot rule out ────────────────────────────

/** The server admits a turn first and writes its question later. */
async function unconfirmedPastEveryLook() {
  const sending = await openAndSend();
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(chat.state.submissionUnconfirmed).toBe(true);
  return sending;
}
const reopen = () => act(async () => {
  chat.showCachedSession("s1");
  await chat.loadSession("s1", { revalidate: true }).catch(() => undefined);
});

it("settles on reopening when the row was written after the last look", async () => {
  const { original } = await unconfirmedPastEveryLook();
  accepted(original, "completed", "Here it is");
  await advance(LOOKED_LONG_ENOUGH);
  // Nobody looks any more until the conversation is opened again.
  expect(chat.state.submissionUnconfirmed).toBe(true);
  await reopen();
  expect(chat.state).toMatchObject({ submissionFailed: false, submissionUnconfirmed: false });
  expect(asked()).toHaveLength(1);
  expect(readFailedSubmissions("s1")).toEqual([]);
  expect(sent("start_turn")).toHaveLength(1);
});

it("stays unconfirmed when reopening cannot reach the server", async () => {
  await unconfirmedPastEveryLook();
  vi.mocked(getSession).mockRejectedValue(new Error("offline"));
  await reopen();
  expect(chat.state.submissionUnconfirmed).toBe(true);
  expect(asked()).toHaveLength(1);
  expect(readFailedSubmissions("s1")).toHaveLength(1);
  expect(sent("start_turn")).toHaveLength(1);
});

it("cannot tell after a reload that a message never left, and does not send it", async () => {
  serverHas("completed", history());
  const view = open();
  await act(async () => {
    await chat.loadSession("s1");
  });
  SilentSocket.reachable = false;
  await act(async () => {
    void chat.sendMessage("Lost ack");
  });
  await advance(400);
  view.unmount();
  SilentSocket.reachable = true;
  open();
  await act(async () => {
    await chat.loadSession("s1");
  });
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("start_turn")).toHaveLength(0);
  // The stored copy does not say whether it was sent: no "connection dropped".
  expect(asked()).toMatchObject([{ failedSubmission: true, failedSubmissionUnconfirmed: true }]);
});

it.each([
  ["running", 0], ["completed", 0], ["failed", 1], ["cancelled", 1],
] as const)("looks before a Resend: a %s turn is generated %i more times", async (status, again) => {
  const { original } = await unconfirmedPastEveryLook();
  accepted(original, status, status === "completed" ? "Here it is" : undefined);
  await act(async () => {
    await chat.resendLastMessage();
  });
  await advance(400);
  // Never a second question here, but a turn that ended badly is paid for again.
  expect(sent("start_turn")).toHaveLength(1);
  expect(sent("regenerate")).toHaveLength(again);
  expect(asked()).toHaveLength(1);
});

it("shows both questions of a server that does not recognise a repeated id", async () => {
  // PocketBase and older servers reserve nothing: each start writes a row.
  const rows = history();
  SilentSocket.answer = (command) => {
    if (command.type !== "start_turn") return;
    rows.push(row(rows.length + 1, "user", "Lost ack", {
      client_submission_id: command.client_submission_id,
    }));
  };
  const { original } = await unconfirmedPastEveryLook();
  await act(async () => {
    void chat.retryFailedSubmission(chat.state.messages.at(-1)!.id as number);
  });
  await advance(400);
  // The page did its part, the same id twice, and that was not enough.
  expect(sent("start_turn")).toEqual([original, original]);
  serverHas("completed", rows);
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(asked()).toHaveLength(2);
});

it.each([
  ["reported", 0],
  // Known gap: the turn's inbox and the next turn share no id.
  ["never reported", 1],
] as const)("sends a queued message the last turn read, its reading %s, %i more times", async (reading, again) => {
  serverHas("running", [...history(), row(3, "user", "Question")], "t9");
  SilentSocket.answer = (command, socket) => {
    if (command.type !== "user_input") return;
    setTimeout(() => socket.receive({
      type: "command_ack", command_id: command.command_id, command_type: "user_input",
      turn_id: command.turn_id, accepted: true, error_code: "", message: "",
    }), 20);
  };
  open();
  await act(async () => {
    await chat.loadSession("s1");
  });
  await advance(400);
  await act(async () => {
    chat.queueMessage("Next", ["Next", []], true);
  });
  await advance(400);
  const [offer] = sent("user_input");
  expect(offer).toMatchObject({ turn_id: "t9", content: "Next" });

  const frame = {
    source: "chat", stage: "responding", content: "", session_id: "s1", turn_id: "t9", timestamp: 1,
  };
  await act(async () => {
    const socket = SilentSocket.all.at(-1)!;
    if (reading === "reported") socket.receive({
      ...frame, type: "progress", seq: 1,
      metadata: { trace_kind: "user_input", user_inputs: [{ command_id: offer.command_id, content: "Next" }] },
    });
    socket.receive({
      ...frame, type: "done", seq: reading === "reported" ? 2 : 1, metadata: { status: "completed" },
    });
  });
  await advance(400);
  expect(sent("start_turn")).toHaveLength(again);
  if (again) expect(sent("start_turn")[0].client_submission_id).not.toBe(offer.command_id);
  expect(chat.state.queuedMessages).toEqual([]);
});

const outlineRow = () => ({ ...row(2, "assistant", "Outline"), capability: "deep_research", events: [{
  type: "result", source: "deep_research", stage: "decomposing", content: "", timestamp: 1,
  metadata: { outline_preview: true },
}] });
const report = () => ({
  ...row(3, "assistant", "Report"), capability: "deep_research",
  events: [
    { type: "stage_start", source: "deep_research", stage: "researching", content: "", timestamp: 1 },
    { type: "result", source: "deep_research", stage: "reporting", content: "", timestamp: 2,
      metadata: { response: "Report" } },
  ],
});
const bound = (status: string, answer: number | null = null): Receipt => ({
  state: "bound", turn: { id: "t9", status, failure_code: "", assistant_message_id: answer },
  execution_ended: status !== "running",
});
const hold = () => researchHolds("s1")["2"];
const startResearch = async () => {
  await act(async () => {
    void chat.sendMessage("Topic", [], { confirmed_outline: [] }, undefined, undefined, {
      displayUserMessage: false,
      persistUserMessage: false,
      researchOutlineId: 2,
      requestSnapshotOverride: {
        content: "Topic", capability: "deep_research", language: "en", enabledTools: [], knowledgeBases: [],
        config: { confirmed_outline: [] },
      },
    });
  });
  await advance(400);
};
async function openOutline() {
  serverHas("completed", [firstRow(), outlineRow()]);
  const view = open();
  await act(async () => {
    await chat.loadSession("s1");
  });
  return view;
}
const starts = () => [...sent("start_turn"), ...sent("regenerate")];
const markers = () => openResearchMarkers("s1");
const reload = async (view: Awaited<ReturnType<typeof openOutline>>) => {
  view.unmount();
  resetResearchHolds();
  open();
  await act(async () => {
    await chat.loadSession("s1");
  });
};

it("records research before sending it, under the id it is sent with", async () => {
  await openOutline();
  await startResearch();
  expect(starts()).toHaveLength(1);
  expect(markers()).toMatchObject([{ outlineId: "2", submissionId: starts()[0].client_submission_id }]);
});

it("does not send research it cannot record", async () => {
  await openOutline();
  const write = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("full");
  });
  await startResearch();
  write.mockRestore();
  expect(starts()).toHaveLength(0);
  expect(hold()).toBe("failed");
});

it("starts nothing while the server cannot be asked", async () => {
  await openOutline();
  research.reachable = false;
  await startResearch();
  expect(starts()).toHaveLength(0);
  expect(markers()).toEqual([]);
});

it.each(["unknown", "reserved"])("keeps %s research locked across a reload, and never resends it", async (state) => {
  const view = await openOutline();
  await startResearch();
  const id = markers()[0].submissionId;
  research.receipts.set(id, { state });
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(hold()).toBe("unconfirmed");
  await reload(view);
  await advance(LOOKED_LONG_ENOUGH);
  expect(hold()).toBe("unconfirmed");
  expect(markers()).toMatchObject([{ submissionId: id }]);
  expect(starts()).toHaveLength(1);
  // Looking is not withdrawing: it may still arrive.
  expect(research.calls).not.toContain("retire");
});

it("joins research found running after a reload", async () => {
  const view = await openOutline();
  await startResearch();
  await drop();
  research.receipts.set(markers()[0].submissionId, bound("running"));
  serverHas("running", [firstRow(), outlineRow()], "t9");
  await reload(view);
  await advance(LOOKED_LONG_ENOUGH);
  expect(hold()).toBe("researching");
  expect(sent("subscribe_turn")).toMatchObject([{ turn_id: "t9" }]);
  expect(starts()).toHaveLength(1);
});

it("shows a report finished meanwhile, then forgets the start", async () => {
  await openOutline();
  await startResearch();
  research.receipts.set(markers()[0].submissionId, bound("completed", 3));
  serverHas("completed", [firstRow(), outlineRow(), report()]);
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(chat.state.messages.at(-1)).toMatchObject({ id: 3, content: "Report" });
  expect(markers()).toEqual([]);
  expect(hold()).toBeUndefined();
  expect(starts()).toHaveLength(1);
});

it("keeps the start on record while its finished report cannot be loaded", async () => {
  await openOutline();
  await startResearch();
  research.receipts.set(markers()[0].submissionId, bound("completed", 3));
  vi.mocked(getSession).mockRejectedValue(new Error("offline"));
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(markers()).toHaveLength(1);
  expect(hold()).toBe("unconfirmed");
});

const refuse = (command: Command, socket: SilentSocket) => {
  if (command.type !== "start_turn") return;
  setTimeout(() => socket.receive({
    type: "protocol_error", error_code: "start_turn_rejected", message: "Refused",
    retryable: true, session_id: "s1", turn_id: "", submission_id: command.client_submission_id,
  }), 0);
};

it("unlocks a refused outline only once its id can no longer start", async () => {
  await openOutline();
  SilentSocket.answer = refuse;
  await startResearch();
  await advance(LOOKED_LONG_ENOUGH);
  expect(research.calls).toContain("retire");
  expect(markers()).toEqual([]);
  expect(hold()).toBe("failed");
  expect(starts()).toHaveLength(1);
});

it("joins research that was admitted although its start was refused", async () => {
  await openOutline();
  SilentSocket.answer = (command, socket) => {
    if (command.type === "start_turn") {
      research.receipts.set(String(command.client_submission_id), bound("running"));
      serverHas("running", [firstRow(), outlineRow()], "t9");
    }
    refuse(command, socket);
  };
  await startResearch();
  await advance(LOOKED_LONG_ENOUGH);
  expect(hold()).toBe("researching");
  expect(sent("subscribe_turn")).toMatchObject([{ turn_id: "t9" }]);
  expect(starts()).toHaveLength(1);
});

it("does not take another tab's chat for this research, or stop it", async () => {
  await openOutline();
  await startResearch();
  await act(async () => {
    chat.cancelStreamingTurn();
  });
  serverHas("running", [firstRow(), outlineRow(), row(3, "user", "Something else")], "other");
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(sent("cancel_turn").filter((item) => item.turn_id === "other")).toEqual([]);
  // Stopped before it began, so it is fenced by its own id.
  expect(research.calls).toContain("retire");
  expect(markers()).toEqual([]);
});

it("follows a start another tab recorded", async () => {
  await openOutline();
  const other = { submissionId: "theirs", sessionId: "s1", outlineId: "2", createdAt: 1, priorRuns: 0 };
  storeResearchMarker(other);
  const key = Object.keys(localStorage).find((name) => name.endsWith(":theirs"))!;
  research.receipts.set("theirs", bound("running"));
  serverHas("running", [firstRow(), outlineRow()], "t9");
  const changed = (newValue: string | null, oldValue: string | null) => act(async () => {
    window.dispatchEvent(new StorageEvent("storage", { key, newValue, oldValue }));
  });
  await changed(localStorage.getItem(key), null);
  await advance(400);
  expect(hold()).toBe("researching");
  await startResearch();
  expect(starts()).toHaveLength(0);
});

it("says so on a server that cannot be asked by id, and guesses nothing", async () => {
  const view = await openOutline();
  Object.assign(research, { recovery: false, guard: false });
  await startResearch();
  expect(starts()).toHaveLength(1);
  // An id it cannot answer for is not sent as if it could.
  expect(starts()[0].client_submission_id ?? "").toBe("");
  expect(starts()[0]).not.toHaveProperty("research_outline_message_id");
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(hold()).toBe("unconfirmed");
  expect(research.calls).toEqual([]);
  serverHas("completed", [firstRow(), outlineRow(), report()]);
  await reload(view);
  await advance(LOOKED_LONG_ENOUGH);
  // The report is shown, but it could be another tab's.
  expect(chat.state.messages.at(-1)).toMatchObject({ content: "Report" });
  expect(markers()).toHaveLength(1);
  expect(starts()).toHaveLength(1);
});

const lostWorker = (): Receipt => ({
  state: "bound", execution_ended: false,
  turn: { id: "t9", status: "failed", failure_code: "worker_lost", assistant_message_id: null },
});

it("names the outline, and no earlier run when there is none", async () => {
  await openOutline();
  await startResearch();
  expect(starts()).toMatchObject([{ research_outline_message_id: 2, persist_user_message: false }]);
  expect(starts()[0]).not.toHaveProperty("research_restart_of");
});

it("shows an ended run it did not know of, and replaces it only when asked again", async () => {
  await openOutline();
  research.attempts = [
    { submission_id: "latest", ...bound("failed") }, { submission_id: "older", ...bound("failed") },
  ];
  await startResearch();
  expect(starts()).toHaveLength(0);
  expect(hold()).toBe("failed");
  await startResearch();
  expect(starts()).toMatchObject([{ research_restart_of: "latest" }]);
});

it("joins a run another device started, and lets go when it ends", async () => {
  await openOutline();
  research.attempts = [{ submission_id: "theirs", ...bound("running") }];
  serverHas("running", [firstRow(), outlineRow()], "t9");
  await startResearch();
  expect(starts()).toHaveLength(0);
  expect(hold()).toBe("researching");
  research.attempts = [{ submission_id: "theirs", ...bound("failed") }];
  serverHas("failed", [firstRow(), outlineRow()]);
  await act(async () => {
    SilentSocket.all.at(-1)!.receive({
      type: "done", source: "", stage: "", content: "", turn_id: "t9", session_id: "s1", seq: 1,
      timestamp: 1, metadata: { status: "failed" },
    });
  });
  await advance(LOOKED_LONG_ENOUGH);
  expect(hold()).toBe("failed");
});

it("never replaces its refused start with another attempt's id by itself", async () => {
  await openOutline();
  SilentSocket.answer = (command, socket) => {
    if (command.type === "start_turn") {
      research.attempts = [{ submission_id: "theirs", ...bound("failed") }];
    }
    refuse(command, socket);
  };
  await startResearch();
  await advance(LOOKED_LONG_ENOUGH);
  expect(starts()).toHaveLength(1);
  expect(markers()).toEqual([]);
  expect(hold()).toBe("failed");
});

it.each(["its own", "another device's"])("locks the outline while %s run may have outlived its worker", async (whose) => {
  const view = await openOutline();
  if (whose === "its own") {
    await startResearch();
    research.receipts.set(markers()[0].submissionId, lostWorker());
    research.attempts = [{ submission_id: markers()[0].submissionId, ...lostWorker() }];
    await drop();
    await advance(LOOKED_LONG_ENOUGH);
    await reload(view);
  } else research.attempts = [{ submission_id: "theirs", ...lostWorker() }];
  const before = starts().length;
  const recorded = markers().length;
  for (let press = 0; press < 2; press += 1) {
    await startResearch();
    expect(starts()).toHaveLength(before);
    expect(hold()).toBe("unended");
  }
  // Asking again is all it did: the record stays, and is not given up. One
  // found on the server is recorded here too.
  expect(markers()).toHaveLength(Math.max(recorded, 1));
  await reload(view);
  expect(hold()).toBe("unended");
});

it.each([[true, "failed"], [false, "unended"]] as const)("tells a deleted run that ended (%s) from one that may not have", async (ended, expected) => {
  await openOutline();
  await startResearch();
  research.receipts.set(markers()[0].submissionId, { state: "turn_deleted", execution_ended: ended });
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(hold()).toBe(expected);
  expect(markers()).toHaveLength(ended ? 0 : 1);
  expect(starts()).toHaveLength(1);
});

// ── Requests beside research that may still be running ──────────────────────

const question = () => screen.queryByRole("alertdialog");
const answer = async (name: string) => {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name }));
  });
  await advance(400);
};
const act400 = async (action: () => void) => {
  await act(async () => {
    action();
  });
  await advance(400);
};
const researchQuestion = () => row(1, "user", "hi", { request_snapshot: {
  content: "hi", capability: "deep_research", language: "en", enabledTools: [], knowledgeBases: [],
} });
async function openInDoubt(status = "completed") {
  serverHas(status, [{ ...researchQuestion(), capability: "deep_research" }, outlineRow()]);
  storeResearchMarker({
    submissionId: "old", sessionId: "s1", outlineId: "2", createdAt: 1, priorRuns: 0, unended: true,
  });
  research.receipts.set("old", lostWorker());
  research.attempts = [{ submission_id: "old", ...lostWorker() }];
  const view = open();
  await act(async () => {
    await chat.loadSession("s1");
  });
  await advance(400);
  return view;
}

const requests: Array<[string, () => void]> = [
  ["a new question", () => void chat.sendMessage("Again", [], {}, undefined, undefined, { capability: "deep_research" })],
  ["an edited question", () => void chat.editMessage(1, "Other")],
  ["a regenerate", () => chat.regenerateLastMessage()],
];

it.each(requests)("sends %s for a new outline only once it is confirmed", async (_name, request) => {
  await openInDoubt();
  await act400(request);
  expect(question()).toHaveTextContent("may still be running");
  expect(question()).toHaveTextContent("Continuing will not stop it");
  expect(question()).toHaveTextContent("Duplicates cannot be ruled out");
  expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
  expect(starts()).toHaveLength(0);
  const before = chat.state.messages;
  await answer("Cancel");
  expect(question()).toBeNull();
  expect(starts()).toHaveLength(0);
  expect(chat.state.messages).toEqual(before);

  await act400(request);
  await answer("Create anyway");
  expect(starts()).toHaveLength(1);
  // Going on settles nothing about the old run.
  expect(markers()).toMatchObject([{ submissionId: "old" }]);
  expect(research.calls).not.toContain("retire");
});

it("asks before a failed research question is resent, with its row left alone", async () => {
  await openInDoubt("failed");
  await act400(() => void chat.resendLastMessage());
  expect(question()).not.toBeNull();
  await answer("Cancel");
  expect(starts()).toHaveLength(0);
  expect(chat.state.messages).toHaveLength(2);
});

it("takes Escape for a no", async () => {
  await openInDoubt();
  await act400(requests[0][1]);
  await act400(() => void fireEvent.keyDown(window, { key: "Escape" }));
  expect(question()).toBeNull();
  expect(starts()).toHaveLength(0);
});

it("does not ask when nothing is in doubt, or about ordinary chat", async () => {
  await openInDoubt();
  await act400(() => void chat.sendMessage("Just chat", [], {}, undefined, undefined, { capability: "chat" }));
  expect(question()).toBeNull();
  expect(starts()).toHaveLength(1);
});

it("lets a new outline through once the server says the old run ended", async () => {
  await openInDoubt();
  research.receipts.set("old", { ...lostWorker(), execution_ended: true });
  research.attempts = [];
  await act400(requests[0][1]);
  expect(question()).toBeNull();
  expect(starts()).toHaveLength(1);
});

it("still asks after a reload, and after the old turn was deleted", async () => {
  const view = await openInDoubt();
  await act400(() => void chat.deleteTurn(1));
  expect(deleteMessage).toHaveBeenCalled();
  serverHas("completed", []);
  research.attempts = [];
  research.receipts.set("old", { state: "turn_deleted", execution_ended: false });
  await reload(view);
  await advance(LOOKED_LONG_ENOUGH);
  expect(markers()).toMatchObject([{ submissionId: "old" }]);
  await act400(requests[0][1]);
  expect(question()).not.toBeNull();
  expect(starts()).toHaveLength(0);
});

it("records another device's run before its turn is deleted, or does not delete it", async () => {
  await openOutline();
  research.attempts = [{ submission_id: "theirs", ...lostWorker() }];
  vi.mocked(deleteMessage).mockClear();
  const write = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("full");
  });
  await act400(() => void chat.deleteTurn(1));
  write.mockRestore();
  expect(deleteMessage).not.toHaveBeenCalled();
  await act400(() => void chat.deleteTurn(1));
  expect(deleteMessage).toHaveBeenCalledTimes(1);
  expect(markers()).toMatchObject([{ submissionId: "theirs", unended: true }]);
});

/** The old run belongs to an outline that is no longer in this chat. */
async function openBesideOldRun() {
  storeResearchMarker({
    submissionId: "old", sessionId: "s1", outlineId: "90", createdAt: 1, priorRuns: 0, unended: true,
  });
  research.receipts.set("old", { state: "turn_deleted", execution_ended: false });
  await openOutline();
  await advance(400);
}

it("asks before another outline is started, and cancelling gives it back", async () => {
  await openBesideOldRun();
  await startResearch();
  expect(question()).toHaveTextContent("both may be billed");
  await answer("Cancel");
  expect(starts()).toHaveLength(0);
  expect(markers()).toMatchObject([{ submissionId: "old" }]);
  expect(hold()).toBe("failed");
  await startResearch();
  await answer("Start anyway");
  expect(starts()).toMatchObject([{ research_outline_message_id: 2 }]);
  expect(markers()).toHaveLength(2);
});

it("obeys the server's refusal of a confirmed start, without sending another", async () => {
  await openBesideOldRun();
  SilentSocket.answer = (command, socket) => {
    if (command.type === "start_turn") {
      research.attempts = [{ submission_id: "theirs", ...lostWorker() }];
    }
    refuse(command, socket);
  };
  await startResearch();
  await answer("Start anyway");
  await advance(LOOKED_LONG_ENOUGH);
  expect(starts()).toHaveLength(1);
  expect(hold()).toBe("unended");
});

it.each(["outline", "start"] as const)("claims nothing it cannot know in the %s question", (request) => {
  // It is also asked about a start that may never have arrived.
  const { body } = RESEARCH_CONFIRMATIONS[request];
  expect(body).toMatch(/may still be running.*will not stop it.*may be billed.*cannot be ruled out/);
  expect(body).not.toMatch(/has not been stopped|already|is billed/);
});

it("offers no way past a locked outline, not even a confirmation", async () => {
  await openInDoubt();
  await startResearch();
  expect(question()).toBeNull();
  expect(starts()).toHaveLength(0);
  expect(hold()).toBe("unended");
});

it("keeps a queued research question in the queue when it is not confirmed", async () => {
  await openInDoubt();
  await act400(() => void chat.queueMessage("Later", [
    "Later", [], {}, undefined, undefined, { capability: "deep_research" },
  ], false));
  expect(question()).not.toBeNull();
  await answer("Cancel");
  await advance(LOOKED_LONG_ENOUGH);
  // Not asked again and again, not sent, and not lost.
  expect(question()).toBeNull();
  expect(starts()).toHaveLength(0);
  expect(chat.state.queuedMessages).toMatchObject([{ content: "Later" }]);
});

it("checks a lost run again when asked, and says when nothing answered", async () => {
  await openInDoubt();
  const check = () => {
    const outcome = inquireResearch("recheck", "s1", "2").then(() => "answered", () => "unanswered");
    return advance(400).then(() => outcome);
  };
  research.reachable = false;
  expect(await check()).toBe("unanswered");
  expect(hold()).toBe("unended");
  research.reachable = true;
  expect(await check()).toBe("answered");
  expect(hold()).toBe("unended");
  // Only the server's word that it ended gives the outline back.
  const ended = { ...lostWorker(), execution_ended: true };
  research.receipts.set("old", ended);
  expect(await check()).toBe("answered");
  expect(hold()).toBe("failed");
  expect(markers()).toEqual([]);
  expect(starts()).toHaveLength(0);
});

// ── The same outline, while its last start is in doubt ──────────────────────

async function inDoubtAfterSending(setUp: () => void = () => undefined) {
  await openOutline();
  setUp();
  await startResearch();
  await drop();
  await advance(LOOKED_LONG_ENOUGH);
  expect(hold()).toBe("unconfirmed");
  return starts()[0].client_submission_id as string;
}

it("starts the same outline again only after the server withdrew the first id", async () => {
  const first = await inDoubtAfterSending();
  await startResearch();
  expect(research.receipts.get(first)).toMatchObject({ state: "retired" });
  expect(question()).toBeNull();
  expect(starts()).toHaveLength(2);
  expect(starts()[1].client_submission_id).not.toBe(first);
});

it("keeps the outline locked while the withdrawal is not answered", async () => {
  const first = await inDoubtAfterSending();
  research.reachable = false;
  await startResearch();
  expect(question()).toBeNull();
  expect(starts()).toHaveLength(1);
  expect(hold()).toBe("unconfirmed");
  expect(markers()).toMatchObject([{ submissionId: first }]);
});

it("finds, when withdrawing, a start that was admitted and never ended", async () => {
  const first = await inDoubtAfterSending();
  research.receipts.set(first, lostWorker());
  await startResearch();
  expect(starts()).toHaveLength(1);
  expect(hold()).toBe("unended");
});

const withoutRecovery = () => void Object.assign(research, { recovery: false, guard: false });

it("never restarts the same outline on a server that proves nothing", async () => {
  await inDoubtAfterSending(withoutRecovery);
  const recorded = markers();
  for (let press = 0; press < 2; press += 1) {
    await startResearch();
    // Not even asked: consent would not prove that the first one ended.
    expect(question()).toBeNull();
    expect(starts()).toHaveLength(1);
    expect(hold()).toBe("unconfirmed");
  }
  for (const inquiry of ["recheck", "withdraw"] as const) {
    expect(await inquire(inquiry)).toBe("answered");
    expect(hold()).toBe("unconfirmed");
  }
  expect(withdrawableResearch("s1").has("2")).toBe(false);
  expect(research.calls).toEqual([]);
  expect(markers()).toEqual(recorded);
});

it("still lets another outline start there, once it is confirmed", async () => {
  withoutRecovery();
  storeResearchMarker({
    submissionId: "old", sessionId: "s1", outlineId: "90", createdAt: 1, priorRuns: 0,
  });
  await openOutline();
  await startResearch();
  await answer("Cancel");
  expect(starts()).toHaveLength(0);
  await startResearch();
  await answer("Start anyway");
  expect(starts()).toHaveLength(1);
  // Consent is not proof: the first one stays on record.
  expect(markers().map((marker) => marker.submissionId)).toContain("old");
});

it("does not take such a server's refusal for proof that nothing started", async () => {
  await openOutline();
  withoutRecovery();
  SilentSocket.answer = refuse;
  await startResearch();
  await advance(LOOKED_LONG_ENOUGH);
  expect(hold()).toBe("unconfirmed");
  expect(markers()).toHaveLength(1);
});

it.each([true, false])("keeps a doubtful outline locked when its record is gone (recovery: %s)", async (recovery) => {
  await inDoubtAfterSending(recovery ? undefined : withoutRecovery);
  localStorage.clear();
  await startResearch();
  expect(question()).toBeNull();
  expect(starts()).toHaveLength(1);
  expect(hold()).toBe("unconfirmed");
});

const inquire = (inquiry: "recheck" | "withdraw", outlineId = "2") => {
  const outcome = inquireResearch(inquiry, "s1", outlineId).then(() => "answered", () => "unanswered");
  return advance(400).then(() => outcome);
};

it("unlocks only when the server withdrew the start, never on a look", async () => {
  const first = await inDoubtAfterSending();
  expect(withdrawableResearch("s1").has("2")).toBe(true);
  expect(await inquire("recheck")).toBe("answered");
  // Nor does withdrawing another outline's start touch this one.
  await inquire("withdraw", "90");
  expect(research.calls).not.toContain("retire");
  expect(hold()).toBe("unconfirmed");
  research.reachable = false;
  expect(await inquire("withdraw")).toBe("unanswered");
  expect(hold()).toBe("unconfirmed");
  research.reachable = true;
  expect(await inquire("withdraw")).toBe("answered");
  expect(research.receipts.get(first)).toMatchObject({ state: "retired" });
  expect(hold()).toBe("failed");
  expect(withdrawableResearch("s1").has("2")).toBe(false);
  expect(markers()).toEqual([]);
  // Withdrawing started nothing.
  expect(starts()).toHaveLength(1);
});

it.each([["running", "researching"], ["lost", "unended"]] as const)("locks on a withdrawal that finds the start %s", async (found, expected) => {
  const first = await inDoubtAfterSending();
  research.receipts.set(first, found === "lost" ? lostWorker() : bound("running"));
  if (found === "running") serverHas("running", [firstRow(), outlineRow()], "t9");
  await inquire("withdraw");
  expect(hold()).toBe(expected);
  expect(withdrawableResearch("s1").has("2")).toBe(false);
  expect(markers()).toHaveLength(1);
  expect(starts()).toHaveLength(1);
});

it("gives the outline back without a doubt when the start never left", async () => {
  await openOutline();
  SilentSocket.reachable = false;
  await startResearch();
  await advance(LOOKED_LONG_ENOUGH);
  expect(starts()).toHaveLength(0);
  expect(markers()).toEqual([]);
  expect(hold()).toBe("failed");
});

it("does not unlock an outline for one of two starts", async () => {
  for (const [submissionId, createdAt] of [["unknown", 1], ["ended", 2]] as const) {
    storeResearchMarker({ submissionId, sessionId: "s1", outlineId: "2", createdAt, priorRuns: 0 });
  }
  research.receipts.set("ended", bound("failed"));
  await openOutline();
  await advance(LOOKED_LONG_ENOUGH);
  expect(markers()).toMatchObject([{ submissionId: "unknown" }]);
  expect(hold()).toBe("unconfirmed");
});
