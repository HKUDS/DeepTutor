import { useRef, useState } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MessageSquare } from "lucide-react";
import ChatComposer from "@/components/chat/home/ChatComposer";
import type { ResourceSelection } from "@/features/chat/ChatStateAdapter";
import { mentionAt, withoutMention } from "@/lib/composer-mention";
import { masteryOutline, markdownFile } from "@/lib/composer-snapshots";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/hooks/useAuthStatus", () => ({ useAuthStatus: () => ({ learningPolicy: null }) }));
vi.mock("@/lib/workspace-drafts", () => ({
  currentWorkspaceDraftLocation: () => ({ workspaceId: "", pathname: "/chat" }),
  readWorkspaceDraft: async () => null,
  saveWorkspaceDraft: async () => undefined,
}));
afterEach(() => vi.restoreAllMocks());

const onSend = vi.fn();
const onSelectBookPicker = vi.fn();
const onSelectAgent = vi.fn();
const noop = () => {};

function Harness({ agent = null }: { agent?: string | null }) {
  const [open, setOpen] = useState(false);
  const [selection, setSelection] = useState<ResourceSelection>({ skills: [], mcp: [] });
  const cap = { value: "", label: "Chat", description: "Chat", icon: MessageSquare, allowedTools: [] };
  return (
    <ChatComposer
      composerRef={useRef(null)} capMenuRef={useRef(null)} capBtnRef={useRef(null)}
      spaceMenuRef={useRef(null)} spaceBtnRef={useRef(null)} dragCounter={useRef(0)}
      dragging={false} capMenuOpen={false} spaceMenuOpen={open} hasMessages
      attachments={[]} attachmentError={null} activeCap={cap} capabilities={[cap]}
      knowledgeBases={[{ name: "Chemistry" }]} connectedAgents={[{ name: "Claude Code" }]}
      selectedAgent={agent} onSelectAgent={onSelectAgent}
      resourceCatalog={{ skills: [{ id: "s1", name: "Flashcards" }], mcp: [{ id: "m1", name: "Drive" }] } as never}
      resourceSelection={selection} onResourceSelectionChange={setSelection}
      llmOptions={[]} activeLLMDefault={null} llmSelection={null} llmOptionsLoading={false} llmOptionsError={false}
      selectedNotebookRecords={[]} selectedBookReferences={[]} selectedHistorySessions={[]}
      selectedAgentSessions={[]} selectedQuestionEntries={[]} notebookReferenceGroups={[]}
      selectedPersona={null} selectedMemoryFiles={[]} selectedKnowledgeBases={[]}
      isStreaming={false} isVisualizeMode={false} capabilityNeedsConfig={false} capabilityConfigConfirmed={false}
      onRequestConfigConfirm={noop} onSetCapMenuOpen={noop} onSetSpaceMenuOpen={setOpen} onToggleKB={noop}
      onSelectLLM={noop} onSelectNotebookPicker={noop} onSelectBookPicker={onSelectBookPicker}
      onSelectHistoryPicker={noop} onSelectAgentsPicker={noop} onSelectQuestionBankPicker={noop}
      onSelectPersonaPicker={noop} onClearPersona={noop} onToggleMemoryFile={noop} onSend={onSend}
      onRemoveAttachment={noop} onRemoveHistory={noop} onRemoveAgent={noop} onRemoveBookReference={noop}
      onRemoveNotebook={noop} onRemoveQuestion={noop} onDragEnter={noop} onDragLeave={noop} onDragOver={noop}
      onDrop={noop} onPaste={noop} onAddFiles={noop} onSelectCapability={noop} onCancelStreaming={noop}
    />
  );
}

function type(value: string) {
  const input = screen.getByRole<HTMLTextAreaElement>("textbox", { name: "" });
  act(() => input.focus());
  fireEvent.change(input, { target: { value } });
  return input;
}
const panel = () => screen.queryByRole("dialog", { name: "Resources" });

it("opens the same one-level card for @ as for the + button", async () => {
  render(<Harness />);
  const rows = () => within(panel()!).getAllByRole("button").map((row) => row.textContent);
  fireEvent.click(screen.getByRole("button", { name: "Resources" }));
  const byButton = rows();
  expect(byButton).toEqual([
    "Attach files", "Take photo", "Skills", "MCP Services", "Persona",
    "navigation.learning", "navigation.resources", "layout.schedule", "navigation.partners",
  ]);
  fireEvent.keyDown(panel()!, { key: "Escape" });
  await waitFor(() => expect(panel()).not.toBeInTheDocument());
  const input = type("@");
  expect(rows()).toEqual(byButton);
  expect(input).toHaveFocus();
  // Going into a place takes the @ out: what follows is picked, not typed.
  fireEvent.click(screen.getByRole("button", { name: "navigation.learning" }));
  expect(input).toHaveValue("");
  expect(rows()).toEqual(["navigation.learning", "Mastery Path", "Books", "Question Bank"]);
});

it("finds a skill by name, adds it to the message and takes the @ text out", async () => {
  render(<Harness />);
  const input = type("Quiz me @flash");
  fireEvent.keyDown(input, { key: "Enter" });
  expect(input).toHaveValue("Quiz me ");
  expect(screen.getByRole("button", { name: "Remove Skills · Flashcards" })).toBeInTheDocument();
  await waitFor(() => expect(panel()).not.toBeInTheDocument());
  expect(onSend).not.toHaveBeenCalled();
});

it("opens a list or a picker from the keyboard", () => {
  render(<Harness />);
  let input = type("@knowl");
  fireEvent.keyDown(input, { key: "Enter" });
  expect(input).toHaveValue("");
  expect(within(panel()!).getByText("Chemistry")).toBeInTheDocument();
  act(() => input.focus());
  input = type("@books");
  fireEvent.keyDown(input, { key: "Enter" });
  expect(onSelectBookPicker).toHaveBeenCalledOnce();
});

it("treats an @ that finds nothing, or one Escape closed, as text", async () => {
  render(<Harness />);
  const input = type("@nobody-here");
  expect(panel()).not.toBeInTheDocument();
  type("@");
  expect(panel()).toBeInTheDocument();
  fireEvent.keyDown(input, { key: "Escape" });
  await waitFor(() => expect(panel()).not.toBeInTheDocument());
  type("@flash");
  expect(panel()).not.toBeInTheDocument();
  fireEvent.keyDown(input, { key: "Enter" });
  await act(async () => {});
  await waitFor(() => expect(onSend).toHaveBeenCalledWith("@flash"));
});

it("gives a slash no meaning of its own", () => {
  render(<Harness />);
  for (const text of ["/", "/persona", "/language"]) type(text);
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(panel()).not.toBeInTheDocument();
});

it("names the agent being asked at the start of the message, where it can be removed", () => {
  render(<Harness agent="Claude Code" />);
  fireEvent.click(screen.getByRole("button", { name: "Remove Ask subagent · Claude Code" }));
  expect(onSelectAgent).toHaveBeenCalledWith(null);
});

it("reads the mention around the caret", () => {
  expect(mentionAt("看看@化学", 5)).toEqual({ start: 2, query: "化学" });
  expect(mentionAt("a @", 3)).toEqual({ start: 2, query: "" });
  for (const text of ["me@example.com", "@a b", "none"]) expect(mentionAt(text, text.length)).toBeNull();
  expect(withoutMention("ask @chem now", 9)).toEqual({ value: "ask  now", caret: 4 });
});

it("writes a learning path as an outline", async () => {
  const text = masteryOutline("Algebra", {
    name: "Algebra", counts: { mastered: 1, learning: 0, new: 1, total: 2 }, due_reviews: 0, complete: false,
    modules: [{ id: "m", name: "Groups", objective: "Know groups", order: 0, mastered: 1, total: 2,
      knowledge_points: [{ name: "Axioms", status: "mastered" }, { name: "Cosets", status: "new" }] }],
  } as never, (key) => key);
  expect(text).toContain("## Groups\nKnow groups\n- Axioms (mastered)\n- Cosets (composer.add.notStarted)");
  expect(markdownFile("A/B: c?", text).name).toBe("A B c.md");
});
