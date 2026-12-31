import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import React from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import ResearchOutlineEditor, {
  type OutlineStatus,
} from "@/components/research/ResearchOutlineEditor";
import {
  RESEARCH_CONFIRMATIONS,
  RESEARCH_NOTICES,
} from "@/features/chat/controllers/research-runs";
import {
  LOW_ROUND_PRESETS,
  MAX_CONFIRMED_SUBTOPICS,
  type OutlineItem,
} from "@/lib/research-types";

const fixture = vi.hoisted(() => ({
  t: (key: string, values?: Record<string, unknown>) =>
    key.replace(/\{\{(\w+)\}\}/g, (_, name) => String(values?.[name] ?? "")),
}));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: fixture.t }) }));

const outline = (count: number): OutlineItem[] =>
  Array.from({ length: count }, (_, n) => ({
    title: `Topic ${n + 1}`,
    overview: "",
  }));

function renderEditor(count: number, status?: OutlineStatus) {
  const onConfirm = vi.fn();
  const props = { outline: outline(count), topic: "Topic", onConfirm };
  const view = render(<ResearchOutlineEditor {...props} status={status} />);
  return {
    onConfirm,
    setStatus: (next: typeof status) =>
      view.rerender(<ResearchOutlineEditor {...props} status={next} />),
  };
}

const add = () => screen.getByRole("button", { name: "Add sub-topic" });
const start = () => screen.getByRole("button", { name: "Start Research" });

afterEach(cleanup);

it("counts the sub-topics that will be sent and warns about extra cost", () => {
  renderEditor(2, "editing");
  const count = screen.getByRole("status");
  expect(count).toHaveTextContent("Sub-topics to research: 2 (limit 12)");
  expect(screen.getByText(/can cost more.*up to 12 in total/)).toBeVisible();

  // An untitled row is not sent, so it does not count yet.
  fireEvent.click(add());
  expect(count).toHaveTextContent("Sub-topics to research: 2");
  fireEvent.change(screen.getAllByPlaceholderText("Sub-topic title...")[2], {
    target: { value: "Mine" },
  });
  expect(count).toHaveTextContent("Sub-topics to research: 3");
  fireEvent.click(screen.getByRole("button", { name: "Remove Mine" }));
  expect(count).toHaveTextContent("Sub-topics to research: 2");
});

it("stops adding at the limit, keeps focus and still starts", () => {
  const { onConfirm } = renderEditor(MAX_CONFIRMED_SUBTOPICS - 1, "editing");
  expect(add()).not.toHaveAttribute("aria-disabled");
  add().focus();
  fireEvent.click(add());
  expect(add()).toHaveFocus();
  expect(add()).toHaveAttribute("aria-disabled", "true");
  expect(add()).toHaveAccessibleDescription(/limit reached/);

  fireEvent.click(add());
  const titles = screen.getAllByPlaceholderText("Sub-topic title...");
  expect(titles).toHaveLength(MAX_CONFIRMED_SUBTOPICS);
  fireEvent.change(titles[MAX_CONFIRMED_SUBTOPICS - 1], {
    target: { value: "Last" },
  });
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(start());
  expect(onConfirm.mock.calls[0][0]).toHaveLength(MAX_CONFIRMED_SUBTOPICS);
});

it("keeps every row of a longer outline and says how many to remove", () => {
  const { onConfirm } = renderEditor(MAX_CONFIRMED_SUBTOPICS + 1, "editing");
  expect(screen.getAllByPlaceholderText("Sub-topic title...")).toHaveLength(13);
  expect(screen.getByRole("alert")).toHaveTextContent(
    "One run can research at most 12 sub-topics. Remove 1 to start.",
  );
  expect(start()).toBeDisabled();
  expect(start()).toHaveAccessibleDescription(/Remove 1 to start/);
  fireEvent.click(start());
  expect(onConfirm).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Remove Topic 13" }));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(start()).toBeEnabled();
});

it("shows the confirmed list, and keeps the edits if the run fails", () => {
  const { setStatus } = renderEditor(2, "editing");
  fireEvent.click(add());
  fireEvent.change(screen.getAllByPlaceholderText("Sub-topic title...")[2], {
    target: { value: "Mine" },
  });
  fireEvent.click(start());
  setStatus("researching");
  const header = screen.getByRole("button", { name: /3 sub-topics/ });
  fireEvent.click(header);
  expect(screen.getByText("Mine")).toBeInTheDocument();

  setStatus("failed");
  expect(screen.getByDisplayValue("Mine")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Retry Research" })).toBeEnabled();
});

/** Starts an outline of two topics whose connection drops unanswered. */
function dropStart(
  ask: Partial<Record<"onRecheck" | "onWithdraw", () => void | Promise<void>>> = {},
) {
  const onConfirm = vi.fn();
  const props = { outline: outline(2), topic: "Topic", onConfirm, ...ask };
  const view = render(<ResearchOutlineEditor {...props} status="editing" />);
  const setStatus = (next: OutlineStatus) =>
    view.rerender(<ResearchOutlineEditor {...props} status={next} />);
  fireEvent.click(start());
  setStatus("unconfirmed");
  return { onConfirm, setStatus };
}

const recheckButton = () => screen.queryByRole("button", { name: "Check again" });
const withdrawButton = () =>
  screen.queryByRole("button", { name: "Withdraw if not started" });

/** Nothing on screen edits or starts the outline. */
function expectLocked() {
  expect(screen.queryByRole("button", { name: /Start|Retry|Edit/ })).toBeNull();
  expect(screen.queryByRole("textbox")).toBeNull();
}

it("keeps a dropped start locked, unsent and not called a failure", () => {
  const { onConfirm } = dropStart({ onRecheck: vi.fn(), onWithdraw: vi.fn() });
  expect(screen.getByText("Not confirmed")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent(
    /not known whether.*has started.*may still be running and being billed/,
  );
  expect(screen.queryByText(/Research failed/)).toBeNull();
  expectLocked();
  fireEvent.click(screen.getByRole("button", { name: /2 sub-topics/ }));
  expect(screen.getByText("Topic 2")).toBeInTheDocument();
  expectLocked();
  expect(onConfirm).toHaveBeenCalledTimes(1);
});

it("does not take a missing reply after reconnecting for an answer", () => {
  const { setStatus, onConfirm } = dropStart();
  setStatus("editing");
  expect(screen.getByText("Not confirmed")).toBeInTheDocument();
  expectLocked();
  expect(onConfirm).toHaveBeenCalledTimes(1);
});

it("follows the server once it reports on the dropped start", () => {
  const { setStatus } = dropStart({ onRecheck: vi.fn(), onWithdraw: vi.fn() });
  setStatus("researching");
  expect(screen.getByText("Researching")).toBeInTheDocument();
  expect(recheckButton()).toBeNull();
  expect(withdrawButton()).toBeNull();
  setStatus("done");
  expect(screen.getByText("Research Complete")).toBeInTheDocument();
  setStatus("failed");
  expect(screen.getByRole("button", { name: "Retry Research" })).toBeEnabled();
});

it("offers no withdrawal where the server cannot void a start", () => {
  dropStart({ onRecheck: vi.fn() });
  expect(recheckButton()).toBeInTheDocument();
  expect(withdrawButton()).toBeNull();
  expect(screen.queryByText(/Withdrawing/)).toBeNull();
  expectLocked();
});

it.each(["onRecheck", "onWithdraw"] as const)(
  "stays locked when %s is answered without settling the run",
  async (question) => {
    const onRecheck = vi.fn();
    const onWithdraw = vi.fn();
    const { onConfirm } = dropStart({ onRecheck, onWithdraw });
    const button = question === "onRecheck" ? recheckButton : withdrawButton;
    await act(async () => void fireEvent.click(button()!));
    // Looking is not withdrawing, nor the other way round.
    expect(onRecheck).toHaveBeenCalledTimes(question === "onRecheck" ? 1 : 0);
    expect(onWithdraw).toHaveBeenCalledTimes(question === "onWithdraw" ? 1 : 0);
    expect(screen.getByText("Not confirmed")).toBeInTheDocument();
    expectLocked();
    expect(onConfirm).toHaveBeenCalledTimes(1);
  },
);

it("stays locked when a withdrawal gets no answer", async () => {
  const onWithdraw = vi.fn(() => Promise.reject(new Error("timeout")));
  dropStart({ onRecheck: vi.fn(), onWithdraw });
  withdrawButton()!.focus();
  await act(async () => void fireEvent.click(withdrawButton()!));
  expect(screen.getByRole("alert")).toHaveTextContent(/Couldn't reach/);
  expect(withdrawButton()).toHaveFocus();
  expectLocked();
});

it("asks one question at a time", async () => {
  let answer!: () => void;
  const onWithdraw = vi.fn(
    () => new Promise<void>((resolve) => void (answer = resolve)),
  );
  const onRecheck = vi.fn();
  dropStart({ onRecheck, onWithdraw });
  fireEvent.click(withdrawButton()!);
  expect(recheckButton()).toHaveAttribute("aria-disabled", "true");
  fireEvent.click(recheckButton()!);
  fireEvent.click(screen.getByRole("button", { name: "Checking…" }));
  expect(onRecheck).not.toHaveBeenCalled();
  expect(onWithdraw).toHaveBeenCalledTimes(1);
  await act(async () => answer());
  expect(recheckButton()).not.toHaveAttribute("aria-disabled");
});

it("unlocks a withdrawn start, says what withdrawing does, starts nothing", async () => {
  const onWithdraw = vi.fn();
  const { setStatus, onConfirm } = dropStart({ onWithdraw });
  expect(withdrawButton()).toHaveAccessibleDescription(
    /has not started from starting.*does not stop research that has already started/,
  );
  withdrawButton()!.focus();
  await act(async () => void fireEvent.click(withdrawButton()!));
  setStatus("failed");
  expect(screen.getByRole("button", { name: "Retry Research" })).toBeEnabled();
  expect(document.body).not.toHaveFocus();
  expect(onConfirm).toHaveBeenCalledTimes(1);
});

it("offers no withdrawal once the start turns out to have begun", () => {
  const { setStatus } = dropStart({ onRecheck: vi.fn(), onWithdraw: vi.fn() });
  setStatus("unended");
  expect(screen.getByText("End not confirmed")).toBeInTheDocument();
  expect(withdrawButton()).toBeNull();
  expect(recheckButton()).toBeInTheDocument();
  expectLocked();
});

it("keeps one outline's doubt away from another", () => {
  const props = { topic: "Topic", onConfirm: vi.fn() };
  render(
    <>
      <ResearchOutlineEditor
        {...props}
        outline={outline(1)}
        status="unconfirmed"
      />
      <ResearchOutlineEditor {...props} outline={outline(2)} status="editing" />
    </>,
  );
  expect(screen.getAllByText("Not confirmed")).toHaveLength(1);
  expect(start()).toBeEnabled();
  expect(start()).not.toHaveAccessibleDescription();
});

function renderUnended(onRecheck?: () => void | Promise<void>) {
  const onConfirm = vi.fn();
  const props = { outline: outline(2), topic: "Topic", onConfirm, onRecheck };
  const view = render(<ResearchOutlineEditor {...props} status="unended" />);
  return {
    onConfirm,
    setStatus: (next: OutlineStatus) =>
      view.rerender(<ResearchOutlineEditor {...props} status={next} />),
  };
}

it("offers only another look at a run whose end is not confirmed", async () => {
  const onRecheck = vi.fn();
  const { onConfirm } = renderUnended(onRecheck);
  expect(screen.getByText("End not confirmed")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent(
    /may still be running and being billed.*cannot be started again/,
  );
  // Unlike a start that was never admitted, it cannot be withdrawn.
  expect(screen.queryByText("Not confirmed")).toBeNull();
  expectLocked();
  expect(screen.queryByText(/type in the chat to regenerate/)).toBeNull();
  expect(screen.queryByText(/Research failed|stopped/)).toBeNull();

  // Unfolding the card shows the outline, still without fields to edit.
  fireEvent.click(screen.getByRole("button", { name: /2 sub-topics/ }));
  expect(screen.getByText("Topic 2")).toBeInTheDocument();
  expect(screen.queryByRole("textbox")).toBeNull();

  expect(recheckButton()).toHaveAccessibleDescription(/may still be running/);
  await act(async () => void fireEvent.click(recheckButton()!));
  expect(onRecheck).toHaveBeenCalledTimes(1);
  expect(onConfirm).not.toHaveBeenCalled();
  expect(screen.getByText("End not confirmed")).toBeInTheDocument();
});

it("asks once at a time, keeps focus and stays locked if asking fails", async () => {
  let fail!: (error: Error) => void;
  const onRecheck = vi.fn(
    () => new Promise<void>((_, reject) => void (fail = reject)),
  );
  renderUnended(onRecheck);
  recheckButton()!.focus();
  fireEvent.click(recheckButton()!);
  const pending = screen.getByRole("button", { name: "Checking…" });
  expect(pending).toHaveAttribute("aria-disabled", "true");
  expect(pending).toHaveFocus();
  fireEvent.click(pending);
  expect(onRecheck).toHaveBeenCalledTimes(1);

  await act(async () => fail(new Error("offline")));
  expect(screen.getByRole("alert")).toHaveTextContent(/Couldn't reach/);
  expect(recheckButton()).not.toHaveAttribute("aria-disabled");
  expect(withdrawButton()).toBeNull();
  expect(screen.getByText("End not confirmed")).toBeInTheDocument();
});

it("has no button to press when nothing can ask the server", () => {
  renderUnended();
  expect(recheckButton()).toBeNull();
  expect(withdrawButton()).toBeNull();
});

it.each(["unconfirmed", "editing"] as const)(
  "does not unlock an unended run when the status falls back to %s",
  (status) => {
    const { setStatus } = renderUnended(vi.fn());
    setStatus(status);
    expect(screen.getByText("End not confirmed")).toBeInTheDocument();
    expect(withdrawButton()).toBeNull();
    expect(screen.queryByRole("button", { name: "Start Research" })).toBeNull();
  },
);

it("follows an unended run once the server can say what became of it", () => {
  const { setStatus } = renderUnended(vi.fn());
  setStatus("researching");
  expect(screen.getByText("Researching")).toBeInTheDocument();
  expect(recheckButton()).toBeNull();
  setStatus("unended");
  setStatus("failed");
  expect(screen.getByRole("button", { name: "Retry Research" })).toBeEnabled();
});

it("keeps an unended run's lock away from another outline", () => {
  const props = { topic: "Topic", onConfirm: vi.fn(), onRecheck: vi.fn() };
  render(
    <>
      <ResearchOutlineEditor {...props} outline={outline(1)} status="unended" />
      <ResearchOutlineEditor {...props} outline={outline(2)} status="editing" />
    </>,
  );
  expect(screen.getAllByText("End not confirmed")).toHaveLength(1);
  expect(start()).toBeEnabled();
});

it("states the limits the backend enforces", () => {
  const research = path.resolve(process.cwd(), "../deeptutor/agents/research");
  const config = readFileSync(path.join(research, "request_config.py"), "utf8");
  const pipeline = readFileSync(path.join(research, "pipeline.py"), "utf8");
  expect(config).toContain(
    `MAX_CONFIRMED_SUBTOPICS = ${MAX_CONFIRMED_SUBTOPICS}\n`,
  );
  for (const [preset, rounds] of Object.entries(LOW_ROUND_PRESETS)) {
    expect(config).toMatch(
      new RegExp(`"${preset}": \\{\\s*"max_iterations": ${rounds},`),
    );
  }
  // The settings copy says 4.
  expect(pipeline).toContain("MIN_TOOL_BLOCK_ITERATIONS = 4\n");
});

const KEYS = [
  "Research rounds per sub-topic are limited to {{rounds}}. When the model can use research tools, the limit rises to 4. A round can make several model and tool calls, so the total varies.",
  "Sub-topics to research: {{planned}} (limit {{limit}})",
  "Each extra sub-topic makes more model and tool calls, which can cost more. Research may also add sub-topics if it finds new leads, up to {{limit}} in total.",
  "One run can research at most {{limit}} sub-topics. Remove {{extra}} to start.",
  "Sub-topic limit reached. Remove one to add another.",
  "Not confirmed",
  "It is not known whether this research has started. It may still be running and being billed, so this outline stays locked.",
  "Withdrawing keeps research that has not started from starting, and then unlocks the outline. It does not stop research that has already started.",
  "Withdraw if not started",
  "End not confirmed",
  "Check again",
  "Checking…",
  ...Object.values(RESEARCH_NOTICES).filter(
    // Korean is a partial translation and falls back to English here.
    (notice) => notice !== RESEARCH_NOTICES.unreachable,
  ),
  ...Object.values(RESEARCH_CONFIRMATIONS).flatMap((copy) =>
    Object.values(copy),
  ),
];

it("shows the same words for an unended run as the notice does", () => {
  renderUnended();
  expect(screen.getByRole("status")).toHaveTextContent(
    RESEARCH_NOTICES.unended,
  );
});

const fields = (text: string) => (text.match(/{{\w+}}/g) ?? []).sort();
const locales = path.resolve(process.cwd(), "locales");
const languages = readdirSync(locales, { withFileTypes: true })
  .filter((entry) => entry.isDirectory())
  .map((entry) => entry.name);

it.each(languages)("%s has the research limit copy", (language) => {
  const copy = JSON.parse(
    readFileSync(path.join(locales, language, "app.json"), "utf8"),
  ) as Record<string, string>;
  for (const key of KEYS) {
    expect(copy[key], key).toBeTruthy();
    expect(fields(copy[key])).toEqual(fields(key));
    if (language !== "en") expect(copy[key]).not.toBe(key);
  }
});
