import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MessageSquare, PenLine } from "lucide-react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";

initI18n("en");

/**
 * The composer's send gate follows the quiz form: a document attached to the
 * message is a valid paper, and removing it takes the confirmation back.
 */
const harness = vi.hoisted(() => ({
  props: null as Record<string, unknown> | null,
}));

vi.mock("@/components/chat/home/ChatComposer", () => ({
  default: (props: Record<string, unknown>) => {
    harness.props = props;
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
vi.mock("@/lib/file-attachments", async (original) => {
  const actual = await original<typeof import("@/lib/file-attachments")>();
  return { ...actual, readFileAsDataUrl: vi.fn(actual.readFileAsDataUrl) };
});
vi.mock("@/lib/attachment-limits", async (original) => ({
  ...(await original<typeof import("@/lib/attachment-limits")>()),
  useAttachmentLimits: () => ({ maxFileBytes: 1e8, maxTotalBytes: 1e8 }),
}));

const { default: StandaloneComposer } = await import(
  "@/components/chat/home/StandaloneComposer"
);

const { readFileAsDataUrl } = await import("@/lib/file-attachments");

const quiz = {
  value: "deep_question",
  label: "Quiz",
  description: "Quiz",
  icon: PenLine,
  allowedTools: [],
};

it("ties the confirmation to the attached paper", async () => {
  const user = userEvent.setup();
  const composer = (
    seed: React.ComponentProps<typeof StandaloneComposer>["seedAttachments"],
  ) => (
    <StandaloneComposer
      onSubmit={vi.fn()}
      onCancelStreaming={vi.fn()}
      isStreaming={false}
      hasMessages={false}
      capabilities={[quiz]}
      activeCapValue="deep_question"
      seedAttachments={seed}
    />
  );
  const view = render(composer(null));
  await user.click(await screen.findByRole("button", { name: "Mimic Paper" }));
  const confirm = () => screen.getByRole("button", { name: /^Confirm/ });
  expect(confirm()).toBeDisabled();

  view.rerender(
    composer({
      id: 1,
      attachments: [{ type: "file", filename: "exam.docx", base64: "eA==" }],
    }),
  );
  await user.click(confirm());
  expect(harness.props!.capabilityConfigConfirmed).toBe(true);

  act(() => (harness.props!.onRemoveAttachment as (index: number) => void)(0));
  expect(harness.props!.capabilityConfigConfirmed).toBe(false);
  expect(confirm()).toBeDisabled();
});

describe("which PDF is the paper", () => {
  type Attachment = { type: string; filename: string; base64?: string };
  const base64 = (text: string) => btoa(text);
  const pdf = (name: string, text: string) =>
    new File([text], name, { type: "application/pdf" });

  /** Mount in Mimic mode with these message attachments and return a sender. */
  async function mountMimic(attachments: Attachment[]) {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(
      <StandaloneComposer
        onSubmit={onSubmit}
        onCancelStreaming={vi.fn()}
        isStreaming={false}
        hasMessages={false}
        capabilities={[quiz]}
        activeCapValue="deep_question"
        seedAttachments={{ id: 1, attachments }}
      />,
    );
    await user.click(await screen.findByRole("button", { name: "Mimic Paper" }));
    const send = async () => {
      await act(async () => {
        await (harness.props!.onSend as (text: string) => Promise<void>)("go");
      });
      const { attachments: sent } = onSubmit.mock.calls.at(-1)![0] as {
        attachments: Attachment[];
      };
      return sent.map((item) => [item.type, item.filename, item.base64]);
    };
    const choose = (file: File) =>
      user.upload(screen.getByLabelText("Upload PDF"), file);
    return { user, send, choose };
  }

  const message: Attachment[] = [
    { type: "image", filename: "page.png", base64: base64("png") },
    { type: "file", filename: "notes.pdf", base64: base64("notes") },
    { type: "file", filename: "outline.docx", base64: base64("docx") },
  ];
  const messageSent = message.map((m) => [m.type, m.filename, m.base64]);

  it("puts the chosen paper first and keeps the message's own order", async () => {
    const { send, choose } = await mountMimic(message);
    await choose(pdf("exam.pdf", "exam"));
    expect(await send()).toEqual([
      ["pdf", "exam.pdf", base64("exam")],
      ...messageSent,
    ]);
  });

  it("leaves the message alone when no paper was chosen", async () => {
    const { send } = await mountMimic(message);
    expect(await send()).toEqual(messageSent);
  });

  it("keeps the chosen paper first when the message has the same file", async () => {
    const { send, choose } = await mountMimic([message[1]]);
    await choose(pdf("notes.pdf", "notes"));
    expect(await send()).toEqual([
      ["pdf", "notes.pdf", base64("notes")],
      ["file", "notes.pdf", base64("notes")],
    ]);
  });

  it("sends a paper once after it was removed and chosen again", async () => {
    const { user, send, choose } = await mountMimic(message);
    const exam = pdf("exam.pdf", "exam");
    await choose(exam);
    await user.click(screen.getByRole("button", { name: "Remove PDF" }));
    await choose(exam);
    expect(await send()).toEqual([
      ["pdf", "exam.pdf", base64("exam")],
      ...messageSent,
    ]);
  });

  it("does not send the chosen paper with a custom quiz", async () => {
    const { user, send, choose } = await mountMimic(message);
    await choose(pdf("exam.pdf", "exam"));
    await user.click(screen.getByRole("button", { name: "Custom" }));
    expect(await send()).toEqual(messageSent);
  });
});

describe("what was confirmed", () => {
  type Attachment = { type: string; filename: string; base64?: string };
  const chat = {
    value: "",
    label: "Chat",
    description: "Chat",
    icon: MessageSquare,
    allowedTools: [],
  };
  const file = (name: string, type = "application/pdf") =>
    new File([name], name, { type });
  const DOCX =
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

  async function mountMimic({
    attachments = [],
    onSubmit = vi.fn(),
  }: { attachments?: Attachment[]; onSubmit?: () => void } = {}) {
    const user = userEvent.setup();
    const composer = (activeCapValue = "deep_question") => (
      <StandaloneComposer
        onSubmit={onSubmit}
        onCancelStreaming={vi.fn()}
        isStreaming={false}
        hasMessages={false}
        capabilities={[chat, quiz]}
        activeCapValue={activeCapValue}
        seedAttachments={{ id: 1, attachments }}
      />
    );
    const view = render(composer());
    await user.click(await screen.findByRole("button", { name: "Mimic Paper" }));
    const button = () => screen.getByRole("button", { name: /^Confirm/ });
    return {
      user,
      confirm: async () => {
        await user.click(button());
        expect(confirmed()).toBe(true);
      },
      canConfirm: () => !(button() as HTMLButtonElement).disabled,
      switchTo: (value: string) => view.rerender(composer(value)),
      unmount: view.unmount,
      folder: () => screen.getByRole("textbox", { name: /^Parsed Dir/ }),
    };
  }
  const confirmed = () => harness.props!.capabilityConfigConfirmed;
  const add = (...files: File[]) =>
    act(async () => {
      await (harness.props!.onAddFiles as (list: File[]) => Promise<void>)(files);
    });
  const remove = (index: number) =>
    act(async () => {
      (harness.props!.onRemoveAttachment as (at: number) => void)(index);
    });
  /** Hold the next file read until the test lets it finish. */
  const holdNextRead = () => {
    let finish!: () => void;
    vi.mocked(readFileAsDataUrl).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = () => resolve("data:application/pdf;base64,eA==");
        }),
    );
    return () => finish();
  };

  afterEach(() => window.history.replaceState(null, "", "/"));

  it("does not pass from one attached paper to its replacement", async () => {
    const { confirm, canConfirm } = await mountMimic();
    await add(file("a.pdf"));
    await confirm();
    await remove(0);
    expect(confirmed()).toBe(false);
    await add(file("b.pdf"));
    expect(confirmed()).toBe(false);
    expect(canConfirm()).toBe(true);
  });

  it("is asked for again when the same file comes back", async () => {
    const { confirm } = await mountMimic();
    const paper = file("a.pdf");
    await add(paper);
    await confirm();
    await remove(0);
    await add(paper);
    expect(confirmed()).toBe(false);
  });

  it("ends when a PDF outranks the confirmed folder, and stays ended", async () => {
    const { user, confirm, folder } = await mountMimic();
    await user.type(folder(), "exam-1");
    await confirm();
    await add(file("a.pdf"));
    expect(confirmed()).toBe(false);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Using a.pdf, attached to your message. The parsed folder is not used while a PDF is attached.",
    );
    await remove(0);
    expect(confirmed()).toBe(false);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Using the parsed folder as the paper.",
    );
  });

  it("ends when removing the confirmed PDF uncovers a folder", async () => {
    const { user, confirm, folder } = await mountMimic();
    await add(file("a.pdf"));
    await user.type(folder(), "exam-1");
    await confirm();
    await remove(0);
    expect(confirmed()).toBe(false);
  });

  it("passes to no other PDF when the first one is removed", async () => {
    const { confirm } = await mountMimic();
    await add(file("a.pdf"), file("b.pdf"));
    await confirm();
    await remove(0);
    expect(confirmed()).toBe(false);
  });

  it("survives attachments that leave the paper as it is", async () => {
    const { confirm } = await mountMimic();
    await add(file("a.pdf"));
    await confirm();
    await add(file("page.png", "image/png"));
    await add(file("notes.docx", DOCX));
    await add(file("later.pdf"));
    expect(confirmed()).toBe(true);
    await remove(1);
    expect(confirmed()).toBe(true);
  });

  it("covers every document when there is no PDF or folder", async () => {
    const { confirm } = await mountMimic();
    await add(file("one.docx", DOCX));
    await confirm();
    await add(file("page.png", "image/png"));
    expect(confirmed()).toBe(true);
    await add(file("two.docx", DOCX));
    expect(confirmed()).toBe(false);
  });

  it("recognises an attached PDF that has no extension", async () => {
    const { confirm } = await mountMimic();
    await add(file("exam"));
    await confirm();
  });

  it("is not affected by attachments in Custom mode", async () => {
    const { user, confirm } = await mountMimic();
    await user.click(screen.getByRole("button", { name: "Custom" }));
    await confirm();
    await add(file("a.pdf"));
    expect(confirmed()).toBe(true);
  });

  it("ends when a slow PDF arrives after the folder was confirmed", async () => {
    const { user, confirm, folder } = await mountMimic();
    await user.type(folder(), "exam-1");
    const finish = holdNextRead();
    const adding = (
      harness.props!.onAddFiles as (list: File[]) => Promise<void>
    )([file("slow.pdf")]);
    await confirm();
    await act(async () => {
      finish();
      await adding;
    });
    expect(confirmed()).toBe(false);
  });

  it("ends when the host opens a conversation in another mode", async () => {
    const { user, confirm, folder, switchTo } = await mountMimic();
    await user.type(folder(), "exam-1");
    await confirm();
    switchTo("");
    switchTo("deep_question");
    expect(confirmed()).toBe(false);
  });

  describe("while the chosen PDF is being read for sending", () => {
    async function startSend() {
      const onSubmit = vi.fn();
      window.history.replaceState(null, "", "/learning/reading/w/sessions/a");
      const view = await mountMimic({ onSubmit });
      await view.user.upload(
        screen.getByLabelText("Upload PDF"),
        file("exam.pdf"),
      );
      await view.confirm();
      const finish = holdNextRead();
      const sending = (
        harness.props!.onSend as (text: string) => Promise<unknown>
      )("go");
      const settle = async () => {
        let result: unknown;
        await act(async () => {
          finish();
          result = await sending;
        });
        return result;
      };
      return { onSubmit, settle, unmount: view.unmount };
    }

    it("sends once when the conversation stays open", async () => {
      const { onSubmit, settle } = await startSend();
      expect(await settle()).not.toBe(false);
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });

    it("sends nothing into a conversation opened meanwhile", async () => {
      const { onSubmit, settle } = await startSend();
      window.history.replaceState(null, "", "/learning/reading/w/sessions/b");
      expect(await settle()).toBe(false);
      expect(onSubmit).not.toHaveBeenCalled();
    });

    it("sends nothing after the composer is gone", async () => {
      const { onSubmit, settle, unmount } = await startSend();
      unmount();
      expect(await settle()).toBe(false);
      expect(onSubmit).not.toHaveBeenCalled();
    });
  });
});
