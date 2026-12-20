import { act, render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";

initI18n("en");

/**
 * Smoke coverage for the state pool `StandaloneComposer` owns behind the
 * stateless `ChatComposer`: the empty-input guard, the happy-path send
 * payload, and the streaming lock (with its ask_user escape hatch). The
 * composer shell itself is stood in by a stub that records the props, so
 * these tests pin the pool's decisions, not the presentation.
 */
const harness = vi.hoisted(() => ({
  submitted: vi.fn(),
  composerProps: null as Record<string, unknown> | null,
}));

vi.mock("@/components/chat/home/ChatComposer", () => ({
  default: (props: Record<string, unknown>) => {
    harness.composerProps = props;
    return null;
  },
}));

vi.mock("@/features/knowledge/api/catalog", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("@/features/knowledge/api/catalog")
  >()),
  listKnowledgeBases: vi.fn(async () => []),
}));

vi.mock("@/lib/llm-options", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/llm-options")>()),
  listLLMOptions: vi.fn(async () => ({ options: [], active: null })),
}));

vi.mock("@/lib/subagents-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/subagents-api")>()),
  getSubagentSettings: vi.fn(async () => ({ consult_budget: 3 })),
}));

vi.mock("@/lib/attachment-limits", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/attachment-limits")>()),
  useAttachmentLimits: () => ({
    maxFileBytes: 50 * 1024 * 1024,
    maxTotalBytes: 200 * 1024 * 1024,
  }),
}));

vi.mock("@/components/notebook/NotebookRecordPicker", () => ({
  default: () => null,
}));
vi.mock("@/components/chat/HistorySessionPicker", () => ({
  default: () => null,
}));
vi.mock("@/components/chat/QuestionBankPicker", () => ({
  default: () => null,
}));
vi.mock("@/components/chat/PersonaPicker", () => ({ default: () => null }));
vi.mock("@/components/chat/MemoryPicker", () => ({ default: () => null }));
vi.mock("@/components/chat/BookReferencePicker", () => ({
  default: () => null,
}));
vi.mock("@/components/chat/home/CapabilityConfigCard", () => ({
  default: () => null,
}));
vi.mock("@/components/quiz/QuizConfigPanel", () => ({ default: () => null }));
vi.mock("@/components/visualize/VisualizeConfigPanel", () => ({
  default: () => null,
}));
vi.mock("@/components/research/ResearchConfigPanel", () => ({
  default: () => null,
}));

const { default: StandaloneComposer } = await import(
  "@/components/chat/home/StandaloneComposer"
);
const { listKnowledgeBases } = await import(
  "@/features/knowledge/api/catalog"
);

type ComposerSend = (content: string) => Promise<void> | void;

type MountOverrides = {
  isStreaming?: boolean;
  awaitingUserReply?: boolean;
  selectedKnowledgeBases?: string[];
  onKnowledgeBasesChange?: (names: string[]) => void;
};

function renderComposer(overrides: MountOverrides = {}) {
  return (
    <StandaloneComposer
      onSubmit={harness.submitted}
      onCancelStreaming={() => undefined}
      isStreaming={overrides.isStreaming ?? false}
      awaitingUserReply={overrides.awaitingUserReply ?? false}
      selectedKnowledgeBases={overrides.selectedKnowledgeBases}
      onKnowledgeBasesChange={overrides.onKnowledgeBasesChange}
      hasMessages={false}
      inputPlaceholder="Ask"
    />
  );
}

async function mount(
  overrides: MountOverrides = {},
): Promise<{
  onSend: ComposerSend;
  rerender: (next?: MountOverrides) => Promise<void>;
  unmount: () => void;
}> {
  let rendered!: ReturnType<typeof render>;
  await act(async () => {
    rendered = render(renderComposer(overrides));
  });
  return {
    onSend: harness.composerProps!.onSend as ComposerSend,
    rerender: async (next: MountOverrides = overrides) => {
      await act(async () => {
        rendered.rerender(renderComposer(next));
      });
    },
    unmount: rendered.unmount,
  };
}

const lastSubmission = () =>
  harness.submitted.mock.calls.at(-1)![0] as Record<string, unknown>;

describe("StandaloneComposer smoke", () => {
  beforeEach(() => {
    harness.submitted.mockClear();
    harness.composerProps = null;
    vi.mocked(listKnowledgeBases).mockReset();
    vi.mocked(listKnowledgeBases).mockResolvedValue([]);
  });

  it("refuses to send while the input is empty", async () => {
    const { onSend } = await mount();

    await act(async () => {
      await onSend("");
    });
    await act(async () => {
      await onSend("   ");
    });

    expect(harness.submitted).not.toHaveBeenCalled();
  });

  it("sends the text and consumes one-shot state after the send", async () => {
    const { onSend } = await mount();

    await act(async () => {
      await onSend("hello");
    });

    expect(harness.submitted).toHaveBeenCalledTimes(1);
    expect(lastSubmission()).toEqual(
      expect.objectContaining({
        content: "hello",
        attachments: [],
        knowledgeBases: [],
        notebookReferences: [],
        historyReferences: [],
        bookReferences: [],
        questionNotebookReferences: [],
        memoryReferences: [],
        persona: null,
        llmSelection: null,
        subagentBudget: null,
      }),
    );
    expect(lastSubmission().config).toMatchObject({
      _persistent_knowledge_bases: [],
    });

    await act(async () => {
      await onSend("");
    });
    expect(harness.submitted).toHaveBeenCalledTimes(1);
  });

  it("sends a workspace-listed agent by its account ref", async () => {
    // Inside a workspace, account-level agents come back as `account:kb:<name>`.
    vi.mocked(listKnowledgeBases).mockResolvedValueOnce([
      {
        id: "account:kb:max",
        name: "max",
        metadata: { type: "subagent", agent_kind: "opencode" },
      },
    ] as Awaited<ReturnType<typeof listKnowledgeBases>>);
    await mount();

    act(() => {
      (harness.composerProps!.onSelectAgent as (name: string | null) => void)(
        "max",
      );
    });
    expect(harness.composerProps!.selectedAgent).toBe("max");

    await act(async () => {
      await (harness.composerProps!.onSend as ComposerSend)("hello");
    });
    expect(lastSubmission()).toEqual(
      expect.objectContaining({
        knowledgeBases: ["account:kb:max"],
        subagentBudget: 3,
      }),
    );
  });

  it("locks the send while a turn is streaming", async () => {
    const { onSend } = await mount({ isStreaming: true });

    await act(async () => {
      await onSend("hello");
    });

    expect(harness.submitted).not.toHaveBeenCalled();
  });

  it("lets an ask_user answer through the streaming lock", async () => {
    const { onSend } = await mount({
      isStreaming: true,
      awaitingUserReply: true,
    });

    await act(async () => {
      await onSend("the answer");
    });

    expect(harness.submitted).toHaveBeenCalledTimes(1);
    expect(lastSubmission()).toEqual(
      expect.objectContaining({ content: "the answer" }),
    );
  });

  it("prunes deleted knowledge bases from controlled selections after a fresh catalog response", async () => {
    vi.mocked(listKnowledgeBases).mockResolvedValue([
      { name: "alive-kb" },
      {
        id: "account:kb:max",
        name: "max",
        metadata: { type: "subagent", agent_kind: "opencode" },
      },
    ] as Awaited<ReturnType<typeof listKnowledgeBases>>);
    const onKnowledgeBasesChange = vi.fn();

    await mount({
      selectedKnowledgeBases: ["deleted-kb", "alive-kb", "account:kb:max"],
      onKnowledgeBasesChange,
    });

    expect(listKnowledgeBases).toHaveBeenNthCalledWith(1, { force: false });
    expect(listKnowledgeBases).toHaveBeenNthCalledWith(2, { force: true });
    expect(onKnowledgeBasesChange).toHaveBeenCalledWith([
      "alive-kb",
      "account:kb:max",
    ]);
  });

  it("keeps a selected knowledge base omitted from a cached catalog when a fresh fetch returns it", async () => {
    let finishFresh!: (
      list: Awaited<ReturnType<typeof listKnowledgeBases>>,
    ) => void;
    vi.mocked(listKnowledgeBases)
      .mockResolvedValueOnce([
        { name: "old-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finishFresh = resolve;
          }),
      );
    const onKnowledgeBasesChange = vi.fn();

    await mount({
      selectedKnowledgeBases: ["new-kb"],
      onKnowledgeBasesChange,
    });

    // Cached response omitted "new-kb", but must NOT prune before a fresh response.
    expect(listKnowledgeBases).toHaveBeenNthCalledWith(1, { force: false });
    expect(listKnowledgeBases).toHaveBeenNthCalledWith(2, { force: true });
    expect(onKnowledgeBasesChange).not.toHaveBeenCalled();

    await act(async () => {
      finishFresh([
        { name: "old-kb" },
        { name: "new-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(onKnowledgeBasesChange).not.toHaveBeenCalled();
    expect(harness.composerProps!.knowledgeBases).toEqual([
      { name: "old-kb" },
      { name: "new-kb" },
    ]);
  });

  it("prunes all selected knowledge bases when a fresh catalog returns empty", async () => {
    vi.mocked(listKnowledgeBases).mockResolvedValue([]);
    const onKnowledgeBasesChange = vi.fn();

    await mount({
      selectedKnowledgeBases: ["deleted-kb"],
      onKnowledgeBasesChange,
    });

    expect(listKnowledgeBases).toHaveBeenCalledWith({ force: true });
    expect(onKnowledgeBasesChange).toHaveBeenCalledWith([]);
  });

  it("preserves selected knowledge bases when loading the catalog fails", async () => {
    vi.mocked(listKnowledgeBases).mockRejectedValueOnce(new Error("offline"));
    const onKnowledgeBasesChange = vi.fn();

    await mount({
      selectedKnowledgeBases: ["persisted-kb"],
      onKnowledgeBasesChange,
    });

    expect(onKnowledgeBasesChange).not.toHaveBeenCalled();
  });

  it("preserves selected knowledge bases when forced revalidation after a cached miss fails", async () => {
    vi.mocked(listKnowledgeBases)
      .mockResolvedValueOnce([])
      .mockRejectedValueOnce(new Error("offline"));
    const onKnowledgeBasesChange = vi.fn();

    await mount({
      selectedKnowledgeBases: ["new-kb"],
      onKnowledgeBasesChange,
    });

    expect(listKnowledgeBases).toHaveBeenCalledTimes(2);
    expect(listKnowledgeBases).toHaveBeenNthCalledWith(1, { force: false });
    expect(listKnowledgeBases).toHaveBeenNthCalledWith(2, { force: true });
    expect(onKnowledgeBasesChange).not.toHaveBeenCalled();
  });

  it("refreshes the catalog on focus and prunes a knowledge base deleted elsewhere", async () => {
    vi.mocked(listKnowledgeBases)
      .mockResolvedValueOnce([
        { name: "course-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>)
      .mockResolvedValueOnce([]);

    await mount();

    act(() => {
      (harness.composerProps!.onToggleKB as (name: string) => void)(
        "course-kb",
      );
    });
    expect(harness.composerProps!.selectedKnowledgeBases).toEqual([
      "course-kb",
    ]);

    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(listKnowledgeBases).toHaveBeenLastCalledWith({ force: true });
    expect(harness.composerProps!.selectedKnowledgeBases).toEqual([]);
  });

  it("ignores a knowledge-base catalog response resolved after unmount", async () => {
    let finish!: (
      list: Awaited<ReturnType<typeof listKnowledgeBases>>,
    ) => void;
    vi.mocked(listKnowledgeBases).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const onKnowledgeBasesChange = vi.fn();

    const { unmount } = await mount({
      selectedKnowledgeBases: ["stale-kb"],
      onKnowledgeBasesChange,
    });
    unmount();

    await act(async () => {
      finish([]);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(onKnowledgeBasesChange).not.toHaveBeenCalled();
  });

  it("ignores a slower initial catalog response after a newer focus refresh", async () => {
    let finishInitial!: (
      list: Awaited<ReturnType<typeof listKnowledgeBases>>,
    ) => void;
    vi.mocked(listKnowledgeBases)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finishInitial = resolve;
          }),
      )
      .mockResolvedValueOnce([]);
    const onKnowledgeBasesChange = vi.fn();

    await mount({
      selectedKnowledgeBases: ["deleted-kb"],
      onKnowledgeBasesChange,
    });

    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(onKnowledgeBasesChange).toHaveBeenCalledWith([]);

    await act(async () => {
      finishInitial([
        { name: "deleted-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(harness.composerProps!.knowledgeBases).toEqual([]);
  });

  it("does not prune a restored selection against a prior fresh snapshot while a newer forced refresh is pending", async () => {
    let finishSecondFresh!: (
      list: Awaited<ReturnType<typeof listKnowledgeBases>>,
    ) => void;
    vi.mocked(listKnowledgeBases)
      .mockResolvedValueOnce([
        { name: "old-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>)
      .mockResolvedValueOnce([
        { name: "old-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finishSecondFresh = resolve;
          }),
      );
    const onKnowledgeBasesChange = vi.fn();

    const { rerender } = await mount({
      selectedKnowledgeBases: ["old-kb"],
      onKnowledgeBasesChange,
    });

    // Complete a forced refresh so the catalog state is `"fresh"` with only `old-kb`.
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(listKnowledgeBases).toHaveBeenNthCalledWith(2, { force: true });

    // Start a newer forced refresh (deferred) before restoring a selection that
    // contains a KB created elsewhere.
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(listKnowledgeBases).toHaveBeenNthCalledWith(3, { force: true });

    await rerender({
      selectedKnowledgeBases: ["old-kb", "new-kb"],
      onKnowledgeBasesChange,
    });

    // Must not prune from the previous fresh snapshot while the newer refresh is pending.
    expect(onKnowledgeBasesChange).not.toHaveBeenCalled();
    expect(listKnowledgeBases).toHaveBeenCalledTimes(3);

    await act(async () => {
      finishSecondFresh([
        { name: "old-kb" },
        { name: "new-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(onKnowledgeBasesChange).not.toHaveBeenCalled();
    expect(harness.composerProps!.knowledgeBases).toEqual([
      { name: "old-kb" },
      { name: "new-kb" },
    ]);
  });

  it("prunes a restored deleted selection once a pending forced refresh settles without it", async () => {
    let finishSecondFresh!: (
      list: Awaited<ReturnType<typeof listKnowledgeBases>>,
    ) => void;
    vi.mocked(listKnowledgeBases)
      .mockResolvedValueOnce([
        { name: "old-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>)
      .mockResolvedValueOnce([
        { name: "old-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finishSecondFresh = resolve;
          }),
      );
    const onKnowledgeBasesChange = vi.fn();

    const { rerender } = await mount({
      selectedKnowledgeBases: ["old-kb"],
      onKnowledgeBasesChange,
    });

    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      await Promise.resolve();
      await Promise.resolve();
    });

    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });

    await rerender({
      selectedKnowledgeBases: ["old-kb", "deleted-kb"],
      onKnowledgeBasesChange,
    });
    expect(onKnowledgeBasesChange).not.toHaveBeenCalled();

    await act(async () => {
      finishSecondFresh([
        { name: "old-kb" },
      ] as Awaited<ReturnType<typeof listKnowledgeBases>>);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(onKnowledgeBasesChange).toHaveBeenCalledWith(["old-kb"]);
  });

  it("keeps a restored KB alias matching a library entry across a successful fresh refresh", async () => {
    vi.mocked(listKnowledgeBases).mockResolvedValue([
      { id: "user:kb:Math", name: "Math" },
      { id: "workspace:ws_a:kb:Physics", name: "Physics" },
    ] as Awaited<ReturnType<typeof listKnowledgeBases>>);
    const onKnowledgeBasesChange = vi.fn();

    await mount({
      selectedKnowledgeBases: ["account:kb:Math", "workspace:ws_a:kb:Physics"],
      onKnowledgeBasesChange,
    });

    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(listKnowledgeBases).toHaveBeenLastCalledWith({ force: true });
    expect(onKnowledgeBasesChange).not.toHaveBeenCalled();
  });

  it("prunes only missing or different-workspace KBs while preserving surviving aliases", async () => {
    vi.mocked(listKnowledgeBases).mockResolvedValue([
      { id: "user:kb:Math", name: "Math" },
      { id: "workspace:ws_a:kb:Physics", name: "Physics" },
    ] as Awaited<ReturnType<typeof listKnowledgeBases>>);
    const onKnowledgeBasesChange = vi.fn();

    await mount({
      selectedKnowledgeBases: [
        "account:kb:Math",
        "workspace:ws_b:kb:Physics",
        "deleted-kb",
      ],
      onKnowledgeBasesChange,
    });

    expect(listKnowledgeBases).toHaveBeenLastCalledWith({ force: true });
    expect(onKnowledgeBasesChange).toHaveBeenCalledWith(["account:kb:Math"]);
  });
});
