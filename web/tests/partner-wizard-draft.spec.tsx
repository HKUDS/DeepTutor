/** The New partner wizard: leaving, coming back, and what Review promises. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import NewPartnerPage from "@/app/(shell)/(workspace)/partners/new/page";
import { partnerDraftScope, readPartnerDraft } from "@/lib/partner-wizard-draft";
import { updateRecoveryPrincipal } from "@/lib/recovery-principal";

const api = vi.hoisted(() => ({ create: vi.fn(), tools: vi.fn(), push: vi.fn() }));
const translate = vi.hoisted(
  () => (key: string, vars?: Record<string, unknown>) =>
    key.replace(/{{(\w+)}}/g, (_, name) => String(vars?.[name] ?? "")),
);
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translate, i18n: { language: "en" } }),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: api.push }) }));
vi.mock("@/lib/llm-options", () => ({
  listLLMOptions: async () => ({ options: [], active: null }),
  sameLLMSelection: () => false,
}));
vi.mock("@/lib/partners-api", () => ({
  createPartner: api.create,
  getToolOptions: api.tools,
}));
vi.mock("@/features/knowledge/api/catalog", () => ({
  listKnowledgeBases: async () => [{ id: "kb-1", name: "Synthetic probability" }],
}));
vi.mock("@/lib/skills-api", () => ({
  listSkills: async () => [{ name: "concept-explainer" }, { name: "quiz-maker" }],
}));
vi.mock("@/lib/notebook-api", () => ({ listNotebooks: async () => [] }));
vi.mock("@/shared/ui/Tooltip", () => ({
  default: ({ children }: { children: React.ReactNode }) => children,
}));
vi.mock("@/components/partners/FaceEditor", () => ({ default: () => null }));
vi.mock("@/components/partners/PartnerReplyLanguageSelect", () => ({ default: () => null }));
vi.mock("@/components/partners/PartnerModelPicker", () => ({ default: () => null }));
vi.mock("@/components/partners/PartnerModelSelect", () => ({ default: () => null }));
vi.mock("@/components/partners/PartnerWorkspacePicker", () => ({ default: () => null }));
vi.mock("@/components/partners/SoulPicker", () => ({ default: () => null }));

const signIn = (user_id: string) =>
  updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id });
/** Mount and let the model and tool lists arrive. */
const open = async () => {
  let view!: ReturnType<typeof render>;
  await act(async () => {
    view = render(<NewPartnerPage />);
  });
  return view;
};
const nameField = () => screen.getByPlaceholderText("e.g. Ada") as HTMLInputElement;
const next = () => fireEvent.click(screen.getByRole("button", { name: "Continue" }));
const stepButton = (name: string) => screen.getByRole("button", { name });
const row = (label: string) =>
  within(screen.getByText(label, { selector: "dt" }).parentElement as HTMLElement);

beforeEach(() => {
  localStorage.clear();
  api.create.mockReset().mockResolvedValue({ partner_id: "ada" });
  api.push.mockReset();
  api.tools.mockReset().mockResolvedValue({
    tools: [{ name: "web_search" }, { name: "reason" }],
    builtin_tools: [{ name: "rag" }, { name: "read_skill" }, { name: "exec" }],
    mcp_tools: [],
  });
  signIn("ann");
});
afterEach(() => {
  cleanup();
  updateRecoveryPrincipal(null);
});

it("keeps an edited draft after leaving, and stays quiet for an untouched form", async () => {
  const first = await open();
  first.unmount();
  const untouched = await open();
  expect(screen.queryByText("Draft restored")).not.toBeInTheDocument();
  fireEvent.change(nameField(), { target: { value: "Unsaved partner" } });
  next();
  untouched.unmount();

  await open();
  expect(screen.getByText("Draft restored")).toBeInTheDocument();
  fireEvent.click(stepButton("Identity"));
  expect(nameField().value).toBe("Unsaved partner");
});

it("keeps draft notices on their own line, clear of the step labels", async () => {
  await open();
  const stepper = () => screen.getByRole("list").parentElement as HTMLElement;
  const line = () => stepper().nextElementSibling as HTMLElement;
  // The line is there before anything is typed, so the form doesn't move.
  const reserved = line();
  expect(reserved).toBeEmptyDOMElement();
  fireEvent.change(nameField(), { target: { value: "Ada" } });
  expect(line()).toBe(reserved);
  expect(within(reserved).getByText("Draft saved")).toBeInTheDocument();
  expect(within(stepper()).queryByText("Draft saved")).not.toBeInTheDocument();

  cleanup();
  await open();
  expect(within(line()).getByRole("status")).toHaveTextContent("Draft restored");
  expect(within(line()).getByRole("button", { name: "Start over" })).toBeEnabled();
});

it("discards a draft only after confirmation", async () => {
  await open();
  fireEvent.change(nameField(), { target: { value: "Ada" } });
  cleanup();
  await open();

  fireEvent.click(screen.getByRole("button", { name: "Start over" }));
  fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }));
  expect(nameField().value).toBe("Ada");

  fireEvent.click(screen.getByRole("button", { name: "Start over" }));
  fireEvent.click(
    within(screen.getByRole("alertdialog")).getByRole("button", { name: "Start over" }),
  );
  expect(nameField().value).toBe("");
  expect(readPartnerDraft(partnerDraftScope()!)).toBeNull();
});

it("never offers one account's draft to another", async () => {
  await open();
  fireEvent.change(nameField(), { target: { value: "Ann's partner" } });
  cleanup();
  signIn("bob");
  await open();
  expect(nameField().value).toBe("");
});

it("says so, and asks before the tab closes, when the browser refuses the draft", async () => {
  // The harness installs its own storage class, so patch what is really used.
  const full = vi.spyOn(Object.getPrototypeOf(localStorage) as Storage, "setItem").mockImplementation(() => {
    throw new DOMException("full", "QuotaExceededError");
  });
  await open();
  const closing = () => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };
  expect(closing()).toBe(false);
  fireEvent.change(nameField(), { target: { value: "Ada" } });
  expect(screen.getByRole("alert")).toHaveTextContent("could not save the draft");
  expect(closing()).toBe(true);
  full.mockRestore();
});

it("names enabled tools and copied resources, and returns from an edit", async () => {
  await open();
  fireEvent.change(nameField(), { target: { value: "Probability" } });
  next();
  next();
  for (const none of await screen.findAllByRole("button", { name: "None" })) fireEvent.click(none);
  fireEvent.click(screen.getByRole("checkbox", { name: "rag" }));
  next();
  fireEvent.click(await screen.findByRole("button", { name: "Synthetic probability" }));
  fireEvent.click(screen.getByRole("button", { name: "quiz-maker" }));
  next();

  expect(row("System tools").getByText("None")).toBeInTheDocument();
  expect(row("Built-in tools").getByText("rag")).toBeInTheDocument();
  expect(row("Knowledge bases").getByText("Synthetic probability")).toBeInTheDocument();
  expect(row("Skills").getByText("concept-explainer")).toBeInTheDocument();
  expect(row("Memory").getByText("Always on")).toBeInTheDocument();
  expect(screen.getByText(/read_skill tool is off/)).toBeInTheDocument();

  // Clearing every skill must survive going back to the Library step.
  fireEvent.click(screen.getByRole("button", { name: "Edit: Skills" }));
  fireEvent.click(await screen.findByRole("button", { name: "concept-explainer" }));
  fireEvent.click(stepButton("Mind"));
  fireEvent.click(stepButton("Library"));
  await screen.findByRole("button", { name: "concept-explainer" });
  fireEvent.click(stepButton("Review"));
  expect(row("Skills").getByText("None")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Create partner" }));
  await waitFor(() => expect(api.push).toHaveBeenCalledWith("/partners/ada"));
  expect(api.create.mock.calls[0][0]).toMatchObject({
    enabled_tools: [],
    builtin_tools: ["rag"],
    mcp_tools: [],
    assets: { knowledge_bases: ["kb-1"], skills: [], notebooks: [] },
  });
  expect(readPartnerDraft(partnerDraftScope()!)).toBeNull();
});

it("describes default tools as all, even when the list cannot load, and keeps a failed create", async () => {
  api.tools.mockRejectedValue(new Error("offline"));
  api.create.mockRejectedValue(new Error("Create failed"));
  await open();
  fireEvent.change(nameField(), { target: { value: "Ada" } });
  next();
  next();
  next();
  await screen.findByRole("button", { name: "concept-explainer" });
  next();
  expect(row("System tools").getByText("All")).toBeInTheDocument();
  expect(row("Built-in tools").getByText("All")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Create partner" }));
  expect(await screen.findByText("Create failed")).toBeInTheDocument();
  expect(api.create.mock.calls[0][0]).toMatchObject({ enabled_tools: null, builtin_tools: null });
  expect(readPartnerDraft(partnerDraftScope()!)?.name).toBe("Ada");
});
