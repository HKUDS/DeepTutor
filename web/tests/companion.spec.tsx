import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import CompanionPage from "@/app/(shell)/(workspace)/companion/page";
import { initI18n } from "@/i18n/init";

const api = vi.hoisted(() => ({
  initCompanion: vi.fn(),
  confirmPersona: vi.fn(),
  getCompanionHistory: vi.fn(),
  streamCompanionMessage: vi.fn(),
}));

vi.mock("@/lib/companion-api", () => ({
  initCompanion: api.initCompanion,
  confirmPersona: api.confirmPersona,
  getCompanionHistory: api.getCompanionHistory,
  streamCompanionMessage: api.streamCompanionMessage,
  DEFAULT_HISTORY_LIMIT: 50,
  HISTORY_LIMIT_MIN: 1,
  HISTORY_LIMIT_MAX: 200,
}));

vi.mock("@/hooks/useActiveWorkspaceId", () => ({
  useActiveWorkspaceId: () => "ws-1",
}));

vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <div>{content}</div>,
}));

initI18n("en");

const PERSONAS = [
  { id: "classmate", name: "Study Buddy", description: "Easygoing classmate." },
  { id: "senior", name: "Gentle Senior", description: "Patient upperclassman." },
];

function initResponse(overrides: Record<string, unknown> = {}) {
  return {
    partner_id: "p1",
    persona_id: "classmate",
    confirmed: true,
    personas: PERSONAS,
    workspace_id: "ws-1",
    ...overrides,
  };
}

function historyPage(
  messages: Array<{ role: string; content: string }>,
  nextBefore: number | null = null,
) {
  return { messages, next_before: nextBefore, start: 0, total: messages.length };
}

function streamOf(events: Array<Record<string, unknown>>) {
  return async function* () {
    for (const event of events) {
      yield event;
    }
  };
}

function sendMessage(text: string) {
  const input = screen.getByLabelText("Companion message");
  fireEvent.change(input, { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
}

beforeEach(() => {
  api.initCompanion.mockReset();
  api.confirmPersona.mockReset();
  api.getCompanionHistory.mockReset();
  api.streamCompanionMessage.mockReset();
});

describe("CompanionPage", () => {
  it("shows the persona picker with classmate selected when unconfirmed, then confirms and loads history", async () => {
    api.initCompanion.mockResolvedValue(initResponse({ confirmed: false }));
    api.confirmPersona.mockResolvedValue({
      partner_id: "p1",
      persona_id: "classmate",
      greeting_sent: true,
    });
    api.getCompanionHistory.mockResolvedValue(
      historyPage([{ role: "assistant", content: "Hi, I'm your study buddy!" }]),
    );

    render(<CompanionPage />);

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toBeInTheDocument();
    expect(api.initCompanion).toHaveBeenCalledWith("ws-1");

    const classmate = screen.getByRole("button", { name: /Study Buddy/ });
    expect(classmate).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /Gentle Senior/ })).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));

    await waitFor(() =>
      expect(api.confirmPersona).toHaveBeenCalledWith("p1", "classmate"),
    );
    expect(
      await screen.findByText("Hi, I'm your study buddy!"),
    ).toBeInTheDocument();
    expect(api.getCompanionHistory).toHaveBeenCalledWith(undefined);
  });

  it("loads history directly when the companion is already confirmed and pages backwards", async () => {
    api.initCompanion.mockResolvedValue(initResponse());
    api.getCompanionHistory
      .mockResolvedValueOnce(
        historyPage(
          [
            { role: "user", content: "hello" },
            { role: "assistant", content: "hello!" },
          ],
          12,
        ),
      )
      .mockResolvedValueOnce(
        historyPage([{ role: "user", content: "an earlier question" }], null),
      );

    render(<CompanionPage />);

    expect(await screen.findByText("hello!")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    fireEvent.click(
      await screen.findByRole("button", { name: "Load earlier messages" }),
    );

    await waitFor(() =>
      expect(api.getCompanionHistory).toHaveBeenLastCalledWith({
        before: 12,
        limit: 50,
      }),
    );
    expect(await screen.findByText("an earlier question")).toBeInTheDocument();
    expect(screen.getByText("hello")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Load earlier messages" }),
    ).not.toBeInTheDocument();
  });

  it("renders the SSE thinking indicator and appends the final content", async () => {
    api.initCompanion.mockResolvedValue(initResponse());
    api.getCompanionHistory.mockResolvedValue(historyPage([]));

    let releaseContent!: () => void;
    const gate = new Promise<void>((resolve) => {
      releaseContent = resolve;
    });
    api.streamCompanionMessage.mockImplementation(async function* () {
      yield { kind: "thinking", payload: { content: "" } };
      await gate;
      yield { kind: "content", payload: { content: "The answer is 42." } };
      yield { kind: "done", payload: { partner_id: "p1" } };
    });

    render(<CompanionPage />);
    await screen.findByText("No messages yet.");

    sendMessage("What is the answer?");

    expect(await screen.findByText("What is the answer?")).toBeInTheDocument();
    expect(await screen.findByText("Thinking…")).toBeInTheDocument();
    expect(api.streamCompanionMessage).toHaveBeenCalledWith("What is the answer?");

    await act(async () => {
      releaseContent();
    });

    expect(await screen.findByText("The answer is 42.")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("Thinking…")).not.toBeInTheDocument());
    expect(api.streamCompanionMessage).toHaveBeenCalledTimes(1);
  });

  it("marks the user message failed on an SSE error and never auto-retries", async () => {
    api.initCompanion.mockResolvedValue(initResponse());
    api.getCompanionHistory.mockResolvedValue(historyPage([]));
    api.streamCompanionMessage.mockImplementation(
      streamOf([{ kind: "error", payload: { detail: "Companion is busy right now." } }]),
    );

    render(<CompanionPage />);
    await screen.findByText("No messages yet.");

    sendMessage("Are you there?");

    expect(await screen.findByText("Companion is busy right now.")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Retry message" }),
    ).toBeInTheDocument();
    expect(api.streamCompanionMessage).toHaveBeenCalledTimes(1);

    // Give any (illegal) auto-retry a chance to fire: it must not.
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(api.streamCompanionMessage).toHaveBeenCalledTimes(1);
    // Initial load + the pre-send baseline snapshot; no reconcile fetch yet.
    expect(api.getCompanionHistory).toHaveBeenCalledTimes(2);
    expect(api.getCompanionHistory).toHaveBeenCalledWith({ limit: 1 });
  });

  it("on manual retry reconciles with history and does not resend a message that already landed", async () => {
    api.initCompanion.mockResolvedValue(initResponse());
    api.getCompanionHistory
      .mockResolvedValueOnce(historyPage([]))
      .mockResolvedValueOnce(historyPage([]))
      .mockResolvedValueOnce(
        historyPage([
          { role: "user", content: "Are you there?" },
          { role: "assistant", content: "I'm here." },
        ]),
      );
    api.streamCompanionMessage.mockImplementation(
      streamOf([{ kind: "error", payload: { detail: "Lost connection." } }]),
    );

    render(<CompanionPage />);
    await screen.findByText("No messages yet.");
    sendMessage("Are you there?");
    expect(await screen.findByText("Lost connection.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry message" }));

    await waitFor(() =>
      expect(api.getCompanionHistory).toHaveBeenLastCalledWith({ limit: 200 }),
    );
    expect(await screen.findByText("I'm here.")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Retry message" }),
    ).not.toBeInTheDocument();
    // The message was already on the server: no second /chat call.
    expect(api.streamCompanionMessage).toHaveBeenCalledTimes(1);
  });

  it("on manual retry resends when the failed message is not in history", async () => {
    api.initCompanion.mockResolvedValue(initResponse());
    api.getCompanionHistory
      .mockResolvedValueOnce(historyPage([]))
      .mockResolvedValueOnce(historyPage([]))
      .mockResolvedValueOnce(historyPage([]));
    api.streamCompanionMessage
      .mockImplementationOnce(
        streamOf([{ kind: "error", payload: { detail: "Transient failure." } }]),
      )
      .mockImplementationOnce(
        streamOf([
          { kind: "content", payload: { content: "Second attempt works." } },
          { kind: "done", payload: { partner_id: "p1" } },
        ]),
      );

    render(<CompanionPage />);
    await screen.findByText("No messages yet.");
    sendMessage("Try me");
    expect(await screen.findByText("Transient failure.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry message" }));

    expect(await screen.findByText("Second attempt works.")).toBeInTheDocument();
    expect(api.streamCompanionMessage).toHaveBeenCalledTimes(2);
    expect(api.streamCompanionMessage).toHaveBeenLastCalledWith("Try me");
    expect(
      screen.queryByRole("button", { name: "Retry message" }),
    ).not.toBeInTheDocument();
  });

  it("switches personality from settings without reloading history or resending a greeting", async () => {
    api.initCompanion.mockResolvedValue(initResponse());
    api.getCompanionHistory.mockResolvedValue(
      historyPage([{ role: "assistant", content: "Old greeting." }]),
    );
    api.confirmPersona.mockResolvedValue({
      partner_id: "p1",
      persona_id: "senior",
      greeting_sent: false,
    });

    render(<CompanionPage />);
    await screen.findByText("Old greeting.");

    fireEvent.click(
      screen.getByRole("button", { name: "Companion settings" }),
    );
    fireEvent.click(await screen.findByRole("button", { name: /Gentle Senior/ }));

    await waitFor(() =>
      expect(api.confirmPersona).toHaveBeenCalledWith("p1", "senior"),
    );
    expect(api.getCompanionHistory).toHaveBeenCalledTimes(1);
    expect(api.streamCompanionMessage).not.toHaveBeenCalled();
    expect(await screen.findByText("Gentle Senior")).toBeInTheDocument();
  });

  it("surfaces an initial history load failure with a retry instead of an empty history", async () => {
    api.initCompanion.mockResolvedValue(initResponse());
    api.getCompanionHistory
      .mockRejectedValueOnce(new Error("History request failed: 500"))
      .mockResolvedValueOnce(
        historyPage([{ role: "assistant", content: "Recovered greeting." }]),
      );

    render(<CompanionPage />);

    expect(
      await screen.findByText("Something went wrong. Try again."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("History request failed: 500"),
    ).toBeInTheDocument();
    expect(screen.queryByText("No messages yet.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("Recovered greeting.")).toBeInTheDocument();
    expect(api.getCompanionHistory).toHaveBeenCalledTimes(2);
  });

  it("retry reconciliation ignores an earlier message with identical text", async () => {
    api.initCompanion.mockResolvedValue(initResponse());
    const oldHistory = historyPage([
      { role: "user", content: "Same question" },
      { role: "assistant", content: "Old answer" },
    ]);
    api.getCompanionHistory
      .mockResolvedValueOnce(oldHistory) // initial load, total = 2
      .mockResolvedValueOnce(oldHistory) // pre-send baseline, total = 2
      .mockResolvedValueOnce(oldHistory); // reconcile: nothing appended since
    api.streamCompanionMessage
      .mockImplementationOnce(
        streamOf([{ kind: "error", payload: { detail: "Transient failure." } }]),
      )
      .mockImplementationOnce(
        streamOf([
          { kind: "content", payload: { content: "New answer." } },
          { kind: "done", payload: { partner_id: "p1" } },
        ]),
      );

    render(<CompanionPage />);
    expect(await screen.findByText("Old answer")).toBeInTheDocument();

    sendMessage("Same question");
    expect(await screen.findByText("Transient failure.")).toBeInTheDocument();
    // The earlier "Same question" in history must not be treated as this send.
    expect(api.streamCompanionMessage).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Retry message" }));

    expect(await screen.findByText("New answer.")).toBeInTheDocument();
    expect(api.streamCompanionMessage).toHaveBeenCalledTimes(2);
    expect(api.streamCompanionMessage).toHaveBeenLastCalledWith("Same question");
    expect(
      screen.queryByRole("button", { name: "Retry message" }),
    ).not.toBeInTheDocument();
  });
});
