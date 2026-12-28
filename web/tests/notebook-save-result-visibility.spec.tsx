import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import SaveToNotebookModal from "@/components/notebook/SaveToNotebookModal";
import { apiFetch } from "@/lib/api";
import { listNotebooks, type NotebookSummary } from "@/lib/notebook-api";
import { subscribeNotifications, type Notification } from "@/lib/notifications";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values: Record<string, unknown> = {}) =>
      key.replace(/{{(\w+)}}/g, (_match, name: string) => String(values[name])),
  }),
}));
vi.mock("@/components/common/PickerShell", () => ({
  default: ({ open, children }: { open: boolean; children: React.ReactNode }) =>
    open ? <div>{children}</div> : null,
}));
vi.mock("@/components/common/PickerHeader", () => ({ default: () => null }));
vi.mock("@/features/notes/components/AddToNote", () => ({ default: () => null }));
vi.mock("@/lib/notebook-api", () => ({ listNotebooks: vi.fn(), createNotebook: vi.fn() }));
vi.mock("@/lib/api", () => ({ apiUrl: (url: string) => url, apiFetch: vi.fn() }));

const payload = { recordType: "chat" as const, title: "Title", userQuery: "Question", output: "Answer" };
const collections = (first: number, second = 0) =>
  [
    { id: "a", name: "First", record_count: first },
    { id: "b", name: "Second", record_count: second },
  ] as NotebookSummary[];
const reply = (event: object) => new Response(`data: ${JSON.stringify(event)}\n\n`);

let toasts: Notification[] = [];
let unsubscribe = () => {};

beforeEach(() => {
  toasts = [];
  unsubscribe = subscribeNotifications((toast) => toasts.push(toast));
  vi.mocked(listNotebooks).mockResolvedValue(collections(0));
});
afterEach(() => {
  cleanup();
  unsubscribe();
  vi.clearAllMocks();
});

async function save(names: string[], onSaved?: () => void) {
  const onClose = vi.fn();
  render(<SaveToNotebookModal open payload={payload} onClose={onClose} onSaved={onSaved} />);
  await screen.findByText("First");
  for (const name of names) fireEvent.click(screen.getByText(name));
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
  });
  return onClose;
}
const pressed = (name: RegExp) => screen.getByRole("button", { name }).getAttribute("aria-pressed");

it("says that it is saving while the request is open", async () => {
  vi.mocked(apiFetch).mockImplementation(() => new Promise(() => undefined));
  await save(["First"]);
  expect(await screen.findByRole("button", { name: "Saving..." })).toBeDisabled();
});

it("confirms a save with a toast that outlives the dialog", async () => {
  vi.mocked(apiFetch).mockResolvedValue(reply({ type: "result", added_to_notebooks: ["a"] }));
  const onClose = await save(["First"]);
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(toasts).toMatchObject([{ message: "Saved to notebook.", tone: "success" }]);
});

it("leaves the confirmation to a caller that gives its own", async () => {
  vi.mocked(apiFetch).mockResolvedValue(reply({ type: "result", added_to_notebooks: ["a"] }));
  const onSaved = vi.fn();
  await save(["First"], onSaved);
  await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  expect(toasts).toEqual([]);
});

it("explains a failed summary in plain words and folds the raw answer away", async () => {
  const raw = 'HTTP 400 {"error":{"code":"synthetic_code"}}';
  vi.mocked(apiFetch).mockResolvedValue(reply({ type: "error", saved: false, detail: raw }));
  const onClose = await save(["First"]);

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Failed to save to notebook.");
  expect(alert).toHaveTextContent("The summary could not be generated, so nothing was saved.");
  expect(alert).toHaveTextContent("The model service did not accept the request.");
  expect(alert).not.toHaveTextContent("synthetic_code");
  const details = screen.getByText("Technical details").closest("details");
  expect(details).not.toHaveAttribute("open");
  expect(details).toHaveTextContent(raw);

  // Nothing was written, so the choice stays ready for another try.
  expect(onClose).not.toHaveBeenCalled();
  expect(toasts).toEqual([]);
  expect(pressed(/First/)).toBe("true");
  expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
});

it("does not blame the model when DeepTutor itself refuses the request", async () => {
  vi.mocked(apiFetch).mockResolvedValue(new Response("", { status: 422 }));
  await save(["First"]);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Failed to save to notebook.");
  expect(alert).not.toHaveTextContent("model service");
  expect(screen.getByText("HTTP 422")).toBeInTheDocument();
});

it.each([
  ["the answer stops early", () => Promise.resolve(new Response('data: {"type":"summary_chunk","content":"Part"}\n\n'))],
  ["the connection drops", () => Promise.reject(new TypeError("Synthetic network error"))],
  ["a gateway times out", () => Promise.resolve(new Response("", { status: 504 }))],
  ["the server fails without ruling out a write", () => Promise.resolve(reply({ type: "error", detail: "Synthetic reason" }))],
])("does not claim failure or invite a repeat when %s", async (_name, answer) => {
  vi.mocked(listNotebooks).mockResolvedValueOnce(collections(0)).mockResolvedValue(collections(1));
  vi.mocked(apiFetch).mockImplementation(answer);
  await save(["First"]);

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("It is not clear whether this was saved");
  expect(alert).toHaveTextContent("you could end up with two copies");
  expect(alert).not.toHaveTextContent("Failed to save");
  expect(alert).not.toHaveTextContent("Try again");
  expect(await screen.findByText("1 records")).toBeInTheDocument();
  expect(apiFetch).toHaveBeenCalledTimes(1);

  // Saving again takes choosing the collection again, beside its new count.
  expect(pressed(/First/)).toBe("false");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  fireEvent.click(screen.getByText("First"));
  expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
});

it("keeps the save error when the counts cannot be read", async () => {
  vi.mocked(listNotebooks).mockResolvedValueOnce(collections(0)).mockRejectedValue(new Error("Offline"));
  vi.mocked(apiFetch).mockResolvedValue(reply({ type: "error", saved: false, detail: "Synthetic reason" }));
  await save(["First"]);
  expect(await screen.findByRole("alert")).toHaveTextContent("Failed to save to notebook.");
  await waitFor(() => expect(listNotebooks).toHaveBeenCalledTimes(2));
  expect(screen.getByText("First")).toBeInTheDocument();
});

it("keeps only the collections that missed a partial save selected", async () => {
  vi.mocked(apiFetch).mockResolvedValue(reply({ type: "result", added_to_notebooks: ["a"] }));
  const onClose = await save(["First", "Second"]);

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Could not save to: Second");
  expect(alert).toHaveTextContent("Saved to: First");
  expect(pressed(/First/)).toBe("false");
  expect(pressed(/Second/)).toBe("true");
  expect(onClose).not.toHaveBeenCalled();
  expect(toasts).toEqual([]);
});

it("repeats a partial miss in a toast for callers that close the dialog", async () => {
  vi.mocked(apiFetch).mockResolvedValue(reply({ type: "result", added_to_notebooks: ["a"] }));
  const onSaved = vi.fn();
  await save(["First", "Second"], onSaved);
  await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  expect(toasts).toMatchObject([{ message: "Could not save to: Second", tone: "error" }]);
});
