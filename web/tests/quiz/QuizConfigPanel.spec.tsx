import { useEffect, useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import CapabilityConfigCard from "@/components/chat/home/CapabilityConfigCard";
import QuizConfigPanel from "@/components/quiz/QuizConfigPanel";
import {
  buildQuizWSConfig,
  DEFAULT_QUIZ_CONFIG,
  type DeepQuestionFormConfig,
} from "@/lib/quiz-types";

initI18n("en");

beforeAll(() => {
  // jsdom has no pointer capture.
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

let current: DeepQuestionFormConfig;

/** Holds the form the way the composers do: any edit drops the confirmation. */
function Host({
  initial,
  paperAttached,
  startConfirmed = false,
}: {
  initial?: Partial<DeepQuestionFormConfig>;
  paperAttached?: boolean;
  startConfirmed?: boolean;
}) {
  const [value, setValue] = useState({ ...DEFAULT_QUIZ_CONFIG, ...initial });
  const [pdf, setPdf] = useState<File | null>(null);
  const [confirmed, setConfirmed] = useState(startConfirmed);
  useEffect(() => {
    current = value;
  }, [value]);
  return (
    <CapabilityConfigCard
      capability="deep_question"
      confirmed={confirmed}
      canConfirm
      onConfirm={() => setConfirmed(true)}
    >
      <QuizConfigPanel
        value={value}
        onChange={(next) => {
          setValue(next);
          setConfirmed(false);
        }}
        uploadedPdf={pdf}
        onUploadPdf={(file) => {
          setPdf(file);
          setConfirmed(false);
        }}
        paperAttached={paperAttached}
      />
    </CapabilityConfigCard>
  );
}

const twoTypes = {
  question_types: ["choice", "short_answer"],
} satisfies Partial<DeepQuestionFormConfig>;
const count = () => screen.getByRole("spinbutton", { name: /^Count/ });
const confirm = () => screen.getByRole("button", { name: /^Confirm/ });
const divider = () =>
  screen.getByRole("slider", { name: "Adjust Multiple Choice and Short Answer" });

describe("quiz count", () => {
  it("lets 10 be typed over 99 with two types selected", async () => {
    const user = userEvent.setup();
    render(<Host initial={{ ...twoTypes, num_questions: 99 }} />);
    expect(confirm()).toBeDisabled();

    await user.tripleClick(count());
    await user.keyboard("1");
    expect(count()).toHaveValue("1");
    expect(count()).toHaveAccessibleDescription(/Enter at least 2/);
    expect(confirm()).toBeDisabled();

    await user.keyboard("0");
    expect(count()).toHaveValue("10");
    expect(count()).toBeValid();
    expect(divider()).toHaveAttribute(
      "aria-valuetext",
      "Multiple Choice: 5, Short Answer: 5",
    );
    await user.click(confirm());
    expect(confirm()).toHaveTextContent("Confirmed");
    expect(buildQuizWSConfig(current)).toMatchObject({
      num_questions: 10,
      per_type_counts: { choice: 5, short_answer: 5 },
    });
  });

  it.each(["0", "51", "99", "1.5", "abc"])(
    "keeps %s visible and refuses to confirm it",
    async (typed) => {
      const user = userEvent.setup();
      render(<Host />);
      await user.clear(count());
      expect(count()).toHaveValue("");
      expect(confirm()).toBeDisabled();
      await user.type(count(), typed);
      await user.tab();
      expect(count()).toHaveValue(typed);
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Enter a whole number from 1 to 50.",
      );
      expect(confirm()).toBeDisabled();
    },
  );

  it("states the range, which starts at the number of selected types", () => {
    render(<Host initial={twoTypes} />);
    expect(screen.getByText("Count (2–50)")).toBeInTheDocument();
  });

  it("steps with the arrow keys, but not while an input method composes", () => {
    render(<Host />);
    fireEvent.keyDown(count(), { key: "ArrowUp" });
    expect(count()).toHaveValue("4");
    fireEvent.keyDown(count(), { key: "ArrowUp", isComposing: true });
    expect(count()).toHaveValue("4");
    fireEvent.keyDown(count(), { key: "ArrowDown" });
    expect(count()).toHaveValue("3");
  });

  it("accepts full-width digits and tidies them on blur", () => {
    render(<Host />);
    fireEvent.change(count(), { target: { value: "１２" } });
    expect(count()).toHaveValue("１２");
    expect(current.num_questions).toBe(12);
    fireEvent.blur(count());
    expect(count()).toHaveValue("12");
  });

  it("does not treat a restored invalid setup as confirmed", () => {
    render(<Host initial={{ num_questions: 99 }} startConfirmed />);
    expect(screen.queryByText("Confirmed")).toBeNull();
    expect(confirm()).toBeDisabled();
  });
});

describe("type mix", () => {
  const ten = { ...twoTypes, num_questions: 10 };

  it("moves with the keyboard, keeps the total and drops the confirmation", () => {
    render(<Host initial={ten} startConfirmed />);
    const press = (key: string) => fireEvent.keyDown(divider(), { key });
    expect(divider()).toHaveAttribute("tabindex", "0");

    press("ArrowRight");
    expect(current.per_type_counts).toEqual({ choice: 6, short_answer: 4 });
    expect(confirm()).toBeEnabled();
    press("Home");
    expect(current.per_type_counts).toEqual({ choice: 1, short_answer: 9 });
    press("ArrowLeft");
    expect(current.per_type_counts).toEqual({ choice: 1, short_answer: 9 });
    press("End");
    expect(current.per_type_counts).toEqual({ choice: 9, short_answer: 1 });
    expect(current.num_questions).toBe(10);
  });

  it("still drags with the pointer, including back to the start", () => {
    render(<Host initial={ten} />);
    vi.spyOn(divider().parentElement!, "getBoundingClientRect").mockReturnValue(
      { left: 0, width: 100 } as DOMRect,
    );
    // jsdom's PointerEvent support varies; a MouseEvent carries clientX.
    const pointer = (type: string, clientX: number) =>
      fireEvent(
        divider(),
        new MouseEvent(type, { bubbles: true, cancelable: true, clientX }),
      );
    pointer("pointerdown", 50);
    pointer("pointermove", 20);
    expect(current.per_type_counts).toEqual({ choice: 2, short_answer: 8 });
    pointer("pointermove", 50);
    expect(current.per_type_counts).toEqual({ choice: 5, short_answer: 5 });
    pointer("pointerup", 50);
    pointer("pointermove", 90);
    expect(current.per_type_counts).toEqual({ choice: 5, short_answer: 5 });
  });

  it("asks for a higher count instead of raising it when types are added", async () => {
    const user = userEvent.setup();
    const { container } = render(
      <Host initial={{ num_questions: 1, question_types: ["choice"] }} />,
    );
    await user.click(container.querySelector("button[aria-expanded]")!);
    await user.click(screen.getByRole("button", { name: "Coding" }));
    expect(count()).toHaveValue("1");
    expect(screen.getByRole("alert")).toHaveTextContent("2 types selected.");
    expect(confirm()).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Coding" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(confirm()).toBeEnabled();
  });
});

describe("mimic source", () => {
  const mimic = { mode: "mimic" } satisfies Partial<DeepQuestionFormConfig>;
  const needsSource = /Mimic Paper needs a source/;

  it("cannot be confirmed without a paper", async () => {
    const user = userEvent.setup();
    render(<Host paperAttached={false} />);
    await user.click(screen.getByRole("button", { name: "Mimic Paper" }));
    expect(screen.getByRole("alert")).toHaveTextContent(needsSource);
    expect(confirm()).toBeDisabled();

    await user.type(screen.getByRole("textbox", { name: /^Parsed Dir/ }), "exam-1");
    expect(screen.queryByText(needsSource)).toBeNull();
    expect(confirm()).toBeEnabled();
  });

  it("accepts an uploaded PDF and asks again once it is removed", async () => {
    const user = userEvent.setup();
    const { container } = render(<Host initial={mimic} paperAttached={false} />);
    await user.upload(
      container.querySelector<HTMLInputElement>('input[type="file"]')!,
      new File(["%PDF"], "exam.pdf", { type: "application/pdf" }),
    );
    expect(confirm()).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Remove PDF" }));
    expect(confirm()).toBeDisabled();
  });

  it("names the document attached to the message as the source", () => {
    render(<Host initial={mimic} paperAttached />);
    expect(screen.getByText(/Using the document attached/)).toBeInTheDocument();
    expect(confirm()).toBeEnabled();
  });

  it("explains without refusing when the host cannot see attachments", () => {
    render(<Host initial={mimic} />);
    expect(screen.getByText(needsSource)).toBeInTheDocument();
    expect(confirm()).toBeEnabled();
  });

  it("validates the maximum too", async () => {
    const user = userEvent.setup();
    render(<Host initial={mimic} paperAttached />);
    const max = screen.getByRole("spinbutton", { name: /^Max \(1–100\)/ });
    await user.clear(max);
    await user.type(max, "101");
    expect(max).toHaveAccessibleDescription("Enter a whole number from 1 to 100.");
    expect(confirm()).toBeDisabled();
  });
});

describe("paper and type fields", () => {
  const LONG = `${"a-very-long-exam-name-".repeat(8)}.pdf`;
  const pdfFile = (name = LONG) =>
    new File(["%PDF"], name, { type: "application/pdf" });

  /** The panel alone with a paper already uploaded. */
  const uploaded = () => {
    const onUploadPdf = vi.fn();
    const onChange = vi.fn();
    render(
      <QuizConfigPanel
        value={{ ...DEFAULT_QUIZ_CONFIG, mode: "mimic" }}
        onChange={onChange}
        uploadedPdf={pdfFile()}
        onUploadPdf={onUploadPdf}
      />,
    );
    return { onUploadPdf, onChange };
  };

  it("keeps the PDF when anything but the remove button is clicked", async () => {
    const user = userEvent.setup();
    const { onUploadPdf, onChange } = uploaded();
    const name = screen.getByText(LONG);
    await user.click(screen.getByText("Paper"));
    await user.click(name);
    await user.click(name.parentElement!);
    await user.click(name.parentElement!.querySelector("svg")!);
    expect(onUploadPdf).not.toHaveBeenCalled();
    expect(onChange).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Remove PDF" }));
    expect(onUploadPdf).toHaveBeenCalledExactlyOnceWith(null);
  });

  it.each(["{Enter}", " "])("removes once from the keyboard with %j", async (key) => {
    const user = userEvent.setup();
    const { onUploadPdf } = uploaded();
    screen.getByRole("button", { name: "Remove PDF" }).focus();
    await user.keyboard(key);
    expect(onUploadPdf).toHaveBeenCalledExactlyOnceWith(null);
  });

  it("names the group and keeps a long file name readable", () => {
    uploaded();
    expect(screen.getByRole("group", { name: "Paper" })).toContainElement(
      screen.getByRole("button", { name: "Remove PDF" }),
    );
    expect(screen.getByText(LONG)).toHaveAttribute("title", LONG);
  });

  it("opens the picker once per click and can be reached with Tab", async () => {
    const user = userEvent.setup();
    render(<Host initial={{ mode: "mimic" }} paperAttached={false} />);
    const picker = screen.getByLabelText<HTMLInputElement>("Upload PDF");
    const opened = vi.fn();
    picker.addEventListener("click", opened);
    expect(picker.labels).toHaveLength(1);

    await user.click(screen.getByText("Paper"));
    expect(opened).not.toHaveBeenCalled();
    await user.click(screen.getByText("Upload PDF"));
    expect(opened).toHaveBeenCalledTimes(1);

    screen.getByRole("button", { name: "Mimic Paper" }).focus();
    await user.tab();
    expect(picker).toHaveFocus();
    expect(picker).toHaveAccessibleDescription(/Mimic Paper needs a source/);
  });

  it("takes the same file again after it was removed", async () => {
    const user = userEvent.setup();
    render(<Host initial={{ mode: "mimic" }} paperAttached={false} />);
    const file = pdfFile("exam.pdf");
    await user.upload(screen.getByLabelText("Upload PDF"), file);
    await user.click(screen.getByRole("button", { name: "Remove PDF" }));
    await user.upload(screen.getByLabelText("Upload PDF"), file);
    expect(screen.getByText("exam.pdf")).toBeInTheDocument();
  });

  it("closes the type menu from its title without reopening it", async () => {
    const user = userEvent.setup();
    render(<Host initial={twoTypes} />);
    const trigger = screen.getByRole("button", { name: "Type 2 types" });
    await user.click(screen.getByText("Type"));
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    await user.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    await user.click(screen.getByText("Type"));
    expect(trigger).toHaveAttribute("aria-expanded", "false");
  });
});

describe("focus after the PDF is removed", () => {
  const pdf = new File(["%PDF"], "exam.pdf", { type: "application/pdf" });
  const panel = (
    uploadedPdf: File | null,
    onUploadPdf: (file: File | null) => void = vi.fn(),
  ) => (
    <>
      <button type="button">Elsewhere</button>
      <QuizConfigPanel
        value={{ ...DEFAULT_QUIZ_CONFIG, mode: "mimic" }}
        onChange={vi.fn()}
        uploadedPdf={uploadedPdf}
        onUploadPdf={onUploadPdf}
      />
    </>
  );
  const remove = () => screen.getByRole("button", { name: "Remove PDF" });
  const picker = () => screen.getByLabelText<HTMLInputElement>("Upload PDF");

  it.each(["mouse", "{Enter}", " "])(
    "moves to the upload control after removing with %j",
    async (how) => {
      const user = userEvent.setup();
      render(<Host initial={{ mode: "mimic" }} paperAttached={false} />);
      await user.upload(picker(), pdf);
      if (how === "mouse") {
        await user.click(remove());
      } else {
        remove().focus();
        await user.keyboard(how);
      }
      expect(picker()).toHaveFocus();
      expect(screen.getByRole("group", { name: "Paper" })).toContainElement(
        picker(),
      );

      await user.tab();
      expect(screen.getByRole("textbox", { name: /^Parsed Dir/ })).toHaveFocus();
      await user.upload(picker(), pdf);
      expect(screen.getByText("exam.pdf")).toBeInTheDocument();
    },
  );

  it("leaves focus alone when the paper is cleared from outside", () => {
    const view = render(panel(pdf));
    screen.getByRole("button", { name: "Elsewhere" }).focus();
    view.rerender(panel(null));
    expect(screen.getByRole("button", { name: "Elsewhere" })).toHaveFocus();

    view.rerender(panel(pdf));
    screen.getByRole("button", { name: "Elsewhere" }).blur();
    view.rerender(panel(null));
    expect(picker()).not.toHaveFocus();
  });

  it("does not save up a focus move when the removal is not applied", async () => {
    const user = userEvent.setup();
    const view = render(panel(pdf));
    await user.click(remove());
    expect(remove()).toHaveFocus();
    view.rerender(panel(null));
    expect(picker()).not.toHaveFocus();
  });

  it("does nothing when the file picker is cancelled", () => {
    const onUploadPdf = vi.fn();
    render(panel(null, onUploadPdf));
    screen.getByRole("button", { name: "Elsewhere" }).focus();
    fireEvent.change(picker(), { target: { files: [] } });
    expect(onUploadPdf).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Elsewhere" })).toHaveFocus();
  });

  it("survives the panel closing as part of the removal", async () => {
    const user = userEvent.setup();
    function Closing() {
      const [open, setOpen] = useState(true);
      return open ? panel(pdf, () => setOpen(false)) : <p>Closed</p>;
    }
    render(<Closing />);
    await user.click(remove());
    expect(screen.getByText("Closed")).toBeInTheDocument();
    expect(document.body).toHaveFocus();
  });

  it("still accepts a dropped PDF without moving focus", () => {
    const onUploadPdf = vi.fn();
    render(panel(null, onUploadPdf));
    screen.getByRole("button", { name: "Elsewhere" }).focus();
    fireEvent.drop(picker().closest("label")!, {
      dataTransfer: { files: [pdf] },
    });
    expect(onUploadPdf).toHaveBeenCalledExactlyOnceWith(pdf);
    expect(screen.getByRole("button", { name: "Elsewhere" })).toHaveFocus();
  });
});

describe("which paper is used", () => {
  const PDF = new File(["%PDF"], "exam.pdf", { type: "application/pdf" });
  type Props = Partial<React.ComponentProps<typeof QuizConfigPanel>> & {
    folder?: string;
  };
  const panel = ({ folder = "", ...props }: Props = {}) => (
    <QuizConfigPanel
      value={{ ...DEFAULT_QUIZ_CONFIG, mode: "mimic", paper_path: folder }}
      onChange={vi.fn()}
      uploadedPdf={null}
      onUploadPdf={vi.fn()}
      {...props}
    />
  );
  const status = () => screen.getByRole("status");
  const attached = { paperAttached: true, attachedPdfName: "notes.pdf" };

  it.each<[string, Props, string]>([
    [
      "the panel's PDF",
      { uploadedPdf: PDF, paperAttached: false, attachedPdfName: null },
      "Using exam.pdf as the paper.",
    ],
    [
      "the panel's PDF over the message's",
      { uploadedPdf: PDF, ...attached },
      "Using exam.pdf, chosen here. The PDF attached to your message is not the paper.",
    ],
    [
      "the message's PDF",
      attached,
      "Using notes.pdf, attached to your message, as the paper.",
    ],
    [
      "the message's PDF over the folder",
      { ...attached, folder: "exam-1" },
      "Using notes.pdf, attached to your message. The parsed folder is not used while a PDF is attached.",
    ],
    [
      "the folder over another document",
      { paperAttached: true, attachedPdfName: null, folder: "exam-1" },
      "Using the parsed folder as the paper.",
    ],
    [
      "another document",
      { paperAttached: true, attachedPdfName: null },
      "Using the document attached to your message as the paper.",
    ],
  ])("names %s", (_name, props, text) => {
    render(panel(props));
    expect(status()).toHaveTextContent(text);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("claims nothing when the host cannot tell what is attached", () => {
    const view = render(panel({ paperAttached: true, folder: "exam-1" }));
    expect(status()).toBeEmptyDOMElement();
    view.rerender(panel({ folder: "exam-1" }));
    expect(status()).toBeEmptyDOMElement();
  });

  it("leaves a missing paper to the error alone", () => {
    render(panel({ paperAttached: false, attachedPdfName: null }));
    expect(status()).toBeEmptyDOMElement();
    expect(screen.getByRole("alert")).toHaveTextContent(/needs a source/);
  });

  it("updates one mounted region without touching focus or the folder", () => {
    const view = render(panel({ paperAttached: false, attachedPdfName: null, folder: "exam-1" }));
    const region = status();
    const folder = screen.getByRole("textbox", { name: /^Parsed Dir/ });
    folder.focus();
    view.rerender(panel({ ...attached, folder: "exam-1" }));
    expect(status()).toBe(region);
    expect(folder).toHaveFocus();
    expect(folder).toBeEnabled();
    expect(folder).toHaveValue("exam-1");
    expect(folder).toHaveAccessibleDescription(/parsed folder is not used/);

    view.rerender(panel({ paperAttached: false, attachedPdfName: null, folder: "exam-1" }));
    expect(region).toHaveTextContent("Using the parsed folder as the paper.");
  });

  it("does not change the announcement on every keystroke", async () => {
    const user = userEvent.setup();
    render(<Host initial={{ mode: "mimic", paper_path: "e" }} paperAttached={false} />);
    const before = status().textContent;
    await user.type(screen.getByRole("textbox", { name: /^Parsed Dir/ }), "xam-1");
    expect(status().textContent).toBe(before);
  });
});
