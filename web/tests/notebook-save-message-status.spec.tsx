import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import SaveToNotebookModal from "@/components/notebook/SaveToNotebookModal";
import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { apiFetch } from "@/lib/api";
import { buildConversationNotebookSave } from "@/lib/conversation-notebook-save";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/components/common/PickerShell", () => ({
  default: ({ open, children }: { open: boolean; children: React.ReactNode }) =>
    open ? <div>{children}</div> : null,
}));
vi.mock("@/components/common/PickerHeader", () => ({ default: () => null }));
vi.mock("@/features/notes/components/AddToNote", () => ({
  default: ({ markdown }: { markdown: string }) => <output data-testid="note">{markdown}</output>,
}));
vi.mock("@/lib/notebook-api", () => ({
  listNotebooks: async () => [{ id: "qa", name: "QA collection", record_count: 0 }],
  createNotebook: vi.fn(),
}));
vi.mock("@/lib/api", () => ({ apiUrl: (url: string) => url, apiFetch: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const event = (type: string, metadata: Record<string, unknown> = {}) =>
  ({ type, content: "", metadata, source: "", stage: "" }) as unknown as StreamEvent;

const user = (id: number, content: string, extra: Partial<MessageItem> = {}): MessageItem => ({
  id, role: "user", content, parentMessageId: null, ...extra,
});
const reply = (id: number, parent: number, content: string, extra: Partial<MessageItem> = {}): MessageItem => ({
  id, role: "assistant", content, parentMessageId: parent, ...extra,
});

function build(messages: MessageItem[], extra: { isStreaming?: boolean; selectedBranches?: Record<string, number> } = {}) {
  return buildConversationNotebookSave(messages, {
    source: "chat",
    fallbackTitle: "Chat Session",
    activeCapability: "chat",
    language: "en",
    sessionId: "synthetic",
    selectedBranches: {},
    ...extra,
  });
}
const statuses = (...args: Parameters<typeof build>) =>
  build(...args).modalMessages.map((message) => message.status);

// Five rows, as reported: #3 has no text and #5 was never confirmed.
const reported: MessageItem[] = [
  user(1, "Settled question"),
  reply(2, 1, "Settled answer"),
  reply(3, 2, "", { events: [event("result")] }),
  reply(4, 3, "Later answer"),
  user(-5, "Unconfirmed draft", {
    parentMessageId: 4, failedSubmission: true, failedSubmissionUnconfirmed: true,
  }),
];

function open(messages: MessageItem[], extra: Parameters<typeof build>[1] = {}) {
  const props = (rows: MessageItem[]) => {
    const { payload, modalMessages } = build(rows, extra);
    return { payload, messages: modalMessages };
  };
  const onClose = vi.fn();
  const view = render(<SaveToNotebookModal open {...props(messages)} onClose={onClose} />);
  return {
    refresh: (rows: MessageItem[], isOpen = true) =>
      view.rerender(<SaveToNotebookModal open={isOpen} {...props(rows)} onClose={onClose} />),
  };
}
const row = (name: RegExp) => screen.getByRole("button", { name });
const save = () => screen.getByRole("button", { name: "Save" });
const sentBody = () => JSON.parse(String(vi.mocked(apiFetch).mock.calls[0][1]?.body));

it("tells unsent, unconfirmed and in-flight messages from settled ones", () => {
  const draft = (extra: Partial<MessageItem>) => [user(1, "Q"), reply(2, 1, "A"), user(-3, "Draft", { parentMessageId: 2, ...extra })];

  expect(statuses(draft({ failedSubmission: true }))).toEqual([undefined, undefined, "unsent"]);
  expect(statuses(draft({ failedSubmission: true, failedSubmissionUnconfirmed: true })))
    .toEqual([undefined, undefined, "unconfirmed"]);
  // Sent, but its reply row has not been added yet.
  expect(statuses(draft({}))).toEqual([undefined, undefined, "pending"]);
  // A retry clears `failedSubmission` while the request is in flight.
  const retried = [...draft({ failedSubmission: false, failedSubmissionUnconfirmed: true }), reply(-4, -3, "Part")];
  expect(statuses(retried, { isStreaming: true })).toEqual([undefined, undefined, "pending", "pending"]);
  expect(statuses(retried)).toEqual([undefined, undefined, undefined, undefined]);
});

it("marks only the live reply as pending when a saved question is answered again", () => {
  expect(statuses([user(1, "Q"), reply(-2, 1, "Part")], { isStreaming: true })).toEqual([undefined, "pending"]);
});

it.each([
  ["a terminal error", event("error", { turn_terminal: true })],
  ["a cancelled turn", event("done", { status: "cancelled" })],
  ["a failed turn", event("done", { status: "failed" })],
])("marks a reply ended by %s as incomplete", (_name, ending) => {
  expect(statuses([user(1, "Q"), reply(2, 1, "Part", { events: [ending] })])).toEqual([undefined, "incomplete"]);
});

it("does not mark a reply that recovered from an ordinary error", () => {
  const events = [event("error"), event("done", { status: "completed" })];
  expect(statuses([user(1, "Q"), reply(2, 1, "A", { events })])).toEqual([undefined, undefined]);
});

it("offers only the branch on screen", () => {
  const rows = [user(1, "Old wording"), reply(2, 1, "Old answer"), user(3, "New wording"), reply(4, 3, "New answer")];
  const shown = (selected: number) =>
    build(rows, { selectedBranches: { null: selected } }).modalMessages.map((message) => message.content);

  expect(shown(3)).toEqual(["New wording", "New answer"]);
  expect(shown(1)).toEqual(["Old wording", "Old answer"]);
});

it("does not open for a conversation with nothing settled, nor name a record after a draft", () => {
  expect(build([user(-1, "Draft", { failedSubmission: true })]).payload).toBeNull();
  const { payload } = build(reported);
  expect(payload?.title).toBe("Settled question");
  expect(payload?.metadata.total_message_count).toBe(3);
});

it("leaves the unconfirmed and empty messages out of the choice, the request and the note", async () => {
  vi.mocked(apiFetch).mockImplementation(() => new Promise(() => undefined));
  open(reported);

  expect(row(/#5.*Not confirmed/)).toBeDisabled();
  expect(row(/#3.*\(empty message\)/)).toBeDisabled();
  for (const name of [/#1/, /#2/, /#4/]) expect(row(name)).toHaveAttribute("aria-pressed", "true");

  fireEvent.click(screen.getByRole("button", { name: "Clear" }));
  fireEvent.click(screen.getByRole("button", { name: "Select all" }));
  expect(row(/#5/)).toHaveAttribute("aria-pressed", "false");
  expect(row(/#3/)).toHaveAttribute("aria-pressed", "false");
  // The draft is not the last turn: the settled one before it is.
  fireEvent.click(screen.getByRole("button", { name: "Last turn" }));
  expect(row(/#4/)).toHaveAttribute("aria-pressed", "true");
  expect(row(/#5/)).toHaveAttribute("aria-pressed", "false");

  expect(await screen.findByTestId("note")).not.toHaveTextContent("Unconfirmed draft");
  fireEvent.click(await screen.findByText("QA collection"));
  fireEvent.click(save());
  await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));

  const body = sentBody();
  expect(JSON.stringify(body)).not.toContain("Unconfirmed draft");
  expect(body).toMatchObject({
    title: "Settled question",
    user_query: "Settled question",
    metadata: { message_count: 3, total_message_count: 3, selected_message_indexes: [0, 1, 3] },
  });
});

it("saves an unfinished reply only when picked, and says so in the record", async () => {
  vi.mocked(apiFetch).mockImplementation(() => new Promise(() => undefined));
  open([user(1, "Q"), reply(2, 1, "Half an answer", { events: [event("error", { turn_terminal: true })] })]);

  const partial = row(/#2.*This reply did not finish\./);
  expect(partial).toBeEnabled();
  expect(partial).toHaveAttribute("aria-pressed", "false");
  fireEvent.click(partial);
  fireEvent.click(await screen.findByText("QA collection"));
  fireEvent.click(save());
  await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));

  expect(sentBody().output).toBe(
    "## User\nQ\n\n## Assistant\n> This reply did not finish.\n\nHalf an answer",
  );
});

it("keeps the choices made while the conversation changes behind the dialog", async () => {
  const view = open(reported);
  fireEvent.click(await screen.findByText("QA collection"));
  fireEvent.click(row(/#4/));
  expect(save()).toBeEnabled();

  view.refresh([...reported.slice(0, 4), user(5, "Now confirmed", { parentMessageId: 4 }), reply(6, 5, "New answer")]);
  expect(row(/#4/)).toHaveAttribute("aria-pressed", "false");
  expect(screen.queryByText("New answer")).toBeNull();
  expect(save()).toBeEnabled();
});

it("keeps a failed save's error on screen when the conversation refreshes", async () => {
  vi.mocked(apiFetch).mockResolvedValue(new Response('data: {"type":"error","detail":"Synthetic failure"}\n\n'));
  const view = open(reported);
  fireEvent.click(await screen.findByText("QA collection"));
  fireEvent.click(save());
  expect(await screen.findByText("Synthetic failure")).toBeInTheDocument();

  view.refresh([...reported]);
  expect(screen.getByText("Synthetic failure")).toBeInTheDocument();
});

it("reads the conversation again the next time it opens", async () => {
  const view = open(reported);
  await screen.findByText("QA collection");
  const later = [...reported.slice(0, 4), user(5, "Now confirmed", { parentMessageId: 4 })];
  view.refresh(later, false);
  view.refresh(later);
  expect(row(/#5.*Now confirmed/)).toHaveAttribute("aria-pressed", "true");
  await screen.findByText("QA collection");
});
