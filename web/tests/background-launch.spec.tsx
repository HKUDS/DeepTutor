import { useRef, useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MessageSquare } from "lucide-react";

import ChatComposer from "@/components/chat/home/ChatComposer";
import type { CapabilityDef } from "@/features/capabilities/presentation";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock("@/hooks/useAuthStatus", () => ({
  useAuthStatus: () => ({ learningPolicy: null }),
}));

vi.mock("@/lib/workspace-drafts", () => ({
  currentWorkspaceDraftLocation: () => ({ workspaceId: "", pathname: "/chat" }),
  readWorkspaceDraft: vi.fn().mockResolvedValue(null),
  saveWorkspaceDraft: vi.fn().mockResolvedValue(undefined),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function cap(value: string, label: string): CapabilityDef {
  return {
    value,
    label,
    description: label,
    icon: MessageSquare,
    allowedTools: [],
  };
}

function Harness({
  capability,
  onRunInBackground,
}: {
  capability: CapabilityDef;
  onRunInBackground: (content: string) => void;
}) {
  const [spaceOpen, setSpaceOpen] = useState(false);
  const composerRef = useRef<HTMLDivElement>(null);
  const capMenuRef = useRef<HTMLDivElement>(null);
  const capBtnRef = useRef<HTMLButtonElement>(null);
  const spaceMenuRef = useRef<HTMLDivElement>(null);
  const spaceBtnRef = useRef<HTMLButtonElement>(null);
  const dragCounter = useRef(0);

  return (
    <ChatComposer
      composerRef={composerRef}
      capMenuRef={capMenuRef}
      capBtnRef={capBtnRef}
      spaceMenuRef={spaceMenuRef}
      spaceBtnRef={spaceBtnRef}
      dragCounter={dragCounter}
      dragging={false}
      capMenuOpen={false}
      spaceMenuOpen={spaceOpen}
      hasMessages
      attachments={[]}
      attachmentError={null}
      activeCap={capability}
      knowledgeBases={[]}
      llmOptions={[]}
      activeLLMDefault={null}
      llmSelection={null}
      llmOptionsLoading={false}
      llmOptionsError={false}
      selectedNotebookRecords={[]}
      selectedBookReferences={[]}
      selectedHistorySessions={[]}
      selectedAgentSessions={[]}
      selectedQuestionEntries={[]}
      notebookReferenceGroups={[]}
      selectedPersona={null}
      selectedMemoryFiles={[]}
      selectedKnowledgeBases={[]}
      isStreaming={false}
      isVisualizeMode={capability.value === "visualize"}
      capabilityNeedsConfig={false}
      capabilityConfigConfirmed
      onRequestConfigConfirm={() => {}}
      capabilities={[capability]}
      onSetCapMenuOpen={() => {}}
      onSetSpaceMenuOpen={setSpaceOpen}
      onToggleKB={() => {}}
      onSelectLLM={() => {}}
      onSelectNotebookPicker={() => {}}
      onSelectBookPicker={() => {}}
      onSelectHistoryPicker={() => {}}
      onSelectAgentsPicker={() => {}}
      onSelectQuestionBankPicker={() => {}}
      onSelectPersonaPicker={() => {}}
      onClearPersona={() => {}}
      onToggleMemoryFile={() => {}}
      onSend={() => {}}
      onRunInBackground={onRunInBackground}
      onRemoveAttachment={() => {}}
      onRemoveHistory={() => {}}
      onRemoveAgent={() => {}}
      onRemoveBookReference={() => {}}
      onRemoveNotebook={() => {}}
      onRemoveQuestion={() => {}}
      onDragEnter={() => {}}
      onDragLeave={() => {}}
      onDragOver={() => {}}
      onDrop={() => {}}
      onPaste={() => {}}
      onAddFiles={() => {}}
      onSelectCapability={() => {}}
      onCancelStreaming={() => {}}
    />
  );
}

describe("explicit background launch", () => {
  it.each([
    ["deep_research", "Deep Research"],
    ["visualize", "Visualize"],
    ["deep_question", "Quiz generation"],
  ])("offers Run in background for %s", (value, label) => {
    const onRunInBackground = vi.fn();
    render(
      <Harness
        capability={cap(value, label)}
        onRunInBackground={onRunInBackground}
      />,
    );
    const btn = screen.getByRole("button", { name: "Run in background" });
    expect(btn).toBeDisabled();
    const input = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(input, {
      target: { value: `Run ${value} in background` },
    });
    expect(btn).toBeEnabled();
    fireEvent.click(btn);
    expect(onRunInBackground).toHaveBeenCalledWith(`Run ${value} in background`);
    expect(input.value).toBe("");
  });

  it("hides Run in background for ordinary Chat", () => {
    render(
      <Harness
        capability={cap("chat", "Chat")}
        onRunInBackground={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button", { name: "Run in background" })).toBeNull();
  });
});
