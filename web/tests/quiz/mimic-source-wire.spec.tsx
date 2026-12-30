import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PenLine } from "lucide-react";
import { readFileSync } from "node:fs";
import path from "node:path";
import { useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";
import { updateRecoveryPrincipal } from "@/lib/recovery-principal";
import { getSession } from "@/lib/session-api";

initI18n("en");

/**
 * The browser's half of the Mimic source contract: what is shown as the paper
 * and what leaves the tab. The server's half feeds the same samples to a real
 * turn (tests/services/session/test_mimic_source_end_to_end.py). ChatWorkspace
 * has its own cases; this file covers the standalone composer and the replays.
 * No socket or request leaves the test.
 */
type Sample = { type: string; filename: string; mime_type: string; content: string };
const contract = JSON.parse(
  readFileSync(
    path.resolve(process.cwd(), "../tests/fixtures/mimic_source_contract.json"),
    "utf8",
  ),
) as {
  max_questions: number;
  cases: Array<{
    id: string;
    panel: Omit<Sample, "type"> | null;
    message: Sample[];
    paper_path: string;
    shown: string;
  }>;
};

const composer = vi.hoisted(() => ({
  props: null as Record<string, unknown> | null,
}));
vi.mock("@/components/chat/home/ChatComposer", () => ({
  default: (props: Record<string, unknown>) => {
    composer.props = props;
    return null;
  },
}));
vi.mock("@/features/knowledge/api/catalog", async (original) => ({
  ...(await original<typeof import("@/features/knowledge/api/catalog")>()),
  listKnowledgeBases: vi.fn(async () => []),
}));
vi.mock("@/lib/llm-options", async (original) => ({
  ...(await original<typeof import("@/lib/llm-options")>()),
  listLLMOptions: vi.fn(async () => ({ options: [], active: null })),
}));
vi.mock("@/lib/subagents-api", async (original) => ({
  ...(await original<typeof import("@/lib/subagents-api")>()),
  getSubagentSettings: vi.fn(async () => ({ consult_budget: 3 })),
}));
vi.mock("@/lib/attachment-limits", async (original) => ({
  ...(await original<typeof import("@/lib/attachment-limits")>()),
  useAttachmentLimits: () => ({ maxFileBytes: 1e8, maxTotalBytes: 1e8 }),
}));
vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<typeof import("@/lib/session-api")>()),
  getSession: vi.fn(),
  supportsSubmissionReplacement: async () => true,
}));

const { default: StandaloneComposer } = await import(
  "@/components/chat/home/StandaloneComposer"
);

type Command = Record<string, unknown>;

/** Accepts every command and never answers. */
class SilentSocket {
  static all: SilentSocket[] = [];
  readyState = 0;
  sent: Command[] = [];
  private listeners = new Map<string, Array<(event: unknown) => void>>();
  constructor() {
    SilentSocket.all.push(this);
    queueMicrotask(() => {
      if (this.readyState !== 0) return;
      this.readyState = 1;
      this.emit("open");
    });
  }
  addEventListener(type: string, listener: (event: unknown) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }
  send(data: string) {
    this.sent.push(JSON.parse(data) as Command);
  }
  close() {
    if (this.readyState === 3) return;
    this.readyState = 3;
    this.emit("close");
  }
  private emit(type: string) {
    for (const listener of this.listeners.get(type) ?? []) listener({});
  }
}

/** Anything that would have changed something outside this tab. */
let writes: string[] = [];
const offline = () => {
  throw new Error("this test must stay offline");
};

beforeEach(() => {
  writes = [];
  vi.stubGlobal("WebSocket", SilentSocket);
  vi.stubGlobal("EventSource", offline);
  vi.stubGlobal("XMLHttpRequest", offline);
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : null;
    const method = (init?.method ?? request?.method ?? "GET").toUpperCase();
    if (method !== "GET") writes.push(`${method} ${request?.url ?? String(input)}`);
    offline();
  });
  SilentSocket.all = [];
  localStorage.clear();
  sessionStorage.clear();
  updateRecoveryPrincipal({ enabled: false, authenticated: true });
});
// The network stand-ins go last: until the page is gone and its timers have run
// out, giving back the real ones would let it reach a server on this machine.
afterEach(async () => {
  try {
    cleanup();
    if (vi.isFakeTimers()) {
      for (let waited = 0; vi.getTimerCount() > 0 && waited < 60_000; waited += 1_000) {
        await vi.advanceTimersByTimeAsync(1_000);
      }
      expect(vi.getTimerCount()).toBe(0);
    }
    vi.useRealTimers();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(writes).toEqual([]);
  } finally {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  }
});

// Real time, for work whose amount is fixed: fifteen seconds of page time in
// steps, or a form typed key by key. What is asserted does not depend on it.
const SLOW_MS = 20_000;

describe("the standalone composer sends the paper it shows", () => {
  const seed = ({ type, filename, mime_type, content }: Sample) => ({
    type,
    filename,
    mimeType: mime_type,
    base64: btoa(content),
  });

  it.each(contract.cases)("$id", async ({ panel, message, paper_path, shown }) => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(
      <StandaloneComposer
        onSubmit={onSubmit}
        onCancelStreaming={vi.fn()}
        isStreaming={false}
        hasMessages={false}
        capabilities={[
          {
            value: "deep_question",
            label: "Quiz",
            description: "Quiz",
            icon: PenLine,
            allowedTools: [],
          },
        ]}
        activeCapValue="deep_question"
        seedAttachments={{ id: 1, attachments: message.map(seed) }}
      />,
    );
    await user.click(await screen.findByRole("button", { name: "Mimic Paper" }));
    if (paper_path) {
      await user.type(screen.getByPlaceholderText("e.g. 2211asm1"), paper_path);
    }
    if (panel) {
      await user.upload(
        screen.getByLabelText("Upload PDF"),
        new File([panel.content], panel.filename, { type: panel.mime_type }),
      );
    }

    expect(screen.getByText(shown)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^Confirm/ }));
    expect(composer.props!.capabilityConfigConfirmed).toBe(true);
    await act(async () => {
      await (composer.props!.onSend as (text: string) => Promise<void>)("go");
    });

    const submission = onSubmit.mock.calls[0][0] as {
      attachments: Array<{ type: string; filename: string; mime_type?: string; base64?: string }>;
    };
    expect(submission).toMatchObject({ config: { mode: "mimic", paper_path } });
    const wire = (item: Sample) =>
      [item.type, item.filename, item.mime_type, btoa(item.content)];
    expect(
      submission.attachments.map((item) =>
        [item.type, item.filename, item.mime_type, item.base64]),
    ).toEqual([...(panel ? [{ ...panel, type: "pdf" }] : []), ...message].map(wire));
  }, SLOW_MS);
});

describe("a Mimic question sent again", () => {
  let chat: ReturnType<typeof useChatStateAdapter>;
  function Harness() {
    const adapter = useChatStateAdapter();
    useEffect(() => {
      chat = adapter;
    });
    return null;
  }

  const config = {
    mode: "mimic",
    paper_path: "parsed-exam",
    max_questions: contract.max_questions,
  };
  // One name twice: only the ids tell these files apart.
  const stored = ["first", "second"].map((id) => ({
    type: "file",
    id,
    filename: "paper.pdf",
    mime_type: "application/pdf",
    base64: "",
    url: `/files/attachments/s1/${id}/paper.pdf`,
  }));
  const question = (metadata = {}) => ({
    id: 1, session_id: "s1", role: "user", content: "More like these",
    capability: "deep_question", events: [], attachments: stored,
    created_at: 1, parent_message_id: null,
    metadata: {
      request_snapshot: {
        content: "More like these", capability: "deep_question", language: "en",
        enabledTools: [], knowledgeBases: [], config,
      },
      ...metadata,
    },
  });
  const answer = {
    id: 2, session_id: "s1", role: "assistant", content: "A quiz",
    capability: "deep_question", events: [], attachments: [],
    created_at: 2, parent_message_id: 1, metadata: {},
  };

  const sent = (type: string) =>
    SilentSocket.all.flatMap((socket) => socket.sent).filter((item) => item.type === type);
  // In steps: React commits when an act ends, as a page does between round trips.
  const advance = async (ms: number) => {
    for (let spent = 0; spent < ms; spent += 10) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10);
      });
    }
  };
  async function openWith(status: string, messages: unknown[]) {
    vi.useFakeTimers();
    vi.mocked(getSession).mockImplementation(async () => structuredClone({
      id: "s1", session_id: "s1", title: "Quiz", created_at: 1,
      updated_at: Date.now() / 1000, status, messages,
      preferences: { capability: "deep_question" }, active_turns: [],
    }) as never);
    render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
    await act(async () => {
      await chat.loadSession("s1");
    });
  }

  it("asks for a plain regenerate, whose settings are the server's to restore", async () => {
    // B5: exactly what the server test regenerates with. If this grows, that
    // test's `repeat` has to grow with it.
    await openWith("completed", [question(), answer]);
    await act(async () => {
      chat.regenerateLastMessage();
    });
    await advance(400);
    expect(sent("regenerate")).toMatchObject([{ session_id: "s1" }]);
    expect(sent("regenerate")[0].overrides).toEqual({ language: "en" });
  });

  it("asks to replay the saved request after a failed turn", async () => {
    await openWith("failed", [
      question({ orphaned_failed_turn: { turn_id: "t1", retryable: true } }),
    ]);
    await act(async () => {
      await chat.resendLastMessage();
    });
    await advance(400);
    expect(sent("start_turn")).toEqual([]);
    expect(sent("regenerate")).toMatchObject([
      { session_id: "s1", overrides: { replay_snapshot: true } },
    ]);
  });

  it("keeps the settings and names the same stored files when only the words change", async () => {
    await openWith("completed", [question(), answer]);
    await act(async () => {
      void chat.editMessage(1, "Harder ones, please");
    });
    await advance(400);
    expect(sent("start_turn")).toHaveLength(1);
    const start = sent("start_turn")[0];
    expect(start).toMatchObject({
      content: "Harder ones, please", capability: "deep_question", config,
    });
    // B6 and R2: without the id the server cannot find the file it stored.
    expect(
      (start.attachments as Array<{ id?: string; url?: string }>).map(({ id, url }) => [id, url]),
    ).toEqual(stored.map(({ id, url }) => [id, url]));
  });

  it("repeats an unsent question unchanged, and only when asked", async () => {
    await openWith("completed", []);
    const attachments = contract.cases[0].message.map((item) => ({
      type: item.type,
      filename: item.filename,
      mime_type: item.mime_type,
      base64: btoa(item.content),
    }));
    await act(async () => {
      void chat.sendMessage("More like these", attachments, config);
    });
    await advance(400);
    const [original] = sent("start_turn");
    expect(original).toMatchObject({ attachments, config });
    await act(async () => {
      SilentSocket.all.at(-1)!.close();
    });
    await advance(15_000);
    expect(sent("start_turn")).toHaveLength(1);

    const unsent = chat.state.messages.at(-1)!;
    expect(unsent.failedSubmission).toBe(true);
    await act(async () => {
      void chat.retryFailedSubmission(unsent.id as number);
    });
    await advance(400);
    expect(sent("start_turn")).toEqual([original, original]);
  }, SLOW_MS);
});
